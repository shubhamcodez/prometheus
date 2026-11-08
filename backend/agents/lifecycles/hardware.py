"""Hardware probe status machine."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class HardwareProbeStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    ERROR = "error"


_TRANSITIONS: dict[HardwareProbeStatus, frozenset[HardwareProbeStatus]] = {
    HardwareProbeStatus.PENDING: frozenset(
        {HardwareProbeStatus.READY, HardwareProbeStatus.ERROR}
    ),
    HardwareProbeStatus.READY: frozenset(
        {HardwareProbeStatus.PENDING, HardwareProbeStatus.ERROR}
    ),
    HardwareProbeStatus.ERROR: frozenset(
        {HardwareProbeStatus.PENDING, HardwareProbeStatus.READY}
    ),
}


def parse_probe_status(
    raw: object, *, default: HardwareProbeStatus = HardwareProbeStatus.PENDING
) -> HardwareProbeStatus:
    return parse_state(HardwareProbeStatus, raw, default=default)


def set_probe_status(
    current: object,
    next_status: object,
    *,
    strict: bool = False,
) -> HardwareProbeStatus:
    cur = parse_probe_status(current)
    nxt = parse_probe_status(next_status, default=cur)
    return transition(cur, nxt, _TRANSITIONS, strict=strict)
