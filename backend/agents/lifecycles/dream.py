"""Nightly dreaming job phase + run-mode classification."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class DreamJobPhase(StrEnum):
    IDLE = "idle"
    RUNNING = "running"


class DreamRunMode(StrEnum):
    NOOP = "noop"
    LLM = "llm"
    HEURISTIC = "heuristic"


_JOB_TRANSITIONS: dict[DreamJobPhase, frozenset[DreamJobPhase]] = {
    DreamJobPhase.IDLE: frozenset({DreamJobPhase.RUNNING}),
    DreamJobPhase.RUNNING: frozenset({DreamJobPhase.IDLE}),
}


def parse_dream_job(raw: object, *, default: DreamJobPhase = DreamJobPhase.IDLE) -> DreamJobPhase:
    if raw is True:
        return DreamJobPhase.RUNNING
    if raw is False:
        return DreamJobPhase.IDLE
    return parse_state(DreamJobPhase, raw, default=default)


def set_dream_job(
    current: object,
    next_phase: object,
    *,
    strict: bool = False,
) -> DreamJobPhase:
    cur = parse_dream_job(current)
    if isinstance(next_phase, bool):
        nxt = DreamJobPhase.RUNNING if next_phase else DreamJobPhase.IDLE
    else:
        nxt = parse_dream_job(next_phase, default=cur)
    return transition(cur, nxt, _JOB_TRANSITIONS, strict=strict)


def parse_dream_mode(
    raw: object, *, default: DreamRunMode = DreamRunMode.NOOP
) -> DreamRunMode:
    return parse_state(DreamRunMode, raw, default=default)


def classify_dream_mode(*, llm: bool = False, heuristic: bool = False) -> DreamRunMode:
    if llm:
        return DreamRunMode.LLM
    if heuristic:
        return DreamRunMode.HEURISTIC
    return DreamRunMode.NOOP
