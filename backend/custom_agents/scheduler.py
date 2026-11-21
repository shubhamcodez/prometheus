"""Run custom-agent routines on a timer."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

_TICK_SECONDS = 30


def _zone(name: str):
    raw = (name or "local").strip()
    if not raw or raw.lower() == "local":
        return datetime.now().astimezone().tzinfo or timezone.utc
    try:
        return ZoneInfo(raw)
    except Exception:
        return datetime.now().astimezone().tzinfo or timezone.utc


def _parse_hhmm(value: str) -> tuple[int, int]:
    try:
        hour, minute = (value or "08:00").split(":", 1)
        return max(0, min(23, int(hour))), max(0, min(59, int(minute)))
    except Exception:
        return 8, 0


def _interval_minutes(value: object) -> int:
    try:
        return max(5, int(value or 60))
    except (TypeError, ValueError):
        return 60


def _weekdays(value: object) -> set[int]:
    allowed: set[int] = set()
    if isinstance(value, list):
        for day in value:
            try:
                number = int(day)
            except (TypeError, ValueError):
                continue
            if 0 <= number <= 6:
                allowed.add(number)
    return allowed or set(range(7))


def schedule_next(routine: dict[str, Any], *, after: datetime | None = None) -> str:
    """Next UTC ISO time this routine should run."""
    schedule = routine.get("schedule") or {}
    kind = schedule.get("kind") or "daily"
    tz = _zone(str(schedule.get("timezone") or "local"))
    now = (after or datetime.now(timezone.utc)).astimezone(tz)
    if kind == "interval":
        minutes = _interval_minutes(schedule.get("interval_minutes"))
        nxt = now + timedelta(minutes=minutes)
    elif kind == "once":
        raw = str(schedule.get("at") or "").strip()
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=tz)
            nxt = parsed.astimezone(tz)
        except Exception:
            nxt = now + timedelta(minutes=5)
    else:
        hour, minute = _parse_hhmm(str(schedule.get("time") or "08:00"))
        allowed = _weekdays(schedule.get("weekdays"))
        nxt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        for _ in range(8):
            if nxt.weekday() in allowed:
                break
            nxt += timedelta(days=1)
    return nxt.astimezone(timezone.utc).isoformat()


def _chat_for_routine(agent: dict[str, Any], routine: dict[str, Any]) -> str:
    """isolated writes the agent's own chat. continue writes the open Prometheus chat."""
    mode = str(routine.get("run_mode") or "isolated").strip().lower()
    if mode == "continue":
        try:
            from memory.chat_log import get_current_chat_id

            current = (get_current_chat_id() or "").strip()
            if current:
                return current
        except Exception:
            pass
    return str(agent.get("chat_id") or "")


def _due(routine: dict[str, Any], now: datetime) -> bool:
    if not routine.get("enabled", True):
        return False
    raw = str(routine.get("next_run_at") or "").strip()
    if not raw:
        return False
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when <= now


def _quiet_now() -> bool:
    from config import in_quiet_hours

    return bool(in_quiet_hours())


def _quiet_end():
    from custom_agents.schedule import quiet_hours_end

    return quiet_hours_end()


def _result(chat_id: str, status: str, error: str = "", *, delivered: bool = False) -> dict[str, Any]:
    return {"chat_id": chat_id, "status": status, "error": error, "delivered": delivered}


async def execute_routine(agent_id: str, routine_id: str) -> dict[str, Any]:
    from custom_agents import cycle
    from custom_agents.store import mutate_agent

    now = datetime.now(timezone.utc)
    box: dict[str, Any] = {}

    def plan(agent: dict) -> bool:
        routine = next((item for item in agent.get("routines") or [] if item.get("id") == routine_id), None)
        if not routine:
            box["missing"] = "routine"
            return False
        chat_id = _chat_for_routine(agent, routine)
        box["chat_id"] = chat_id
        if not agent.get("scope_ready", True):
            box["early"] = _result(chat_id, "skipped", "scope")
            return False
        if routine.get("respect_quiet_hours", True) and _quiet_now():
            cycle.mark_quiet(routine, _quiet_end())
            box["early"] = _result(chat_id, "quiet_hours")
            return True
        changed = cycle.reclaim_stale(agent, now)
        if cycle.fresh_claim(agent, now):
            box["early"] = _result(chat_id, "skipped", "busy")
            return bool(changed)
        if not cycle.has_pending(agent, routine_id):
            action = cycle.accept_manual(agent, routine, chat_id=chat_id, now=now)
            if action == "idle":
                box["early"] = _result(chat_id, "ok")
                return True
        events = cycle.claim_pending(agent, now=now, only_routine_id=routine_id, quiet=False)
        if events:
            box["snap"] = cycle.make_snapshot(agent, events)
        return True

    saved = mutate_agent(agent_id, plan)
    if saved is None:
        raise LookupError("Agent not found")
    if box.get("missing"):
        raise LookupError("Routine not found")
    if box.get("early"):
        return box["early"]
    snap = box.get("snap")
    if not snap:
        return _result(str(box.get("chat_id") or ""), "ok")
    return await _run_snapshot(agent_id, snap)


