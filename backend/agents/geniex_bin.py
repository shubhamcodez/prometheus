"""Qualcomm GenieX as the Snapdragon NPU engine.

Downloaded only after the hardware probe sees a Hexagon NPU. NVIDIA, AMD, and
CPU machines stay on llama-server. GenieX is one local OpenAI server: ``qairt``
for a Qualcomm AI Hub bundle, and llama.cpp ``Q4_0`` (hybrid HTP + CPU) for a
normal GGUF. The in-process ONNX loop remains the fallback until this server
answers a health check.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import platform
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

import httpx

from config import data_root

GENIEX_PORT = 8101
_MARKER_MAX = 64_000
_DOWNLOAD_MAX = 200_000_000
_S3 = "https://qaihub-public-assets.s3.us-west-2.amazonaws.com/qai-hub-geniex/"
_DOWNLOAD_HOSTS = frozenset({"qaihub-public-assets.s3.us-west-2.amazonaws.com"})
_PROC: subprocess.Popen | None = None
_ACTIVE_MODEL = ""
_COMPUTE = ""
_NCTX = 0
COMPUTE_MODES = ("npu", "hybrid", "gpu", "cpu")

# Qualcomm AI Hub bundle. Pre-quantized, NPU only, served by the qairt backend.
QAIRT_REPO = "ai-hub-models/Qwen3-4B-Instruct-2507"


def runtime_dir() -> Path:
    path = data_root() / "models" / "geniex"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _is_arm64() -> bool:
    return platform.machine().lower() in ("arm64", "aarch64")


def supported_platform() -> bool:
    """GenieX publishes Windows ARM64 and Linux ARM64 builds only."""
    if not _is_arm64():
        return False
    return sys.platform in ("win32", "linux")


def hexagon_present(devices: list[dict[str, Any]] | None = None) -> bool:
    """True for a Qualcomm Hexagon NPU. Intel and Ryzen NPUs do not count."""
    if devices is None:
        try:
            from agents.hardware import hardware_snapshot

            devices = list(hardware_snapshot(refresh=False).get("devices") or [])
        except Exception:
            devices = []
    for device in devices:
        if str(device.get("kind") or "") != "npu":
            continue
        vendor = str(device.get("vendor") or "").lower()
        name = str(device.get("name") or "").lower()
        if vendor == "qualcomm" or "hexagon" in name or "snapdragon" in name:
            return True
    return False


def wants_geniex(devices: list[dict[str, Any]] | None = None) -> bool:
    return supported_platform() and hexagon_present(devices)


def asset_url_ok(url: str) -> str:
    """An https object on Qualcomm's public asset host. Anything else is refused."""
    text = (url or "").strip()
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in _DOWNLOAD_HOSTS:
        return ""
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return ""
    return text


def pick_cli_asset(manifest: dict[str, Any], *, platform_name: str) -> dict[str, Any] | None:
    """The CLI archive (Linux) or silent installer (Windows) for this machine."""
    kind = "cli-installer" if platform_name == "windows" else "cli-archive"
    for asset in manifest.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        if asset.get("kind") != kind or asset.get("platform") != platform_name:
            continue
        if str(asset.get("arch") or "") != "arm64":
            continue
        if not asset_url_ok(str(asset.get("url") or "")):
            continue
        digest = str(asset.get("sha256") or "").lower()
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            continue
        try:
            size = int(asset.get("size") or 0)
        except (TypeError, ValueError):
            continue
        if size <= 0 or size > _DOWNLOAD_MAX:
            continue
        return asset
    return None


def model_request(entry: dict[str, Any], installed_path: str | None = None) -> dict[str, Any]:
    """How a catalog row is pulled into GenieX.

    An AI Hub bundle stays ``qairt``. A GGUF already on disk is handed over
    through ``localfs`` from a staging folder that holds a real ``*.gguf``
    (the Hugging Face cache keeps symlinks, which GenieX's layout check
    rejects). Any quant works: GenieX runs Q4_K_M on the HTP too. Only a
    model that is not on disk yet is pulled from Hugging Face by quant.
    """
    if str(entry.get("runtime") or "") == "qairt" or str(entry.get("quant") or "") == "qairt":
        name = str(entry.get("repo_id") or QAIRT_REPO)
        return {"name": name, "hub": "aihub", "local_path": None, "runtime": "qairt"}
    path = Path(installed_path) if installed_path else None
    if path is not None and path.suffix.lower() == ".gguf" and path.exists():
        model_id = re.sub(r"[^A-Za-z0-9._-]+", "-", str(entry.get("id") or "model")).strip("-") or "model"
        return {
            "name": f"local/{model_id}",
            "hub": "localfs",
            "local_path": str(runtime_dir() / "local" / model_id),
            "source": str(path),
            "runtime": "llama_cpp",
        }
    repo = str(entry.get("repo_id") or entry.get("id") or "")
    quant = str(entry.get("quant") or "Q4_K_M")
    return {"name": f"{repo}:{quant}", "hub": "hf", "local_path": None, "runtime": "llama_cpp"}


