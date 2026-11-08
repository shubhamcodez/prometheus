"""SSE / stream timeline phase machine for chat turns."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class StreamPhase(StrEnum):
    CONTEXT = "context"
    SUPERVISOR = "supervisor"
    SUPERVISOR_DONE = "supervisor_done"
    AGENT_START = "agent_start"
    STREAM = "stream"
    FEEDBACK_ASSESS = "feedback_assess"
    PLAN = "plan"
    RUN = "run"
    DONE = "done"


_TRANSITIONS: dict[StreamPhase, frozenset[StreamPhase]] = {
    StreamPhase.CONTEXT: frozenset(StreamPhase),
    StreamPhase.SUPERVISOR: frozenset(StreamPhase),
    StreamPhase.SUPERVISOR_DONE: frozenset(StreamPhase),
    StreamPhase.AGENT_START: frozenset(StreamPhase),
    StreamPhase.STREAM: frozenset(StreamPhase),
    StreamPhase.FEEDBACK_ASSESS: frozenset(StreamPhase),
    StreamPhase.PLAN: frozenset(StreamPhase),
    StreamPhase.RUN: frozenset(StreamPhase),
    StreamPhase.DONE: frozenset(),
}


def parse_stream_phase(
    raw: object, *, default: StreamPhase = StreamPhase.CONTEXT
) -> StreamPhase:
    return parse_state(StreamPhase, raw, default=default)


def set_stream_phase(
    current: object,
    next_phase: object,
    *,
    strict: bool = False,
) -> StreamPhase:
    cur = parse_stream_phase(current)
    nxt = parse_stream_phase(next_phase, default=cur)
    return transition(cur, nxt, _TRANSITIONS, strict=strict)