async def wake_due_agents(now: datetime | None = None) -> None:
    from custom_agents.store import list_agents

    current = now or datetime.now(timezone.utc)
    for summary in list_agents(include_hidden=True):
        agent_id = str((summary or {}).get("id") or "")
        if not agent_id:
            continue
        try:
            await _wake_one(agent_id, current)
        except Exception:
            continue


async def _wake_one(agent_id: str, now: datetime) -> None:
    from custom_agents import cycle
    from custom_agents.store import mutate_agent

    box: dict[str, Any] = {}

    def plan(agent: dict) -> bool:
        if not agent.get("scope_ready", True):
            box["mode"] = "skip"
            return False
        changed = cycle.reclaim_stale(agent, now) or cycle.reclaim_outbox(agent, now)
        in_flight = cycle.fresh_claim(agent, now)
        quiet = _quiet_now()
        for routine in list(agent.get("routines") or []):
            if not isinstance(routine, dict) or not _due(routine, now):
                continue
            if routine.get("respect_quiet_hours", True) and quiet:
                cycle.mark_quiet(routine, _quiet_end())
                changed = True
                continue
            chat_id = _chat_for_routine(agent, routine)
            if cycle.accept_schedule(agent, routine, chat_id=chat_id, now=now) != "duplicate":
                changed = True
        if in_flight:
            # The current run keeps the worker. Newly due work waits in the inbox.
            box["mode"] = "inflight"
            return changed
        events = cycle.claim_pending(agent, now=now, quiet=quiet)
        if events:
            box["snap"] = cycle.make_snapshot(agent, events)
            changed = True
        box["mode"] = "run" if box.get("snap") else "idle"
        return changed

    if mutate_agent(agent_id, plan) is None:
        return
    snap = box.get("snap")
    if box.get("mode") == "run" and snap and str(snap.get("prompt") or "").strip():
        await _run_snapshot(agent_id, snap)
        return
    if box.get("mode") == "run" and snap:
        await _commit(agent_id, snap, reply="Nothing to report.", failed="")
        return
    if box.get("mode") == "idle" and not _quiet_now():
        await flush_outbox(agent_id)


async def flush_outbox(agent_id: str) -> None:
    from custom_agents import cycle
    from custom_agents.store import mutate_agent

    box: dict[str, Any] = {"rows": []}

    def plan(agent: dict) -> bool:
        cycle.reclaim_outbox(agent, datetime.now(timezone.utc))
        rows = cycle.stage_outbox(agent)
        box["rows"] = rows
        return bool(rows)

    if mutate_agent(agent_id, plan) is None:
        return
    await _finish_delivery(agent_id, list(box.get("rows") or []))


async def _run_snapshot(agent_id: str, snap: dict[str, Any]) -> dict[str, Any]:
    try:
        reply = await _invoke(snap)
        failed = ""
    except Exception as exc:
        reply = ""
        failed = str(exc)
    return await _commit(agent_id, snap, reply=reply, failed=failed)


async def _commit(agent_id: str, snap: dict[str, Any], *, reply: str, failed: str) -> dict[str, Any]:
    from custom_agents import cycle
    from custom_agents.store import mutate_agent

    box: dict[str, Any] = {"rows": []}
    chat_id = str(snap.get("chat_id") or "")

    def plan(agent: dict) -> bool:
        now = datetime.now(timezone.utc)
        if failed:
            key = cycle.note_failure(agent, snap, failed, now)
        else:
            key = cycle.note_success(agent, snap, reply, now)
        box["rows"] = cycle.stage_outbox(agent, only_key=key, now=now) if key else []
        return True

    if mutate_agent(agent_id, plan) is None:
        return _result(chat_id, "error", "Agent not found")
    delivered = await _finish_delivery(agent_id, list(box.get("rows") or []))
    if failed:
        return _result(chat_id, "error", failed, delivered=delivered)
    return _result(chat_id, "ok", delivered=delivered)