def stage_local_gguf(source: str | Path, folder: str | Path) -> Path:
    """Put the real GGUF (not a symlink) in ``folder``. A hard link costs no disk."""
    src = Path(source)
    real = src.resolve()
    dest_dir = Path(folder)
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / (src.name if src.name.lower().endswith(".gguf") else real.name + ".gguf")
    for other in dest_dir.glob("*.gguf"):
        if other.name != target.name:
            other.unlink(missing_ok=True)
    if target.exists() and target.stat().st_size == real.stat().st_size:
        return dest_dir
    target.unlink(missing_ok=True)
    try:
        os.link(real, target)
    except OSError:
        shutil.copy2(real, target)
    return dest_dir


def _read_marker() -> dict[str, Any]:
    marker = runtime_dir() / "current.json"
    if not marker.is_file():
        return {}
    try:
        if marker.stat().st_size > _MARKER_MAX:
            return {}
        with marker.open("r", encoding="utf-8-sig") as handle:
            text = handle.read(_MARKER_MAX)
            if handle.read(1):
                return {}
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, TypeError):
        return {}


def _find_exe(root: Path) -> Path | None:
    names = ("geniex.exe", "geniex")
    for name in names:
        direct = root / name
        if direct.is_file():
            return direct
    from tools.workspace_io import walk_tree

    for _dirpath, _dirnames, filenames in walk_tree(root):
        for name in names:
            if name in filenames:
                return Path(_dirpath) / name
    return None


def binary_path() -> Optional[Path]:
    data = _read_marker()
    exe = Path(str(data.get("exe") or ""))
    if exe.is_file():
        try:
            exe.resolve().relative_to(runtime_dir().resolve())
        except (OSError, ValueError):
            exe = Path()
        else:
            return exe
    return _find_exe(runtime_dir())


def available() -> bool:
    return binary_path() is not None


def _platform_name() -> str:
    return "windows" if sys.platform == "win32" else "linux"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _download(url: str, dest: Path, expected_sha256: str, expected_size: int) -> None:
    current = asset_url_ok(url)
    if not current:
        raise RuntimeError("Refusing that GenieX download.")
    expected = expected_sha256.lower()
    try:
        with httpx.Client(timeout=180.0, follow_redirects=False) as client:
            for _ in range(5):
                with client.stream("GET", current) as resp:
                    if resp.status_code in {301, 302, 303, 307, 308}:
                        loc = resp.headers.get("location") or ""
                        current = asset_url_ok(urljoin(str(resp.url), loc))
                        if not current:
                            raise RuntimeError("Refusing that GenieX download.")
                        continue
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    if total and total > _DOWNLOAD_MAX:
                        raise RuntimeError("The GenieX download is too large.")
                    got = 0
                    with dest.open("wb") as handle:
                        for chunk in resp.iter_bytes(1024 * 256):
                            got += len(chunk)
                            if got > _DOWNLOAD_MAX:
                                raise RuntimeError("The GenieX download is too large.")
                            handle.write(chunk)
                    if got != expected_size:
                        raise RuntimeError("The GenieX download size did not match the manifest.")
                    if _sha256_file(dest) != expected:
                        raise RuntimeError("The GenieX download checksum did not match the manifest.")
                    return
        raise RuntimeError("Refusing that GenieX download.")
    except Exception:
        dest.unlink(missing_ok=True)
        raise


