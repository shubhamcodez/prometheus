"""Durable task records — status lives on disk, not in the model window.

Product path writes ``memory/tasks.json``. When
``config.task_store_sqlite_enabled()`` is true (default **off**), create/update
also best-effort dual-writes into the AdmissionStore SQLite WAL. When
``config.task_store_json_off_enabled()`` is also true (Wave52; default **off**,
requires sqlite on), AdmissionStore ``legacy.product`` is authoritative for
reads and ``tasks.json`` is not written. Defaults stay JSON-primary; S1 Go is
not claimed.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from config import chats_dir, data_root
from agents.lifecycles.task import (
    PlanStepStatus,
    TaskStatus,
    derive_task_status,
    is_open_task,
    set_task_status,
    stored_task_status,
    task_can_resume,
)

_LOCK = threading.Lock()
_TASKS_MAX = 2_000_000
_CACHE: dict[str, Any] | None = None
_CACHE_STAMP: tuple[str, int, int] | None = None
_PATH: tuple[str, Path] | None = None

_OPEN = frozenset(s.value for s in (
    TaskStatus.PENDING,
    TaskStatus.ACTIVE,
    TaskStatus.BLOCKED,
    TaskStatus.WAITING_APPROVAL,
    TaskStatus.PAUSED,
))
_STATUSES = frozenset(s.value for s in TaskStatus)


def _path(*, create: bool = False) -> Path:
    """Memory tasks file. Listing does not create the directory."""
    global _PATH
    root = data_root()
    key = os.path.normcase(str(root))
    if _PATH is not None and _PATH[0] == key:
        dest = _PATH[1]
    else:
        dest = root / "memory" / "tasks.json"
        _PATH = (key, dest)
    if create:
        dest.parent.mkdir(parents=True, exist_ok=True)
    return dest


def _read_path() -> Path:
    dest = _path()
    if dest.is_file():
        return dest
    legacy = Path(chats_dir()) / "tasks.json"
    if legacy.is_file():
        return legacy
    return dest


def _empty() -> dict[str, Any]:
    return {"tasks": []}


def _json_off_active() -> bool:
    try:
        from config import task_store_json_off_enabled

        return bool(task_store_json_off_enabled())
    except Exception:
        return False


def _load_from_sqlite() -> dict[str, Any]:
    """Product-authoritative load when JSON-off cutover is active (Wave52)."""
    try:
        from runtime.admission_store import open_store
        from runtime.store_migration import product_task_from_admission_row

        store = open_store()
        rows = store.list_legacy_mirrored_tasks(limit=200)
        tasks: list[dict[str, Any]] = []
        for row in rows:
            product = product_task_from_admission_row(row)
            if isinstance(product, dict) and str(product.get("id") or "").strip():
                tasks.append(product)
        return {"tasks": tasks}
    except Exception:
        return _empty()


def _load() -> dict[str, Any]:
    global _CACHE, _CACHE_STAMP
    if _json_off_active():
        # Cache key is synthetic — SQLite mtime is not a single file stamp.
        key = "sqlite-primary"
        if _CACHE is not None and _CACHE_STAMP is not None and _CACHE_STAMP[0] == key:
            return _CACHE
        data = _load_from_sqlite()
        _CACHE = data
        _CACHE_STAMP = (key, 0, len(data.get("tasks") or []))
        return data
    path = _read_path()
    key = os.path.normcase(str(path))
    try:
        st = path.stat()
    except OSError:
        if _CACHE_STAMP is not None and _CACHE_STAMP[0] == key:
            _CACHE = None
            _CACHE_STAMP = None
        return _empty()
    stamp = (key, int(st.st_mtime_ns), int(st.st_size))
    if _CACHE is not None and stamp == _CACHE_STAMP:
        return _CACHE
    if st.st_size > _TASKS_MAX:
        return {"tasks": []}
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_TASKS_MAX)
            more = handle.read(1)
        if more:
            return {"tasks": []}
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("tasks"), list):
            _CACHE = data
            _CACHE_STAMP = stamp
            return data
    except (OSError, json.JSONDecodeError):
        return _empty()
    return _empty()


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
    if size > _TASKS_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_TASKS_MAX)
            if handle.read(1):
                return False
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(data, dict) and isinstance(data.get("tasks"), list)


def _save(data: dict[str, Any]) -> bool:
    global _CACHE, _CACHE_STAMP
    if _json_off_active():
        # Durable write is AdmissionStore via _mirror_task_to_sqlite; do not
        # create or refresh tasks.json when JSON-off is armed.
        _CACHE = data
        _CACHE_STAMP = ("sqlite-primary", 0, len(data.get("tasks") or []))
        return True
    path = _path(create=True)
    if not _replace_allowed(path):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)
    _CACHE = data
    try:
        st = path.stat()
        _CACHE_STAMP = (os.path.normcase(str(path)), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        _CACHE_STAMP = None
    return True


def _public_step(step: Any) -> Any:
    if not isinstance(step, dict):
        return step
    row = dict(step)
    for key, value in row.items():
        if isinstance(value, list):
            row[key] = list(value)
        elif isinstance(value, dict):
            row[key] = dict(value)
    return row


def _public(task: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in task.items() if not str(k).startswith("_")}
    plan = out.get("plan")
    if isinstance(plan, list):
        out["plan"] = [_public_step(step) for step in plan]
    return out


def _mirror_task_to_sqlite(task: dict[str, Any], *, reason: str = "dual_write") -> bool:
    """AdmissionStore mirror when ``task_store_sqlite`` is on.

    Best-effort when JSON remains product-primary (failures swallowed so a store
    outage cannot break the JSON path). When JSON-off is active, returns False
    on failure so callers can refuse a silent memory-only write.
    """
    json_off = _json_off_active()
    try:
        from config import task_store_sqlite_enabled

        if not task_store_sqlite_enabled():
            return not json_off
    except Exception:
        return not json_off
    if not isinstance(task, dict) or not str(task.get("id") or "").strip():
        return False
    try:
        from runtime.admission_store import open_store
        from runtime.store_migration import legacy_task_to_spec

        spec, quarantine_reason = legacy_task_to_spec(task)
        if spec is None:
            return False
        store = open_store()
        admitted = store.admit(spec, enqueue_outbox=False)
        mapped = str(spec.get("status") or "").strip() or admitted.status
        # Refresh status + spec_json on every dual-write so updates stay honest.
        store.set_status(
            admitted.task_id,
            mapped,
            event_type="legacy_mirror",
            public={
                "reason": reason,
                "legacy_status": task.get("status"),
                "created": bool(admitted.created),
                "deduped": bool(admitted.deduped),
                "quarantine": quarantine_reason or "",
                "json_off": bool(json_off),
            },
            bump_version=bool(admitted.deduped and admitted.status != mapped),
            spec=spec,
        )
        return True
    except Exception:
        return False


def create_task(
    *,
    chat_id: str = "",
    run_id: str = "",
    title: str = "",
    goal: str = "",
    owner: str = "prometheus",
    plan: Optional[list[dict[str, Any]]] = None,
    next_action: str = "",
    pin: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    now = time.time()
    task = {
        "id": "tsk_" + uuid.uuid4().hex[:12],
        "chat_id": chat_id or "",
        "run_id": run_id or "",
        "title": (title or goal or "Untitled task")[:160],
        "goal": (goal or "")[:2000],
        "owner": (owner or "prometheus")[:80],
        "status": TaskStatus.ACTIVE.value,
        "next_action": (next_action or "")[:400],
        "artifact": "",
        "plan": list(plan or []),
        "error": "",
        "resumable": True,
        # F10 / PR-07: monotonic version + sequence for immutable snapshots.
        "version": 1,
        "sequence": 0,
        "snapshot_id": "",
        "created_at": now,
        "updated_at": now,
    }
    # F22: optional first-pin-wins model pin (absent when unused).
    if isinstance(pin, dict):
        task["pin"] = dict(pin)
    with _LOCK:
        if not _json_off_active():
            existing = _read_path()
            try:
                if existing.is_file() and existing.stat().st_size > _TASKS_MAX:
                    return {"id": "", "error": "The task file is too large."}
            except OSError:
                pass
        data = _load()
        data["tasks"].insert(0, task)
        data["tasks"] = data["tasks"][:200]
        if not _save(data):
            return {"id": "", "error": "The task file could not be read."}
    try:
        from agents.task_machine import append_task_event, write_snapshot

        snap = write_snapshot(task, reason="created")
        task["snapshot_id"] = snap.snapshot_id
        with _LOCK:
            data = _load()
            for row in data.get("tasks") or []:
                if row.get("id") == task["id"]:
                    row["snapshot_id"] = snap.snapshot_id
                    _save(data)
                    break
        append_task_event(task["id"], "created", {"snapshot_id": snap.snapshot_id}, sequence=0)
    except Exception:
        pass
    mirrored = _mirror_task_to_sqlite(task, reason="created")
    if _json_off_active() and not mirrored:
        return {"id": "", "error": "The task store could not be written."}
    return _public(task)


def get_task(task_id: str) -> Optional[dict[str, Any]]:
    tid = (task_id or "").strip()
    if not tid:
        return None
    with _LOCK:
        for t in _load().get("tasks") or []:
            if t.get("id") == tid:
                return _public(t)
    return None


def get_task_by_run(run_id: str) -> Optional[dict[str, Any]]:
    rid = (run_id or "").strip()
    if not rid:
        return None
    with _LOCK:
        for t in _load().get("tasks") or []:
            if t.get("run_id") == rid:
                return _public(t)
    return None


def update_task(task_id: str, **fields: Any) -> Optional[dict[str, Any]]:
    """Update allowed fields. Status uses soft transitions by default.

    Pass ``strict_status=True`` (F10 / PR-07) to reject illegal edges with
    ``IllegalTransition`` instead of silently keeping the prior status.
    """
    tid = (task_id or "").strip()
    if not tid:
        return None
    strict_status = bool(fields.pop("strict_status", False))
    allowed = {
        "status",
        "owner",
        "next_action",
        "artifact",
        "plan",
        "error",
        "run_id",
        "title",
        "goal",
        "resumable",
        "chat_id",
        "cost_usd",
        "tokens_used",
        "version",
        "sequence",
        "snapshot_id",
        "budget",  # F10 spent step/replan counters frozen on budget halt
        "pin",  # F22 first-pin-wins; keep allowlisted when present
    }
    status_changed = False
    public: Optional[dict[str, Any]] = None
    with _LOCK:
        data = _load()
        for t in data.get("tasks") or []:
            if t.get("id") != tid:
                continue
            for k, v in fields.items():
                if k not in allowed:
                    continue
                if k == "status":
                    sv = str(v or "").strip().lower()
                    current = stored_task_status(t.get("status"))
                    if sv not in _STATUSES or current is None:
                        continue
                    if strict_status:
                        from agents.task_machine import assert_task_transition

                        nxt = assert_task_transition(current, sv)
                        if nxt.value != current.value:
                            t[k] = nxt.value
                            status_changed = True
                    else:
                        nxt = set_task_status(current, sv, strict=False)
                        if nxt.value != current.value:
                            status_changed = True
                        t[k] = nxt.value
                elif k == "pin":
                    # Freeze once: do not replace an existing pin with a later snapshot (F22).
                    if isinstance(t.get("pin"), dict):
                        continue
                    if isinstance(v, dict):
                        t[k] = dict(v)
                elif k == "budget":
                    if isinstance(v, dict):
                        t[k] = dict(v)
                else:
                    t[k] = v
            if status_changed:
                t["version"] = max(1, int(t.get("version") or 1)) + 1
                t["sequence"] = max(0, int(t.get("sequence") or 0)) + 1
            t["updated_at"] = time.time()
            _save(data)
            public = _public(t)
            break
        else:
            return None
    if status_changed and public is not None:
        try:
            from agents.task_machine import append_task_event, write_snapshot

            snap = write_snapshot(public, reason="update_task")
            with _LOCK:
                data = _load()
                for row in data.get("tasks") or []:
                    if row.get("id") == tid:
                        row["snapshot_id"] = snap.snapshot_id
                        _save(data)
                        public = _public(row)
                        break
            append_task_event(
                tid,
                "status_transition",
                {"status": public.get("status"), "snapshot_id": snap.snapshot_id},
                sequence=int(public.get("sequence") or 0),
            )
        except Exception:
            pass
    if public is not None:
        mirrored = _mirror_task_to_sqlite(public, reason="update_task")
        if _json_off_active() and not mirrored:
            return None
    return public


def transition_task(
    task_id: str,
    next_status: str,
    *,
    reason: str = "",
) -> dict[str, Any]:
    """Strict status change with version bump and immutable snapshot (PR-07)."""
    from agents.task_machine import append_task_event, transition_task_row, write_snapshot

    tid = (task_id or "").strip()
    if not tid:
        raise ValueError("task id required")
    public: Optional[dict[str, Any]] = None
    with _LOCK:
        data = _load()
        for t in data.get("tasks") or []:
            if t.get("id") != tid:
                continue
            # Snapshot I/O stays outside this lock (Lock is not re-entrant).
            updated = transition_task_row(t, next_status, reason=reason, persist_snapshot=False)
            t.clear()
            t.update(updated)
            _save(data)
            public = _public(t)
            break
        else:
            raise KeyError(f"unknown task: {tid}")
    assert public is not None
    try:
        snap = write_snapshot(public, reason=reason or "transition")
        public = {**public, "snapshot_id": snap.snapshot_id}
        with _LOCK:
            data = _load()
            for row in data.get("tasks") or []:
                if row.get("id") == tid:
                    row["snapshot_id"] = snap.snapshot_id
                    _save(data)
                    public = _public(row)
                    break
        append_task_event(
            tid,
            "status_transition",
            {
                "to": public.get("status"),
                "reason": reason,
                "snapshot_id": snap.snapshot_id,
            },
            sequence=int(public.get("sequence") or 0),
        )
    except Exception:
        pass
    mirrored = _mirror_task_to_sqlite(public, reason=reason or "transition")
    if _json_off_active() and not mirrored:
        raise RuntimeError("The task store could not be written.")
    return public


def list_tasks(
    *,
    chat_id: Optional[str] = None,
    open_only: bool = False,
    limit: int = 40,
) -> list[dict[str, Any]]:
    with _LOCK:
        items = [_public(t) for t in (_load().get("tasks") or [])]
    if chat_id:
        items = [t for t in items if t.get("chat_id") == chat_id]
    if open_only:
        items = [t for t in items if is_open_task(t.get("status"))]
    return items[: max(1, min(200, int(limit)))]


def pause_inflight() -> int:
    """Mark active runs as paused so they can resume after a crash/restart.

    Each paused row gets a version bump and an immutable snapshot (F10 crash hook).
    """
    n = 0
    paused_rows: list[dict[str, Any]] = []
    with _LOCK:
        data = _load()
        for t in data.get("tasks") or []:
            if stored_task_status(t.get("status")) != TaskStatus.ACTIVE:
                continue
            t["status"] = set_task_status(TaskStatus.ACTIVE, TaskStatus.PAUSED, strict=False).value
            t["next_action"] = t.get("next_action") or "Resume after restart"
            t["version"] = max(1, int(t.get("version") or 1)) + 1
            t["sequence"] = max(0, int(t.get("sequence") or 0)) + 1
            t["updated_at"] = time.time()
            # Freeze spent step/replan counters from the live agent thread when present.
            chat_id = str(t.get("chat_id") or "").strip()
            run_id = str(t.get("run_id") or "").strip()
            if chat_id and run_id:
                try:
                    from agents.agent_state import load_state

                    live = load_state(chat_id)
                    if (
                        str(live.get("run_id") or "").strip() == run_id
                        and isinstance(live.get("budget"), dict)
                    ):
                        t["budget"] = dict(live["budget"])
                except Exception:
                    pass
            paused_rows.append(dict(t))
            n += 1
        if n:
            _save(data)
    if paused_rows:
        try:
            from agents.task_machine import append_task_event, write_snapshot

            for row in paused_rows:
                snap = write_snapshot(row, reason="crash_pause")
                append_task_event(
                    str(row.get("id") or ""),
                    "crash_pause",
                    {"snapshot_id": snap.snapshot_id},
                    sequence=int(row.get("sequence") or 0),
                )
                with _LOCK:
                    data = _load()
                    for t in data.get("tasks") or []:
                        if t.get("id") == row.get("id"):
                            t["snapshot_id"] = snap.snapshot_id
                            _save(data)
                            row = dict(t)
                            break
                _mirror_task_to_sqlite(row, reason="crash_pause")
        except Exception:
            for row in paused_rows:
                _mirror_task_to_sqlite(row, reason="crash_pause")
    return n


def sync_from_agent_state(state: dict[str, Any], *, status: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Keep the matching task in sync with AgentState after each plan step."""
    run_id = (state.get("run_id") or "").strip()
    if not run_id:
        return None
    plan = list(state.get("plan") or [])
    next_action = ""
    for step in plan:
        step_status = str(step.get("status") or "")
        if step_status in (PlanStepStatus.ACTIVE, PlanStepStatus.PENDING):
            next_action = f"{step.get('agent') or 'prometheus'}: {step.get('goal') or ''}".strip()
            break
    findings = state.get("findings") or []
    pending = False
    try:
        from agents.hitl import list_pending

        pending = bool(list_pending(state.get("chat_id")))
    except Exception:
        pending = False
    public: Optional[dict[str, Any]] = None
    with _LOCK:
        data = _load()
        task = None
        for t in data.get("tasks") or []:
            if t.get("run_id") == run_id:
                task = t
                break
        if not task:
            return None
        current = stored_task_status(task.get("status"))
        if current in {TaskStatus.CANCELLED, TaskStatus.CANCELED}:
            return _public(task)
        if current is None:
            return _public(task)
        artifact = findings[-1][:400] if findings else task.get("artifact") or ""
        if status is None:
            derived = derive_task_status(
                plan,
                errors=state.get("errors") or [],
                pending_approval=pending,
                current=current,
            )
        else:
            explicit = stored_task_status(status)
            if explicit is None:
                return _public(task)
            derived = explicit
            if pending and derived in {TaskStatus.ACTIVE, TaskStatus.BLOCKED}:
                derived = TaskStatus.WAITING_APPROVAL
        task["status"] = set_task_status(current, derived, strict=False).value
        task["next_action"] = next_action[:400]
        task["artifact"] = artifact
        task["plan"] = plan
        task["error"] = (state.get("errors") or [""])[-1] if state.get("errors") else ""
        task["updated_at"] = time.time()
        _save(data)
        public = _public(task)
    if public is not None:
        _mirror_task_to_sqlite(public, reason="sync_from_agent_state")
    return public


