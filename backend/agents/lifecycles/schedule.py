"""Orchestrator schedule fire + standing-check offer machines."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class ScheduleFireStatus(StrEnum):
    OK = "ok"
    ERROR = "error"
    QUIET_HOURS = "quiet_hours"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class OfferPhase(StrEnum):
    NONE = "none"
    OFFERED = "offered"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    EXPIRED = "expired"


_FIRE_TRANSITIONS: dict[ScheduleFireStatus, frozenset[ScheduleFireStatus]] = {
    ScheduleFireStatus.OK: frozenset(ScheduleFireStatus),
    ScheduleFireStatus.ERROR: frozenset(ScheduleFireStatus),
    ScheduleFireStatus.QUIET_HOURS: frozenset(ScheduleFireStatus),
    ScheduleFireStatus.SKIPPED: frozenset(ScheduleFireStatus),
    ScheduleFireStatus.CANCELLED: frozenset(ScheduleFireStatus),
}

_OFFER_TRANSITIONS: dict[OfferPhase, frozenset[OfferPhase]] = {
    OfferPhase.NONE: frozenset({OfferPhase.OFFERED}),
    OfferPhase.OFFERED: frozenset(
        {OfferPhase.ACCEPTED, OfferPhase.DECLINED, OfferPhase.EXPIRED, OfferPhase.NONE}
    ),
    OfferPhase.ACCEPTED: frozenset({OfferPhase.NONE}),
    OfferPhase.DECLINED: frozenset({OfferPhase.NONE}),
    OfferPhase.EXPIRED: frozenset({OfferPhase.NONE, OfferPhase.OFFERED}),
}


def parse_fire_status(
    raw: object, *, default: ScheduleFireStatus = ScheduleFireStatus.OK
) -> ScheduleFireStatus:
    return parse_state(ScheduleFireStatus, raw, default=default)


def set_fire_status(current: object, next_status: object) -> ScheduleFireStatus:
    cur = parse_fire_status(current, default=ScheduleFireStatus.OK)
    nxt = parse_fire_status(next_status, default=cur)
    return transition(cur, nxt, _FIRE_TRANSITIONS, strict=False)


def parse_offer_phase(raw: object, *, default: OfferPhase = OfferPhase.NONE) -> OfferPhase:
    return parse_state(OfferPhase, raw, default=default)


def set_offer_phase(current: object, next_phase: object, *, strict: bool = False) -> OfferPhase:
    cur = parse_offer_phase(current)
    nxt = parse_offer_phase(next_phase, default=cur)
    return transition(cur, nxt, _OFFER_TRANSITIONS, strict=strict)
