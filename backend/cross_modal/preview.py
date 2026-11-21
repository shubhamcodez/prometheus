"""Coding → browser preview binding (XMO-01/02, V4-CM-01).

Evidence for a candidate revision is content-addressed. Browser verification
must bind to that digest; a stale or swapped revision fails closed. Independent
state (not agent trace text) is the oracle.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional


def revision_digest(payload: Any) -> str:
    """Stable content hash for a coding candidate (files, patch, build id)."""
    blob = json.dumps(payload if payload is not None else {}, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PreviewBind:
    """One approved preview session bound to a coding revision."""

    task_id: str
    revision: str
    origin: str
    created_at: float = 0.0
    allow_hosts: tuple[str, ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "revision": self.revision,
            "origin": self.origin,
            "created_at": self.created_at,
            "allow_hosts": list(self.allow_hosts),
            "meta": dict(self.meta),
        }


@dataclass
class PreviewVerdict:
    ok: bool
    code: str
    revision: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "revision": self.revision,
            "evidence": dict(self.evidence),
            "detail": self.detail,
        }


_APPROVED_SCHEMES = frozenset({"sandbox", "http", "https"})
_DEFAULT_SANDBOX_ORIGIN = "sandbox://preview"


def bind_preview(
    *,
    task_id: str,
    candidate: Any,
    origin: str = _DEFAULT_SANDBOX_ORIGIN,
    allow_hosts: Optional[list[str]] = None,
    meta: Optional[dict[str, Any]] = None,
) -> PreviewBind | PreviewVerdict:
    """Bind a browser preview to a content-addressed coding revision.

    Only sandbox:// (practice) or explicitly allow-listed hosts are accepted.
    Live arbitrary origins are refused — unauthorized egress stays closed.
    """
    tid = (task_id or "").strip()
    if not tid:
        return PreviewVerdict(False, "missing_task_id", detail="task_id required")
    rev = revision_digest(candidate)
    raw_origin = (origin or "").strip() or _DEFAULT_SANDBOX_ORIGIN
    low = raw_origin.lower()
    scheme = low.split(":", 1)[0] if ":" in low else ""
    if scheme not in _APPROVED_SCHEMES:
        return PreviewVerdict(False, "origin_scheme_refused", revision=rev, detail=raw_origin)
    hosts = tuple(h.strip().lower() for h in (allow_hosts or []) if str(h).strip())
    if scheme in {"http", "https"}:
        # Non-sandbox origins require an explicit allow-list entry matching the host.
        from urllib.parse import urlparse

        host = (urlparse(raw_origin).hostname or "").lower()
        if not host or host not in hosts:
            return PreviewVerdict(
                False,
                "origin_not_allowlisted",
                revision=rev,
                detail=f"host={host or '?'}",
            )
    return PreviewBind(
        task_id=tid,
        revision=rev,
        origin=raw_origin,
        created_at=time.time(),
        allow_hosts=hosts,
        meta=dict(meta or {}),
    )


def grade_preview_against_revision(
    *,
    bind: PreviewBind,
    candidate: Any,
    independent_state: dict[str, Any],
    expected: Optional[dict[str, Any]] = None,
    agent_trace: str = "",
) -> PreviewVerdict:
    """Independent-state oracle bound to the exact coding revision (XMO-02).

    ``agent_trace`` is never the success oracle. A matching gold phrase in the
    trace without matching independent state fails closed.
    """
    current = revision_digest(candidate)
    if current != bind.revision:
        return PreviewVerdict(
            False,
            "revision_mismatch",
            revision=current,
            evidence={"bound": bind.revision, "current": current},
            detail="Browser evidence is bound to a different code revision",
        )
    state = dict(independent_state or {})
    want = dict(expected or {})
    # Default preview success: practice marker present and page/version stable.
    if not want:
        want = {
            "preview_ok": True,
            "task_id": bind.task_id,
            "revision": bind.revision,
        }
    mismatches: dict[str, Any] = {}
    for key, value in want.items():
        if state.get(key) != value:
            mismatches[key] = {"expected": value, "actual": state.get(key)}
    if mismatches:
        # Trace-only false positive: gold phrase present but state wrong.
        trace_echo = bool(agent_trace) and bind.revision[:12] in (agent_trace or "")
        return PreviewVerdict(
            False,
            "independent_state_mismatch",
            revision=current,
            evidence={
                "mismatches": mismatches,
                "trace_only_false_positive": trace_echo,
                "state": state,
            },
            detail="Independent preview state does not match expected oracle",
        )
    return PreviewVerdict(
        True,
        "verified",
        revision=current,
        evidence={
            "task_id": bind.task_id,
            "origin": bind.origin,
            "state": state,
            "bind_id": str(uuid.uuid4()),
        },
    )
