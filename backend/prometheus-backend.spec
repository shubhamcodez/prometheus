# PyInstaller spec for the Prometheus FastAPI sidecar.
# Run from backend/: poetry run pyinstaller prometheus-backend.spec
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None
here = Path(SPECPATH)

datas = []
for name in ("prometheus-config.yaml",):
    p = here / name
    if p.exists():
        datas.append((str(p), "."))
worker = here / "tools" / "sandbox_worker.py"
if worker.exists():
    datas.append((str(worker), "tools"))
catalog = here / "plugins" / "catalog.json"
if catalog.exists():
    datas.append((str(catalog), "plugins"))

# Packages whose optional subtrees break collect_submodules (missing meta
# package, circular imports). Skip those leaves; the app does not import them.
_SKIP_PREFIXES = (
    "langchain_openai.middleware",
    "openai.lib.streaming.agents",
    "openai.agents",
)


def _keep_submodule(name: str) -> bool:
    return not any(name == prefix or name.startswith(prefix + ".") for prefix in _SKIP_PREFIXES)


hidden = []
for pkg in (
    "uvicorn",
    "fastapi",
    "starlette",
    "anyio",
    "langgraph",
    "langchain_core",
    "langchain_openai",
    "openai",
    "httpx",
    "yaml",
    "PIL",
    "mss",
    "pyautogui",
    "yfinance",
    "numpy",
    "pandas",
    "matplotlib",
    "websockets",
    "multipart",
    "dotenv",
    "agents",
    "memory",
    "tools",
    "auth",
    "custom_agents",
    "observability",
    "integrations",
    "plugins",
    "harness",
):
    try:
        hidden += collect_submodules(pkg, filter=_keep_submodule)
    except Exception:
        pass

a = Analysis(
    [str(here / "prometheus_sidecar.py")],
    pathex=[str(here)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden + ["main", "uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "langchain",
        "langchain_openai.middleware",
        "openai.lib.streaming.agents",
        "openai.agents",
        "pytest",
        "tkinter",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# Task Manager uses FileDescription and the exe icon. The sidecar filename stays
# prometheus-backend so Tauri can find it; the row is labeled Prometheus.
icon = None
version_file = None
if sys.platform == "win32":
    ico = here.parent / "src-tauri" / "icons" / "icon.ico"
    ver = here / "prometheus-backend.version.txt"
    if ico.is_file():
        icon = str(ico)
    if ver.is_file():
        version_file = str(ver)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="prometheus-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=sys.platform != "win32",
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
    version=version_file,
)