def _fetch_manifest() -> dict[str, Any]:
    latest_url = asset_url_ok(_S3 + "latest.json")
    with httpx.Client(timeout=30.0, follow_redirects=False) as client:
        latest = client.get(latest_url)
        latest.raise_for_status()
        pointer = latest.json()
        name = str(pointer.get("manifest") or "")
        if not name.startswith("manifest-") or not name.endswith(".json") or "/" in name:
            raise RuntimeError("GenieX did not publish a manifest name.")
        manifest_url = asset_url_ok(_S3 + name)
        if not manifest_url:
            raise RuntimeError("Refusing that GenieX manifest.")
        response = client.get(manifest_url)
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, dict):
        raise RuntimeError("GenieX manifest was not a JSON object.")
    return data


def _extract_tar(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    dest = dest.resolve()
    with tarfile.open(archive, "r:*") as handle:
        total = 0
        for member in handle.getmembers():
            if not member.isfile():
                continue
            size = int(member.size or 0)
            total += size
            if size > _DOWNLOAD_MAX or total > _DOWNLOAD_MAX:
                raise RuntimeError("The GenieX archive is too large to extract.")
            target = (dest / member.name).resolve()
            target.relative_to(dest)
        try:
            handle.extractall(dest, filter="data")
        except TypeError:
            handle.extractall(dest)


def _install_windows(installer: Path) -> Path:
    app = runtime_dir() / "app"
    app.mkdir(parents=True, exist_ok=True)
    log_path = runtime_dir() / "geniex-setup.log"
    args = [
        str(installer),
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/SP-",
        f"/DIR={app}",
        f"/LOG={log_path}",
    ]
    from tools.win_subprocess import run_hidden

    completed = run_hidden(args, cwd=str(runtime_dir()), timeout=180, check=False)
    exe = _find_exe(app)
    if completed.returncode != 0 or exe is None:
        tail = ""
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-800:]
        except OSError:
            tail = ""
        raise RuntimeError(
            "GenieX installer did not leave geniex.exe. "
            + (tail.strip() or f"exit {completed.returncode}")
        )
    return exe


