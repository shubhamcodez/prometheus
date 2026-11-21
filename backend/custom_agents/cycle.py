"""Always-on cycle for one custom agent.

The schedule only enqueues work. The inbox is what a later wake retries, so a
timer is consumed before the run starts. One agent has one fresh claim at a
time. A reply is delivered once, or held back when there is nothing to report.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from agents.lifecycles.schedule import ScheduleFireStatus
from custom_agents.routine_lifecycle import (
    RoutineKind,
    apply_routine_outcome,
    parse_routine_kind,
)

GATED_TOOLS = frozenset({"desktop", "browser", "send", "delete", "mcp"})
IDENTICAL_LIMIT = 3
ATTEMPT_LIMIT = 5
CLAIM_LEASE = timedelta(minutes=10)
_QUIET_REPLIES = frozenset(
    {
        "",
        "no response",
        "no response.",
        "nothing to report",
        "nothing to report.",
        "nothing new",
        "nothing new.",
    }
)
_PROTECTED = ("approval_boundary", "brief", "tools", "memory")


def scheduled_tools(tools: list) -> list[str]:
    """Tools a wake may use. Write specialists stay off (F06 unattended ceiling)."""
    from custom_agents.context import apply_unattended_tool_ceiling

    return apply_unattended_tool_ceiling(list(tools or []))


def should_deliver(reply: str) -> bool:
    return (reply or "").strip().lower() not in _QUIET_REPLIES


def work_prompt(agent: dict, routine: dict) -> str:
    prompt = str(routine.get("prompt") or "").strip()
    skill_body = _skill_body(agent, routine.get("skill_id") or "")
    if skill_body:
        prompt = f"{prompt}\n\nFollow this skill:\n{skill_body}" if prompt else f"Follow this skill:\n{skill_body}"
    elif not prompt and _has_open(agent):
        prompt = "Continue the open items in standing memory."
    bookmark = str(routine.get("bookmark") or "").strip()
    if prompt and bookmark:
        prompt += (
            f"\n\nCover only what is new since {bookmark}. "
            "Do not repeat an item already reported."
        )
    return prompt


def mark_quiet(routine: dict, end: datetime | None) -> None:
    apply_routine_outcome(routine, ScheduleFireStatus.QUIET_HOURS)
    if end is None:
        return
    when = end if end.tzinfo is not None else end.replace(tzinfo=timezone.utc)
    routine["next_run_at"] = when.astimezone(timezone.utc).isoformat()


def fresh_claim(agent: dict, now: datetime) -> bool:
    current = _aware(now)
    return any(isinstance(event, dict) and _is_fresh(event, current) for event in _events(agent))


def has_pending(agent: dict, routine_id: str) -> bool:
    for event in _events(agent):
        if not isinstance(event, dict):
            continue
        if event.get("routine_id") == routine_id and event.get("status") == "pending":
            return True
    return False


def reclaim_stale(agent: dict, now: datetime) -> bool:
    """A claim older than the lease is pending again. Too many interrupts pause it."""
    current = _aware(now)
    changed = False
    for event in list(_events(agent)):
        if not isinstance(event, dict) or event.get("status") != "claimed":
            continue
        if _is_fresh(event, current):
            continue
        event["attempts"] = int(event.get("attempts") or 0) + 1
        event["claim_token"] = ""
        event["claimed_at"] = ""
        changed = True
        if event["attempts"] >= ATTEMPT_LIMIT:
            event["status"] = "dead"
            event["finished_at"] = current.isoformat()
            routine = _routine(agent, str(event.get("routine_id") or ""))
            if routine is not None:
                pause_routine(routine, "The run was interrupted too many times.")
                _push_run(routine, "error", str(routine.get("last_error") or ""), False, current)
        else:
            event["status"] = "pending"
    if changed:
        _trim(agent)
    return changed


def accept_schedule(agent: dict, routine: dict, *, chat_id: str, now: datetime) -> str:
    """Consume the due instant and leave a pending event. A second call does not."""
    current = _aware(now)
    if not _schedule_open(agent, str(routine.get("id") or "")):
        return "duplicate"
    due_stamp = str(routine.get("next_run_at") or "")
    prompt = work_prompt(agent, routine)
    if not prompt:
        _finish_idle(routine, current)
        routine["last_status"] = "no_work"
        _trim(agent)
        return "idle"

    # F26: misfire policy decides how many overdue slots become work.
    decision = _routine_misfire(routine, current)
    routine["last_misfire"] = decision.as_dict()
    if decision.fire_count <= 0:
        _consume(routine, current)
        apply_routine_outcome(routine, ScheduleFireStatus.SKIPPED)
        _push_run(routine, "misfire_skip", decision.reason, False, current)
        _trim(agent)
        return "skipped"

    fires = max(1, int(decision.fire_count))
    for index in range(fires):
        suffix = "" if index == 0 else f":catch_up:{index}"
        _events(agent).append(
            _new_event(
                source_id=f"routine:{routine.get('id')}:{due_stamp}{suffix}",
                kind="follow_up" if _is_once(routine) else "schedule",
                routine_id=str(routine.get("id") or ""),
                chat_id=chat_id,
                prompt=prompt,
                now=current,
            )
        )
    # The due instant is consumed now. A retry reads the inbox, not the timer.
    _consume(routine, current)
    _trim(agent)
    return "queued"


def accept_manual(agent: dict, routine: dict, *, chat_id: str, now: datetime) -> str:
    """Queue a dry-run / test wake without consuming production ``next_run_at`` (F26)."""
    current = _aware(now)
    prompt = work_prompt(agent, routine)
    if not prompt:
        # Explicit no_work — do not advance the production timer.
        routine["bookmark"] = current.isoformat()
        routine["consecutive_failures"] = 0
        routine["last_error"] = ""
        apply_routine_outcome(routine, ScheduleFireStatus.SKIPPED)
        routine["last_status"] = "no_work"
        _push_run(routine, "no_work", "", False, current)
        _trim(agent)
        return "idle"
    _events(agent).append(
        _new_event(
            source_id=f"manual:{routine.get('id')}:{uuid.uuid4().hex[:12]}",
            kind="manual",
            routine_id=str(routine.get("id") or ""),
            chat_id=chat_id,
            prompt=prompt,
            now=current,
        )
    )
    # Manual /test must never shift production schedules (TC-0228 / F26).
    _trim(agent)
    return "queued"


def enqueue_user(agent: dict, text: str, *, source_id: str, chat_id: str, now: datetime) -> str:
    body = (text or "").strip()
    if not body:
        return "idle"
    current = _aware(now)
    key = str(source_id or "").strip() or f"user:{uuid.uuid4().hex[:12]}"
    if any(isinstance(event, dict) and event.get("source_id") == key for event in _events(agent)):
        return "duplicate"
    _events(agent).append(
        _new_event(
            source_id=key,
            kind="user",
            routine_id="",
            chat_id=chat_id,
            prompt=body,
            now=current,
        )
    )
    _trim(agent)
    return "queued"


def claim_pending(
    agent: dict,
    *,
    now: datetime,
    only_routine_id: str | None = None,
    quiet: bool = False,
) -> list[dict]:
    """Claim one chat's pending events. A fresh claim elsewhere yields nothing."""
    current = _aware(now)
    if fresh_claim(agent, current):
        return []
    pending: list[dict] = []
    for event in _events(agent):
        if not isinstance(event, dict) or event.get("status") != "pending":
            continue
        if only_routine_id is not None and event.get("routine_id") != only_routine_id:
            continue
        if quiet and _waits_for_quiet(agent, event):
            continue
        pending.append(event)
    if not pending:
        return []
    chat_id = str(pending[0].get("chat_id") or "")
    group = [event for event in pending if str(event.get("chat_id") or "") == chat_id]
    token = uuid.uuid4().hex[:12]
    stamp = current.isoformat()
    for event in group:
        event["status"] = "claimed"
        event["claim_token"] = token
        event["claimed_at"] = stamp
    return group


