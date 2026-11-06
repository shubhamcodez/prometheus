"""OpenAI-compatible NPU/GPU servers from Intel and AMD, started on demand.

* Intel NPU / GPU: OpenVINO Model Server (``ovms``) serving an OpenVINO IR
  model (``--target_device NPU`` needs an int4 channel-wise build). API under
  ``/v3``.
* AMD Ryzen AI NPU: Lemonade Server (ONNX Runtime GenAI with the VitisAI EP),
  serving an AMD ``onnx-hybrid`` checkpoint. API under ``/api/v1``.

Neither is bundled. These start only when the user has installed the server
(PATH, or ``PROMETHEUS_OVMS`` / ``PROMETHEUS_LEMONADE`` pointing at the exe).
Not run on real Intel/AMD hardware yet; see issues.md QA-29.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx

from config import data_root

OVMS_PORT = 8102
LEMONADE_PORT = 8103
_PROC: subprocess.Popen | None = None
_ENGINE = ""


def _exe(engine: str) -> str:
    if engine == "ovms":
        return os.environ.get("PROMETHEUS_OVMS") or shutil.which("ovms") or ""
    return (
        os.environ.get("PROMETHEUS_LEMONADE")
        or shutil.which("lemonade-server")
        or shutil.which("lemonade-server-dev")
        or ""
    )


def base_url(engine: str) -> str:
    if engine == "ovms":
        return f"http://127.0.0.1:{OVMS_PORT}/v3"
    return f"http://127.0.0.1:{LEMONADE_PORT}/api/v1"


def lemonade_name(repo: str) -> str:
    tail = repo.split("/")[-1]
    return "user." + re.sub(r"[^A-Za-z0-9._-]+", "-", tail)[:80]


def command(engine: str, repo: str, *, target_device: str = "NPU", exe: str = "") -> list[list[str]]:
    """The commands that pull and serve ``repo``. The last one is the server."""
    exe = exe or _exe(engine) or engine
    if engine == "ovms":
        models = data_root() / "models" / "ovms"
        return [
            [
                exe,
                "--rest_port",
                str(OVMS_PORT),
                "--source_model",
                repo,
                "--model_repository_path",
                str(models),
                "--target_device",
                target_device,
                "--task",
                "text_generation",
            ]
        ]
    if engine == "lemonade":
        name = lemonade_name(repo)
        return [
            [exe, "pull", name, "--checkpoint", repo, "--recipe", "oga-hybrid"],
            [exe, "serve", "--port", str(LEMONADE_PORT)],
        ]
    raise ValueError(f"Unknown accelerator server: {engine}")


def api_model(engine: str, repo: str) -> str:
    return repo if engine == "ovms" else lemonade_name(repo)


def _ready(engine: str) -> bool:
    try:
        with httpx.Client(timeout=httpx.Timeout(1.0, connect=0.4)) as client:
            return client.get(base_url(engine) + "/models").status_code == 200
    except Exception:
        return False


def stop_server(*, force: bool = False) -> None:
    global _PROC, _ENGINE
    proc, _PROC, _ENGINE = _PROC, None, ""
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=1.5 if force else 8)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def server_process_alive() -> bool:
    return _PROC is not None and _PROC.poll() is None


def start(engine: str, repo: str, *, target_device: str = "NPU", timeout_sec: float = 900.0) -> tuple[str, str]:
    """Pull (Lemonade) and serve ``repo``; return (base_url, api model name)."""
    global _PROC, _ENGINE
    exe = _exe(engine)
    if not exe:
        raise RuntimeError(f"{engine} is not installed on this PC.")
    if not repo:
        raise RuntimeError(f"This model has no build for {engine}.")
    from tools.win_subprocess import popen_hidden, run_hidden

    stop_server()
    cmds = command(engine, repo, target_device=target_device, exe=exe)
    for prep in cmds[:-1]:
        done = run_hidden(prep, cwd=str(Path(exe).parent), timeout=timeout_sec, check=False, capture_output=True, text=True)
        if done.returncode != 0:
            raise RuntimeError(((done.stderr or "") + (done.stdout or "")).strip()[-800:] or f"{engine} pull failed")
    err_path = data_root() / "models" / f"{engine}-server.last.err"
    err_path.parent.mkdir(parents=True, exist_ok=True)
    with open(err_path, "wb") as err:
        _PROC = popen_hidden(cmds[-1], cwd=str(Path(exe).parent), stdout=subprocess.DEVNULL, stderr=err)
    _ENGINE = engine
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if _PROC.poll() is not None:
            tail = err_path.read_text(encoding="utf-8", errors="replace")[-800:]
            _PROC = None
            raise RuntimeError(tail.strip() or f"{engine} exited before it was ready")
        if _ready(engine):
            return base_url(engine), api_model(engine, repo)
        time.sleep(1.0)
    stop_server(force=True)
    raise RuntimeError(f"{engine} did not become ready in {int(timeout_sec)} s")
