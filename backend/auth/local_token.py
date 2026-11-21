"""Per-install API token so loopback is not an open shell/HITL/keys API.

The token lives in data_root/secrets/prometheus-api-token (0600). Vite injects it on
the dev proxy; Tauri reads the same file. Nothing HTTP-serves the token.

Lifecycle
---------
- Mint: ``get_or_create_token`` creates a 64-hex token (32 random bytes) when the
  file is missing, empty, or weaker than ``MIN_TOKEN_LEN``.
- Rotate: ``rotate_token`` overwrites the file, bumps generation meta, and clears
  the process cache. After rotate, restart the Vite proxy / Tauri window so they
  pick up the new value.
- Env override: ``PROMETHEUS_API_TOKEN`` wins when it is strong. Weak or empty
  env values are ignored (fail closed for auth).
- Path override: ``PROMETHEUS_API_TOKEN_PATH``.

Regenerate without code: delete ``<data>/secrets/prometheus-api-token`` and
restart the backend (or call ``rotate_token``). Do not paste the token into
chat, traces, or tickets.
"""
from __future__ import annotations

import hmac
import os
import secrets
import time
from pathlib import Path
from typing import Optional

_TOKEN: Optional[str] = None
_TOKEN_GENERATION = 0
_TOKEN_MAX = 4_096
# secrets.token_hex(32) is 64 chars; reject shorter / low-entropy stand-ins.
MIN_TOKEN_LEN = 32
_MIN_UNIQUE_CHARS = 8

# Shared with CORS / WS origin checks. A present Origin outside this set is refused
# on token-gated routes (attacker-controlled local pages must not ride the API).
ALLOWED_LOOPBACK_ORIGINS = frozenset(
    {
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:1420",
        "http://127.0.0.1:1420",
        "http://localhost:1430",
        "http://127.0.0.1:1430",
        "http://tauri.localhost",
        "https://tauri.localhost",
        "tauri://localhost",
    }
)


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


def token_meta_path() -> Path:
    return token_path().with_name("prometheus-api-token.meta")


def token_generation() -> int:
    return int(_TOKEN_GENERATION)


def is_strong_token(token: Optional[str]) -> bool:
    """Reject empty, short, or trivially repetitive tokens."""
    got = (token or "").strip()
    if len(got) < MIN_TOKEN_LEN or len(got) > _TOKEN_MAX:
        return False
    if any(ch.isspace() for ch in got):
        return False
    if len(set(got)) < _MIN_UNIQUE_CHARS:
        return False
    return True


def clear_token_cache() -> None:
    global _TOKEN
    _TOKEN = None


def revoke_cached_token() -> None:
    """Drop the process cache so the next verify re-reads disk (or fails if removed)."""
    clear_token_cache()


def origin_allowed(origin: Optional[str]) -> bool:
    """Missing Origin is allowed (non-browser / same-machine). A set Origin must match."""
    text = (origin or "").strip()
    if not text:
        return True
    return text in ALLOWED_LOOPBACK_ORIGINS


def _mint_token() -> str:
    return secrets.token_hex(32)


def _write_token(path: Path, token: str) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(token, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        try:
            meta = token_meta_path()
            meta.write_text(
                f"generation={_TOKEN_GENERATION}\nupdated_at={int(time.time())}\n",
                encoding="utf-8",
            )
            try:
                os.chmod(meta, 0o600)
            except OSError:
                pass
        except OSError:
            pass
        return True
    except OSError:
        return False


def _read_token_file(path: Path) -> Optional[str]:
    try:
        if not path.is_file():
            return None
        if path.stat().st_size > _TOKEN_MAX:
            return None
        with path.open("r", encoding="utf-8") as handle:
            existing = handle.read(_TOKEN_MAX).strip()
            more = handle.read(1)
        if more or not existing:
            return None
        return existing
    except OSError:
        return None


def get_or_create_token() -> str:
    global _TOKEN
    if _TOKEN and is_strong_token(_TOKEN):
        return _TOKEN
    env = (os.environ.get("PROMETHEUS_API_TOKEN") or "").strip()
    if is_strong_token(env):
        _TOKEN = env
        return _TOKEN
    path = token_path()
    # Oversized / unreadable-at-cap files stay on disk (fail closed). Weak short
    # values are replaced by a mint below.
    try:
        if path.is_file() and path.stat().st_size > _TOKEN_MAX:
            return ""
    except OSError:
        pass
    existing = _read_token_file(path)
    if is_strong_token(existing):
        _TOKEN = existing
        return _TOKEN
    # Missing, empty, or weak on disk → mint. Weak files are replaced.
    token = _mint_token()
    _write_token(path, token)
    _TOKEN = token
    return _TOKEN


def rotate_token() -> str:
    """Overwrite the token file with a new strong value and refresh the cache.

    Callers that cached the old token (Vite proxy process, Tauri ``api_token``)
    must re-read the file or restart. Env ``PROMETHEUS_API_TOKEN`` is not
    changed; unset it if you want the file to win after rotate.
    """
    global _TOKEN, _TOKEN_GENERATION
    if (os.environ.get("PROMETHEUS_API_TOKEN") or "").strip():
        raise RuntimeError("cannot rotate when PROMETHEUS_API_TOKEN is set")
    _TOKEN_GENERATION += 1
    path = token_path()
    token = _mint_token()
    if not _write_token(path, token):
        _TOKEN = token
        return _TOKEN
    _TOKEN = token
    return _TOKEN


def verify_token(provided: Optional[str]) -> bool:
    expected = get_or_create_token()
    got = (provided or "").strip()
    if not is_strong_token(expected) or not got:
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
    return verify_token((raw or "").strip())


def request_has_valid_token(request, *, allow_query: bool = False) -> bool:
    token = token_from_headers(request.headers)
    if verify_token(token):
        return True
    if not allow_query:
        return False
    q = (request.query_params.get("token") or "").strip()
    return verify_token(q)


def ws_has_valid_token(ws) -> bool:
    try:
        origin = ws.headers.get("origin") or ws.headers.get("Origin")
    except Exception:
        origin = None
    if not origin_allowed(origin):
        return False
    token = token_from_headers(ws.headers)
    if verify_token(token):
        return True
    q = (ws.query_params.get("token") or "").strip()
    return verify_token(q)
