"""F10 / PR-07 foundations: durable task machine, snapshots, budgets, outbox.

PR-08 SQLite WAL admission outbox lives in ``runtime.admission_store`` and is
exposed here as ``SqliteWalOutbox``. Default product path for snapshots is
``memory/task-snapshots/*.json``. Opt-in SQLite dual-write via
``PROMETHEUS_TASK_SNAPSHOTS_SQLITE`` / ``task_snapshots_sqlite`` (Wave65;
default **off**) mirrors ``write_snapshot`` into MigrationStore
``legacy_task_snapshots``. Opt-in JSON-off via
``PROMETHEUS_TASK_SNAPSHOTS_JSON_OFF`` / ``task_snapshots_json_off`` (Wave66;
default **off**; fail-closed without sqlite) skips those JSON files and makes
SQLite authoritative for ``latest_snapshot``. Default product path for events
is ``memory/task-events/*.jsonl``. Opt-in SQLite dual-write via
``PROMETHEUS_TASK_EVENTS_SQLITE`` / ``task_events_sqlite`` (Wave67; default
**off**) mirrors ``append_task_event`` into MigrationStore
``legacy_task_events`` (distinct from ``admission_store.task_events``). Opt-in
JSONL-off via ``PROMETHEUS_TASK_EVENTS_JSONL_OFF`` / ``task_events_jsonl_off``
(Wave68; default **off**; fail-closed without sqlite) skips those JSONL files
and makes SQLite authoritative for ``list_task_events``. This module freezes:

- immutable versioned task snapshots
- strict status transitions (IllegalTransition on illegal edges)
- step / specialist / replan budget gates that halt rather than silently continue
- outbox protocol (JSON file stub + SQLite WAL implementation)

Crash/resume stays on the existing ``agents.tasks`` store; snapshots are the
recoverable evidence trail. Automatic replan storms are refused by
``MAX_REPLAN_DEPTH``. Bounded automatic replan *admission* is ``admit_replan``
(event + budget); the router executes the returned plan. Does **not** claim
S1 Go, flip product defaults, or delete existing JSON.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional, Protocol

from agents.lifecycles._base import IllegalTransition
from agents.lifecycles.control import StopReason
from agents.lifecycles.task import (
    TaskStatus,
    normalize_task_status,
    set_task_status,
    stored_task_status,
    task_can_resume,
)

# Snapshot / event schema for this foundations cut. Bump when the on-disk shape changes.
SNAPSHOT_SCHEMA_VERSION = 1
EVENT_SCHEMA_VERSION = 1
MAX_REPLAN_DEPTH = 2
DEFAULT_MAX_STEPS = 20
DEFAULT_MAX_SPECIALISTS = 5

_LOCK = threading.Lock()


class BudgetExhausted(RuntimeError):
    """Raised when a step/specialist/replan budget would be exceeded."""

    def __init__(self, reason: str, *, stop_reason: str = StopReason.BUDGET_EXHAUSTED.value):
        super().__init__(reason)
        self.reason = reason
        self.stop_reason = stop_reason


@dataclass(frozen=True)
class TaskBudget:
    max_steps: int = DEFAULT_MAX_STEPS
    max_specialists: int = DEFAULT_MAX_SPECIALISTS
    steps_used: int = 0
    replans: int = 0
    max_replans: int = MAX_REPLAN_DEPTH

    def remaining_steps(self) -> int:
        return max(0, int(self.max_steps) - int(self.steps_used))

    def remaining_replans(self) -> int:
        return max(0, int(self.max_replans) - int(self.replans))

    def exhausted(self) -> bool:
        return self.remaining_steps() <= 0 or self.remaining_replans() < 0

    def as_dict(self) -> dict[str, int]:
        return {
            "max_steps": int(self.max_steps),
            "max_specialists": int(self.max_specialists),
            "steps_used": int(self.steps_used),
            "replans": int(self.replans),
            "max_replans": int(self.max_replans),
        }


@dataclass(frozen=True)
class TaskSnapshot:
    """Immutable point-in-time copy of a durable task row."""

    schema_version: int
    snapshot_id: str
    task_id: str
    version: int
    sequence: int
    status: str
    created_at: float
    payload: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "snapshot_id": self.snapshot_id,
            "task_id": self.task_id,
            "version": self.version,
            "sequence": self.sequence,
            "status": self.status,
            "created_at": self.created_at,
            "payload": deepcopy(self.payload),
        }


@dataclass
class TaskEvent:
    schema_version: int
    event_id: str
    task_id: str
    sequence: int
    kind: str
    created_at: float
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class OutboxStore(Protocol):
    """Outbox protocol — JSON stub or ``SqliteWalOutbox`` (PR-08 foundations)."""

    def enqueue(self, topic: str, payload: dict[str, Any], *, idempotency_key: str = "") -> str: ...

    def list_pending(self, *, limit: int = 40) -> list[dict[str, Any]]: ...

    def ack(self, entry_id: str) -> bool: ...


def normalize_budget(raw: Optional[dict[str, Any]] = None) -> TaskBudget:
    data = dict(raw or {})
    return TaskBudget(
        max_steps=max(1, int(data.get("max_steps") or DEFAULT_MAX_STEPS)),
        max_specialists=max(1, int(data.get("max_specialists") or DEFAULT_MAX_SPECIALISTS)),
        steps_used=max(0, int(data.get("steps_used") or 0)),
        replans=max(0, int(data.get("replans") or 0)),
        max_replans=max(0, int(data.get("max_replans") if data.get("max_replans") is not None else MAX_REPLAN_DEPTH)),
    )


def merge_budget(state_budget: Optional[dict], spec_budget: Optional[dict] = None) -> dict[str, int]:
    """Combine agent-state and task-spec budget fields without inventing headroom."""
    base = normalize_budget(state_budget).as_dict()
    if isinstance(spec_budget, dict):
        for key in ("max_steps", "max_specialists", "max_replans"):
            if key in spec_budget and spec_budget[key] is not None:
                base[key] = max(1 if key != "max_replans" else 0, int(spec_budget[key]))
    return base


def assert_budget_allows_step(budget: Optional[dict[str, Any]]) -> TaskBudget:
    """Refuse another plan step once ``steps_used`` has reached ``max_steps``."""
    current = normalize_budget(budget)
    if current.steps_used >= current.max_steps:
        raise BudgetExhausted(
            f"Step budget exhausted ({current.steps_used}/{current.max_steps}).",
            stop_reason=StopReason.BUDGET_EXHAUSTED.value,
        )
    return current


def assert_replan_allowed(budget: Optional[dict[str, Any]]) -> TaskBudget:
    """Refuse another replan once the hard depth is reached (no replan storms)."""
    current = normalize_budget(budget)
    if current.replans >= current.max_replans:
        raise BudgetExhausted(
            f"Replan depth exhausted ({current.replans}/{current.max_replans}).",
            stop_reason=StopReason.REPLAN_LIMIT.value,
        )
    return current


def clip_plan_to_specialist_budget(
    plan: list[dict[str, Any]],
    budget: Optional[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Drop surplus specialists so the plan cannot silently exceed the cap."""
    current = normalize_budget(budget)
    if not plan:
        return []
    return list(plan[: current.max_specialists])


