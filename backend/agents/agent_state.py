"""Persistent AgentState — source of truth outside the model context window.

Default product path: ``chats/agent-state/<chat_id>.json``.

Opt-in SQLite dual-write via ``PROMETHEUS_AGENT_STATE_SQLITE`` / ``agent_state_sqlite``
(Wave63; default **off**) mirrors ``save_state`` into MigrationStore
``legacy_agent_state``. Opt-in JSON-off via ``PROMETHEUS_AGENT_STATE_JSON_OFF`` /
``agent_state_json_off`` (Wave64; default **off**; fail-closed without sqlite)
skips the JSON file and reloads from SQLite. Does **not** claim S1 Go, flip
product defaults, or delete existing JSON.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional

from config import chats_dir
from agents.lifecycles.task import (
    AgentThreadStatus,
    PlanStepStatus,
    advance_plan_step,
    set_step_status,
    set_thread_status,
)

_STATE_LOCK = threading.Lock()
_STATE_MEM: OrderedDict[str, dict[str, Any]] = OrderedDict()
_STATE_MEM_MAX = 24
_STATE_MAX = 1_000_000
_LIST_FIELDS = (
    "plan",
    "findings",
    "tool_results",
    "artifacts",
    "errors",
    "unresolved",
    "hitl",
    "action_signatures",
    "constraints",
    "decisions",
    "files_examined",
    "files_modified",
    "assumptions",
    "completed",
)


def _copy_row(item: Any) -> Any:
    if not isinstance(item, dict):
        return item
    row = dict(item)
    for key, value in row.items():
        if isinstance(value, list):
            row[key] = list(value)
        elif isinstance(value, dict):
            row[key] = dict(value)
    return row


def _detach_state(state: dict[str, Any]) -> dict[str, Any]:
    """A caller can edit this copy without changing the cached state."""
    out = dict(state)
    for key in _LIST_FIELDS:
        value = out.get(key)
        if isinstance(value, list):
            out[key] = [_copy_row(item) for item in value]
    budget = out.get("budget")
    if isinstance(budget, dict):
        out["budget"] = dict(budget)
    spec = out.get("task_spec")
    if isinstance(spec, dict):
        out["task_spec"] = dict(spec)
    return out


def _state_dir() -> Path:
    return Path(chats_dir()) / "agent-state"


def _path_for(chat_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (chat_id or "default"))
    return _state_dir() / f"{safe}.json"


def _remember_state(chat_id: str, state: dict[str, Any]) -> dict[str, Any]:
    _STATE_MEM[chat_id] = state
    _STATE_MEM.move_to_end(chat_id)
    while len(_STATE_MEM) > _STATE_MEM_MAX:
        _STATE_MEM.popitem(last=False)
    return state


def _agent_state_sqlite_enabled() -> bool:
    try:
        from config import agent_state_sqlite_enabled

        return bool(agent_state_sqlite_enabled())
    except Exception:
        return False


def _agent_state_json_off_active() -> bool:
    try:
        from config import agent_state_json_off_enabled

        return bool(agent_state_json_off_enabled())
    except Exception:
        return False


def _mirror_state_to_sqlite(state: dict[str, Any]) -> None:
    if not _agent_state_sqlite_enabled():
        return
    try:
        from runtime.store_migration import mirror_product_agent_state

        mirror_product_agent_state(state)
    except Exception:
        return


def _purge_state_from_sqlite(chat_id: str) -> bool:
    if not _agent_state_sqlite_enabled():
        return False
    try:
        from runtime.store_migration import purge_product_agent_state

        result = purge_product_agent_state(chat_id)
        return bool((result or {}).get("deleted"))
    except Exception:
        return False


def _load_from_sqlite(chat_id: str) -> Optional[dict[str, Any]]:
    """Seed one agent-state blob from legacy_agent_state (Wave64 JSON-off)."""
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        row = store.get_agent_state(chat_id)
    except Exception:
        return None
    if not isinstance(row, dict):
        return None
    clean = {k: v for k, v in row.items() if not str(k).startswith("_")}
    if not str(clean.get("chat_id") or "").strip():
        clean["chat_id"] = chat_id
    return clean


def clear_agent_state_for_tests() -> None:
    """Drop in-process agent-state cache (Wave63/64 dual-write / JSON-off oracles)."""
    with _STATE_LOCK:
        _STATE_MEM.clear()
    try:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


def empty_state(chat_id: str = "", run_id: Optional[str] = None) -> dict[str, Any]:
    return {
        "chat_id": chat_id or "",
        "run_id": run_id or str(uuid.uuid4()),
        "goal": "",
        "task_spec": {},
        "plan": [],
        "current_step": 0,
        "findings": [],
        "tool_results": [],
        "artifacts": [],
        "errors": [],
        "unresolved": [],
        "budget": {
            "max_steps": 20,
            "max_specialists": 5,
            "steps_used": 0,
            "replans": 0,
            "max_replans": 2,
        },
        "hitl": [],
        "action_signatures": [],
        "task_id": "",
        "original_request": "",
        "constraints": [],
        "decisions": [],
        "files_examined": [],
        "files_modified": [],
        "assumptions": [],
        "completed": [],
        "status": AgentThreadStatus.IDLE.value,
        "next_action": "",
        "owner": "prometheus",
        "updated_at": time.time(),
    }


def load_state(chat_id: Optional[str]) -> dict[str, Any]:
    if not chat_id:
        return empty_state()
    with _STATE_LOCK:
        cached = _STATE_MEM.get(chat_id)
        if cached is not None:
            _STATE_MEM.move_to_end(chat_id)
            return _detach_state(cached)
        # Wave64: when JSON-off is armed, SQLite is product-authoritative.
        if _agent_state_json_off_active():
            row = _load_from_sqlite(chat_id)
            if isinstance(row, dict):
                base = empty_state(chat_id)
                base.update(row)
                base["chat_id"] = chat_id
                return _detach_state(_remember_state(chat_id, base))
            return _detach_state(_remember_state(chat_id, empty_state(chat_id)))
        path = _path_for(chat_id)
        if not path.is_file():
            return _detach_state(_remember_state(chat_id, empty_state(chat_id)))
        try:
            if path.stat().st_size > _STATE_MAX:
                return _detach_state(empty_state(chat_id))
            with path.open("r", encoding="utf-8") as handle:
                raw = handle.read(_STATE_MAX)
                more = handle.read(1)
            if more:
                return _detach_state(empty_state(chat_id))
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError):
            return _detach_state(empty_state(chat_id))
        if not isinstance(data, dict):
            return _detach_state(empty_state(chat_id))
        base = empty_state(chat_id)
        base.update(data)
        return _detach_state(_remember_state(chat_id, base))


def _replace_allowed(path: Path) -> bool:
    """A missing or empty file can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return True
    if size == 0:
        return True
    if size > _STATE_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_STATE_MAX)
            if handle.read(1):
                return False
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(data, dict)