async def _finish_delivery(agent_id: str, rows: list[dict[str, str]]) -> bool:
    from custom_agents import cycle
    from custom_agents.store import mutate_agent

    if not rows:
        return False
    sent: list[str] = []
    retry: list[str] = []
    for row in rows:
        if _append_delivery(row):
            sent.append(str(row.get("key") or ""))
        else:
            retry.append(str(row.get("key") or ""))

    def settle(agent: dict) -> bool:
        cycle.settle_outbox(agent, sent_keys=sent, retry_keys=retry)
        return True

    mutate_agent(agent_id, settle)
    return bool(sent)


async def _invoke(snap: dict[str, Any]) -> str:
    from agents.admission import enroll_internal_transport, finish_enrolled_turn
    from agents.execution_policy import unattended_scope
    from agents.graph_checkpoint import get_product_router_graph
    from config import get_llm_api_key, get_llm_provider

    from custom_agents.context import apply_unattended_tool_ceiling, build_agent_system_prompt

    graph = get_product_router_graph()
    profile = dict(snap.get("profile") or {})
    tools = apply_unattended_tool_ceiling(list(snap.get("tools") or []))
    profile["tools"] = list(tools)
    prompt = str(snap.get("prompt") or "")
    chat_id = str(snap.get("chat_id") or "")
    enrolled = enroll_internal_transport(
        transport="custom_agent_routine",
        message=prompt,
        chat_id=chat_id,
        task_id=str(profile.get("id") or ""),
        custom_profile=profile,
    )
    state = enrolled.apply_to_state(
        {
            "message": prompt,
            "chat_id": chat_id,
            "api_key": get_llm_api_key() or "",
            "provider": get_llm_provider(),
            "coding_mode": False,
            "coding_project_context": "",
            "custom_agent_id": profile.get("id") or "",
            "custom_agent_system": build_agent_system_prompt(profile, prompt),
            "custom_agent_tools": list(tools),
            "orchestrator_fire": True,
        }
    )
    try:
        from agents.graph_checkpoint import ainvoke_with_config

        with unattended_scope(True):
            result = await ainvoke_with_config(graph, state)
        return ((result or {}).get("reply") or "").strip()
    finally:
        finish_enrolled_turn(enrolled)


def _append_delivery(row: dict[str, str]) -> bool:
    """Append routine delivery via idempotent server commit (OUT-01 / AA-05).

    Crash between chat append and outbox ``sent`` must not create a second
    chat line on reclaim — always use ``commit_turn_pair`` with a stable
    ``routine:<key>`` run id. Never fall back to non-idempotent appends.
    """
    chat_id = str(row.get("chat_id") or "")
    body = str(row.get("body") or "")
    if not chat_id or not body:
        return True
    from memory.chat_log import commit_turn_pair

    prompt = str(row.get("prompt") or "")
    key = str(row.get("key") or chat_id)
    try:
        commit_turn_pair(
            chat_id,
            user_content=prompt,
            assistant_content=body,
            run_id=f"routine:{key}",
        )
    except Exception:
        return False
    return True


async def tick() -> None:
    try:
        await wake_due_agents()
    except Exception:
        pass
    try:
        from tools.session_loops import run_due_loops_sync

        await asyncio.to_thread(run_due_loops_sync)
    except Exception:
        pass
    try:
        from agents.orchestrator_schedule import run_due

        await run_due()
    except Exception:
        pass
    try:
        from memory.dreaming import maybe_run_dreaming

        await asyncio.to_thread(maybe_run_dreaming)
    except Exception:
        pass
    try:
        from tools.ci_watch import poll_watches

        await asyncio.to_thread(poll_watches)
    except Exception:
        pass
    try:
        from personal.publish import run_due, run_due_publishes

        # User-authored Personal posts.json rows, then F07 grant occurrences.
        await asyncio.to_thread(run_due)
        await asyncio.to_thread(run_due_publishes)
    except Exception:
        pass


async def scheduler_loop() -> None:
    while True:
        try:
            await tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(_TICK_SECONDS)