def ensure_binary() -> Path:
    """Download GenieX after a Hexagon NPU is present. Other machines raise."""
    existing = binary_path()
    if existing is not None:
        return existing
    if not wants_geniex():
        raise RuntimeError(
            "GenieX is only downloaded on a Snapdragon PC with a Hexagon NPU."
        )
    manifest = _fetch_manifest()
    asset = pick_cli_asset(manifest, platform_name=_platform_name())
    if not asset:
        raise RuntimeError("This GenieX release has no CLI build for this PC.")
    name = str(asset.get("name") or "geniex-cli")
    dest = runtime_dir() / name
    _download(str(asset["url"]), dest, str(asset["sha256"]), int(asset["size"]))
    try:
        if _platform_name() == "windows":
            exe = _install_windows(dest)
        else:
            folder = runtime_dir() / "app"
            if folder.exists():
                shutil.rmtree(folder)
            _extract_tar(dest, folder)
            exe = _find_exe(folder)
            if exe is None:
                raise RuntimeError("The GenieX archive did not contain the geniex binary.")
            exe.chmod(exe.stat().st_mode | 0o755)
    finally:
        dest.unlink(missing_ok=True)
    payload = {
        "tag": str(manifest.get("tag") or ""),
        "exe": str(exe),
        "asset": name,
        "sha256": str(asset["sha256"]),
    }
    (runtime_dir() / "current.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return exe


def _run(args: list[str], *, timeout: float) -> subprocess.CompletedProcess[str]:
    from tools.win_subprocess import run_hidden

    exe = ensure_binary()
    return run_hidden(
        [str(exe), *args],
        cwd=str(exe.parent),
        timeout=timeout,
        check=False,
        capture_output=True,
        text=True,
    )


def _pulled_stamp(name: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:120] or "model"
    return runtime_dir() / "pulled" / f"{safe}.source.json"


def pull(spec: dict[str, Any], *, timeout: float = 1800.0) -> str:
    """Cache one model. Returns the name ``/v1/chat/completions`` should send."""
    name = str(spec.get("name") or "").strip()
    hub = str(spec.get("hub") or "").strip()
    if not name or hub not in ("hf", "aihub", "localfs"):
        raise RuntimeError("GenieX pull needs a model name and a known hub.")
    source = str(spec.get("source") or "")
    stamp = _pulled_stamp(name)
    fingerprint = ""
    if source:
        try:
            st = Path(source).resolve().stat()
            fingerprint = f"{Path(source).resolve()}|{st.st_size}|{int(st.st_mtime)}"
        except OSError:
            fingerprint = ""
        try:
            if fingerprint and stamp.is_file() and json.loads(stamp.read_text(encoding="utf-8")).get("fingerprint") == fingerprint:
                return name
        except (OSError, json.JSONDecodeError, AttributeError):
            pass
        stage_local_gguf(source, str(spec.get("local_path") or runtime_dir() / "local" / "model"))
    args = ["pull", name, "--model-hub", hub, "--model-type", "llm"]
    local_path = spec.get("local_path")
    if local_path:
        args.extend(["--local-path", str(local_path)])
    completed = _run(args, timeout=timeout)
    if completed.returncode != 0:
        detail = ((completed.stderr or "") + "\n" + (completed.stdout or "")).strip()
        raise RuntimeError(detail[-800:] or "geniex pull failed.")
    if fingerprint:
        try:
            stamp.parent.mkdir(parents=True, exist_ok=True)
            stamp.write_text(json.dumps({"fingerprint": fingerprint, "name": name}), encoding="utf-8")
        except OSError:
            pass
    return name


def active_model() -> str:
    return _ACTIVE_MODEL


def set_active_model(name: str) -> None:
    global _ACTIVE_MODEL
    _ACTIVE_MODEL = (name or "").strip()


def openai_base_url() -> str:
    return f"http://127.0.0.1:{GENIEX_PORT}/v1"


def server_process_alive() -> bool:
    return _PROC is not None and _PROC.poll() is None


def _health_ready(base: str) -> tuple[bool, str]:
    try:
        with httpx.Client(timeout=httpx.Timeout(0.8, connect=0.35)) as client:
            response = client.get(f"{base}/models")
            if response.status_code != 200:
                return False, f"http {response.status_code}"
            return True, "ok"
    except Exception as exc:
        return False, str(exc)


def probe_health() -> dict[str, Any]:
    """UI-facing server state: idle | loading | ready."""
    from agents.lifecycles.model_job import RuntimeHealth, classify_runtime_health

    base = openai_base_url()
    alive = server_process_alive()
    ok, detail = _health_ready(base)
    status = classify_runtime_health(ready=ok, process_alive=alive, loading=alive and not ok)
    if status == RuntimeHealth.READY:
        return {
            "status": status.value,
            "ready": True,
            "detail": "ok",
            "process_alive": alive,
            "runtime": "geniex",
            "model": active_model(),
        }
    if status == RuntimeHealth.LOADING:
        return {
            "status": status.value,
            "ready": False,
            "detail": detail or "starting",
            "process_alive": True,
            "runtime": "geniex",
            "model": active_model(),
        }
    return {
        "status": status.value,
        "ready": False,
        "detail": detail or "idle",
        "process_alive": False,
        "runtime": "geniex",
        "model": active_model(),
    }


def wait_until_ready(*, timeout_sec: float = 60.0) -> bool:
    base = openai_base_url()
    deadline = time.time() + max(1.0, float(timeout_sec))
    while time.time() < deadline:
        if _PROC is not None and _PROC.poll() is not None:
            ok, _detail = _health_ready(base)
            return ok
        ok, _detail = _health_ready(base)
        if ok:
            return True
        time.sleep(0.4)
    return False


def _kill_port_listeners() -> None:
    if sys.platform != "win32":
        return
    try:
        out = subprocess.check_output(
            ["netstat", "-ano"],
            text=True,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return
    needle = f":{GENIEX_PORT} "
    pids: set[int] = set()
    for line in out.splitlines():
        if needle not in line or "LISTENING" not in line.upper():
            continue
        parts = line.split()
        if not parts:
            continue
        try:
            pids.add(int(parts[-1]))
        except ValueError:
            continue
    for pid in pids:
        if pid <= 0:
            continue
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F", "/T"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass


def stop_server(*, force: bool = False) -> None:
    global _PROC, _COMPUTE
    if _PROC is None:
        _COMPUTE = ""
        _kill_port_listeners()
        return
    try:
        _PROC.terminate()
        _PROC.wait(timeout=1.2 if force else 8)
    except Exception:
        try:
            _PROC.kill()
        except Exception:
            pass
    try:
        if _PROC is not None and _PROC.poll() is None:
            _PROC.kill()
    except Exception:
        pass
    _PROC = None
    _kill_port_listeners()


def active_compute() -> str:
    return _COMPUTE


def active_nctx() -> int:
    return _NCTX


def start_server(compute: str = "npu", nctx: int = 4096) -> str:
    """Start ``geniex serve --compute <compute> --nctx <nctx>`` unless that server already answers."""
    global _PROC, _COMPUTE, _NCTX
    compute = compute if compute in COMPUTE_MODES else "npu"
    nctx = int(nctx or 4096)
    base = openai_base_url()
    if nctx > 4096:
        try:
            return _start_server_once(compute, nctx)
        except Exception:
            import logging

            logging.getLogger("prometheus.models").warning("geniex nctx %s failed; retrying 4096", nctx)
            nctx = 4096
    return _start_server_once(compute, nctx)


def _start_server_once(compute: str, nctx: int) -> str:
    global _PROC, _COMPUTE, _NCTX
    base = openai_base_url()
    if compute == _COMPUTE and nctx == _NCTX:
        if server_process_alive() and wait_until_ready(timeout_sec=5.0):
            return base
        ok, _detail = _health_ready(base)
        if ok:
            return base
    stop_server()
    exe = ensure_binary()
    args = [
        str(exe),
        "serve",
        "--host",
        f"127.0.0.1:{GENIEX_PORT}",
        "--compute",
        compute,
        "--nctx",
        str(nctx),
        "--origins",
        "http://127.0.0.1",
    ]
    from tools.win_subprocess import popen_hidden

    err_path = runtime_dir() / "geniex-server.last.err"
    try:
        err_path.unlink(missing_ok=True)
    except OSError:
        pass
    err_handle = open(err_path, "wb")
    try:
        _PROC = popen_hidden(
            args,
            cwd=str(exe.parent),
            stdout=subprocess.DEVNULL,
            stderr=err_handle,
        )
    except Exception:
        err_handle.close()
        raise
    try:
        if not wait_until_ready(timeout_sec=60.0):
            tail = ""
            try:
                err_handle.flush()
                tail = err_path.read_text(encoding="utf-8", errors="replace")[-800:]
            except OSError:
                tail = ""
            raise RuntimeError(tail.strip() or "geniex serve did not become ready.")
        _COMPUTE = compute
        _NCTX = nctx
        return base
    finally:
        try:
            err_handle.close()
        except Exception:
            pass


def last_server_error_tail(limit: int = 1200) -> str:
    try:
        return (runtime_dir() / "geniex-server.last.err").read_text(encoding="utf-8", errors="replace")[-limit:]
    except OSError:
        return ""


def prepare_and_serve(spec: dict[str, Any], compute: str = "npu") -> tuple[str, str]:
    """Pull the model, start the server, and remember the API model name."""
    name = pull(spec)
    base = start_server(compute)
    set_active_model(name)
    return base, name


def _active_read_abort() -> Any:
    """Abort for this thread's leased NPU read.

    Stop clears ``lease.abort`` before calling it. ``read_abort`` stays so
    the in-flight client can still be closed.
    """
    try:
        from agents.local_models import _ACTIVE_LEASE
    except Exception:
        return None
    lease = _ACTIVE_LEASE.get()
    if lease is None:
        return None
    abort = getattr(lease, "read_abort", None)
    if abort is not None:
        return abort
    return getattr(lease, "abort", None)


def completion_or_none(messages: list[dict[str, str]], *, max_tokens: int) -> str | None:
    """Chat through GenieX when the server is healthy. None leaves the ONNX loop in place."""
    model = active_model()
    if not model or not probe_health().get("ready"):
        return None
    from memory.task_brief import clamp_local_new_tokens

    limited = clamp_local_new_tokens(max_tokens, provider="npu")
    try:
        limited = int(limited)
    except (TypeError, ValueError):
        limited = max_tokens
    from openai import OpenAI

    client = OpenAI(api_key="geniex", base_url=openai_base_url())
    abort = _active_read_abort()
    if abort is not None:
        try:
            abort.client = client
        except Exception:
            abort = None
        if abort is not None and getattr(abort, "fired", False):
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            return None
    response = client.chat.completions.create(
        model=model,
        messages=messages,
        max_tokens=limited,
        extra_body={"enable_think": False},
    )
    return (response.choices[0].message.content or "").strip()


def remove_model(name: str) -> None:
    text = (name or "").strip()
    if not text or binary_path() is None:
        return
    try:
        _run(["remove", text], timeout=120.0)
    except Exception:
        return
