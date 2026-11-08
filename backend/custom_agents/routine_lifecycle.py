"""Custom-agent routine schedule fire status + enable machine."""
from __future__ import annotations

from enum import StrEnum
from typing import Any

from agents.lifecycles._base import parse_state, transition
from agents.lifecycles.schedule import ScheduleFireStatus, set_fire_status


class RoutineEnable(StrEnum):
    ENABLED = "enabled"
    DISABLED = "disabled"


class RoutineKind(StrEnum):
    DAILY = "daily"
    INTERVAL = "interval"
    ONCE = "once"


_ENABLE_TRANSITIONS: dict[RoutineEnable, frozenset[RoutineEnable]] = {
    RoutineEnable.ENABLED: frozenset({RoutineEnable.DISABLED}),
    RoutineEnable.DISABLED: frozenset({RoutineEnable.ENABLED}),
}


def parse_routine_enable(raw: object, *, enabled: bool | None = None) -> RoutineEnable:
    if enabled is True:
        return RoutineEnable.ENABLED
    if enabled is False:
        return RoutineEnable.DISABLED
    text = str(raw or "").strip().lower()
    if text in ("1", "true", "yes", "on", "enabled"):
        return RoutineEnable.ENABLED
    return RoutineEnable.DISABLED


def set_routine_enable(current: object, *, enabled: bool) -> RoutineEnable:
    cur = parse_routine_enable(current)
    nxt = RoutineEnable.ENABLED if enabled else RoutineEnable.DISABLED
    return transition(cur, nxt, _ENABLE_TRANSITIONS, strict=False)


def parse_routine_kind(raw: object, *, default: RoutineKind = RoutineKind.DAILY) -> RoutineKind:
    text = str(raw or "").strip().lower()
    if text not in {k.value for k in RoutineKind}:
        return default
    return RoutineKind(text)


def set_routine_fire_status(current: object, next_status: object) -> ScheduleFireStatus:
    return set_fire_status(current or ScheduleFireStatus.OK, next_status)


def apply_routine_outcome(routine: dict[str, Any], status: object) -> dict[str, Any]:
    """Write last_status and disable once-routines after a fire."""
    fired = set_routine_fire_status(routine.get("last_status"), status)
    routine["last_status"] = fired.value
    kind = parse_routine_kind((routine.get("schedule") or {}).get("kind"))
    if kind == RoutineKind.ONCE and fired in {
        ScheduleFireStatus.OK,
        ScheduleFireStatus.ERROR,
    }:
        routine["enabled"] = set_routine_enable(routine.get("enabled"), enabled=False) == RoutineEnable.ENABLED
        if not routine["enabled"]:
            routine["next_run_at"] = ""
    return routine
