"""F13 clean-machine isolation helpers beyond Wave38 synthetic (Wave47).

Deepens PATH/env scrubbing (Edge **and** Chrome), isolated install-prefix
layout, AppLocker-like deny basenames, decoy tracking, and Hyper-V
availability probes — without requiring a separate VM.

Honesty: this is **not** a true clean-machine VM with Edge uninstalled.
"""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_EDGE_PATH_MARKERS = (
    "microsoft\\edge",
    "microsoft edge",
    "\\msedge",
    "/msedge",
    "\\edge\\application",
    "/edge/application",
)
_CHROME_PATH_MARKERS = (
    "google\\chrome",
    "google chrome",
    "\\chrome\\application",
    "/chrome/application",
    "chromedriver",
)

# AppLocker-like deny list: basenames that clean-lab must never invoke.
APPLOCKER_LIKE_DENY_BASENAMES = frozenset(
    {
        "msedge.exe",
        "msedge",
        "msedge.cmd",
        "microsoftedge.exe",
        "chrome.exe",
        "chrome",
        "googlechrome.exe",
        "chromium.exe",
    }
)


@dataclass
class CleanLabPrefix:
    """Isolated install + data + jail layout for clean-lab drills."""

    root: Path
    install: Path
    data: Path
    jail: Path
    decoy_bin: Path
    pw_browsers: Path
    program_files: Path
    program_files_x86: Path
    local_appdata: Path
    deny_basenames: frozenset[str] = field(default_factory=lambda: APPLOCKER_LIKE_DENY_BASENAMES)

    def chromium_pin_dir(self) -> Path:
        return self.install / "browsers" / "chromium"


def scrub_path_for_clean_lab(raw: str | None = None, *, scrub_chrome: bool = True) -> str:
    """Drop Edge (and optionally Chrome) Program Files entries from PATH."""
    text = raw if raw is not None else os.environ.get("PATH", "")
    kept: list[str] = []
    markers = _EDGE_PATH_MARKERS + (_CHROME_PATH_MARKERS if scrub_chrome else ())
    for part in text.split(os.pathsep):
        chunk = part.strip()
        if not chunk:
            continue
        low = chunk.replace("/", "\\").lower()
        if any(marker in low for marker in markers):
            continue
        trimmed = low.rstrip("\\")
        if trimmed.endswith("\\edge") or trimmed.endswith("\\msedge"):
            continue
        if scrub_chrome and (trimmed.endswith("\\chrome") or trimmed.endswith("\\google\\chrome")):
            continue
        kept.append(chunk)
    return os.pathsep.join(kept)


def write_decoy_msedge(bin_dir: Path) -> Path:
    """Stub msedge that records invocations; must never run under REQUIRE_PIN."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    marker = bin_dir / "decoy-msedge-invoked.txt"
    if sys.platform == "win32":
        decoy = bin_dir / "msedge.exe"
        decoy_cmd = bin_dir / "msedge.cmd"
        decoy_cmd.write_text(
            "@echo off\r\n"
            f'echo invoked>"{marker}"\r\n'
            "exit /b 99\r\n",
            encoding="utf-8",
        )
        decoy.write_bytes(b"MZ-decoy-not-a-browser")
        return decoy
    decoy = bin_dir / "msedge"
    decoy.write_text(
        "#!/bin/sh\n"
        f'echo invoked > "{marker}"\n'
        "exit 99\n",
        encoding="utf-8",
    )
    decoy.chmod(0o755)
    return decoy


def write_decoy_chrome(bin_dir: Path) -> Path:
    """Stub chrome on PATH that must never be chosen under REQUIRE_PIN + pin dir."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    marker = bin_dir / "decoy-chrome-invoked.txt"
    if sys.platform == "win32":
        decoy = bin_dir / "chrome.exe"
        decoy_cmd = bin_dir / "chrome.cmd"
        decoy_cmd.write_text(
            "@echo off\r\n"
            f'echo invoked>"{marker}"\r\n'
            "exit /b 99\r\n",
            encoding="utf-8",
        )
        decoy.write_bytes(b"MZ-decoy-chrome-not-a-browser")
        return decoy
    decoy = bin_dir / "chrome"
    decoy.write_text(
        "#!/bin/sh\n"
        f'echo invoked > "{marker}"\n'
        "exit 99\n",
        encoding="utf-8",
    )
    decoy.chmod(0o755)
    return decoy


