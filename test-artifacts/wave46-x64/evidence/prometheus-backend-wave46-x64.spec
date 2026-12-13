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
# Shipped SKILL.md playbooks (tools/skills.py _app_skill_dir). Without them a plan step
# that names only a skill (shell-task, market-data, ...) loses its runtime.
for skill_md in sorted((here.parent / ".agents" / "skills").glob("*/SKILL.md")):
    datas.append((str(skill_md), f".agents/skills/{skill_md.parent.name}"))

# QA-31: pywinpty's conpty.dll starts OpenConsole.exe from its own folder. PyInstaller
# bundles the .dll but not the .exe (plain data), so every packaged terminal session
# exited at once ("Shell session ended."). Ship the console host next to conpty.dll.
binaries = []
if sys.platform == "win32":
    try:
        import winpty as _winpty

        _wp = Path(_winpty.__file__).resolve().parent
        for _name in ("OpenConsole.exe", "conpty.dll"):
            if (_wp / _name).is_file():
                binaries.append((str(_wp / _name), "winpty"))
    except Exception:
        pass

# QA-48: bundled ripgrep (tools.file_grep.rg_path looks in <_MEIPASS>/bin/ripgrep/<arch>/rg.exe).
for _rg in sorted((here / "bin" / "ripgrep").glob("*/rg.exe")):
    binaries.append((str(_rg), f"bin/ripgrep/{_rg.parent.name}"))
_rg_license = here / "bin" / "ripgrep" / "UNLICENSE"
if _rg_license.is_file():
    datas.append((str(_rg_license), "bin/ripgrep"))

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
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden + ["main", "uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto"],
    hookspath=[],
    hooksconfig={
        "matplotlib": {"backends": ["Agg"]},
    },
    runtime_hooks=[],
    excludes=[
        "langchain",
        "langchain_openai.middleware",
        "openai.lib.streaming.agents",
        "openai.agents",
        "pytest",
        "tkinter",
        "matplotlib.testing",
        "matplotlib.sphinxext",
        "matplotlib.tests",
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

