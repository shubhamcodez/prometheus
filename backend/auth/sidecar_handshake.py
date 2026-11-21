"""Authenticated sidecar identity for Tauri readiness (PR-04 / F28).

TCP connect on :8000 is not enough: another local process can bind the port.
The shell waits on GET /ready with the loopback token and checks executable,
launch nonce, protocol/schema/build version, and data-root identity.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sys
from pathlib import Path
from typing import Any, Optional

PROTOCOL_VERSION = 1
SCHEMA_VERSION = 1
PRODUCT = "prometheus"
# Keep in sync with backend/pyproject.toml / package.json until a single stamp lands.
DEFAULT_BUILD_VERSION = "0.2.0"

_SESSION_NONCE: Optional[str] = None
_LAUNCH_NONCE: Optional[str] = None


def build_version() -> str:
    raw = (os.environ.get("PROMETHEUS_BUILD_VERSION") or "").strip()
    return raw or DEFAULT_BUILD_VERSION


def session_nonce() -> str:
    """Process-lifetime nonce returned on every /ready (not the launch challenge)."""
    global _SESSION_NONCE
    if _SESSION_NONCE:
        return _SESSION_NONCE
    _SESSION_NONCE = secrets.token_hex(16)
    return _SESSION_NONCE


def launch_nonce() -> str:
    """Challenge from the parent shell (env). Empty when started outside Tauri."""
    global _LAUNCH_NONCE
    if _LAUNCH_NONCE is not None:
        return _LAUNCH_NONCE
    _LAUNCH_NONCE = (os.environ.get("PROMETHEUS_LAUNCH_NONCE") or "").strip()
    return _LAUNCH_NONCE


def reset_handshake_state_for_tests() -> None:
    global _SESSION_NONCE, _LAUNCH_NONCE
    _SESSION_NONCE = None
    _LAUNCH_NONCE = None


def normalize_data_root(path: Path | str) -> str:
    text = str(path or "").strip()
    if not text:
        return ""
    try:
        resolved = Path(text).expanduser().resolve()
    except OSError:
        resolved = Path(text).expanduser()
    # Case-fold on Windows so APPDATA vs AppData does not false-fail.
    out = str(resolved).replace("\\", "/")
    if sys.platform == "win32":
        return out.casefold()
    return out


def data_root_fingerprint(path: Path | str) -> str:
    norm = normalize_data_root(path)
    if not norm:
        return ""
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:32]


def executable_identity() -> dict[str, Any]:
    raw = sys.executable or ""
    try:
        exe = Path(raw).resolve()
    except OSError:
        exe = Path(raw)
    info: dict[str, Any] = {
        "path": str(exe) if raw else "",
        "frozen": bool(getattr(sys, "frozen", False)),
        "pid": os.getpid(),
        "argv0": Path(sys.argv[0]).name if sys.argv else "",
    }
    try:
        if exe.is_file():
            st = exe.stat()
            info["size"] = int(st.st_size)
            info["mtime_ns"] = int(st.st_mtime_ns)
            stamp = f"{normalize_data_root(exe)}|{st.st_size}|{st.st_mtime_ns}"
            info["stamp"] = hashlib.sha256(stamp.encode("utf-8")).hexdigest()[:32]
    except OSError:
        pass
    return info


def current_data_root() -> Path:
    try:
        from config import data_root

        return data_root()
    except Exception:
        env = (os.environ.get("PROMETHEUS_DATA_DIR") or "").strip()
        if env:
            return Path(env).expanduser()
        return Path(__file__).resolve().parents[2] / "user_data"


def data_root_identity(root: Path | str | None = None) -> dict[str, Any]:
    path = Path(root) if root is not None else current_data_root()
    packaged = False
    try:
        from config import is_packaged

        packaged = bool(is_packaged())
    except Exception:
        packaged = (os.environ.get("PROMETHEUS_PACKAGED") or "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
    norm = normalize_data_root(path)
    return {
        "path": norm,
        "fingerprint": data_root_fingerprint(norm),
        "packaged": packaged,
    }


def handshake_payload() -> dict[str, Any]:
    """Body for GET /ready after the loopback token is accepted."""
    return {
        "ok": True,
        "product": PRODUCT,
        "protocol_version": PROTOCOL_VERSION,
        "schema_version": SCHEMA_VERSION,
        "build_version": build_version(),
        "session_nonce": session_nonce(),
        "launch_nonce": launch_nonce(),
        "executable": executable_identity(),
        "data_root": data_root_identity(),
    }


def verify_handshake(
    payload: Any,
    *,
    expected_data_root: Path | str | None = None,
    expected_launch_nonce: str | None = None,
    min_protocol: int = PROTOCOL_VERSION,
) -> tuple[bool, str]:
    """Client-side checks for a /ready JSON body. Used by tests and docs for Tauri."""
    if not isinstance(payload, dict):
        return False, "not_object"
    if payload.get("product") != PRODUCT:
        return False, "wrong_product"
    if not payload.get("ok"):
        return False, "not_ok"
    try:
        proto = int(payload.get("protocol_version"))
    except (TypeError, ValueError):
        return False, "bad_protocol"
    if proto < int(min_protocol):
        return False, "protocol_too_old"
    try:
        int(payload.get("schema_version"))
    except (TypeError, ValueError):
        return False, "bad_schema"
    if not (payload.get("build_version") or "").strip():
        return False, "missing_build"
    session = (payload.get("session_nonce") or "").strip()
    if len(session) < 16:
        return False, "missing_session_nonce"
    exe = payload.get("executable")
    if not isinstance(exe, dict) or not (exe.get("stamp") or exe.get("path") or exe.get("pid")):
        return False, "missing_executable"
    if expected_launch_nonce is not None:
        want = (expected_launch_nonce or "").strip()
        got = (payload.get("launch_nonce") or "").strip()
        if want and got != want:
            return False, "launch_nonce_mismatch"
    root = payload.get("data_root")
    if not isinstance(root, dict):
        return False, "missing_data_root"
    got_fp = (root.get("fingerprint") or "").strip()
    got_path = (root.get("path") or "").strip()
    if not got_fp and not got_path:
        return False, "empty_data_root"
    if expected_data_root is not None:
        want_fp = data_root_fingerprint(expected_data_root)
        want_path = normalize_data_root(expected_data_root)
        if want_fp and got_fp and got_fp != want_fp:
            return False, "data_root_mismatch"
        if want_path and got_path and got_path != want_path:
            return False, "data_root_mismatch"
    return True, "ok"


def looks_like_impostor_health(payload: Any) -> bool:
    """True when a public /health body is missing Prometheus markers (fake listener)."""
    if not isinstance(payload, dict):
        return True
    if payload.get("status") != "ok":
        return True
    # Our /health always includes packaged bool; impostors often omit it.
    if "packaged" not in payload:
        return True
    return False
