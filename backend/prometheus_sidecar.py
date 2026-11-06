"""Packaged FastAPI entrypoint (PyInstaller sidecar). Binds localhost only."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _platform_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        xdg = (os.environ.get("XDG_DATA_HOME") or "").strip()
        base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "Prometheus"


def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _prepare_env() -> None:
    frozen = getattr(sys, "frozen", False)
    if frozen:
        os.environ.setdefault("PROMETHEUS_PACKAGED", "1")
    os.environ.setdefault("UVICORN_RELOAD", "0")
    if frozen:
        here = Path(sys.executable).resolve().parent
    else:
        here = Path(__file__).resolve().parent
    os.chdir(str(here) if (here / "main.py").exists() else str(Path(__file__).resolve().parent))
    os.environ.setdefault("PROMETHEUS_DATA_DIR", str(_platform_data_dir()))


def main() -> None:
    if _truthy("PROMETHEUS_SANDBOX_WORKER"):
        from tools.sandbox_worker import main as worker_main

        worker_main()
        return
    if _truthy("PROMETHEUS_TEST_WORKER"):
        from tools.test_worker import main as test_worker_main

        test_worker_main()
        return
    _prepare_env()
    import uvicorn

    raw_port = os.environ.get("PORT", "8000")
    try:
        port = int(raw_port)
    except (TypeError, ValueError):
        port = 8000
    if port < 1 or port > 65535:
        port = 8000
    uvicorn.run("main:app", host="127.0.0.1", port=port, reload=False)


if __name__ == "__main__":
    main()
