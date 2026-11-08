"""Google OAuth connection lifecycle for a browser session."""
from __future__ import annotations

from enum import StrEnum
from typing import Any

from agents.lifecycles._base import parse_state, transition


class GoogleAuthStatus(StrEnum):
    NOT_CONFIGURED = "not_configured"
    DISCONNECTED = "disconnected"
    PENDING = "pending"
    CONNECTED = "connected"
    ERROR = "error"


_TRANSITIONS: dict[GoogleAuthStatus, frozenset[GoogleAuthStatus]] = {
    GoogleAuthStatus.NOT_CONFIGURED: frozenset(
        {GoogleAuthStatus.DISCONNECTED, GoogleAuthStatus.PENDING, GoogleAuthStatus.ERROR}
    ),
    GoogleAuthStatus.DISCONNECTED: frozenset(
        {
            GoogleAuthStatus.PENDING,
            GoogleAuthStatus.CONNECTED,
            GoogleAuthStatus.ERROR,
            GoogleAuthStatus.NOT_CONFIGURED,
        }
    ),
    GoogleAuthStatus.PENDING: frozenset(
        {
            GoogleAuthStatus.CONNECTED,
            GoogleAuthStatus.DISCONNECTED,
            GoogleAuthStatus.ERROR,
        }
    ),
    GoogleAuthStatus.CONNECTED: frozenset(
        {GoogleAuthStatus.DISCONNECTED, GoogleAuthStatus.ERROR, GoogleAuthStatus.PENDING}
    ),
    GoogleAuthStatus.ERROR: frozenset(
        {
            GoogleAuthStatus.DISCONNECTED,
            GoogleAuthStatus.PENDING,
            GoogleAuthStatus.CONNECTED,
            GoogleAuthStatus.NOT_CONFIGURED,
        }
    ),
}


def parse_google_auth(raw: object, *, connected: bool | None = None) -> GoogleAuthStatus:
    if connected is True:
        return GoogleAuthStatus.CONNECTED
    if connected is False:
        return GoogleAuthStatus.DISCONNECTED
    text = str(raw or "").strip().lower()
    if text in ("1", "true", "yes", "connected"):
        return GoogleAuthStatus.CONNECTED
    if text in ("pending", "pkce", "authorizing"):
        return GoogleAuthStatus.PENDING
    if text in ("error", "failed"):
        return GoogleAuthStatus.ERROR
    if text in ("not_configured", "unconfigured"):
        return GoogleAuthStatus.NOT_CONFIGURED
    return parse_state(GoogleAuthStatus, text, default=GoogleAuthStatus.DISCONNECTED)


def set_google_auth(current: object, next_status: object, *, strict: bool = False) -> GoogleAuthStatus:
    cur = parse_google_auth(current)
    nxt = parse_google_auth(next_status)
    return transition(cur, nxt, _TRANSITIONS, strict=strict)


def classify_google_auth(
    *,
    configured: bool,
    connected: bool,
    pending: bool = False,
    error: str = "",
) -> GoogleAuthStatus:
    # Session connection wins over client-config: a signed-in store row stays
    # CONNECTED even when OAuth env credentials are temporarily unset.
    if error:
        return GoogleAuthStatus.ERROR
    if connected:
        return GoogleAuthStatus.CONNECTED
    if pending:
        return GoogleAuthStatus.PENDING
    if not configured:
        return GoogleAuthStatus.NOT_CONFIGURED
    return GoogleAuthStatus.DISCONNECTED


def google_status_payload(
    *,
    connected: bool,
    configured: bool,
    user: Any = None,
    error: str = "",
    pending: bool = False,
) -> dict[str, Any]:
    status = classify_google_auth(
        configured=configured,
        connected=connected,
        pending=pending,
        error=error,
    )
    # Keep the raw session boolean for callers; do not derive it from status
    # alone (configured/pending/error must not erase a live sign-in).
    return {
        "connected": bool(connected),
        "status": status.value,
        "configured": bool(configured),
        "pending": status == GoogleAuthStatus.PENDING,
        "user": user,
        "error": error or "",
    }
