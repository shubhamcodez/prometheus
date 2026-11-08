"""Office-file check outcome for render / formula recalc."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class OfficeCheckOutcome(StrEnum):
    SKIPPED = "skipped"
    PASSED = "passed"
    FAILED = "failed"


_TRANSITIONS: dict[OfficeCheckOutcome, frozenset[OfficeCheckOutcome]] = {
    OfficeCheckOutcome.SKIPPED: frozenset(
        {OfficeCheckOutcome.PASSED, OfficeCheckOutcome.FAILED, OfficeCheckOutcome.SKIPPED}
    ),
    OfficeCheckOutcome.PASSED: frozenset({OfficeCheckOutcome.FAILED, OfficeCheckOutcome.SKIPPED}),
    OfficeCheckOutcome.FAILED: frozenset({OfficeCheckOutcome.PASSED, OfficeCheckOutcome.SKIPPED}),
}


def parse_office_check(
    raw: object, *, default: OfficeCheckOutcome = OfficeCheckOutcome.SKIPPED
) -> OfficeCheckOutcome:
    return parse_state(OfficeCheckOutcome, raw, default=default)


def set_office_check(
    current: object,
    next_outcome: object,
    *,
    strict: bool = False,
) -> OfficeCheckOutcome:
    cur = parse_office_check(current)
    nxt = parse_office_check(next_outcome, default=cur)
    return transition(cur, nxt, _TRANSITIONS, strict=strict)