def consume_step(budget: Optional[dict[str, Any]]) -> dict[str, int]:
    """Increment ``steps_used`` after a step starts; raise when already exhausted."""
    current = assert_budget_allows_step(budget)
    out = current.as_dict()
    out["steps_used"] = int(out["steps_used"]) + 1
    return out


def record_replan(budget: Optional[dict[str, Any]]) -> dict[str, int]:
    """Increment replan count after a bounded replan is admitted."""
    current = assert_replan_allowed(budget)
    out = current.as_dict()
    out["replans"] = int(out["replans"]) + 1
    return out


def admit_replan(
    state: dict[str, Any],
    *,
    reason: str,
    agents: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Admit one bounded automatic replan and persist evidence (F10 / S1).

    - Increments ``budget.replans`` via ``record_replan`` (raises ``BudgetExhausted``
      at the hard depth — no storms).
    - Appends a ``replan`` task event when ``task_id`` is known.
    - Optionally refreshes the durable task plan / next_action from ``agents``.

    Does **not** run specialists; the router executes the returned plan. Does
    **not** reset ``steps_used``. Does **not** elevate tool permissions.
    """
    out = dict(state or {})
    why = " ".join(str(reason or "").split()).strip() or "plan_stalled"
    budget = record_replan(out.get("budget") or {})
    out["budget"] = budget
    out["next_action"] = f"Replan ({why})"[:400]
    out["last_replan_reason"] = why[:200]

    plan_rows: list[dict[str, Any]] = []
    for i, item in enumerate(list(agents or [])):
        if not isinstance(item, dict):
            continue
        tool = str(item.get("tool") or item.get("agent") or "").strip()
        if not tool:
            continue
        plan_rows.append(
            {
                "id": i + 1,
                "goal": str(item.get("goal") or "")[:800],
                "status": "pending" if i else "active",
                "depends_on": [i] if i else [],
                "agent": tool,
                "tool": tool,
                "skill": str(item.get("skill") or "").strip(),
            }
        )
    if plan_rows:
        out["plan"] = plan_rows
        out["current_step"] = 1
        out["owner"] = plan_rows[0].get("agent") or out.get("owner") or "prometheus"

    try:
        from agents.agent_state import save_state

        save_state(out)
    except Exception:
        pass

    tid = str(out.get("task_id") or "").strip()
    if tid:
        try:
            from agents.tasks import get_task, update_task

            row = get_task(tid)
            if isinstance(row, dict):
                patch: dict[str, Any] = {
                    "budget": budget,
                    "next_action": out.get("next_action") or "",
                }
                if plan_rows:
                    patch["plan"] = plan_rows
                update_task(tid, **patch)
                refreshed = get_task(tid) or row
                append_task_event(
                    tid,
                    "replan",
                    {
                        "reason": why,
                        "budget": budget,
                        "agents": [
                            {
                                "tool": r.get("tool"),
                                "goal": r.get("goal"),
                            }
                            for r in plan_rows
                        ],
                        "snapshot_id": (refreshed or {}).get("snapshot_id") or "",
                    },
                    sequence=int((refreshed or {}).get("sequence") or 0),
                )
        except Exception:
            pass
    return out


def budget_stop_reason(state: dict[str, Any]) -> Optional[str]:
    """Return a stop reason when step or replan budgets are spent; else None.

    Spend-token caps stay in ``run_control.spend_ok`` / ``should_stop``.
    """
    budget = normalize_budget((state or {}).get("budget"))
    if budget.steps_used >= budget.max_steps:
        return StopReason.BUDGET_EXHAUSTED.value
    if budget.replans >= budget.max_replans:
        return StopReason.REPLAN_LIMIT.value
    return None


def is_budget_halt_reason(reason: object) -> bool:
    """True for hard step/replan budget stop reasons (not spend-cap / user-stop)."""
    value = str(reason or "").strip().lower()
    return value in {
        StopReason.BUDGET_EXHAUSTED.value,
        StopReason.REPLAN_LIMIT.value,
    }


def _list_task_events_from_sqlite(
    task_id: str, *, limit: int = 80
) -> list[dict[str, Any]]:
    """Seed task events from legacy_task_events (Wave68 JSONL-off)."""
    tid = (task_id or "").strip()
    if not tid:
        return []
    cap = max(1, min(500, int(limit)))
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        # Pull up to store max, then keep newest-last window like JSONL path.
        rows = store.list_product_task_events(task_id=tid, limit=500)
    except Exception:
        return []
    if not isinstance(rows, list):
        return []
    return rows[-cap:]


def list_task_events(task_id: str, *, limit: int = 80) -> list[dict[str, Any]]:
    """Read task events (newest last).

    Default / dual-write path reads ``memory/task-events/<task>.jsonl``. When
    ``task_events_jsonl_off`` is armed (Wave68; fail-closed without sqlite),
    SQLite ``legacy_task_events`` is product-authoritative and stale JSONL is
    ignored.
    """
    tid = (task_id or "").strip()
    if not tid:
        return []
    # Wave68: when JSONL-off is armed, SQLite is product-authoritative.
    if _task_events_jsonl_off_active():
        return _list_task_events_from_sqlite(tid, limit=limit)
    path = events_path(tid)
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    row = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        return []
    cap = max(1, min(500, int(limit)))
    return rows[-cap:]


def apply_budget_halt(state: dict[str, Any], *, reason: str = "") -> dict[str, Any]:
    """Persist an incomplete halt for step/replan budget exhaustion (F10 / S1).

    - Agent thread becomes unfinished (never complete).
    - Durable task is paused with the spent budget frozen on the row.
    - Snapshot + ``budget_halt`` event record the counters.
    - Idempotent when the same reason was already applied this turn.

    Does **not** reset ``steps_used`` / ``replans``. Spend-token caps stay in
    ``run_control``. LangGraph checkpointer + product ``ainvoke_with_config`` /
    ``get_product_router_graph`` live in ``runtime.graph_checkpointer`` /
    ``agents.graph_checkpoint``; this helper does not flip
    ``PROMETHEUS_GRAPH_CHECKPOINT``.
    """
    from agents.lifecycles.task import (
        AgentThreadStatus,
        TaskStatus,
        set_thread_status,
        stored_task_status,
    )

    out = dict(state or {})
    stop = str(reason or "").strip() or StopReason.BUDGET_EXHAUSTED.value
    if not is_budget_halt_reason(stop):
        stop = StopReason.BUDGET_EXHAUSTED.value
    if out.get("_budget_halt_applied") == stop:
        return out

    budget = normalize_budget(out.get("budget")).as_dict()
    out["budget"] = budget
    out["status"] = set_thread_status(
        out.get("status"), AgentThreadStatus.UNFINISHED, strict=False
    ).value
    out["last_status"] = AgentThreadStatus.UNFINISHED.value
    out["next_action"] = f"Stopped ({stop})"[:400]
    out["_budget_halt_applied"] = stop

    try:
        from agents.agent_state import save_state

        # Ephemeral turn marker stays in-memory only.
        persist = {k: v for k, v in out.items() if k != "_budget_halt_applied"}
        save_state(persist)
    except Exception:
        pass

    tid = str(out.get("task_id") or "").strip()
    if not tid:
        run_id = str(out.get("run_id") or "").strip()
        if run_id:
            try:
                from agents.tasks import get_task_by_run

                linked = get_task_by_run(run_id)
                if isinstance(linked, dict) and linked.get("id"):
                    tid = str(linked["id"])
                    out["task_id"] = tid
            except Exception:
                tid = ""

    if tid:
        try:
            from agents.tasks import get_task, transition_task, update_task

            row = get_task(tid)
            if isinstance(row, dict):
                cur = stored_task_status(row.get("status"))
                terminal = {
                    TaskStatus.COMPLETE,
                    TaskStatus.COMPLETED,
                    TaskStatus.CANCELLED,
                    TaskStatus.CANCELED,
                    TaskStatus.SKIPPED,
                }
                if cur not in terminal:
                    update_task(
                        tid,
                        budget=budget,
                        next_action=f"Stopped ({stop})"[:400],
                        error=f"budget_halt:{stop}"[:400],
                    )
                    if cur != TaskStatus.PAUSED:
                        transition_task(
                            tid,
                            TaskStatus.PAUSED.value,
                            reason=f"budget_halt:{stop}",
                        )
                    refreshed = get_task(tid) or row
                    append_task_event(
                        tid,
                        "budget_halt",
                        {
                            "reason": stop,
                            "budget": budget,
                            "status": (refreshed or {}).get("status"),
                            "snapshot_id": (refreshed or {}).get("snapshot_id") or "",
                        },
                        sequence=int((refreshed or {}).get("sequence") or 0),
                    )
        except Exception:
            pass
    return out


def assert_task_transition(current: object, next_status: object) -> TaskStatus:
    """Strict edge check — illegal pairs raise ``IllegalTransition``."""
    cur = stored_task_status(current)
    if cur is None:
        cur = normalize_task_status(current)
    return set_task_status(cur, next_status, strict=True)


def freeze_snapshot(task: dict[str, Any], *, reason: str = "") -> TaskSnapshot:
    """Build an immutable snapshot from a public task row (no mutation)."""
    if not isinstance(task, dict):
        raise TypeError("task must be a dict")
    tid = str(task.get("id") or "").strip()
    if not tid:
        raise ValueError("task id required for snapshot")
    version = max(1, int(task.get("version") or 1))
    sequence = max(0, int(task.get("sequence") or 0))
    payload = {k: deepcopy(v) for k, v in task.items() if not str(k).startswith("_")}
    if reason:
        payload["_snapshot_reason"] = reason[:200]
    return TaskSnapshot(
        schema_version=SNAPSHOT_SCHEMA_VERSION,
        snapshot_id="snap_" + uuid.uuid4().hex[:12],
        task_id=tid,
        version=version,
        sequence=sequence,
        status=str(task.get("status") or ""),
        created_at=time.time(),
        payload=payload,
    )


def _data_root() -> Path:
    from config import data_root

    return Path(data_root())


def snapshots_dir(task_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (task_id or "task"))
    return _data_root() / "memory" / "task-snapshots" / safe


def events_path(task_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (task_id or "task"))
    return _data_root() / "memory" / "task-events" / f"{safe}.jsonl"


def _task_snapshots_sqlite_enabled() -> bool:
    try:
        from config import task_snapshots_sqlite_enabled

        return bool(task_snapshots_sqlite_enabled())
    except Exception:
        return False


def _task_snapshots_json_off_active() -> bool:
    try:
        from config import task_snapshots_json_off_enabled

        return bool(task_snapshots_json_off_enabled())
    except Exception:
        return False


def _task_events_sqlite_enabled() -> bool:
    try:
        from config import task_events_sqlite_enabled

        return bool(task_events_sqlite_enabled())
    except Exception:
        return False


def _task_events_jsonl_off_active() -> bool:
    try:
        from config import task_events_jsonl_off_enabled

        return bool(task_events_jsonl_off_enabled())
    except Exception:
        return False


def _mirror_snapshot_to_sqlite(snap: TaskSnapshot) -> None:
    if not _task_snapshots_sqlite_enabled():
        return
    try:
        from runtime.store_migration import mirror_product_task_snapshot

        mirror_product_task_snapshot(snap.as_dict())
    except Exception:
        pass


def _mirror_event_to_sqlite(event: TaskEvent) -> None:
    if not _task_events_sqlite_enabled():
        return
    try:
        from runtime.store_migration import mirror_product_task_event

        mirror_product_task_event(event.as_dict())
    except Exception:
        pass


def _latest_snapshot_from_sqlite(task_id: str) -> Optional[dict[str, Any]]:
    """Seed latest snapshot from legacy_task_snapshots (Wave66 JSON-off)."""
    tid = (task_id or "").strip()
    if not tid:
        return None
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        row = store.latest_task_snapshot(tid)
    except Exception:
        return None
    if not isinstance(row, dict):
        return None
    return {k: v for k, v in row.items() if not str(k).startswith("_")}


def write_snapshot(task: dict[str, Any], *, reason: str = "") -> TaskSnapshot:
    """Persist one immutable snapshot and return it.

    Default / dual-write path writes ``memory/task-snapshots/`` JSON. When
    ``task_snapshots_sqlite`` is armed, also mirrors into MigrationStore
    ``legacy_task_snapshots`` (Wave65; default **off**). When
    ``task_snapshots_json_off`` is armed (Wave66; fail-closed without sqlite),
    JSON files are skipped and SQLite is the durable write.
    """
    snap = freeze_snapshot(task, reason=reason)
    # Wave66: JSON-off skips snapshot JSON; SQLite remains the durable write.
    if _task_snapshots_json_off_active():
        _mirror_snapshot_to_sqlite(snap)
        return snap
    folder = snapshots_dir(snap.task_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"v{snap.version}_{snap.snapshot_id}.json"
    tmp = path.with_suffix(".tmp")
    payload = json.dumps(snap.as_dict(), ensure_ascii=False, separators=(",", ":"))
    with _LOCK:
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(path)
    _mirror_snapshot_to_sqlite(snap)
    return snap


def latest_snapshot(task_id: str) -> Optional[dict[str, Any]]:
    # Wave66: when JSON-off is armed, SQLite is product-authoritative.
    if _task_snapshots_json_off_active():
        return _latest_snapshot_from_sqlite(task_id)
    folder = snapshots_dir(task_id)
    if not folder.is_dir():
        return None
    files = sorted(folder.glob("v*_snap_*.json"), key=lambda p: p.stat().st_mtime_ns)
    if not files:
        files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime_ns)
    if not files:
        return None
    try:
        data = json.loads(files[-1].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def append_task_event(
    task_id: str,
    kind: str,
    data: Optional[dict[str, Any]] = None,
    *,
    sequence: int = 0,
) -> TaskEvent:
    """Append a versioned task event.

    Default / dual-write path writes ``memory/task-events/<task>.jsonl``. When
    ``task_events_sqlite`` is armed, also mirrors into MigrationStore
    ``legacy_task_events`` (Wave67; default **off**). When
    ``task_events_jsonl_off`` is armed (Wave68; fail-closed without sqlite),
    JSONL files are skipped and SQLite is the durable write.
    Distinct from ``admission_store.task_events`` (PR-08 admission journal).
    """
    tid = (task_id or "").strip()
    if not tid:
        raise ValueError("task id required")
    event = TaskEvent(
        schema_version=EVENT_SCHEMA_VERSION,
        event_id="evt_" + uuid.uuid4().hex[:12],
        task_id=tid,
        sequence=max(0, int(sequence)),
        kind=(kind or "note")[:80],
        created_at=time.time(),
        data=dict(data or {}),
    )
    # Wave68: JSONL-off skips event JSONL; SQLite remains the durable write.
    if _task_events_jsonl_off_active():
        _mirror_event_to_sqlite(event)
        return event
    path = events_path(tid)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event.as_dict(), ensure_ascii=False, separators=(",", ":")) + "\n"
    with _LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
    _mirror_event_to_sqlite(event)
    return event


def transition_task_row(
    task: dict[str, Any],
    next_status: object,
    *,
    reason: str = "",
    persist_snapshot: bool = True,
) -> dict[str, Any]:
    """Apply a strict status transition, bump version/sequence, optional snapshot.

    Returns a new dict; the caller's original mapping is not mutated.
    """
    if not isinstance(task, dict):
        raise TypeError("task must be a dict")
    current = stored_task_status(task.get("status"))
    if current is None:
        raise IllegalTransition(f"unknown → {next_status}")
    nxt = assert_task_transition(current, next_status)
    out = deepcopy(task)
    out["status"] = nxt.value
    out["version"] = max(1, int(out.get("version") or 1)) + 1
    out["sequence"] = max(0, int(out.get("sequence") or 0)) + 1
    out["updated_at"] = time.time()
    if reason:
        out["next_action"] = reason[:400]
    if persist_snapshot and out.get("id"):
        snap = write_snapshot(out, reason=reason or f"{current.value}->{nxt.value}")
        out["snapshot_id"] = snap.snapshot_id
        append_task_event(
            str(out["id"]),
            "status_transition",
            {
                "from": current.value,
                "to": nxt.value,
                "reason": reason,
                "snapshot_id": snap.snapshot_id,
            },
            sequence=int(out["sequence"]),
        )
    return out


def resume_plan_after_blocked(task: Optional[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
    """Leftover steps for a blocked/open task. Complete/cancelled stay finished.

    Blocked plan steps remain in the leftover list so Resume cannot silently
    convert a blocked action into an approved one — the step stays blocked
    until a later turn re-runs it under current policy.
    """
    from agents.tasks import remaining_plan, resume_agents_for

    if not isinstance(task, dict):
        return None
    if not task_can_resume(task.get("status")):
        return resume_agents_for(task)
    leftover = resume_agents_for(task)
    if leftover is None:
        return None
    # Explicit check: blocked task with open steps must stay resumable.
    status = stored_task_status(task.get("status"))
    if status == TaskStatus.BLOCKED and not leftover:
        # Fall back to remaining_plan if filters dropped refs — still blocked.
        return remaining_plan(task)
    return leftover


class JsonFileOutbox:
    """File-backed outbox stub. PR-08 swaps this for SQLite WAL."""

    def __init__(self, root: Optional[Path] = None) -> None:
        self._root = Path(root) if root else None

    def _path(self) -> Path:
        base = self._root or (_data_root() / "memory" / "task-outbox")
        base.mkdir(parents=True, exist_ok=True)
        return base / "pending.json"

    def _load(self) -> list[dict[str, Any]]:
        path = self._path()
        if not path.is_file():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        rows = data.get("pending") if isinstance(data, dict) else None
        return list(rows) if isinstance(rows, list) else []

    def _save(self, rows: list[dict[str, Any]]) -> None:
        path = self._path()
        tmp = path.with_suffix(".tmp")
        payload = json.dumps({"pending": rows[-500:]}, ensure_ascii=False, separators=(",", ":"))
        with _LOCK:
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(path)

    def enqueue(self, topic: str, payload: dict[str, Any], *, idempotency_key: str = "") -> str:
        key = (idempotency_key or "").strip()
        rows = self._load()
        if key:
            for row in rows:
                if row.get("idempotency_key") == key:
                    return str(row.get("id") or "")
        entry_id = "out_" + uuid.uuid4().hex[:12]
        rows.append(
            {
                "id": entry_id,
                "topic": (topic or "task")[:80],
                "payload": dict(payload or {}),
                "idempotency_key": key,
                "created_at": time.time(),
            }
        )
        self._save(rows)
        return entry_id

    def list_pending(self, *, limit: int = 40) -> list[dict[str, Any]]:
        return self._load()[: max(1, min(200, int(limit)))]

    def ack(self, entry_id: str) -> bool:
        eid = (entry_id or "").strip()
        if not eid:
            return False
        rows = self._load()
        kept = [row for row in rows if row.get("id") != eid]
        if len(kept) == len(rows):
            return False
        self._save(kept)
        return True


class SqliteWalOutbox:
    """SQLite WAL outbox backed by ``runtime.admission_store`` (PR-08 foundations).

    Maps the lightweight ``OutboxStore`` protocol onto durable rows with
    ``pending → sending → sent`` semantics. TaskSpec admission uses the same DB.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        from runtime.admission_store import open_store

        self._path = Path(path) if path else None
        self._store = open_store(self._path, reuse=self._path is None)

    def enqueue(self, topic: str, payload: dict[str, Any], *, idempotency_key: str = "") -> str:
        key = (idempotency_key or "").strip()
        body = dict(payload or {})
        task_id = str(body.get("task_id") or "").strip()
        if not task_id:
            # Protocol callers may enqueue without a prior admit — synthesize a
            # durable task so the outbox FK stays honest.
            from agents.admission_task_spec import admit_task_spec, build_admission_task_spec

            spec = build_admission_task_spec(
                objective=str(body.get("objective") or body.get("goal") or topic or "outbox"),
                source="system",
                idempotency_key=key or ("outbox:" + uuid.uuid4().hex[:16]),
                conversation_id=str(body.get("chat_id") or ""),
            )
            result = admit_task_spec(spec, store=self._store, enqueue_outbox=False)
            task_id = result.task_id
        event_key = key or ("topic:" + (topic or "task") + ":" + uuid.uuid4().hex[:12])
        return self._store.enqueue_outbox(
            task_id=task_id,
            event_key=event_key,
            destination=(topic or "task.event")[:120],
            payload_ref=str(body.get("payload_ref") or task_id),
        )

    def list_pending(self, *, limit: int = 40) -> list[dict[str, Any]]:
        rows = self._store.list_outbox(status="pending", limit=limit)
        # Shape compatible with JsonFileOutbox consumers.
        return [
            {
                "id": r["id"],
                "topic": r.get("destination") or "task.event",
                "payload": {"task_id": r.get("task_id"), "payload_ref": r.get("payload_ref")},
                "idempotency_key": r.get("event_key") or "",
                "status": r.get("status"),
            }
            for r in rows
        ]

    def ack(self, entry_id: str) -> bool:
        return self._store.ack(entry_id)

    def claim_pending(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return self._store.claim_pending(limit=limit)

    def reclaim_stale(self, *, older_than_seconds: float = 60.0) -> int:
        return self._store.reclaim_stale(older_than_seconds=older_than_seconds)

    def close(self) -> None:
        self._store.close()


# Back-compat alias — prior tests expected a stub; foundations now ship WAL.
SqliteOutboxStub = SqliteWalOutbox


def default_outbox() -> OutboxStore:
    """Prefer JSON file outbox for legacy task_machine callers.

    Admission / S1 durable path should construct ``SqliteWalOutbox`` explicitly.
    """
    return JsonFileOutbox()
