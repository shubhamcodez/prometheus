"""Per-install API token so loopback is not an open shell/HITL/keys API.

The token lives in data_root/secrets/prometheus-api-token (0600). Vite injects it on
the dev proxy; Tauri reads the same file. Nothing HTTP-serves the token.
"""
from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path
from typing import Optional

_TOKEN: Optional[str] = None
_TOKEN_MAX = 4_096


def token_path() -> Path:
    raw = (os.environ.get("PROMETHEUS_API_TOKEN_PATH") or "").strip()
    if raw:
        return Path(raw).expanduser()
    try:
        from config import data_root

        root = data_root() / "secrets"
    except Exception:
        root = Path(__file__).resolve().parents[2] / "user_data" / "secrets"
    return root / "prometheus-api-token"


def get_or_create_token() -> str:
    global _TOKEN
    if _TOKEN:
        return _TOKEN
    env = (os.environ.get("PROMETHEUS_API_TOKEN") or "").strip()
    if env:
        _TOKEN = env
        return _TOKEN
    path = token_path()
    try:
        if path.is_file():
            if path.stat().st_size > _TOKEN_MAX:
                return ""
            with path.open("r", encoding="utf-8") as handle:
                existing = handle.read(_TOKEN_MAX).strip()
                more = handle.read(1)
            if more or not existing:
                return ""
            _TOKEN = existing
            return _TOKEN
    except OSError:
        pass
    token = secrets.token_hex(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(token, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError:
        pass
    _TOKEN = token
    return _TOKEN


def verify_token(provided: Optional[str]) -> bool:
    expected = get_or_create_token()
    got = (provided or "").strip()
    if not expected or not got:
        return False
    return hmac.compare_digest(got, expected)


def token_from_headers(headers) -> Optional[str]:
    raw = (
        headers.get("x-prometheus-token")
        or headers.get("X-Prometheus-Token")
        or ""
    ).strip()
    if raw:
        return raw
    auth = (headers.get("authorization") or headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


REMOTE_COOKIE = "prometheus-remote"
_REMOTE_PATHS = frozenset({"/remote", "/remote/send"})


def _bare_path(path: str) -> str:
    return (path or "").split("?", 1)[0].rstrip("/") or "/"


def query_token_allowed(method: str, path: str) -> bool:
    """Browser navigations that cannot send the header. The token stays out of later pages."""
    bare = _bare_path(path)
    return (method == "GET" and bare.startswith("/auth/google/login")) or bare in _REMOTE_PATHS


def remote_cookie_ok(request, path: str) -> bool:
    """The phone page cookie opens only that page, not the rest of the API."""
    if _bare_path(path) not in _REMOTE_PATHS:
        return False
    try:
        raw = request.cookies.get(REMOTE_COOKIE)
    except Exception:
        return False
    ok = verify_token((raw or "").strip())
    # #region agent log
    try:
        with open(r"D:\JARVIS\debug-e87f17.log", "a", encoding="utf-8") as _fh:
            _fh.write(
                '{"sessionId":"e87f17","hypothesisId":"E","location":"local_token.py:remote_cookie_ok","message":"cookie check","data":{"path":%s,"ok":%s},"timestamp":%d}\n'
                % (__import__("json").dumps(_bare_path(path)), "true" if ok else "false", int(__import__("time").time() * 1000))
            )
    except OSError:
        pass
    # #endregion
    return ok


def request_has_valid_token(request, *, allow_query: bool = False) -> bool:
    token = token_from_headers(request.headers)
    if verify_token(token):
        return True
    if not allow_query:
        return False
    q = (request.query_params.get("token") or "").strip()
    return verify_token(q)


def ws_has_valid_token(ws) -> bool:
    token = token_from_headers(ws.headers)
    if verify_token(token):
        return True
    q = (ws.query_params.get("token") or "").strip()
    return verify_token(q)
