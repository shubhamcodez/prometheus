"""Isolated desktop session gate (ADR-12 / V4-CM-04 / DES adjacency).

Unattended or scheduled desktop control requires an authorized isolated
session. Armed interactive screen-control on the user's live desktop is a
separate path and does **not** satisfy the isolated-session Go criterion.

This module is fail-closed foundations — not a VM/driver E2E package.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Optional


class DesktopTrigger(StrEnum):
    INTERACTIVE = "interactive"
    SCHEDULED = "scheduled"
    DELEGATED = "delegated"
    SYSTEM = "system"


class SessionKind(StrEnum):
    """Where desktop input would land."""

    USER_ARMED = "user_armed"  # live user desktop + Settings Armed
    ISOLATED = "isolated"  # authorized disposable session (ADR-12)
    NONE = "none"


@dataclass
class DesktopSessionDecision:
    allowed: bool
    code: str
    kind: str = SessionKind.NONE.value
    detail: str = ""
    session_id: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "kind": self.kind,
            "detail": self.detail,
            "session_id": self.session_id,
        }


@dataclass
class IsolatedDesktopSession:
    id: str
    task_id: str
    created_at: float
    expires_at: float
    takeover: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "takeover": self.takeover,
            "meta": dict(self.meta),
        }


_LOCK = threading.Lock()
_SESSIONS: dict[str, IsolatedDesktopSession] = {}
_DEFAULT_TTL_SEC = 30 * 60


def clear_isolated_sessions() -> None:
    with _LOCK:
        _SESSIONS.clear()


def issue_isolated_session(
    *,
    task_id: str,
    ttl_sec: float = _DEFAULT_TTL_SEC,
    meta: Optional[dict[str, Any]] = None,
) -> IsolatedDesktopSession:
    """Mint a disposable isolated-session grant for one task."""
    tid = (task_id or "").strip() or "task"
    now = time.time()
    sess = IsolatedDesktopSession(
        id=str(uuid.uuid4()),
        task_id=tid,
        created_at=now,
        expires_at=now + max(1.0, float(ttl_sec or _DEFAULT_TTL_SEC)),
        meta=dict(meta or {}),
    )
    with _LOCK:
        _SESSIONS[sess.id] = sess
    return sess


def human_takeover(session_id: str) -> DesktopSessionDecision:
    """User reclaim: freeze agent input on the isolated session."""
    sid = (session_id or "").strip()
    with _LOCK:
        sess = _SESSIONS.get(sid)
        if not sess:
            return DesktopSessionDecision(False, "unknown_session", detail=sid)
        sess.takeover = True
        return DesktopSessionDecision(
            False,
            "human_takeover",
            kind=SessionKind.ISOLATED.value,
            detail="Human takeover active; agent desktop input halted",
            session_id=sid,
        )


def _lookup(session_id: str) -> Optional[IsolatedDesktopSession]:
    sid = (session_id or "").strip()
    if not sid:
        return None
    with _LOCK:
        return _SESSIONS.get(sid)


def authorize_desktop_control(
    *,
    trigger: str,
    armed: bool = False,
    isolated_session_id: str = "",
    now: Optional[float] = None,
) -> DesktopSessionDecision:
    """Authorize desktop input for the given trigger.

    - interactive + Armed → user_armed (current product path; not S3 Go isolation)
    - scheduled / system / delegated → require non-expired isolated session, no takeover
    - missing isolated session on unattended → blocked (V4-CM-04)
    """
    trig = (trigger or "").strip().lower() or DesktopTrigger.INTERACTIVE.value
    clock = time.time() if now is None else float(now)

    if trig in {
        DesktopTrigger.SCHEDULED.value,
        DesktopTrigger.SYSTEM.value,
        DesktopTrigger.DELEGATED.value,
    }:
        sess = _lookup(isolated_session_id)
        if sess is None:
            return DesktopSessionDecision(
                False,
                "isolated_session_required",
                kind=SessionKind.NONE.value,
                detail=(
                    "Scheduled/unattended desktop requires an authorized isolated session "
                    "(ADR-12). Armed user desktop is not a substitute."
                ),
            )
        if sess.takeover:
            return DesktopSessionDecision(
                False,
                "human_takeover",
                kind=SessionKind.ISOLATED.value,
                session_id=sess.id,
                detail="Human takeover active",
            )
        if clock > float(sess.expires_at):
            return DesktopSessionDecision(
                False,
                "isolated_session_expired",
                kind=SessionKind.ISOLATED.value,
                session_id=sess.id,
            )
        return DesktopSessionDecision(
            True,
            "isolated_ok",
            kind=SessionKind.ISOLATED.value,
            session_id=sess.id,
        )

    # Interactive path: Armed user desktop (honest: not isolated Go).
    if armed:
        return DesktopSessionDecision(
            True,
            "user_armed_ok",
            kind=SessionKind.USER_ARMED.value,
            detail="Interactive Armed path; does not satisfy isolated-session Go",
        )
    return DesktopSessionDecision(
        False,
        "not_armed",
        kind=SessionKind.NONE.value,
        detail="Screen control is not armed",
    )
