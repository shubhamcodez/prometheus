"""Product-asks issue queue + A2A task status machines."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class IssueQueueStatus(StrEnum):
    QUEUED = "queued"
    STARTED = "started"
    DONE = "done"


class A2aTaskState(StrEnum):
    SUBMITTED = "submitted"
    COMPLETED = "completed"


_ISSUE_TRANSITIONS: dict[IssueQueueStatus, frozenset[IssueQueueStatus]] = {
    IssueQueueStatus.QUEUED: frozenset({IssueQueueStatus.STARTED, IssueQueueStatus.DONE}),
    IssueQueueStatus.STARTED: frozenset({IssueQueueStatus.DONE, IssueQueueStatus.QUEUED}),
    IssueQueueStatus.DONE: frozenset(),
}

_A2A_TRANSITIONS: dict[A2aTaskState, frozenset[A2aTaskState]] = {
    A2aTaskState.SUBMITTED: frozenset({A2aTaskState.COMPLETED}),
    A2aTaskState.COMPLETED: frozenset(),
}


def parse_issue_status(
    raw: object, *, default: IssueQueueStatus = IssueQueueStatus.QUEUED
) -> IssueQueueStatus:
    return parse_state(IssueQueueStatus, raw, default=default)


def set_issue_status(
    current: object,
    next_status: object,
    *,
    strict: bool = False,
) -> IssueQueueStatus:
    cur = parse_issue_status(current)
    nxt = parse_issue_status(next_status, default=cur)
    return transition(cur, nxt, _ISSUE_TRANSITIONS, strict=strict)


def parse_a2a_state(
    raw: object, *, default: A2aTaskState = A2aTaskState.SUBMITTED
) -> A2aTaskState:
    return parse_state(A2aTaskState, raw, default=default)


def set_a2a_state(
    current: object,
    next_state: object,
    *,
    strict: bool = False,
) -> A2aTaskState:
    cur = parse_a2a_state(current)
    nxt = parse_a2a_state(next_state, default=cur)
    return transition(cur, nxt, _A2A_TRANSITIONS, strict=strict)