def make_snapshot(agent: dict, events: list[dict]) -> dict[str, Any]:
    tools = scheduled_tools(list(agent.get("tools") or []))
    profile = {
        "id": agent.get("id"),
        "name": agent.get("name"),
        "title": agent.get("title") or "",
        "description": agent.get("description") or "",
        "approval_boundary": agent.get("approval_boundary") or "",
        "memory_enabled": agent.get("memory_enabled", True),
        "memory": agent.get("memory") or "",
        "skills": list(agent.get("skills") or []),
        "knowledge": list(agent.get("knowledge") or []),
        "tools": list(tools),
    }
    chat_id = ""
    if events:
        chat_id = str(events[0].get("chat_id") or agent.get("chat_id") or "")
    return {
        "event_ids": [str(event.get("id") or "") for event in events],
        "routine_ids": [str(event.get("routine_id") or "") for event in events],
        "prompt": compose_prompt(events),
        "chat_id": chat_id,
        "tools": list(tools),
        "profile": profile,
    }


def compose_prompt(events: list) -> str:
    parts: list[str] = []
    for event in events or []:
        text = str((event or {}).get("prompt") or "").strip()
        if text:
            parts.append(text)
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    lines = ["Handle these events in one reply. Stay quiet if nothing needs the user.", ""]
    for index, part in enumerate(parts, 1):
        lines.append(f"Event {index}:")
        lines.append(part)
        lines.append("")
    return "\n".join(lines).strip()


