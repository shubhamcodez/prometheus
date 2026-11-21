"""PR-04 / F28: live process E2E for authenticated /ready handshake.

Spawns a real uvicorn (prometheus_sidecar entry) on an ephemeral loopback port.
Proves fail-closed without a strong token, success with a strong token + identity
verify, and shell-side rejection when another local process owns the port.

True packaged Tauri installer E2E is documented as residual in
docs/release/f28-pr04-handshake-e2e.md (this suite is the strongest automated
evidence that runs without a signed installer / GUI shell).
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http_json(
    method: str,
    url: str,
    *,
    headers: Optional[dict[str, str]] = None,
    timeout: float = 2.0,
) -> tuple[int, object]:
    req = Request(url, method=method)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = int(getattr(resp, "status", 200) or 200)
            try:
                return status, json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                return status, raw
    except HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        finally:
            try:
                exc.close()
            except Exception:
                pass
        try:
            body: object = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            body = raw
        return int(exc.code), body
    except URLError as exc:
        raise ConnectionError(str(exc)) from exc


def _wait_tcp(host: str, port: int, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.4):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def _wait_health(base: str, timeout: float = 45.0) -> dict:
    deadline = time.time() + timeout
    last: Exception | None = None
    while time.time() < deadline:
        try:
            status, body = _http_json("GET", f"{base}/health", timeout=1.5)
            if status == 200 and isinstance(body, dict) and body.get("status") == "ok":
                return body
        except Exception as exc:  # noqa: BLE001 — poll until up
            last = exc
        time.sleep(0.2)
    raise TimeoutError(f"sidecar /health not ready: {last}")


class _ImpostorHandler(BaseHTTPRequestHandler):
    """Wrong process on the port: public /health, optional fake /ready."""

    server_version = "ImpostorHTTP/1.0"
    mode = "health_only"  # health_only | ready_unauth | ready_401

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def do_GET(self) -> None:  # noqa: N802
        path = (self.path or "/").split("?", 1)[0]
        if path == "/health":
            body = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/ready":
            if self.mode == "ready_401":
                body = b'{"detail":"Unauthorized"}'
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.mode == "ready_unauth":
                # Looks vaguely ready but missing identity fields.
                body = b'{"status":"ok","ready":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()


def _start_impostor(port: int, mode: str) -> ThreadingHTTPServer:
    _ImpostorHandler.mode = mode
    server = ThreadingHTTPServer(("127.0.0.1", port), _ImpostorHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _shell_probe_ready(
    base: str,
    token: str,
    *,
    expected_data_root: Path,
    expected_launch_nonce: str,
) -> tuple[bool, str]:
    """Mirror Tauri wait_for_sidecar_ready outcomes (token + identity)."""
    from auth.local_token import is_strong_token
    from auth.sidecar_handshake import looks_like_impostor_health, verify_handshake

    if not is_strong_token(token):
        return False, "missing_api_token"
    try:
        status, health = _http_json("GET", f"{base}/health", timeout=1.5)
    except ConnectionError:
        return False, "port_closed"
    if status == 200 and looks_like_impostor_health(health):
        # Public health is not enough; continue to /ready.
        pass
    try:
        status, body = _http_json(
            "GET",
            f"{base}/ready",
            headers={"X-Prometheus-Token": token},
            timeout=2.0,
        )
    except ConnectionError:
        return False, "port_closed"
    if status in (401, 403):
        return False, "impostor_or_foreign_listener"
    if status == 404:
        return False, "impostor_no_ready"
    if not (200 <= status < 300):
        return False, f"http_{status}"
    ok, reason = verify_handshake(
        body,
        expected_data_root=expected_data_root,
        expected_launch_nonce=expected_launch_nonce,
    )
    if not ok:
        return False, reason
    return True, "ok"


class SidecarHandshakeLiveE2E(unittest.TestCase):
    """Live subprocess evidence for packaged/dev handshake path."""

    def setUp(self) -> None:
        self._procs: list[subprocess.Popen] = []
        self._servers: list[ThreadingHTTPServer] = []

    def tearDown(self) -> None:
        for server in self._servers:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        for proc in self._procs:
            self._stop_proc(proc)

    @staticmethod
    def _stop_proc(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        pid = proc.pid
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=3)
            except Exception:
                pass
        # Windows: reap any leftover tree holding data-dir logs.
        if sys.platform == "win32" and pid:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    timeout=10,
                )
            except Exception:
                pass
            time.sleep(0.3)
        for stream in (proc.stdout, proc.stderr):
            if stream is None:
                continue
            try:
                stream.close()
            except Exception:
                pass

    def _spawn_sidecar(
        self,
        *,
        port: int,
        data_dir: Path,
        launch_nonce: str,
        packaged: bool = True,
        build_version: str = "0.2.0",
        extra_env: Optional[dict[str, str]] = None,
    ) -> subprocess.Popen:
        env = os.environ.copy()
        # Keep the child isolated from the developer's real token / data.
        for key in (
            "PROMETHEUS_API_TOKEN",
            "PROMETHEUS_API_TOKEN_PATH",
            "PROMETHEUS_DATA_DIR",
            "PROMETHEUS_LAUNCH_NONCE",
            "PROMETHEUS_PACKAGED",
            "PROMETHEUS_BUILD_VERSION",
            "PORT",
            "UVICORN_RELOAD",
        ):
            env.pop(key, None)
        env.update(
            {
                "PORT": str(port),
                "PROMETHEUS_DATA_DIR": str(data_dir),
                "PROMETHEUS_LAUNCH_NONCE": launch_nonce,
                "PROMETHEUS_PACKAGED": "1" if packaged else "0",
                "PROMETHEUS_BUILD_VERSION": build_version,
                "UVICORN_RELOAD": "0",
                "PYTHONPATH": str(BACKEND_ROOT),
                "PYTHONUNBUFFERED": "1",
            }
        )
        if extra_env:
            env.update(extra_env)
        # Prefer the packaged entrypoint so env prep matches install behavior.
        proc = subprocess.Popen(
            [sys.executable, str(BACKEND_ROOT / "prometheus_sidecar.py")],
            cwd=str(BACKEND_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self._procs.append(proc)
        return proc

    def test_ready_fails_closed_without_token_and_succeeds_with_strong_token(self):
        from auth.local_token import is_strong_token
        from auth.sidecar_handshake import verify_handshake

        port = _free_port()
        td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(td.cleanup)
        data_dir = Path(td.name)
        nonce = "e2e-launch-nonce-0a1b2c3d"
        proc = self._spawn_sidecar(port=port, data_dir=data_dir, launch_nonce=nonce)
        self.addCleanup(lambda: self._stop_proc(proc))
        self.assertTrue(_wait_tcp("127.0.0.1", port, timeout=30), "sidecar never bound")
        if proc.poll() is not None:
            err = (proc.stderr.read() if proc.stderr else "") or ""
            self.fail(f"sidecar exited early code={proc.returncode}: {err[-800:]}")
        base = f"http://127.0.0.1:{port}"
        health = _wait_health(base)
        self.assertEqual(health.get("status"), "ok")
        self.assertIn("packaged", health)

        denied_status, denied_body = _http_json("GET", f"{base}/ready")
        self.assertEqual(denied_status, 401, denied_body)

        weak_status, _ = _http_json(
            "GET",
            f"{base}/ready",
            headers={"X-Prometheus-Token": "short"},
        )
        self.assertEqual(weak_status, 401)

        token_path = data_dir / "secrets" / "prometheus-api-token"
        deadline = time.time() + 20
        token = ""
        while time.time() < deadline:
            if token_path.is_file():
                token = token_path.read_text(encoding="utf-8").strip()
                if is_strong_token(token):
                    break
            time.sleep(0.1)
        self.assertTrue(is_strong_token(token), f"expected strong token file at {token_path}")

        ok_status, body = _http_json(
            "GET",
            f"{base}/ready",
            headers={"X-Prometheus-Token": token},
        )
        self.assertEqual(ok_status, 200, body)
        self.assertIsInstance(body, dict)
        good, reason = verify_handshake(
            body,
            expected_data_root=data_dir,
            expected_launch_nonce=nonce,
        )
        self.assertTrue(good, reason)
        self.assertEqual(body.get("build_version"), "0.2.0")
        self.assertEqual(body.get("launch_nonce"), nonce)
        self.assertTrue(body.get("data_root", {}).get("packaged"))

        # Shell-side probe (Tauri equivalent) accepts the live sidecar.
        accepted, why = _shell_probe_ready(
            base,
            token,
            expected_data_root=data_dir,
            expected_launch_nonce=nonce,
        )
        self.assertTrue(accepted, why)
        # Stop before tempdir cleanup so Windows can release log handles.
        self._stop_proc(proc)

    def test_wrong_process_on_port_rejected_by_shell_probe(self):
        """TC-0410: another local process binds the port → handshake rejects."""
        from auth.local_token import is_strong_token

        port = _free_port()
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            secrets = data_dir / "secrets"
            secrets.mkdir(parents=True, exist_ok=True)
            # Strong token the shell would read — impostor does not know/accept it.
            token = "a1b2c3d4e5f60718293a4b5c6d7e8f90112233445566778899aabbccddeeff00"
            self.assertTrue(is_strong_token(token))
            (secrets / "prometheus-api-token").write_text(token, encoding="utf-8")
            nonce = "real-shell-nonce"

            # Impostor A: TCP + /health only (classic TCP-ready false positive).
            impostor = _start_impostor(port, "health_only")
            self._servers.append(impostor)
            self.assertTrue(_wait_tcp("127.0.0.1", port, timeout=5))
            base = f"http://127.0.0.1:{port}"
            status, health = _http_json("GET", f"{base}/health")
            self.assertEqual(status, 200)
            self.assertEqual(health, {"status": "ok"})

            ok, reason = _shell_probe_ready(
                base,
                token,
                expected_data_root=data_dir,
                expected_launch_nonce=nonce,
            )
            self.assertFalse(ok)
            self.assertEqual(reason, "impostor_no_ready")

            impostor.shutdown()
            impostor.server_close()
            self._servers.remove(impostor)
            time.sleep(0.2)

            # Impostor B: answers /ready with 401 → foreign listener.
            impostor = _start_impostor(port, "ready_401")
            self._servers.append(impostor)
            self.assertTrue(_wait_tcp("127.0.0.1", port, timeout=5))
            ok, reason = _shell_probe_ready(
                base,
                token,
                expected_data_root=data_dir,
                expected_launch_nonce=nonce,
            )
            self.assertFalse(ok)
            self.assertEqual(reason, "impostor_or_foreign_listener")

            impostor.shutdown()
            impostor.server_close()
            self._servers.remove(impostor)
            time.sleep(0.2)

            # Impostor C: unauthenticated 200 /ready without identity.
            impostor = _start_impostor(port, "ready_unauth")
            self._servers.append(impostor)
            self.assertTrue(_wait_tcp("127.0.0.1", port, timeout=5))
            ok, reason = _shell_probe_ready(
                base,
                token,
                expected_data_root=data_dir,
                expected_launch_nonce=nonce,
            )
            self.assertFalse(ok)
            self.assertIn(reason, {"wrong_product", "not_ok", "not_object"})

    def test_empty_token_probe_fails_closed_like_tauri(self):
        from auth.local_token import is_strong_token

        self.assertFalse(is_strong_token(""))
        self.assertFalse(is_strong_token("password"))
        self.assertFalse(is_strong_token("0" * 64))  # low entropy
        ok, reason = _shell_probe_ready(
            "http://127.0.0.1:9",
            "",
            expected_data_root=Path("."),
            expected_launch_nonce="x",
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "missing_api_token")


if __name__ == "__main__":
    unittest.main()
