"""One browser sandbox: created, open, or closed.

Closed is terminal. A second close is a no-op at the call site, not a new phase.
"""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class BrowserSandboxPhase(StrEnum):
    CREATED = "created"
    OPEN = "open"
    CLOSED = "closed"


_TRANSITIONS: dict[BrowserSandboxPhase, frozenset[BrowserSandboxPhase]] = {
    BrowserSandboxPhase.CREATED: frozenset(
        {BrowserSandboxPhase.OPEN, BrowserSandboxPhase.CLOSED}
    ),
    BrowserSandboxPhase.OPEN: frozenset({BrowserSandboxPhase.CLOSED}),
    BrowserSandboxPhase.CLOSED: frozenset(),
}


def parse_browser_sandbox_phase(
    raw: object, *, default: BrowserSandboxPhase = BrowserSandboxPhase.CREATED
) -> BrowserSandboxPhase:
    return parse_state(BrowserSandboxPhase, raw, default=default)


def set_browser_sandbox_phase(
    current: object,
    next_phase: object,
    *,
    strict: bool = True,
) -> BrowserSandboxPhase:
    cur = parse_browser_sandbox_phase(current)
    nxt = parse_browser_sandbox_phase(next_phase, default=cur)
    return transition(cur, nxt, _TRANSITIONS, strict=strict)