def outbox_key(event_ids: list) -> str:
    return ",".join(sorted(str(item) for item in event_ids if str(item)))


def note_success(agent: dict, snapshot: dict, reply: str, now: datetime) -> str:
    """Finish a run. Returns the outbox key to deliver, or "" when staying quiet."""
    frozen = _freeze(agent)
    current = _aware(now)
    stamp = current.isoformat()
    for event_id in snapshot.get("event_ids") or []:
        event = _event_by_id(agent, str(event_id))
        if event is None:
            continue
        event["status"] = "done"
        event["claim_token"] = ""
        event["claimed_at"] = ""
        event["finished_at"] = stamp
    body = (reply or "").strip()
    deliver = should_deliver(body)
    for routine_id in _unique(snapshot.get("routine_ids")):
        routine = _routine(agent, routine_id)
        if routine is None:
            continue
        routine["bookmark"] = stamp
        routine["consecutive_failures"] = 0
        routine["last_error"] = ""
        apply_routine_outcome(routine, ScheduleFireStatus.OK)
        _push_run(routine, "ok", "", deliver, current)
    key = _queue_outbox(agent, snapshot, body, current, ":ok") if deliver else ""
    _trim(agent)
    _thaw(agent, frozen)
    return key


def note_failure(agent: dict, snapshot: dict, error: str, now: datetime) -> str:
    """Record a failed run. Returns the outbox key for this attempt."""
    frozen = _freeze(agent)
    current = _aware(now)
    text = (error or "").strip()[:500]
    paused: set[str] = set()
    for routine_id in _unique(snapshot.get("routine_ids")):
        routine = _routine(agent, routine_id)
        if routine is not None and _bump_failure(routine, text):
            paused.add(routine_id)
    attempt = 0
    for event_id in snapshot.get("event_ids") or []:
        event = _event_by_id(agent, str(event_id))
        if event is None:
            continue
        event["attempts"] = int(event.get("attempts") or 0) + 1
        attempt = max(attempt, int(event["attempts"]))
        event["claim_token"] = ""
        event["claimed_at"] = ""
        routine_id = str(event.get("routine_id") or "")
        if event["attempts"] >= ATTEMPT_LIMIT and routine_id:
            paused.add(routine_id)
        if event["attempts"] >= ATTEMPT_LIMIT or routine_id in paused:
            event["status"] = "dead"
            event["finished_at"] = current.isoformat()
        else:
            event["status"] = "pending"
    for routine_id in _unique(snapshot.get("routine_ids")):
        routine = _routine(agent, routine_id)
        if routine is None:
            continue
        if routine_id in paused:
            pause_routine(routine, "")
        else:
            apply_routine_outcome(routine, ScheduleFireStatus.ERROR)
        _push_run(routine, "error", str(routine.get("last_error") or text), True, current)
    key = _queue_outbox(
        agent,
        snapshot,
        f"Routine failed: {text}"[:2000],
        current,
        f":error:{attempt}",
    )
    _trim(agent)
    _thaw(agent, frozen)
    return key


def take_outbox(agent: dict, *, only_key: str | None = None) -> list[dict[str, str]]:
    taken: list[dict[str, str]] = []
    for row in _outbox(agent):
        if not isinstance(row, dict) or row.get("status") != "pending":
            continue
        if only_key is not None and row.get("key") != only_key:
            continue
        row["status"] = "sent"
        taken.append(_outbox_copy(row))
    return taken


