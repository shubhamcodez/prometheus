"""CLI launch pin machine: unset ↔ pinned agent id."""
from __future__ import annotations

from enum import StrEnum
from typing import Optional

from agents.lifecycles._base import transition


class LaunchPin(StrEnum):
    UNSET = "unset"
    PINNED = "pinned"


_TRANSITIONS: dict[LaunchPin, frozenset[LaunchPin]] = {
    LaunchPin.UNSET: frozenset({LaunchPin.PINNED}),
    LaunchPin.PINNED: frozenset({LaunchPin.UNSET, LaunchPin.PINNED}),
}


def parse_launch_pin(agent_id: Optional[str]) -> LaunchPin:
    return LaunchPin.PINNED if str(agent_id or "").strip() else LaunchPin.UNSET


def set_launch_pin(current_id: Optional[str], next_id: Optional[str]) -> tuple[LaunchPin, str]:
    """Return (phase, agent_id). Empty next_id clears the pin."""
    cur = parse_launch_pin(current_id)
    want = str(next_id or "").strip()
    nxt = LaunchPin.PINNED if want else LaunchPin.UNSET
    phase = transition(cur, nxt, _TRANSITIONS, strict=False)
    return phase, (want if phase == LaunchPin.PINNED else "")
