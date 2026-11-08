"""Interactive host-shell session: missing, open, or closed.

Busy (a command in flight) is a client latch on top of `open`. It is not a
second stored phase, because a poll can still report the process as alive.
"""
from __future__ import annotations

from enum import StrEnum


class ShellSessionPhase(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    MISSING = "missing"


def classify_shell_session(*, present: bool, alive: bool | None = None) -> ShellSessionPhase:
    if not present:
        return ShellSessionPhase.MISSING
    if alive is False:
        return ShellSessionPhase.CLOSED
    return ShellSessionPhase.OPEN
