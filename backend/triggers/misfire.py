"""Misfire policies for scheduled / external wakes (ADR-07, F26).

Policies:
- skip: drop all missed slots; advance to the next future occurrence
- coalesce: collapse missed slots into a single catch-up fire
- catch_up: fire up to ``max_catch_up`` missed slots, then skip the rest

High-impact external sends never use unbounded catch_up.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class MisfirePolicy(StrEnum):
    SKIP = "skip"
    COALESCE = "coalesce"
    CATCH_UP = "catch_up"
    N_A = "n_a"  # interactive / one-shot wakes with no recurrence


DEFAULT_MAX_CATCH_UP = 3
# External-effect families never replay a week's backlog.
HIGH_IMPACT_MAX_CATCH_UP = 1


@dataclass(frozen=True)
class MisfireDecision:
    policy: MisfirePolicy
    missed_slots: int
    fire_count: int
    skipped_slots: int
    notify: bool
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "policy": self.policy.value,
            "missed_slots": self.missed_slots,
            "fire_count": self.fire_count,
            "skipped_slots": self.skipped_slots,
            "notify": self.notify,
            "reason": self.reason,
        }


def parse_misfire_policy(raw: object, *, default: MisfirePolicy = MisfirePolicy.COALESCE) -> MisfirePolicy:
    text = str(raw or "").strip().lower().replace("-", "_")
    if not text or text in {"define", "none", "null"}:
        return default
    try:
        return MisfirePolicy(text)
    except ValueError:
        return default


def apply_misfire(
    policy: object,
    *,
    missed_slots: int,
    max_catch_up: int | None = None,
    high_impact: bool = False,
) -> MisfireDecision:
    """Decide how many of ``missed_slots`` overdue occurrences to fire."""
    pol = parse_misfire_policy(policy)
    missed = max(0, int(missed_slots or 0))
    if pol is MisfirePolicy.N_A or missed <= 0:
        return MisfireDecision(
            policy=pol,
            missed_slots=missed,
            fire_count=1 if missed == 0 else 0,
            skipped_slots=0,
            notify=False,
            reason="no_misfire" if missed <= 0 else "n_a",
        )

    cap = DEFAULT_MAX_CATCH_UP if max_catch_up is None else max(0, int(max_catch_up))
    if high_impact:
        cap = min(cap, HIGH_IMPACT_MAX_CATCH_UP)

    if pol is MisfirePolicy.SKIP:
        return MisfireDecision(
            policy=pol,
            missed_slots=missed,
            fire_count=0,
            skipped_slots=missed,
            notify=missed > 0,
            reason="skip_all_missed",
        )

    if pol is MisfirePolicy.COALESCE:
        return MisfireDecision(
            policy=pol,
            missed_slots=missed,
            fire_count=1 if missed >= 1 else 0,
            skipped_slots=max(0, missed - 1),
            notify=missed > 1,
            reason="coalesce_to_one",
        )

    # catch_up
    fire = min(missed, cap)
    skipped = max(0, missed - fire)
    return MisfireDecision(
        policy=pol,
        missed_slots=missed,
        fire_count=fire,
        skipped_slots=skipped,
        notify=skipped > 0 or fire > 1,
        reason="bounded_catch_up" if skipped else "catch_up_all",
    )