def stage_outbox(agent: dict, *, only_key: str | None = None, now: datetime | None = None) -> list[dict[str, str]]:
    """Mark matching rows sending. The caller settles them after the chat write."""
    current = _aware(now or datetime.now(timezone.utc))
    staged: list[dict[str, str]] = []
    for row in _outbox(agent):
        if not isinstance(row, dict) or row.get("status") != "pending":
            continue
        if only_key is not None and row.get("key") != only_key:
            continue
        row["status"] = "sending"
        row["sending_at"] = current.isoformat()
        staged.append(_outbox_copy(row))
    return staged


def settle_outbox(agent: dict, *, sent_keys: list[str], retry_keys: list[str]) -> None:
    sent = set(sent_keys)
    retry = set(retry_keys)
    for row in _outbox(agent):
        if not isinstance(row, dict):
            continue
        key = str(row.get("key") or "")
        if key in sent:
            row["status"] = "sent"
        elif key in retry and row.get("status") == "sending":
            row["status"] = "pending"


def reclaim_outbox(agent: dict, now: datetime) -> bool:
    """A sending row left behind by a crash becomes pending again."""
    current = _aware(now)
    changed = False
    for row in _outbox(agent):
        if not isinstance(row, dict) or row.get("status") != "sending":
            continue
        when = _parse_dt(row.get("sending_at"))
        if when is not None and current - when < timedelta(minutes=2):
            continue
        row["status"] = "pending"
        changed = True
    return changed


def _outbox_copy(row: dict) -> dict[str, str]:
    return {
        "key": str(row.get("key") or ""),
        "chat_id": str(row.get("chat_id") or ""),
        "prompt": str(row.get("prompt") or ""),
        "body": str(row.get("body") or ""),
    }


def pause_routine(routine: dict, reason: str) -> None:
    routine["enabled"] = False
    routine["next_run_at"] = ""
    if reason:
        routine["last_error"] = reason[:500]
    routine["consecutive_failures"] = max(
        int(routine.get("consecutive_failures") or 0), IDENTICAL_LIMIT
    )
    apply_routine_outcome(routine, ScheduleFireStatus.ERROR)


def _finish_idle(routine: dict, now: datetime) -> None:
    _consume(routine, now)
    routine["bookmark"] = now.isoformat()
    routine["consecutive_failures"] = 0
    routine["last_error"] = ""
    apply_routine_outcome(routine, ScheduleFireStatus.OK)
    _push_run(routine, "ok", "", False, now)


def _consume(routine: dict, now: datetime) -> None:
    if not routine.get("enabled", True):
        return
    if _is_once(routine):
        routine["enabled"] = False
        routine["next_run_at"] = ""
        return
    from custom_agents.scheduler import schedule_next

    routine["next_run_at"] = schedule_next(routine, after=now)


def _queue_outbox(agent: dict, snapshot: dict, body: str, now: datetime, suffix: str) -> str:
    text = (body or "").strip()
    if not text:
        return ""
    key = outbox_key(list(snapshot.get("event_ids") or [])) + suffix
    rows = _outbox(agent)
    for row in rows:
        if isinstance(row, dict) and row.get("key") == key:
            return ""
    rows.append(
        {
            "id": uuid.uuid4().hex[:12],
            "key": key,
            "chat_id": str(snapshot.get("chat_id") or ""),
            "prompt": str(snapshot.get("prompt") or ""),
            "body": text,
            "status": "pending",
            "at": now.isoformat(),
        }
    )
    return key


def _bump_failure(routine: dict, text: str) -> bool:
    if text and text == str(routine.get("last_error") or ""):
        routine["consecutive_failures"] = int(routine.get("consecutive_failures") or 0) + 1
    else:
        routine["consecutive_failures"] = 1
    routine["last_error"] = text
    return int(routine.get("consecutive_failures") or 0) >= IDENTICAL_LIMIT


def _skill_body(agent: dict, skill_id: str) -> str:
    if not skill_id:
        return ""
    for skill in agent.get("skills") or []:
        if isinstance(skill, dict) and skill.get("id") == skill_id:
            return str(skill.get("body") or "").strip()
    return ""


def _has_open(agent: dict) -> bool:
    if not agent.get("memory_enabled", True):
        return False
    from custom_agents.memory_log import _split

    open_items, _done = _split(str(agent.get("memory") or ""))
    return bool(open_items)


def _is_once(routine: dict) -> bool:
    return parse_routine_kind((routine.get("schedule") or {}).get("kind")) == RoutineKind.ONCE


