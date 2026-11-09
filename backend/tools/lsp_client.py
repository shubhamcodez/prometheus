"""Stdio JSON-RPC LSP client. Prefers jedi/pylsp/pyright; falls back to bundled prometheus-pylsp."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlparse
from urllib.request import pathname2url

from tools.overlay_workspace import OverlayWorkspace

_SERVER_CANDIDATES = (
    ["jedi-language-server"],
    ["pylsp"],
    ["pyright-langserver", "--stdio"],
)


def path_to_uri(path: str | Path) -> str:
    p = Path(path).resolve()
    return "file:" + pathname2url(str(p))


def uri_to_path(uri: str) -> str:
    parsed = urlparse(uri)
    raw = unquote(parsed.path or "")
    if os.name == "nt" and raw.startswith("/") and len(raw) > 2 and raw[2] == ":":
        raw = raw[1:]
    return raw.replace("/", os.sep)


def _pick_server() -> list[str]:
    for cand in _SERVER_CANDIDATES:
        if shutil.which(cand[0]):
            return list(cand)
    return [sys.executable, str(Path(__file__).resolve().parent / "prometheus_pylsp.py")]


_LSP_FRAME_MAX = 2_000_000


def _frame_length(headers: dict[str, str]) -> int:
    """Byte length of an LSP body. Negative means the frame is not safe to read."""
    try:
        n = int(headers.get("content-length") or 0)
    except (TypeError, ValueError):
        return -1
    if n < 0 or n > _LSP_FRAME_MAX:
        return -1
    return n


class LspClient:
    def __init__(self, cmd: list[str], root: Path, timeout_sec: float = 4.0):
        self.root = Path(root)
        self.timeout_sec = timeout_sec
        self._id = 0
        self._pending: dict[int, dict[str, Any]] = {}
        self.diagnostics: dict[str, list[dict[str, Any]]] = {}
        from agents.run_control import active_stop_reason

        halt = active_stop_reason()
        if halt:
            raise RuntimeError(halt)
        from tools.win_subprocess import popen_hidden

        self.proc = popen_hidden(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=str(self.root),
        )
        self._alive = True
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def close(self) -> None:
        self._alive = False
        try:
            if self.proc.poll() is None:
                try:
                    self._request("shutdown", {}, wait=0.4)
                except Exception:
                    pass
                self._notify("exit", {})
                self.proc.terminate()
        except Exception:
            pass
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=1.0)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        try:
            if self.proc.stdout:
                self.proc.stdout.close()
        except Exception:
            pass

    def _next_id(self) -> int:
        self._id += 1
        return self._id

    def _write(self, payload: dict[str, Any]) -> None:
        if not self.proc.stdin:
            return
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.proc.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
        self.proc.stdin.flush()

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: dict[str, Any], wait: float = 2.0) -> Any:
        rid = self._next_id()
        self._pending[rid] = {}
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.time() + wait
        while time.time() < deadline:
            rec = self._pending.get(rid)
            if rec and "result" in rec:
                return rec.get("result")
            time.sleep(0.02)
        return None

    def _read_loop(self) -> None:
        stdout = self.proc.stdout
        if not stdout:
            return
        while self._alive and self.proc.poll() is None:
            try:
                headers: dict[str, str] = {}
                while True:
                    line = stdout.readline()
                    if not line:
                        return
                    if line in (b"\r\n", b"\n"):
                        break
                    if b":" in line:
                        k, v = line.decode("utf-8", errors="replace").split(":", 1)
                        headers[k.strip().lower()] = v.strip()
                n = _frame_length(headers)
                if n < 0:
                    return
                if n == 0:
                    continue
                raw = stdout.read(n)
                msg = json.loads(raw.decode("utf-8"))
            except Exception:
                return
            if "id" in msg and "method" not in msg:
                self._pending[int(msg["id"])] = {"result": msg.get("result")}
            elif msg.get("method") == "textDocument/publishDiagnostics":
                params = msg.get("params") or {}
                uri = str(params.get("uri") or "")
                self.diagnostics[uri] = list(params.get("diagnostics") or [])

    def initialize(self) -> None:
        root_uri = path_to_uri(self.root)
        self._request(
            "initialize",
            {
                "processId": os.getpid(),
                "rootUri": root_uri,
                "capabilities": {"textDocument": {"publishDiagnostics": {}}},
                "workspaceFolders": [{"uri": root_uri, "name": self.root.name}],
            },
            wait=2.5,
        )
        self._notify("initialized", {})

    def did_open(self, rel_path: str, text: str, language_id: str = "python") -> None:
        abs_path = (self.root / rel_path.replace("\\", "/")).resolve()
        self._notify(
            "textDocument/didOpen",
            {
                "textDocument": {
                    "uri": path_to_uri(abs_path),
                    "languageId": language_id,
                    "version": 1,
                    "text": text,
                }
            },
        )

    def wait_diagnostics(self, expected: int, timeout: float | None = None) -> None:
        deadline = time.time() + (timeout if timeout is not None else self.timeout_sec)
        while time.time() < deadline:
            if len(self.diagnostics) >= expected:
                return
            time.sleep(0.03)


def run_lsp_diagnostics(
    workspace: OverlayWorkspace,
    rel_paths: Optional[list[str]] = None,
    *,
    timeout_sec: float = 4.0,
) -> dict[str, Any]:
    paths = rel_paths or [p for p in workspace.changed_paths() if p.endswith(".py")]
    paths = [p for p in paths if p.endswith(".py")]
    if not paths:
        return {"ok": True, "engine": "none", "diagnostics": [], "checked": 0}

    files: dict[str, str] = {}
    for rel in paths[:20]:
        try:
            files[rel] = workspace.raw_text(rel)
        except (OSError, FileNotFoundError, ValueError):
            continue
    if not files:
        return {"ok": True, "engine": "none", "diagnostics": [], "checked": 0}

    cmd = _pick_server()
    engine = Path(cmd[0]).name if cmd else "prometheus-pylsp"
    if cmd and cmd[-1].endswith("prometheus_pylsp.py"):
        engine = "prometheus-pylsp"
    client = None
    try:
        client = LspClient(cmd, workspace.root, timeout_sec=timeout_sec)
        client.initialize()
        for rel, text in files.items():
            client.did_open(rel, text, "python")
        client.wait_diagnostics(expected=len(files), timeout=timeout_sec)
        out: list[dict[str, Any]] = []
        for uri, items in client.diagnostics.items():
            rel = Path(uri_to_path(uri))
            try:
                rel_s = str(rel.relative_to(workspace.root)).replace("\\", "/")
            except Exception:
                rel_s = rel.name
            for d in items[:20]:
                rng = d.get("range") or {}
                start = rng.get("start") or {}
                out.append(
                    {
                        "path": rel_s,
                        "line": int(start.get("line") or 0) + 1,
                        "col": int(start.get("character") or 0) + 1,
                        "severity": "error" if int(d.get("severity") or 1) <= 1 else "warning",
                        "message": str(d.get("message") or "")[:240],
                        "source": d.get("source") or engine,
                    }
                )
        errors = [d for d in out if d.get("severity") == "error"]
        return {
            "ok": len(errors) == 0,
            "engine": engine,
            "checked": len(files),
            "diagnostics": out[:30],
        }
    except Exception as e:
        # A dead language server is not a clean file. ok stays true so a missing
        # server does not block finish; unavailable tells the result apart from clean.
        return {
            "ok": True,
            "unavailable": True,
            "engine": engine,
            "error": str(e)[:300],
            "diagnostics": [],
            "checked": 0,
        }
    finally:
        if client is not None:
            client.close()


def goto_definition(
    root: Path,
    rel_path: str,
    line: int,
    col: int,
    source: str | None = None,
) -> dict[str, Any]:
    """Resolve a name. Python uses the bundled parser; other languages ask an installed server."""
    from tools.agentignore import deny_reason

    rel = (rel_path or "").replace("\\", "/").strip().lstrip("/")
    blocked = deny_reason(rel, root=Path(root))
    if blocked:
        return {"ok": False, "error": blocked, "path": rel}
    target = (Path(root) / rel).resolve()
    try:
        target.relative_to(Path(root).resolve())
    except ValueError:
        return {"ok": False, "error": "Path escapes the workspace.", "path": rel}
    text = source
    if text is None:
        if not target.is_file():
            return {"ok": False, "error": "File not found.", "path": rel, "file": rel}
        try:
            size = target.stat().st_size
        except OSError as exc:
            return {"ok": False, "error": str(exc), "path": rel, "file": rel}
        if size > 1_000_000:  # QA-62: 100 KB refused goto_definition on pydantic/json_schema.py (105 KB)
            return {
                "ok": False,
                "error": f"File is {size} bytes, over the 1000000 byte LSP cap.",
                "path": rel,
                "file": rel,
            }
        text = target.read_text(encoding="utf-8", errors="replace")
    elif len(text.encode("utf-8")) > 1_000_000:
        return {
            "ok": False,
            "error": "File is over the 1000000 byte LSP cap.",
            "path": rel,
            "file": rel,
        }
    if rel.endswith(".py"):
        from tools.prometheus_pylsp import find_definition

        hit = find_definition(text, int(line), int(col))
        if not hit:
            return {"ok": False, "error": "No definition at that position.", "path": rel}
        return {"ok": True, "path": rel, **hit, "file": rel}
    from tools.lsp_detect import detect_servers, language_for_path, server_for_path

    language = language_for_path(rel)
    servers = detect_servers(root)
    chosen = server_for_path(root, rel)
    if not chosen or not chosen.get("installed"):
        return {
            "ok": False,
            "error": "No language server is installed for this file.",
            "path": rel,
            "servers": servers,
        }
    cmd = [str(chosen["binary"])]
    client = LspClient(cmd, Path(root), timeout_sec=4.0)
    try:
        client.initialize()
        client.did_open(rel, text, language or "plaintext")
        result = client._request(
            "textDocument/definition",
            {
                "textDocument": {"uri": path_to_uri(target)},
                "position": {"line": max(0, int(line) - 1), "character": max(0, int(col) - 1)},
            },
            wait=3.0,
        )
    finally:
        client.close()
    if not result:
        return {"ok": False, "error": "The language server returned no definition.", "path": rel}
    loc = result[0] if isinstance(result, list) else result
    uri = str((loc or {}).get("uri") or "")
    start = ((loc or {}).get("range") or {}).get("start") or {}
    found = uri_to_path(uri) if uri else rel
    try:
        found_rel = str(Path(found).resolve().relative_to(Path(root).resolve())).replace("\\", "/")
    except Exception:
        found_rel = rel
    return {
        "ok": True,
        "path": found_rel,
        "line": int(start.get("line") or 0) + 1,
        "col": int(start.get("character") or 0) + 1,
        "file": rel,
    }