def make_clean_lab_prefix(root: Path) -> CleanLabPrefix:
    """Create isolated install/data/jail directories under ``root``."""
    root = Path(root)
    install = root / "install"
    data = root / "data"
    jail = root / "jail"
    decoy = root / "decoy-bin"
    pw = jail / "pw-browsers"
    pf = jail / "ProgramFiles"
    pf86 = jail / "ProgramFilesX86"
    local = jail / "LocalAppData"
    for folder in (install, data, jail, decoy, pw, pf, pf86, local):
        folder.mkdir(parents=True, exist_ok=True)
    return CleanLabPrefix(
        root=root,
        install=install,
        data=data,
        jail=jail,
        decoy_bin=decoy,
        pw_browsers=pw,
        program_files=pf,
        program_files_x86=pf86,
        local_appdata=local,
    )


def clean_lab_env(
    prefix: CleanLabPrefix,
    *,
    require_pin: bool = True,
    scrub_chrome: bool = True,
    host_path: str | None = None,
) -> dict[str, str]:
    """Build an env dict with Edge/Chrome PATH scrub + empty PW cache jail."""
    scrubbed = scrub_path_for_clean_lab(host_path, scrub_chrome=scrub_chrome)
    path = os.pathsep.join(p for p in (str(prefix.decoy_bin), scrubbed) if p)
    env: dict[str, str] = {
        "PATH": path,
        "PATHEXT": os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD"),
        "PROMETHEUS_DATA_DIR": str(prefix.data),
        "PROMETHEUS_INSTALL_DIR": str(prefix.install),
        "PROMETHEUS_PACKAGED": "1",
        "PLAYWRIGHT_BROWSERS_PATH": str(prefix.pw_browsers),
        "PROGRAMFILES": str(prefix.program_files),
        "PROGRAMFILES(X86)": str(prefix.program_files_x86),
        "LOCALAPPDATA": str(prefix.local_appdata),
        "PROMETHEUS_BROWSER_REQUIRE_PIN": "1" if require_pin else "0",
        "PROMETHEUS_BROWSER_EXECUTABLE": "",
        # Soft AppLocker-like marker consumed by tests / future launch guards.
        "PROMETHEUS_CLEAN_LAB_DENY_BASENAMES": ",".join(
            sorted(prefix.deny_basenames)
        ),
    }
    return env


def path_contains_denied_browser_dirs(path: str) -> list[str]:
    """Return PATH entries that still look like Edge/Chrome install dirs."""
    hits: list[str] = []
    markers = _EDGE_PATH_MARKERS + _CHROME_PATH_MARKERS
    for part in path.split(os.pathsep):
        low = part.replace("/", "\\").lower()
        if any(m in low for m in markers):
            hits.append(part)
    return hits


def applocker_like_would_deny(executable: str | Path) -> bool:
    """True when basename is on the clean-lab deny list (synthetic AppLocker)."""
    name = Path(executable).name.lower()
    return name in {b.lower() for b in APPLOCKER_LIKE_DENY_BASENAMES}


def stage_install_chromium(install: Path, exe: Path) -> Path:
    """Stage install-relative chromium tree (symlink preferred, else copy)."""
    pin_dir = install / "browsers" / "chromium"
    if pin_dir.exists():
        shutil.rmtree(pin_dir)
    pin_dir.parent.mkdir(parents=True, exist_ok=True)
    src = exe.parent
    try:
        os.symlink(src, pin_dir, target_is_directory=True)
    except OSError:
        shutil.copytree(src, pin_dir)
    dest = pin_dir / exe.name
    if not dest.is_file():
        dest = next(pin_dir.rglob(exe.name))
    return dest


