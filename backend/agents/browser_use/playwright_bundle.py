"""F13: resolve a pinned / bundled Chromium for packaged installs."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


_PIN_PATH = Path(__file__).resolve().with_name("playwright_pin.json")
_PIN_CACHE: dict[str, Any] | None = None


def load_playwright_pin() -> dict[str, Any]:
    """Return the on-disk Chromium pin (empty dict when the file is missing)."""
    global _PIN_CACHE
    if _PIN_CACHE is not None:
        return dict(_PIN_CACHE)
    try:
        raw = json.loads(_PIN_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        _PIN_CACHE = {}
        return {}
    _PIN_CACHE = raw if isinstance(raw, dict) else {}
    return dict(_PIN_CACHE)


def reset_playwright_pin_cache() -> None:
    """Test helper: drop the cached pin document."""
    global _PIN_CACHE
    _PIN_CACHE = None


def _truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def browser_require_pin() -> bool:
    """When set, only env/pin ``executable_path`` is attempted (no Edge / PW cache).

    Use for packaged or CI environments that must fail closed without a real
    Chromium at the pin path. Does not invent a binary.
    """
    return _truthy_env("PROMETHEUS_BROWSER_REQUIRE_PIN")


def browser_edge_fallback_allowed() -> bool:
    """Whether launch may attempt the Windows Edge channel.

    ``PROMETHEUS_BROWSER_REQUIRE_PIN=1`` refuses Edge and the Playwright browser
    cache even when Edge is installed and on PATH. Clean-lab / packaged smoke
    must set REQUIRE_PIN so install-relative Chromium is the only attempt.
    """
    return not browser_require_pin()


def _is_packaged() -> bool:
    try:
        from config import is_packaged

        return bool(is_packaged())
    except Exception:
        return _truthy_env("PROMETHEUS_PACKAGED")


def _data_root() -> Path:
    try:
        from config import data_root

        return Path(data_root())
    except Exception:
        override = os.environ.get("PROMETHEUS_DATA_DIR", "").strip()
        if override:
            return Path(override)
        return Path.cwd()


def _exec_names(pin: dict[str, Any] | None = None) -> list[str]:
    doc = pin if pin is not None else load_playwright_pin()
    names = doc.get("exec_names") if isinstance(doc.get("exec_names"), list) else []
    cleaned = [str(item).strip() for item in names if str(item).strip()]
    if cleaned:
        return cleaned
    if sys.platform == "win32":
        return ["chrome.exe", "chromium.exe"]
    return ["chrome", "chromium"]


def _relative_dir(pin: dict[str, Any] | None = None) -> str:
    doc = pin if pin is not None else load_playwright_pin()
    text = str(doc.get("relative_dir") or "browsers/chromium").strip().replace("\\", "/")
    return text.strip("/") or "browsers/chromium"


def bundled_browser_dir(*, root: Path | None = None) -> Path:
    """Directory where a packaged installer should place Chromium.

    Default root is ``data_root()`` (``%APPDATA%\\Prometheus`` when packaged).
    Installers also ship Chromium under ``<install>/browsers/chromium`` (Tauri
    resources); see ``install_browser_search_roots`` / ``find_bundled_browser_executable``.
    """
    base = Path(root) if root is not None else _data_root()
    return (base / _relative_dir()).resolve()


def install_browser_search_roots() -> list[Path]:
    """Roots that may contain ``browsers/chromium`` beside the packaged install.

    Order: ``PROMETHEUS_INSTALL_DIR`` (tests / explicit), then the directory of
    ``sys.executable`` (NSIS ``$INSTDIR`` for the frozen sidecar). Does not invent
    a Chromium binary.
    """
    roots: list[Path] = []
    override = os.environ.get("PROMETHEUS_INSTALL_DIR", "").strip()
    if override:
        roots.append(Path(override))
    try:
        roots.append(Path(sys.executable).resolve().parent)
    except (OSError, RuntimeError):
        pass
    deduped: list[Path] = []
    seen: set[str] = set()
    for item in roots:
        try:
            key = str(item.resolve()).lower()
        except OSError:
            key = str(item).lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _find_executable_in_folder(folder: Path) -> str | None:
    """Return chrome/chromium under ``folder``, including nested Playwright layouts."""
    if not folder.is_dir():
        return None
    for name in _exec_names():
        candidate = folder / name
        if candidate.is_file():
            return str(candidate.resolve())
    # Playwright-style nested layout: chromium-*/chrome-win/chrome.exe
    try:
        for child in folder.iterdir():
            if not child.is_dir():
                continue
            for name in _exec_names():
                for sub in (
                    child / name,
                    child / "chrome-win" / name,
                    child / "chrome-win64" / name,
                    child / "chrome-linux" / name,
                    child / "chrome-mac" / name,
                    child / "chrome-mac-arm64" / name,
                ):
                    if sub.is_file():
                        return str(sub.resolve())
    except OSError:
        return None
    return None


def find_bundled_browser_executable(*, root: Path | None = None) -> str | None:
    """Return an existing Chromium binary under the pin directory, else None.

    When ``root`` is set, only that root is searched (tests / explicit).
    When omitted, search ``<data>/browsers/chromium`` first, then install-relative
    ``<install>/browsers/chromium`` (NSIS-shipped Tauri resources).
    """
    if root is not None:
        return _find_executable_in_folder(bundled_browser_dir(root=root))

    rel = _relative_dir()
    found = _find_executable_in_folder((_data_root() / rel).resolve())
    if found:
        return found
    for base in install_browser_search_roots():
        found = _find_executable_in_folder((base / rel).resolve())
        if found:
            return found
    return None


def browser_executable_override_missing() -> str | None:
    """Return an error when ``PROMETHEUS_BROWSER_EXECUTABLE`` is set but not a file.

    Explicit override must not silently fall through to Edge / Playwright cache.
    """
    override = os.environ.get("PROMETHEUS_BROWSER_EXECUTABLE", "").strip()
    if not override:
        return None
    path = Path(override)
    if path.is_file():
        return None
    return (
        f"PROMETHEUS_BROWSER_EXECUTABLE is set but not a file: {override}. "
        "Refusing to fall back to Edge or the Playwright cache."
    )


def resolve_browser_executable(*, root: Path | None = None) -> str | None:
    """Prefer an explicit env path, then the packaged pin directory.

    When the env override is set but missing, returns None (see
    ``browser_executable_override_missing``); callers must not add channel
    fallbacks in that case.
    """
    override = os.environ.get("PROMETHEUS_BROWSER_EXECUTABLE", "").strip()
    if override:
        path = Path(override)
        if path.is_file():
            return str(path.resolve())
        return None
    return find_bundled_browser_executable(root=root)


def launch_attempt_options(*, headless: bool, prefer_chromium: bool = False) -> list[dict[str, Any]]:
    """Ordered Chromium launch kwargs, pin/env first when a binary is present.

    Fail-closed cases that return an empty list (caller raises with
    ``packaged_browser_missing_message``):

    - ``PROMETHEUS_BROWSER_EXECUTABLE`` set but not a file
    - ``PROMETHEUS_BROWSER_REQUIRE_PIN=1`` and no pin/env binary
    """
    override_err = browser_executable_override_missing()
    if override_err:
        return []

    attempts: list[dict[str, Any]] = []
    executable = resolve_browser_executable()
    if executable:
        attempts.append({"executable_path": executable, "headless": headless})

    if not browser_edge_fallback_allowed():
        # Pin-only: never Edge channel or Playwright's browser cache.
        return attempts

    if prefer_chromium:
        attempts.append({"headless": headless})
        if sys.platform == "win32":
            attempts.append({"channel": "msedge", "headless": headless})
    else:
        if sys.platform == "win32":
            attempts.append({"channel": "msedge", "headless": headless})
        attempts.append({"headless": headless})
    return attempts


def packaged_browser_missing_message() -> str:
    """Fail-closed guidance when a packaged install cannot open a browser."""
    override_err = browser_executable_override_missing()
    if override_err:
        return override_err
    folder = bundled_browser_dir()
    pin_only = browser_require_pin()
    extras = (
        " PROMETHEUS_BROWSER_REQUIRE_PIN is set, so Edge and the Playwright cache "
        "are not used."
        if pin_only
        else " On Windows, system Edge is also tried unless REQUIRE_PIN is set."
    )
    return (
        "Could not open a browser for real http(s) pages. Packaged installs look for "
        f"Chromium at {folder} or beside the install under browsers/chromium "
        f"(see playwright_pin.json), or set PROMETHEUS_BROWSER_EXECUTABLE.{extras} "
        "The offline sandbox:// practice site does not need Playwright."
    )


def require_packaged_browser_ready(*, root: Path | None = None) -> str | None:
    """Return an error string when launch must not be attempted without a binary.

    Fail-closed when:

    - ``PROMETHEUS_BROWSER_EXECUTABLE`` is set but missing
    - ``PROMETHEUS_BROWSER_REQUIRE_PIN=1`` and no pin/env binary (any platform)
    - packaged + non-Windows and no pin/env binary (Edge unavailable)

    Default packaged Windows without REQUIRE_PIN still allows Edge as a launch
    attempt; clean-machine installer smoke with neither Edge nor pin remains open.
    """
    override_err = browser_executable_override_missing()
    if override_err:
        return override_err
    if resolve_browser_executable(root=root):
        return None
    if browser_require_pin():
        return packaged_browser_missing_message()
    if not _is_packaged():
        return None
    if sys.platform == "win32":
        # Edge channel may still work; not a hard miss without REQUIRE_PIN.
        return None
    return packaged_browser_missing_message()
