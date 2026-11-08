"""Browser-use loop phase machine."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class BrowserPhase(StrEnum):
    OBSERVE = "observe"
    ACT = "act"
    DONE = "done"
    ERROR = "error"
    BLOCKED = "blocked"


_TRANSITIONS: dict[BrowserPhase, frozenset[BrowserPhase]] = {
    BrowserPhase.OBSERVE: frozenset(
        {BrowserPhase.ACT, BrowserPhase.DONE, BrowserPhase.ERROR, BrowserPhase.BLOCKED}
    ),
    BrowserPhase.ACT: frozenset(
        {BrowserPhase.OBSERVE, BrowserPhase.DONE, BrowserPhase.ERROR, BrowserPhase.BLOCKED}
    ),
    BrowserPhase.DONE: frozenset(),
    BrowserPhase.ERROR: frozenset({BrowserPhase.OBSERVE}),
    BrowserPhase.BLOCKED: frozenset({BrowserPhase.OBSERVE, BrowserPhase.ACT}),
}


def parse_browser_phase(
    raw: object, *, default: BrowserPhase = BrowserPhase.OBSERVE
) -> BrowserPhase:
    return parse_state(BrowserPhase, raw, default=default)


def set_browser_phase(
    current: object,
    next_phase: object,
    *,
    strict: bool = False,
) -> BrowserPhase:
    cur = parse_browser_phase(current)
    nxt = parse_browser_phase(next_phase, default=cur)
    return transition(cur, nxt, _TRANSITIONS, strict=strict)
