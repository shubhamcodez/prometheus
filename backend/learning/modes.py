"""Assistance preferences: Do / Collaborate / Coach (Master Spec §15.1).

Orthogonal to Ask/Agent/Plan security modes. Default is Do (no coaching).
"""
from __future__ import annotations

from enum import Enum
from typing import Optional


class AssistanceMode(str, Enum):
    DO = "do"
    COLLABORATE = "collaborate"
    COACH = "coach"
    PRACTICE = "practice"
    ASSESS = "assess"


_ALIASES = {
    "do": AssistanceMode.DO,
    "execute": AssistanceMode.DO,
    "collaborate": AssistanceMode.COLLABORATE,
    "collab": AssistanceMode.COLLABORATE,
    "coach": AssistanceMode.COACH,
    "tutoring": AssistanceMode.COACH,
    "practice": AssistanceMode.PRACTICE,
    "assess": AssistanceMode.ASSESS,
    "assessment": AssistanceMode.ASSESS,
}


def parse_assistance_mode(raw: Optional[str], *, default: AssistanceMode = AssistanceMode.DO) -> AssistanceMode:
    """Parse a mode string; unknown/empty → default (fail closed to Do)."""
    if raw is None:
        return default
    key = str(raw).strip().lower()
    if not key:
        return default
    return _ALIASES.get(key, default)


def coach_hint_ladder() -> tuple[str, ...]:
    """Ordered Coach escalation (question → hint → explanation → example → solution)."""
    return (
        "question",
        "hint",
        "explanation",
        "example",
        "full_solution",
    )


def next_coach_level(current: Optional[str]) -> str:
    ladder = coach_hint_ladder()
    if not current:
        return ladder[0]
    key = str(current).strip().lower()
    if key not in ladder:
        return ladder[0]
    idx = ladder.index(key)
    if idx + 1 >= len(ladder):
        return ladder[-1]
    return ladder[idx + 1]
