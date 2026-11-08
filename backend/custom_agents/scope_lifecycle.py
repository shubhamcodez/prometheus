"""Custom-agent scope clarification machine (outcome → boundary → cadence → ready)."""
from __future__ import annotations

from enum import StrEnum
from typing import Any, Optional

from agents.lifecycles._base import IllegalTransition, parse_state, transition


class ScopePhase(StrEnum):
    NEED_OUTCOME = "need_outcome"
    NEED_BOUNDARY = "need_boundary"
    NEED_CADENCE = "need_cadence"
    READY = "ready"


_QUESTIONS = {
    ScopePhase.NEED_OUTCOME: ("outcome", "What should I produce when this job is done?"),
    ScopePhase.NEED_BOUNDARY: ("boundary", "What should I never do without asking you first?"),
    ScopePhase.NEED_CADENCE: (
        "cadence",
        "Should any of this happen on a schedule, or only when you ask?",
    ),
}

_TRANSITIONS: dict[ScopePhase, frozenset[ScopePhase]] = {
    ScopePhase.NEED_OUTCOME: frozenset({ScopePhase.NEED_BOUNDARY, ScopePhase.READY}),
    ScopePhase.NEED_BOUNDARY: frozenset({ScopePhase.NEED_CADENCE, ScopePhase.READY}),
    ScopePhase.NEED_CADENCE: frozenset({ScopePhase.READY}),
    ScopePhase.READY: frozenset(),
}


def scope_key(phase: ScopePhase) -> str:
    row = _QUESTIONS.get(phase)
    return row[0] if row else ""


def scope_question(phase: ScopePhase) -> str:
    row = _QUESTIONS.get(phase)
    return row[1] if row else ""


def phase_from_scope(scope: dict | None, *, ready: bool = False) -> ScopePhase:
    if ready:
        return ScopePhase.READY
    data = dict(scope or {})
    if not str(data.get("outcome") or "").strip():
        return ScopePhase.NEED_OUTCOME
    if not str(data.get("boundary") or "").strip():
        return ScopePhase.NEED_BOUNDARY
    if not str(data.get("cadence") or "").strip():
        return ScopePhase.NEED_CADENCE
    return ScopePhase.READY


def parse_scope_phase(raw: object, *, default: ScopePhase = ScopePhase.NEED_OUTCOME) -> ScopePhase:
    return parse_state(ScopePhase, raw, default=default)


def advance_scope(
    current: object,
    *,
    skip_to_ready: bool = False,
    filled_key: str = "",
    scope: Optional[dict[str, Any]] = None,
) -> ScopePhase:
    cur = parse_scope_phase(current) if not isinstance(current, ScopePhase) else current
    if isinstance(current, dict) or scope is not None:
        cur = phase_from_scope(scope if scope is not None else current)  # type: ignore[arg-type]
    if skip_to_ready:
        return transition(cur, ScopePhase.READY, _TRANSITIONS, strict=False)
    if filled_key:
        # Recompute from the (already updated) scope when provided.
        if scope is not None:
            return phase_from_scope(scope)
        order = (
            ScopePhase.NEED_OUTCOME,
            ScopePhase.NEED_BOUNDARY,
            ScopePhase.NEED_CADENCE,
            ScopePhase.READY,
        )
        try:
            idx = order.index(cur)
        except ValueError:
            return cur
        nxt = order[min(idx + 1, len(order) - 1)]
        return transition(cur, nxt, _TRANSITIONS, strict=False)
    return cur


def mark_ready(current: object) -> ScopePhase:
    cur = current if isinstance(current, ScopePhase) else parse_scope_phase(current)
    try:
        return transition(cur, ScopePhase.READY, _TRANSITIONS, strict=True)
    except IllegalTransition:
        return ScopePhase.READY
