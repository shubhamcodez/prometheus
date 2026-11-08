"""Desktop GUI arm + computer-use loop phase machines."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class DesktopArm(StrEnum):
    OFF = "off"
    ARMED = "armed"


class DesktopPhase(StrEnum):
    OBSERVE = "observe"
    PLAN = "plan"
    ACT = "act"
    VERIFY = "verify"
    DONE = "done"
    ERROR = "error"


_ARM_TRANSITIONS: dict[DesktopArm, frozenset[DesktopArm]] = {
    DesktopArm.OFF: frozenset({DesktopArm.ARMED}),
    DesktopArm.ARMED: frozenset({DesktopArm.OFF}),
}

_PHASE_TRANSITIONS: dict[DesktopPhase, frozenset[DesktopPhase]] = {
    DesktopPhase.OBSERVE: frozenset(
        {DesktopPhase.PLAN, DesktopPhase.ACT, DesktopPhase.DONE, DesktopPhase.ERROR}
    ),
    DesktopPhase.PLAN: frozenset(
        {DesktopPhase.ACT, DesktopPhase.OBSERVE, DesktopPhase.DONE, DesktopPhase.ERROR}
    ),
    DesktopPhase.ACT: frozenset(
        {DesktopPhase.VERIFY, DesktopPhase.OBSERVE, DesktopPhase.PLAN, DesktopPhase.DONE, DesktopPhase.ERROR}
    ),
    DesktopPhase.VERIFY: frozenset(
        {DesktopPhase.OBSERVE, DesktopPhase.PLAN, DesktopPhase.ACT, DesktopPhase.DONE, DesktopPhase.ERROR}
    ),
    DesktopPhase.DONE: frozenset({DesktopPhase.OBSERVE, DesktopPhase.PLAN}),
    DesktopPhase.ERROR: frozenset({DesktopPhase.OBSERVE, DesktopPhase.PLAN}),
}


def parse_desktop_arm(raw: object, *, armed: bool | None = None) -> DesktopArm:
    if armed is not None:
        return DesktopArm.ARMED if armed else DesktopArm.OFF
    text = str(raw or "").strip().lower()
    if text in ("1", "true", "yes", "on", "armed"):
        return DesktopArm.ARMED
    if text in ("0", "false", "no", "off", ""):
        return DesktopArm.OFF
    return parse_state(DesktopArm, raw, default=DesktopArm.OFF)


def set_desktop_arm(current: object, *, armed: bool) -> DesktopArm:
    cur = parse_desktop_arm(current)
    nxt = DesktopArm.ARMED if armed else DesktopArm.OFF
    return transition(cur, nxt, _ARM_TRANSITIONS, strict=False)


def parse_desktop_phase(raw: object, *, default: DesktopPhase = DesktopPhase.OBSERVE) -> DesktopPhase:
    text = str(raw or "").strip().lower()
    # Loop uses labels like "plan 1/3" — map those onto PLAN.
    if text.startswith("plan"):
        return DesktopPhase.PLAN
    if text.startswith("act"):
        return DesktopPhase.ACT
    if text.startswith("verify"):
        return DesktopPhase.VERIFY
    if text.startswith("observe"):
        return DesktopPhase.OBSERVE
    if text.startswith("done") or text.startswith("complete"):
        return DesktopPhase.DONE
    if text.startswith("error"):
        return DesktopPhase.ERROR
    return parse_state(DesktopPhase, raw, default=default)


def set_desktop_phase(current: object, next_phase: object, *, strict: bool = False) -> DesktopPhase:
    cur = parse_desktop_phase(current)
    nxt = parse_desktop_phase(next_phase, default=cur)
    return transition(cur, nxt, _PHASE_TRANSITIONS, strict=strict)


def format_desktop_phase(phase: object, *, detail: str = "") -> str:
    base = str(parse_desktop_phase(phase))
    extra = (detail or "").strip()
    return f"{base} {extra}".strip() if extra else base