def hyperv_availability() -> dict[str, Any]:
    """Probe Hyper-V / Get-VM without claiming a clean VM exists."""
    result: dict[str, Any] = {
        "available": False,
        "get_vm_cmd": False,
        "vmms_service": None,
        "vms": [],
        "detail": "",
    }
    if sys.platform != "win32":
        result["detail"] = "not win32"
        return result
    import subprocess

    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                (
                    "$r=@{get_vm=$false; vmms=$null; names=@(); err=''};"
                    "try { if (Get-Command Get-VM -EA SilentlyContinue) { "
                    "$r.get_vm=$true; $r.names=@(Get-VM -EA SilentlyContinue | "
                    "% Name) } } catch { $r.err=[string]$_.Exception.Message };"
                    "try { $s=Get-Service vmms -EA SilentlyContinue; "
                    "if ($s) { $r.vmms=$s.Status.ToString() } } catch {};"
                    "$r | ConvertTo-Json -Compress"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
    except Exception as exc:
        result["detail"] = str(exc)
        return result
    text = (completed.stdout or "").strip()
    if not text:
        result["detail"] = (completed.stderr or "empty probe").strip()[:300]
        return result
    try:
        import json

        payload = json.loads(text)
    except Exception:
        result["detail"] = text[:300]
        return result
    result["get_vm_cmd"] = bool(payload.get("get_vm"))
    result["vmms_service"] = payload.get("vmms")
    result["vms"] = list(payload.get("names") or [])
    result["available"] = bool(result["get_vm_cmd"] and result["vms"])
    result["detail"] = str(payload.get("err") or "")
    if not result["get_vm_cmd"]:
        result["detail"] = result["detail"] or "Get-VM unavailable (Hyper-V module/feature)"
    return result


def clean_lab_isolation_hosts() -> dict[str, Any]:
    """Wave48: probe Windows Sandbox / Docker as Hyper-V substitutes.

    Does **not** claim clean-lab Done unless an isolation host actually ran.
    """
    result: dict[str, Any] = {
        "windows_sandbox_exe": False,
        "docker": False,
        "wsl2": False,
        "wsl2_detail": "",
        "ran_isolation": False,
        "detail": "",
    }
    if sys.platform != "win32":
        result["detail"] = "not win32"
        return result
    import shutil
    import subprocess

    sandbox = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsSandbox.exe"
    result["windows_sandbox_exe"] = sandbox.is_file()
    result["docker"] = bool(shutil.which("docker"))
    try:
        wsl = subprocess.run(
            ["wsl", "-l", "-v"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        listing = (wsl.stdout or "") + (wsl.stderr or "")
        result["wsl2"] = "VERSION" in listing.upper() or "Ubuntu" in listing
        # Probe whether a distro can actually start.
        probe = subprocess.run(
            ["wsl", "-e", "true"],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        if probe.returncode == 0:
            result["wsl2_detail"] = "wsl -e true ok"
        else:
            result["wsl2_detail"] = ((probe.stderr or probe.stdout or listing) or "wsl start failed")[
                :400
            ]
            result["wsl2"] = False
    except Exception as exc:
        result["wsl2_detail"] = str(exc)[:300]
        result["wsl2"] = False
    if not result["windows_sandbox_exe"] and not result["docker"] and not result["wsl2"]:
        result["detail"] = (
            "no Windows Sandbox / Docker / healthy WSL2 for clean-machine isolation"
        )
    return result


def isolation_report(prefix: CleanLabPrefix, env: dict[str, str]) -> dict[str, Any]:
    """Machine-readable summary of the isolation posture."""
    return {
        "install": str(prefix.install),
        "data": str(prefix.data),
        "require_pin": env.get("PROMETHEUS_BROWSER_REQUIRE_PIN") == "1",
        "playwright_browsers_path": env.get("PLAYWRIGHT_BROWSERS_PATH"),
        "path_denied_hits": path_contains_denied_browser_dirs(env.get("PATH", "")),
        "deny_basenames": sorted(prefix.deny_basenames),
        "decoy_msedge": (prefix.decoy_bin / "msedge.exe").is_file()
        or (prefix.decoy_bin / "msedge").is_file(),
        "decoy_chrome": (prefix.decoy_bin / "chrome.exe").is_file()
        or (prefix.decoy_bin / "chrome").is_file(),
        "hyperv": hyperv_availability(),
        "isolation_hosts": clean_lab_isolation_hosts(),
    }