def _routine_misfire(routine: dict, now: datetime):
    from triggers.schedule_bridge import resolve_schedule_misfire

    schedule = routine.get("schedule") or {}
    interval_sec = None
    kind = str(schedule.get("kind") or "daily")
    if kind == "interval":
        try:
            interval_sec = max(5, int(schedule.get("interval_minutes") or 60)) * 60
        except (TypeError, ValueError):
            interval_sec = 3600
    elif kind == "once":
        interval_sec = 24 * 3600
    else:
        interval_sec = 24 * 3600
    policy = schedule.get("misfire_policy") or routine.get("misfire_policy")
    return resolve_schedule_misfire(
        "custom_agent_routine",
        due_at=str(routine.get("next_run_at") or ""),
        now=now,
        interval_sec=interval_sec,
        misfire_policy=str(policy) if policy else None,
    )


def _schedule_open(agent: dict, routine_id: str) -> bool:
    for event in _events(agent):
        if not isinstance(event, dict) or event.get("routine_id") != routine_id:
            continue
        if str(event.get("source_id") or "").startswith("manual:"):
            continue
        if event.get("kind") == "user":
            continue
        if event.get("status") in {"pending", "claimed"}:
            return False
    return True


def _waits_for_quiet(agent: dict, event: dict) -> bool:
    routine_id = str(event.get("routine_id") or "")
    if not routine_id:
        return True
    routine = _routine(agent, routine_id)
    if routine is None:
        return True
    return routine.get("respect_quiet_hours", True) is not False


def _new_event(
    *,
    source_id: str,
    kind: str,
    routine_id: str,
    chat_id: str,
    prompt: str,
    now: datetime,
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex[:12],
        "source_id": source_id,
        "kind": kind,
        "routine_id": routine_id,
        "chat_id": chat_id,
        "prompt": prompt,
        "status": "pending",
        "attempts": 0,
        "claimed_at": "",
        "claim_token": "",
        "created_at": now.isoformat(),
    }


def _push_run(routine: dict, status: str, error: str, delivered: bool, now: datetime) -> None:
    runs = list(routine.get("runs") or [])
    runs.insert(
        0,
        {
            "at": now.isoformat(),
            "status": status,
            "error": (error or "")[:500],
            "delivered": bool(delivered),
        },
    )
    routine["runs"] = runs[:8]


def _routine(agent: dict, routine_id: str) -> Optional[dict]:
    if not routine_id:
        return None
    for routine in agent.get("routines") or []:
        if isinstance(routine, dict) and routine.get("id") == routine_id:
            return routine
    return None


def _event_by_id(agent: dict, event_id: str) -> Optional[dict]:
    if not event_id:
        return None
    for event in _events(agent):
        if isinstance(event, dict) and event.get("id") == event_id:
            return event
    return None


def _events(agent: dict) -> list:
    rows = agent.get("inbox")
    if not isinstance(rows, list):
        rows = []
        agent["inbox"] = rows
    return rows


def _outbox(agent: dict) -> list:
    rows = agent.get("outbox")
    if not isinstance(rows, list):
        rows = []
        agent["outbox"] = rows
    return rows


def _trim(agent: dict) -> None:
    rows = [event for event in _events(agent) if isinstance(event, dict)]
    active = [event for event in rows if event.get("status") in {"pending", "claimed"}]
    done = [event for event in rows if event.get("status") not in {"pending", "claimed"}]
    agent["inbox"] = active + done[-20:]
    agent["outbox"] = [row for row in _outbox(agent) if isinstance(row, dict)][-20:]


def _unique(values: list | None) -> list[str]:
    seen: list[str] = []
    for item in values or []:
        text = str(item or "")
        if text and text not in seen:
            seen.append(text)
    return seen


def _freeze(agent: dict) -> dict[str, Any]:
    frozen: dict[str, Any] = {}
    for key in _PROTECTED:
        if key not in agent:
            continue
        frozen[key] = list(agent[key]) if key == "tools" else agent[key]
    return frozen


def _thaw(agent: dict, frozen: dict[str, Any]) -> None:
    for key, value in frozen.items():
        agent[key] = list(value) if key == "tools" else value


def _is_fresh(event: dict, now: datetime) -> bool:
    if event.get("status") != "claimed":
        return False
    when = _parse_dt(event.get("claimed_at"))
    if when is None:
        return False
    return now - when < CLAIM_LEASE


def _parse_dt(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc)


def _aware(now: datetime) -> datetime:
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)
