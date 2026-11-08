"""SWE coding-loop progress machine."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class SwePhase(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"
    FINISHED = "finished"
    CANCELLED = "cancelled"
    FAILED = "failed"


class SweWriteMode(StrEnum):
    NORMAL = "normal"
    ARCHITECT = "architect"
    REPORT_ONLY = "report_only"
    NO_WRITES = "no_writes"


class SweTodoStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    DONE = "done"


_PHASE_TRANSITIONS: dict[SwePhase, frozenset[SwePhase]] = {
    SwePhase.RUNNING: frozenset(
        {SwePhase.PAUSED, SwePhase.FINISHED, SwePhase.CANCELLED, SwePhase.FAILED}
    ),
    SwePhase.PAUSED: frozenset({SwePhase.RUNNING, SwePhase.CANCELLED, SwePhase.FAILED}),
    SwePhase.FINISHED: frozenset(),
    SwePhase.CANCELLED: frozenset(),
    SwePhase.FAILED: frozenset({SwePhase.RUNNING}),
}


def parse_swe_phase(raw: object, *, default: SwePhase = SwePhase.RUNNING) -> SwePhase:
    return parse_state(SwePhase, raw, default=default)


def set_swe_phase(current: object, next_phase: object, *, strict: bool = False) -> SwePhase:
    cur = parse_swe_phase(current)
    nxt = parse_swe_phase(next_phase, default=cur)
    return transition(cur, nxt, _PHASE_TRANSITIONS, strict=strict)


def classify_swe_write_mode(
    *,
    architect: bool = False,
    report_only: bool = False,
    apply_writes: bool = True,
) -> SweWriteMode:
    if architect:
        return SweWriteMode.ARCHITECT
    if report_only:
        return SweWriteMode.REPORT_ONLY
    if not apply_writes:
        return SweWriteMode.NO_WRITES
    return SweWriteMode.NORMAL


_TODO_TRANSITIONS: dict[SweTodoStatus, frozenset[SweTodoStatus]] = {
    SweTodoStatus.PENDING: frozenset({SweTodoStatus.ACTIVE, SweTodoStatus.DONE}),
    SweTodoStatus.ACTIVE: frozenset({SweTodoStatus.PENDING, SweTodoStatus.DONE}),
    SweTodoStatus.DONE: frozenset({SweTodoStatus.PENDING, SweTodoStatus.ACTIVE}),
}


def parse_swe_todo_status(
    raw: object, *, default: SweTodoStatus = SweTodoStatus.PENDING
) -> SweTodoStatus:
    return parse_state(SweTodoStatus, raw, default=default)


def set_swe_todo_status(
    current: object,
    next_status: object,
    *,
    strict: bool = False,
) -> SweTodoStatus:
    cur = parse_swe_todo_status(current)
    nxt = parse_swe_todo_status(next_status, default=cur)
    return transition(cur, nxt, _TODO_TRANSITIONS, strict=strict)


def normalize_swe_todo_item(item: dict, *, previous: object = None) -> dict:
    """Return a shallow copy with a named todo status (via the transition API)."""
    row = dict(item or {})
    cur = previous if previous is not None else SweTodoStatus.PENDING
    row["status"] = set_swe_todo_status(cur, row.get("status"), strict=False).value
    return row