def run_stop_blocks_resume(task: Optional[dict[str, Any]]) -> bool:
    """True when this task's run was already stopped by the user.

    An error or blocked task may still resume. The thread status is not a run:
    unfinished is not a stop.
    """
    if not isinstance(task, dict):
        return False
    status = stored_task_status(task.get("status"))
    if status in {TaskStatus.ERROR, TaskStatus.BLOCKED}:
        return False
    run_id = str(task.get("run_id") or "").strip()
    if not run_id:
        return False
    from agents.run_control import is_cancelled

    return bool(is_cancelled(run_id))


def resume_agents_for(task: Optional[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
    """Leftover steps when this task may resume.

    None leaves the supervisor plan alone: the row is missing, blank, or complete.
    An empty list means this resume id runs no step. A cancelled task returns
    that empty list, so a coding plan chosen for the same turn is dropped. A run
    that ``is_cancelled`` already ended does too, unless the task is still error
    or blocked.
    """
    if not isinstance(task, dict):
        return None
    status = stored_task_status(task.get("status"))
    if status in {TaskStatus.CANCELLED, TaskStatus.CANCELED}:
        return []
    if not task_can_resume(task.get("status")):
        return None
    if run_stop_blocks_resume(task):
        return []
    return remaining_plan(task)


def remaining_plan(task: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    open_steps = {
        PlanStepStatus.PENDING,
        PlanStepStatus.ACTIVE,
        PlanStepStatus.ERROR,
        PlanStepStatus.BLOCKED,
    }
    for i, step in enumerate(task.get("plan") or []):
        if str(step.get("status") or "") in open_steps:
            out.append(
                {
                    "index": i,
                    "agent": step.get("agent"),
                    "tool": step.get("tool") or step.get("agent"),
                    "skill": step.get("skill") or "",
                    "goal": step.get("goal") or task.get("goal"),
                }
            )
    return [
        x
        for x in out
        if x.get("goal") and (x.get("agent") or x.get("tool") or x.get("skill"))
    ]