def save_state(state: dict[str, Any]) -> None:
    chat_id = (state.get("chat_id") or "").strip()
    if not chat_id:
        return
    state["updated_at"] = time.time()
    # Wave64: JSON-off skips agent-state JSON; SQLite remains the durable write.
    if _agent_state_json_off_active():
        with _STATE_LOCK:
            _remember_state(chat_id, state)
        _mirror_state_to_sqlite(state)
        return
    path = _path_for(chat_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    payload = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    with _STATE_LOCK:
        if not _replace_allowed(path):
            return
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(path)
        _remember_state(chat_id, state)
    _mirror_state_to_sqlite(state)


def delete_state(chat_id: Optional[str]) -> bool:
    """Remove one agent-state blob (JSON and/or SQLite mirror; Wave63/64)."""
    cid = (chat_id or "").strip()
    if not cid:
        return False
    path = _path_for(cid)
    json_off = _agent_state_json_off_active()
    removed = False
    with _STATE_LOCK:
        _STATE_MEM.pop(cid, None)
        if not json_off:
            try:
                if path.is_file():
                    path.unlink()
                    removed = True
                elif path.exists():
                    path.unlink(missing_ok=True)
                    removed = True
            except OSError:
                removed = False
            for leftover in (path.with_suffix(".tmp"),):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass
    purged = _purge_state_from_sqlite(cid)
    if json_off:
        return bool(purged)
    return removed


def begin_run(
    chat_id: Optional[str],
    task_spec: dict[str, Any],
    seed_agents: Optional[list[dict[str, Any]]] = None,
    run_id: Optional[str] = None,
) -> dict[str, Any]:
    st = load_state(chat_id)
    st["chat_id"] = chat_id or st.get("chat_id") or ""
    st["run_id"] = run_id or str(uuid.uuid4())
    st["goal"] = (task_spec or {}).get("goal") or ""
    st["task_spec"] = task_spec or {}
    if not str(st.get("original_request") or "").strip():
        first = str((task_spec or {}).get("goal") or "").strip()
        if first:
            st["original_request"] = first[:2000]
    st["constraints"] = _merge_text_list(
        st.get("constraints"),
        (task_spec or {}).get("constraints"),
    )
    from agents.task_machine import MAX_REPLAN_DEPTH, merge_budget

    budget = merge_budget(st.get("budget") or {}, (task_spec or {}).get("budget") or {})
    budget["steps_used"] = 0
    budget["replans"] = 0
    budget.setdefault("max_replans", MAX_REPLAN_DEPTH)
    st["budget"] = budget
    st["errors"] = []
    st["action_signatures"] = []
    st["findings"] = []
    st["tool_results"] = []
    st["artifacts"] = []
    st["unresolved"] = []
    st["hitl"] = []
    plan = []
    for i, item in enumerate(seed_agents or task_spec.get("seed_agents") or []):
        plan.append(
            {
                "id": i + 1,
                "goal": item.get("goal") or "",
                "status": PlanStepStatus.PENDING.value,
                "depends_on": [i] if i else [],
                "agent": item.get("agent") or item.get("tool"),
                "tool": item.get("tool") or item.get("agent"),
                "skill": item.get("skill") or "",
            }
        )
    if plan:
        plan[0]["status"] = set_step_status(
            plan[0].get("status"), PlanStepStatus.ACTIVE, strict=False
        ).value
    st["plan"] = plan
    st["current_step"] = 1 if plan else 0
    st["status"] = set_thread_status(st.get("status"), AgentThreadStatus.ACTIVE).value
    st["owner"] = (plan[0].get("agent") if plan else None) or "prometheus"
    st["next_action"] = (plan[0].get("goal") if plan else "") or st.get("goal") or ""
    save_state(st)
    if plan:
        try:
            from agents.tasks import create_task

            task = create_task(
                chat_id=st.get("chat_id") or "",
                run_id=st.get("run_id") or "",
                title=st.get("goal") or "",
                goal=st.get("goal") or "",
                owner=st.get("owner") or "prometheus",
                plan=plan,
                next_action=st.get("next_action") or "",
            )
            st["task_id"] = task.get("id") or ""
            save_state(st)
        except Exception:
            logging.getLogger("prometheus.agent_state").warning("create_task failed", exc_info=True)
    return st


def resume_run(
    chat_id: Optional[str],
    task: dict[str, Any],
    *,
    preferred_run_id: Optional[str] = None,
) -> dict[str, Any]:
    from agents.lifecycles.task import task_can_resume
    from agents.tasks import run_stop_blocks_resume

    if not task_can_resume((task or {}).get("status")):
        return load_state(chat_id)
    if run_stop_blocks_resume(task):
        return load_state(chat_id)
    st = load_state(chat_id)
    st["chat_id"] = chat_id or st.get("chat_id") or task.get("chat_id") or ""
    st["run_id"] = (
        (preferred_run_id or "").strip()
        or task.get("run_id")
        or st.get("run_id")
        or str(uuid.uuid4())
    )
    st["goal"] = task.get("goal") or st.get("goal") or ""
    st["plan"] = list(task.get("plan") or st.get("plan") or [])
    st["task_id"] = task.get("id") or ""
    st["status"] = set_thread_status(st.get("status"), AgentThreadStatus.ACTIVE).value
    st["owner"] = task.get("owner") or "prometheus"
    st["next_action"] = task.get("next_action") or ""
    # Crash/resume must not reset spent step/replan counters (TC-0089 adjacency).
    if isinstance(task.get("budget"), dict):
        from agents.task_machine import normalize_budget

        live = normalize_budget(st.get("budget")).as_dict()
        frozen = normalize_budget(task.get("budget")).as_dict()
        st["budget"] = {
            "max_steps": max(int(live["max_steps"]), int(frozen["max_steps"])),
            "max_specialists": max(int(live["max_specialists"]), int(frozen["max_specialists"])),
            "max_replans": max(int(live["max_replans"]), int(frozen["max_replans"])),
            "steps_used": max(int(live["steps_used"]), int(frozen["steps_used"])),
            "replans": max(int(live["replans"]), int(frozen["replans"])),
        }
    for step in st["plan"]:
        if step.get("status") == PlanStepStatus.ERROR.value:
            step["status"] = set_step_status(
                step.get("status"), PlanStepStatus.PENDING, strict=False
            ).value
    if st["plan"] and not any(s.get("status") == PlanStepStatus.ACTIVE.value for s in st["plan"]):
        for step in st["plan"]:
            if step.get("status") == PlanStepStatus.PENDING.value:
                step["status"] = set_step_status(
                    step.get("status"), PlanStepStatus.ACTIVE, strict=False
                ).value
                break
    save_state(st)
    try:
        from agents.lifecycles.task import TaskStatus
        from agents.tasks import update_task

        update_task(
            st["task_id"],
            status=TaskStatus.ACTIVE.value,
            run_id=st["run_id"],
            plan=st["plan"],
        )
    except Exception:
        pass
    return st


def mark_plan_step(state: dict[str, Any], index: int, status: str, finding: Optional[str] = None) -> dict[str, Any]:
    plan = list(state.get("plan") or [])
    advance_plan_step(plan, index, status)
    if 0 <= index < len(plan) and plan[index].get("status") == PlanStepStatus.COMPLETE.value:
        if index + 1 < len(plan) and plan[index + 1].get("status") == PlanStepStatus.ACTIVE.value:
            state["current_step"] = plan[index + 1].get("id") or (index + 2)
    state["plan"] = plan
    if finding:
        findings = list(state.get("findings") or [])
        findings.append(finding[:2000])
        state["findings"] = findings[-40:]
    active = next((s for s in plan if s.get("status") == PlanStepStatus.ACTIVE.value), None)
    if active:
        state["next_action"] = f"{active.get('agent') or ''}: {active.get('goal') or ''}".strip()
        state["owner"] = active.get("agent") or state.get("owner") or "prometheus"
    save_state(state)
    try:
        from agents.tasks import sync_from_agent_state

        sync_from_agent_state(state)
    except Exception:
        pass
    return state


def record_action_signature(state: dict[str, Any], signature: str) -> dict[str, Any]:
    sigs = list(state.get("action_signatures") or [])
    sigs.append((signature or "")[:300])
    state["action_signatures"] = sigs[-80:]
    # F10: consume through the task-machine gate — never silently exceed max_steps.
    from agents.task_machine import BudgetExhausted, consume_step, normalize_budget

    try:
        state["budget"] = consume_step(state.get("budget") or {})
    except BudgetExhausted:
        state["budget"] = normalize_budget(state.get("budget")).as_dict()
    save_state(state)
    return state


def record_error(state: dict[str, Any], error: str) -> dict[str, Any]:
    errors = list(state.get("errors") or [])
    errors.append((error or "")[:1500])
    state["errors"] = errors[-20:]
    save_state(state)
    return state


def append_hitl(state: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    hitl = list(state.get("hitl") or [])
    hitl.append(item)
    state["hitl"] = hitl[-30:]
    save_state(state)
    return state


def record_thread_turn(
    state: dict[str, Any],
    *,
    route: str,
    goal: str,
    reply: str,
    unfinished: bool,
) -> dict[str, Any]:
    """Pin last specialist + goal so the next chat turn still knows what was open."""
    from memory.thread_context import summarize_agent_trace

    state["last_route"] = (route or "").strip()
    state["last_goal"] = (goal or state.get("goal") or "")[:800]
    state["last_status"] = set_thread_status(
        state.get("last_status") or state.get("status"),
        AgentThreadStatus.UNFINISHED if unfinished else AgentThreadStatus.COMPLETE,
        strict=False,
    ).value
    state["status"] = set_thread_status(
        state.get("status"),
        AgentThreadStatus.UNFINISHED if unfinished else AgentThreadStatus.COMPLETE,
        strict=False,
    ).value
    state["last_summary"] = summarize_agent_trace(reply or "")[:1500]
    if unfinished and state["last_goal"]:
        note = f"{state['last_route'] or 'agent'} goal still open: {state['last_goal'][:200]}"
        unresolved = [u for u in (state.get("unresolved") or []) if u != note]
        unresolved.append(note)
        state["unresolved"] = unresolved[-8:]
    save_state(state)
    return state


def _merge_text_list(*groups: Any, limit: int = 32) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for group in groups:
        if not isinstance(group, (list, tuple)):
            continue
        for item in group:
            text = str(item or "").strip()
            if not text or text in seen:
                continue
            seen.add(text)
            out.append(text)
            if len(out) >= limit:
                return out
    return out


def _view_line(text: str, limit: int = 180) -> str:
    raw = " ".join(str(text or "").split())
    mark = " [truncated]"
    if len(raw) <= limit:
        return raw
    return raw[: max(1, limit - len(mark))].rstrip() + mark


def structured_view(state: dict[str, Any]) -> str:
    """Compact structured state for the context builder (not raw traces)."""
    if not state:
        return ""
    lines = []
    if state.get("last_route") or state.get("last_goal"):
        lines.append(
            f"Last specialist: {state.get('last_route') or '?'} "
            f"({state.get('last_status') or state.get('status') or 'unknown'})"
        )
        if state.get("last_goal"):
            lines.append(f"Open goal: {state['last_goal']}")
    if state.get("goal") and state.get("goal") != state.get("last_goal"):
        lines.append(f"Goal: {state['goal']}")
    if str(state.get("original_request") or "").strip():
        lines.append("Original request: " + _view_line(state["original_request"]))
    spec = state.get("task_spec") if isinstance(state.get("task_spec"), dict) else {}
    constraints = _merge_text_list(state.get("constraints"), spec.get("constraints"), limit=6)
    if constraints:
        lines.append("Constraints: " + "; ".join(_view_line(item, 160) for item in constraints))
    decisions = _merge_text_list(state.get("decisions"), limit=4)
    if decisions:
        lines.append("Decisions: " + "; ".join(_view_line(item, 160) for item in decisions[-4:]))
    modified = _merge_text_list(state.get("files_modified"), limit=8)
    if modified:
        lines.append("Files modified: " + ", ".join(_view_line(item, 120) for item in modified[-8:]))
    examined = _merge_text_list(state.get("files_examined"), limit=8)
    if examined:
        lines.append("Files examined: " + ", ".join(_view_line(item, 120) for item in examined[-8:]))
    plan = state.get("plan") or []
    if plan:
        lines.append("Plan:")
        for step in plan:
            lines.append(
                f"  [{step.get('status')}] #{step.get('id')} {step.get('agent')}: {step.get('goal')}"
            )
    if state.get("next_action"):
        lines.append(f"Next action: {state['next_action']}")
    if state.get("task_id"):
        lines.append(f"Task: {state['task_id']} ({state.get('status') or 'active'})")
    findings = state.get("findings") or []
    if findings:
        lines.append("Findings: " + "; ".join(findings[-5:]))
    unresolved = state.get("unresolved") or []
    if unresolved:
        lines.append("Unresolved: " + "; ".join(unresolved[-4:]))
    errors = state.get("errors") or []
    if errors:
        lines.append("Recent errors: " + "; ".join(errors[-3:]))
    return "\n".join(lines)
