"""In-flight run registry status machine."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETE = "complete"
    CANCELLED = "cancelled"
    ERROR = "error"
    BLOCKED = "blocked"


class ChildRunStatus(StrEnum):
    RUNNING = "running"
    COMPLETE = "complete"
    CANCELLED = "cancelled"
    ERROR = "error"
    BLOCKED = "blocked"
    ACTIVE = "active"  # legacy child rows


_RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.RUNNING: frozenset(
        {
            RunStatus.COMPLETE,
            RunStatus.CANCELLED,
            RunStatus.ERROR,
            RunStatus.BLOCKED,
        }
    ),
    RunStatus.BLOCKED: frozenset(
        {
            RunStatus.RUNNING,
            RunStatus.COMPLETE,
            RunStatus.CANCELLED,
            RunStatus.ERROR,
        }
    ),
    RunStatus.COMPLETE: frozenset(),
    RunStatus.CANCELLED: frozenset(),
    RunStatus.ERROR: frozenset({RunStatus.RUNNING}),
}

_CHILD_TRANSITIONS: dict[ChildRunStatus, frozenset[ChildRunStatus]] = {
    ChildRunStatus.RUNNING: frozenset(
        {
            ChildRunStatus.COMPLETE,
            ChildRunStatus.CANCELLED,
            ChildRunStatus.ERROR,
            ChildRunStatus.BLOCKED,
        }
    ),
    ChildRunStatus.ACTIVE: frozenset(
        {
            ChildRunStatus.COMPLETE,
            ChildRunStatus.CANCELLED,
            ChildRunStatus.ERROR,
            ChildRunStatus.BLOCKED,
            ChildRunStatus.RUNNING,
        }
    ),
    ChildRunStatus.BLOCKED: frozenset(
        {
            ChildRunStatus.RUNNING,
            ChildRunStatus.COMPLETE,
            ChildRunStatus.ERROR,
            ChildRunStatus.CANCELLED,
        }
    ),
    ChildRunStatus.COMPLETE: frozenset(),
    ChildRunStatus.CANCELLED: frozenset(),
    ChildRunStatus.ERROR: frozenset(),
}


def parse_run_status(raw: object, *, default: RunStatus = RunStatus.RUNNING) -> RunStatus:
    return parse_state(RunStatus, raw, default=default)


def start_run_status(current: object | None = None) -> RunStatus:
    """Start or reopen a run. Cancelled/error runs stay terminal until a new id."""
    if current is None:
        return RunStatus.RUNNING
    cur = parse_run_status(current, default=RunStatus.RUNNING)
    if cur in (RunStatus.CANCELLED, RunStatus.ERROR):
        return cur
    return RunStatus.RUNNING


def finish_run_status(current: object, next_status: object = RunStatus.COMPLETE) -> RunStatus:
    cur = parse_run_status(current, default=RunStatus.RUNNING)
    if cur != RunStatus.RUNNING:
        return cur
    nxt = parse_run_status(next_status, default=RunStatus.COMPLETE)
    return transition(cur, nxt, _RUN_TRANSITIONS, strict=False)


def cancel_run_status(current: object) -> RunStatus:
    return finish_run_status(current, RunStatus.CANCELLED)


def parse_child_status(raw: object, *, default: ChildRunStatus = ChildRunStatus.RUNNING) -> ChildRunStatus:
    return parse_state(ChildRunStatus, raw, default=default)


def finish_child_status(current: object, next_status: object = ChildRunStatus.COMPLETE) -> ChildRunStatus:
    cur = parse_child_status(current)
    nxt = parse_child_status(next_status, default=ChildRunStatus.COMPLETE)
    return transition(cur, nxt, _CHILD_TRANSITIONS, strict=False)
