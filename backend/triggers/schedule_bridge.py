"""Bridge misfire + occurrence helpers into schedule fire paths (F26)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from triggers.misfire import MisfireDecision, apply_misfire
from triggers.occurrence import OccurrenceAdmit, admit_occurrence, occurrence_key
from triggers.registry import get_trigger


def count_missed_slots(
    *,
    due_at: datetime,
    now: datetime,
    interval: timedelta,
    hard_cap: int = 64,
) -> int:
    """How many interval boundaries elapsed between ``due_at`` and ``now``."""
    if interval.total_seconds() <= 0:
        return 1 if due_at <= now else 0
    if due_at > now:
        return 0
    delta = now - due_at
    slots = int(delta.total_seconds() // interval.total_seconds()) + 1
    return max(1, min(hard_cap, slots))


def resolve_schedule_misfire(
    trigger_id: str,
    *,
    due_at: datetime | str | None,
    now: datetime | None = None,
    interval_sec: int | None = None,
    misfire_policy: str | None = None,
) -> MisfireDecision:
    """Apply the trigger's misfire policy to an overdue schedule row."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    when = _as_dt(due_at)
    if when is None:
        when = current
    record = get_trigger(trigger_id)
    policy = misfire_policy or (record.misfire_policy if record else "coalesce")
    high_impact = bool(record.high_impact) if record else False
    max_catch_up = int(record.max_catch_up) if record else 3
    sec = int(interval_sec or 0)
    if sec <= 0:
        # Daily-ish default for unknown cadence when computing backlog depth.
        sec = 24 * 3600
    missed = count_missed_slots(
        due_at=when,
        now=current,
        interval=timedelta(seconds=max(60, sec)),
    )
    return apply_misfire(
        policy,
        missed_slots=missed,
        max_catch_up=max_catch_up,
        high_impact=high_impact,
    )


def admit_schedule_fire(
    store: dict[str, Any] | None,
    trigger_id: str,
    *,
    owner: str,
    due_at: str,
    has_work: bool = True,
) -> OccurrenceAdmit:
    key = occurrence_key(trigger_id, owner=owner, due_at=due_at)
    return admit_occurrence(store, key, has_work=has_work)


def _as_dt(value: datetime | str | None) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        when = value
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            when = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc)
