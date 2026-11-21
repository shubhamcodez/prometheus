"""Durable coding-task state machine. Only this module changes task state."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import Optional

STATES = (
    "CREATED",
    "CLASSIFIED",
    "AUTHORIZED",
    "DISCOVERING",
    "PROPOSING",
    "STAGING",
    "VERIFYING",
    "AWAITING_APPROVAL",
    "COMMITTING",
    "POSTCHECK",
    "COMPLETED",
    "BLOCKED",
    "CONFLICT",
    "FAILED",
    "CANCELLED",
)
_TERMINAL = frozenset({"COMPLETED", "BLOCKED", "CONFLICT", "FAILED", "CANCELLED"})
_NEXT = {
    "CREATED": {"CLASSIFIED"},
    "CLASSIFIED": {"AUTHORIZED"},
    "AUTHORIZED": {"DISCOVERING", "PROPOSING", "STAGING", "BLOCKED", "COMPLETED", "CANCELLED", "FAILED"},
    "DISCOVERING": {"PROPOSING", "STAGING", "BLOCKED", "FAILED", "CANCELLED"},
    "PROPOSING": {"STAGING", "AWAITING_APPROVAL", "VERIFYING", "FAILED", "CANCELLED"},
    "STAGING": {"VERIFYING", "CONFLICT", "FAILED"},
    "VERIFYING": {"COMMITTING", "AWAITING_APPROVAL", "CONFLICT", "FAILED"},
    "AWAITING_APPROVAL": {"COMMITTING", "CANCELLED", "FAILED"},
    "COMMITTING": {"POSTCHECK", "CONFLICT", "FAILED", "BLOCKED"},
    "POSTCHECK": {"COMPLETED", "FAILED"},
    "COMPLETED": set(),
    "BLOCKED": set(),
    "CONFLICT": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}
_EVENT_FOR = {
    "CREATED": "task.created",
    "AUTHORIZED": "task.authorized",
    "STAGING": "candidate.staged",
    "VERIFYING": "verification.completed",
    "COMMITTING": "commit.started",
    "POSTCHECK": "commit.completed",
    "COMPLETED": "commit.completed",
    "FAILED": "task.failed",
    "CANCELLED": "task.cancelled",
    "CONFLICT": "conflict",
    "BLOCKED": "task.failed",
}

_LOCK = threading.Lock()
_OPEN: dict[str, "TaskStore"] = {}
_BY_CHAT: dict[str, tuple[str, str]] = {}
_TASK: ContextVar[Optional["CodingTask"]] = ContextVar("coding_v2_task", default=None)


def task_db_path() -> Path:
    from config import data_root

    folder = data_root() / "coding_v2"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "tasks.sqlite"


class TransitionError(Exception):
    """An illegal or stale task transition. State is unchanged."""


_OUTCOMES = frozenset({"verified", "unverified", "conflict", "blocked", "cancelled", "failed"})
DEFAULT_MAX_REPAIRS = 3
DEFAULT_MAX_TOOL_CALLS = 30
DEFAULT_MAX_SECONDS = 120


def _default_budget() -> dict[str, int]:
    return {
        "max_repairs": DEFAULT_MAX_REPAIRS,
        "max_tool_calls": DEFAULT_MAX_TOOL_CALLS,
        "max_seconds": DEFAULT_MAX_SECONDS,
    }


class TaskView:
    def __init__(
        self,
        task_id: str,
        state: str,
        seq: int,
        digest: str = "",
        outcome: str = "",
        chat_id: str = "",
        policy: Optional[dict] = None,
        snapshot_id: str = "",
        budget: Optional[dict] = None,
        created_at: float = 0.0,
        repairs_used: int = 0,
        tool_calls_used: int = 0,
    ):
        self.id = task_id
        self.state = state
        self.seq = seq
        self.digest = digest
        self.outcome = outcome
        self.chat_id = chat_id
        self.policy = dict(policy or {})
        self.snapshot_id = snapshot_id
        self.budget = dict(budget or _default_budget())
        self.created_at = float(created_at or 0.0)
        self.repairs_used = int(repairs_used or 0)
        self.tool_calls_used = int(tool_calls_used or 0)

    @property
    def modify_live_repo(self) -> bool:
        return bool(self.policy.get("modify_live_repo"))

    def __repr__(self) -> str:
        return f"TaskView({self.id}, {self.state}, seq={self.seq})"


class TaskStore:
    """Append-only event log. The last row is the task state."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                task_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                event TEXT NOT NULL,
                state TEXT NOT NULL,
                attempt_id TEXT,
                payload TEXT NOT NULL DEFAULT '{}',
                PRIMARY KEY (task_id, seq)
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS attempts (
                task_id TEXT NOT NULL,
                attempt_id TEXT NOT NULL,
                state TEXT NOT NULL,
                seq INTEGER NOT NULL,
                PRIMARY KEY (task_id, attempt_id)
            )
            """
        )
        self._conn.commit()
        self._grants: set[tuple[str, str]] = set()
        self._writes: set[tuple[str, str]] = set()

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass
        _OPEN.pop(str(self.path), None)

    def __enter__(self) -> "TaskStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def create(
        self,
        goal: str,
        workspace: str,
        *,
        chat_id: str = "",
        policy: Optional[dict] = None,
        snapshot_id: str = "",
        budget: Optional[dict] = None,
    ) -> TaskView:
        task_id = uuid.uuid4().hex
        limits = _default_budget()
        if isinstance(budget, dict):
            for key in limits:
                if budget.get(key) is not None:
                    limits[key] = int(budget[key])
        payload: dict = {
            "goal": goal[:500],
            "workspace": workspace,
            "budget": limits,
            "created_at": time.time(),
            "repairs_used": 0,
            "tool_calls_used": 0,
        }
        if chat_id:
            payload["chat_id"] = chat_id
        if policy:
            payload["policy"] = policy
        if snapshot_id:
            payload["snapshot_id"] = snapshot_id
        self._append(
            task_id,
            seq=0,
            event="task.created",
            state="CREATED",
            attempt_id="create",
            payload=payload,
        )
        return self.load(task_id)

    def events(self, task_id: str) -> list[dict]:
        """Read the append-only event list. This does not change the task or the workspace."""
        rows = self._conn.execute(
            "SELECT seq, event FROM events WHERE task_id = ? ORDER BY seq ASC",
            (task_id,),
        ).fetchall()
        return [{"seq": int(row[0]), "name": str(row[1])} for row in rows]

    def load(self, task_id: str) -> TaskView:
        rows = self._conn.execute(
            "SELECT state, seq, payload FROM events WHERE task_id = ? ORDER BY seq ASC",
            (task_id,),
        ).fetchall()
        if not rows:
            raise TransitionError(f"unknown task {task_id}")
        policy = None
        snapshot_id = ""
        chat_id = ""
        outcome = ""
        digest = ""
        budget = None
        created_at = 0.0
        repairs_used = 0
        tool_calls_used = 0
        for _state, _seq, raw in rows:
            data = json.loads(raw or "{}")
            if policy is None and isinstance(data.get("policy"), dict):
                policy = data["policy"]
            if budget is None and isinstance(data.get("budget"), dict):
                budget = data["budget"]
            if not created_at and data.get("created_at"):
                created_at = float(data["created_at"])
            if not snapshot_id and data.get("snapshot_id"):
                snapshot_id = str(data["snapshot_id"])
            if not chat_id and data.get("chat_id"):
                chat_id = str(data["chat_id"])
            if data.get("outcome"):
                outcome = str(data["outcome"])
            if data.get("digest"):
                digest = str(data["digest"])
            if "repairs_used" in data:
                repairs_used = int(data["repairs_used"])
            if "tool_calls_used" in data:
                tool_calls_used = int(data["tool_calls_used"])
        state, seq, _raw = rows[-1]
        return TaskView(
            task_id,
            state,
            int(seq),
            digest,
            outcome,
            chat_id,
            policy,
            snapshot_id,
            budget,
            created_at,
            repairs_used,
            tool_calls_used,
        )

    def follow_ups(self, task_id: str) -> list[str]:
        """Queued follow-up text. Reading this list does not write a file."""
        rows = self._conn.execute(
            "SELECT payload FROM events WHERE task_id = ? AND event = ? ORDER BY seq ASC",
            (task_id, "task.follow_up"),
        ).fetchall()
        found: list[str] = []
        for (raw,) in rows:
            data = json.loads(raw or "{}")
            text = str(data.get("text") or "")
            if text:
                found.append(text)
        return found

    def queue_follow_up(self, task_id: str, text: str) -> list[str]:
        """Record a follow-up. A terminal task is left unchanged and does not throw."""
        current = self.load(task_id)
        if current.state in _TERMINAL:
            return self.follow_ups(task_id)
        message = str(text or "")
        with _LOCK:
            current = self.load(task_id)
            if current.state in _TERMINAL:
                return self.follow_ups(task_id)
            self._append(
                task_id,
                seq=current.seq + 1,
                event="task.follow_up",
                state=current.state,
                attempt_id=f"follow:{current.seq + 1}",
                payload={"text": message[:4000]},
            )
        return self.follow_ups(task_id)

    def pin_snapshot(self, task_id: str, snapshot_id: str) -> TaskView:
        """Keep the first snapshot id. A later id does not replace it."""
        current = self.load(task_id)
        incoming = str(snapshot_id or "").strip()
        if current.snapshot_id or not incoming or current.state in _TERMINAL:
            return current
        with _LOCK:
            current = self.load(task_id)
            if current.snapshot_id or current.state in _TERMINAL:
                return current
            self._append(
                task_id,
                seq=current.seq + 1,
                event="task.snapshot",
                state=current.state,
                attempt_id=f"snapshot:{current.seq + 1}",
                payload={"snapshot_id": incoming},
            )
        return self.load(task_id)

    def fail_for_budget(self, task_id: str) -> TaskView:
        """Move a live task to FAILED and record outcome failed. A terminal task stays."""
        view = self.load(task_id)
        if view.state in _TERMINAL:
            return view
        guard = 0
        while "FAILED" not in _NEXT.get(view.state, set()) and view.state not in _TERMINAL and guard < 6:
            guard += 1
            if view.state == "CREATED":
                nxt = "CLASSIFIED"
            elif view.state == "CLASSIFIED":
                nxt = "AUTHORIZED"
            else:
                break
            view = self.transition(
                task_id,
                nxt,
                attempt_id=f"budget:{view.seq}:{nxt}",
                expected_seq=view.seq,
            )
        view = self.load(task_id)
        if view.state not in _TERMINAL and "FAILED" in _NEXT.get(view.state, set()):
            view = self.transition(
                task_id,
                "FAILED",
                attempt_id=f"budget:{view.seq}:failed",
                expected_seq=view.seq,
            )
        view = self.load(task_id)
        if view.outcome != "failed":
            view = self.record_outcome(task_id, "failed")
        return view

    def admit(self, task_id: str, kind: str) -> bool:
        """Allow one repair, commit, or script run. False means do not perform it."""
        view = self.load(task_id)
        if view.state in _TERMINAL:
            return False
        limits = _default_budget()
        limits.update({key: int(view.budget.get(key, limits[key])) for key in limits})
        if kind in {"commit", "run_script"} and view.created_at:
            if time.time() - view.created_at > limits["max_seconds"]:
                self.fail_for_budget(task_id)
                return False
        if kind == "repair":
            if view.repairs_used + 1 > limits["max_repairs"]:
                self.fail_for_budget(task_id)
                return False
            repairs = view.repairs_used + 1
            tools = view.tool_calls_used
        else:
            if view.tool_calls_used + 1 > limits["max_tool_calls"]:
                self.fail_for_budget(task_id)
                return False
            repairs = view.repairs_used
            tools = view.tool_calls_used + 1
        current = self.load(task_id)
        if current.state in _TERMINAL:
            return False
        self._append(
            task_id,
            seq=current.seq + 1,
            event="task.budget",
            state=current.state,
            attempt_id=f"budget:{kind}:{current.seq + 1}",
            payload={"repairs_used": repairs, "tool_calls_used": tools},
        )
        return True

    def transition(
        self,
        task_id: str,
        to_state: str,
        *,
        attempt_id: str,
        expected_seq: int,
        digest: str = "",
    ) -> TaskView:
        """Move the task. A repeated attempt id returns the current view and writes nothing."""
        if to_state not in STATES:
            raise TransitionError(f"unknown state {to_state}")
        with _LOCK:
            current = self.load(task_id)
            prior = self._conn.execute(
                "SELECT state, seq FROM attempts WHERE task_id = ? AND attempt_id = ?",
                (task_id, attempt_id),
            ).fetchone()
            if prior is not None:
                return current
            if int(expected_seq) != current.seq:
                raise TransitionError(f"stale sequence {expected_seq}; task is at {current.seq}")
            if to_state not in _NEXT[current.state]:
                raise TransitionError(f"illegal transition {current.state} -> {to_state}")
            event = _EVENT_FOR.get(to_state, "task.failed")
            if to_state in {"CLASSIFIED", "DISCOVERING", "PROPOSING", "AWAITING_APPROVAL"}:
                event = "task.authorized" if to_state != "CLASSIFIED" else "task.created"
            self._append(
                task_id,
                seq=current.seq + 1,
                event=event,
                state=to_state,
                attempt_id=attempt_id,
                payload={
                    "digest": digest or current.digest,
                    "from": current.state,
                    "outcome": current.outcome,
                },
            )
            return self.load(task_id)

    def record_search(self, task_id: str, query: str, hit_count: int) -> TaskView:
        """Append search.completed. The task state stays where it is."""
        with _LOCK:
            current = self.load(task_id)
            if current.state in _TERMINAL:
                return current
            self._append(
                task_id,
                seq=current.seq + 1,
                event="search.completed",
                state=current.state,
                attempt_id=f"search:{current.seq + 1}",
                payload={
                    "digest": current.digest,
                    "outcome": current.outcome,
                    "query": (query or "")[:200],
                    "hits": int(hit_count),
                },
            )
            return self.load(task_id)

    def record_outcome(self, task_id: str, outcome: str) -> TaskView:
        """Store one of the honest outcome words. This does not enter COMPLETED."""
        word = outcome if outcome in _OUTCOMES else "failed"
        with _LOCK:
            current = self.load(task_id)
            if current.outcome == word:
                return current
            self._append(
                task_id,
                seq=current.seq + 1,
                event="task.outcome",
                state=current.state,
                attempt_id=f"outcome:{current.seq + 1}:{word}",
                payload={"digest": current.digest, "outcome": word},
            )
            return self.load(task_id)

    def _append(
        self,
        task_id: str,
        *,
        seq: int,
        event: str,
        state: str,
        attempt_id: str,
        payload: dict,
    ) -> None:
        body = json.dumps(payload, sort_keys=True)
        self._conn.execute(
            "INSERT INTO events (task_id, seq, event, state, attempt_id, payload) VALUES (?, ?, ?, ?, ?, ?)",
            (task_id, seq, event, state, attempt_id, body),
        )
        self._conn.execute(
            "INSERT OR REPLACE INTO attempts (task_id, attempt_id, state, seq) VALUES (?, ?, ?, ?)",
            (task_id, attempt_id, state, seq),
        )
        self._conn.commit()

    def prepare_commit(self, task_id: str, digest: str) -> str:
        """Walk to COMMITTING and grant this process one commit attempt."""
        view = self.load(task_id)
        attempt = uuid.uuid4().hex
        steps = {
            "CREATED": ("CLASSIFIED", "classified"),
            "CLASSIFIED": ("AUTHORIZED", "authorized"),
            "AUTHORIZED": ("STAGING", "staged"),
            "DISCOVERING": ("STAGING", "staged"),
            "PROPOSING": ("STAGING", "staged"),
            "STAGING": ("VERIFYING", "verified"),
            "VERIFYING": ("COMMITTING", "commit-start"),
        }
        guard = 0
        while view.state != "COMMITTING" and view.state not in _TERMINAL and guard < 8:
            guard += 1
            nxt = steps.get(view.state)
            if nxt is None:
                raise TransitionError(f"cannot commit from {view.state}")
            to_state, suffix = nxt
            view = self.transition(
                task_id,
                to_state,
                attempt_id=f"{attempt}:{suffix}",
                expected_seq=view.seq,
                digest=digest,
            )
        if view.state != "COMMITTING":
            raise TransitionError(f"commit was not authorized from {view.state}")
        self._grants.add((task_id, attempt))
        return attempt

    def grant_ok(self, task_id: str, attempt_id: str, digest: str) -> bool:
        view = self.load(task_id)
        if (task_id, attempt_id) in self._writes:
            return False
        if (task_id, attempt_id) not in self._grants:
            return False
        if view.state != "COMMITTING":
            return False
        if view.digest and digest and view.digest != digest:
            return False
        return True

    def observe_commit(
        self,
        task_id: str,
        attempt_id: str,
        status: str,
        digest: str = "",
        outcome: str = "",
    ) -> TaskView:
        self._grants.discard((task_id, attempt_id))
        view = self.load(task_id)
        if status == "committed":
            self._writes.add((task_id, attempt_id))
            if view.state == "COMMITTING":
                view = self.transition(
                    task_id,
                    "POSTCHECK",
                    attempt_id=f"{attempt_id}:post",
                    expected_seq=view.seq,
                    digest=digest,
                )
            # COMPLETED is only for a baseline check that passed. A scope-only write stays unverified.
            if outcome == "verified" and view.state == "POSTCHECK":
                view = self.transition(
                    task_id,
                    "COMPLETED",
                    attempt_id=f"{attempt_id}:done",
                    expected_seq=view.seq,
                    digest=digest,
                )
            word = "verified" if outcome == "verified" and view.state == "COMPLETED" else "unverified"
            return self.record_outcome(task_id, word)
        if status == "conflict" and view.state == "COMMITTING":
            self.transition(
                task_id,
                "CONFLICT",
                attempt_id=f"{attempt_id}:conflict",
                expected_seq=view.seq,
                digest=digest,
            )
            return self.record_outcome(task_id, "conflict")
        if status == "blocked" and view.state not in _TERMINAL and "BLOCKED" in _NEXT.get(view.state, set()):
            self.transition(
                task_id,
                "BLOCKED",
                attempt_id=f"{attempt_id}:blocked",
                expected_seq=view.seq,
                digest=digest,
            )
            return self.record_outcome(task_id, "blocked")
        if status == "cancelled" and view.state not in _TERMINAL and "CANCELLED" in _NEXT.get(view.state, set()):
            self.transition(
                task_id,
                "CANCELLED",
                attempt_id=f"{attempt_id}:cancelled",
                expected_seq=view.seq,
                digest=digest,
            )
            return self.record_outcome(task_id, "cancelled")
        if view.state not in _TERMINAL:
            self.transition(
                task_id,
                "FAILED",
                attempt_id=f"{attempt_id}:failed",
                expected_seq=view.seq,
                digest=digest,
            )
            return self.record_outcome(task_id, "failed")
        return view

    def finish_without_commit(self, task_id: str) -> TaskView:
        view = self.load(task_id)
        if view.state in _TERMINAL:
            return view
        if view.outcome in _OUTCOMES:
            return view
        guard = 0
        while view.state not in {"AUTHORIZED", "POSTCHECK"} and view.state not in _TERMINAL and guard < 6:
            guard += 1
            if view.state == "CREATED":
                nxt = "CLASSIFIED"
            elif view.state == "CLASSIFIED":
                nxt = "AUTHORIZED"
            else:
                break
            view = self.transition(
                task_id,
                nxt,
                attempt_id=f"readonly:{view.seq}:{nxt}",
                expected_seq=view.seq,
            )
        if view.state in _TERMINAL:
            return view
        return self.record_outcome(task_id, "unverified")

    def block(self, task_id: str) -> TaskView:
        view = self.load(task_id)
        if view.state in _TERMINAL:
            return view
        if "BLOCKED" not in _NEXT.get(view.state, set()):
            view = self.finish_without_commit(task_id)
            if view.state in _TERMINAL or view.outcome == "blocked":
                return view
        view = self.load(task_id)
        if view.state in _TERMINAL or "BLOCKED" not in _NEXT.get(view.state, set()):
            return view
        self.transition(
            task_id,
            "BLOCKED",
            attempt_id=f"blocked:{view.seq}",
            expected_seq=view.seq,
        )
        return self.record_outcome(task_id, "blocked")

    def cancel(self, task_id: str) -> TaskView:
        """Mark the task CANCELLED when that move is legal, and record the outcome."""
        view = self.load(task_id)
        if view.state == "CANCELLED":
            if view.outcome != "cancelled":
                return self.record_outcome(task_id, "cancelled")
            return view
        if view.state in _TERMINAL or "CANCELLED" not in _NEXT.get(view.state, set()):
            return view
        self.transition(
            task_id,
            "CANCELLED",
            attempt_id=f"cancel:{view.seq}",
            expected_seq=view.seq,
        )
        return self.record_outcome(task_id, "cancelled")


class CodingTask:
    """The one task for this coding turn."""

    def __init__(self, store: TaskStore, view: TaskView):
        self.store = store
        self.view = view

    @property
    def id(self) -> str:
        return self.view.id

    def refresh(self) -> TaskView:
        self.view = self.store.load(self.id)
        return self.view


def open_store(path: Optional[Path] = None) -> TaskStore:
    target = Path(path) if path is not None else task_db_path()
    key = str(target)
    found = _OPEN.get(key)
    if found is not None:
        return found
    store = TaskStore(target)
    _OPEN[key] = store
    return store


def start_turn(
    goal: str,
    workspace: str,
    *,
    path: Optional[Path] = None,
    chat_id: str = "",
    mode: Optional[str] = None,
    policy: object = None,
    snapshot_id: str = "",
    budget: Optional[dict] = None,
) -> CodingTask:
    """Open one task. The policy is recorded once, from the mode given here."""
    store = open_store(path)
    recorded = _policy_payload(policy, mode)
    view = store.create(
        goal,
        workspace,
        chat_id=chat_id,
        policy=recorded,
        snapshot_id=snapshot_id,
        budget=budget,
    )
    if chat_id:
        _BY_CHAT[str(chat_id)] = (str(store.path), view.id)
    return CodingTask(store, view)


def _policy_payload(policy: object, mode: Optional[str]) -> Optional[dict]:
    if policy is None and mode is not None:
        from coding_v2.policy import permission_policy_for_mode

        policy = permission_policy_for_mode(mode)
    if policy is None:
        return None
    if isinstance(policy, dict):
        return dict(policy)
    return {
        "mode": str(getattr(policy, "mode", "") or ""),
        "read_repo": bool(getattr(policy, "read_repo", False)),
        "execute_commands": bool(getattr(policy, "execute_commands", False)),
        "stage_edits": bool(getattr(policy, "stage_edits", False)),
        "modify_live_repo": bool(getattr(policy, "modify_live_repo", False)),
        "network_external": bool(getattr(policy, "network_external", False)),
    }


def _task_for_chat(chat_id: str) -> tuple[TaskStore, TaskView] | None:
    found = _BY_CHAT.get(str(chat_id or ""))
    if not found:
        return None
    path, task_id = found
    store = _OPEN.get(path)
    if store is None:
        store = open_store(Path(path))
    try:
        view = store.load(task_id)
    except TransitionError:
        return None
    return store, view


def has_open_coding_task(chat_id: str) -> bool:
    located = _task_for_chat(chat_id)
    if located is None:
        return False
    return located[1].state not in _TERMINAL


def queue_follow_up(chat_id: str, text: str) -> list[str]:
    """Queue text on the open task. A finished task is not restarted and does not throw.

    This does not build a new permission policy and does not write a file.
    """
    located = _task_for_chat(chat_id)
    if located is None:
        return []
    store, view = located
    if view.state in _TERMINAL:
        return store.follow_ups(view.id)
    return store.queue_follow_up(view.id, text)


def bind_task(task: Optional[CodingTask]):
    return _TASK.set(task)


def reset_task(token) -> None:
    if token is not None:
        _TASK.reset(token)


def current_task() -> Optional[CodingTask]:
    return _TASK.get()


def admit_task_action(kind: str) -> bool:
    """True when the bound task may do this action. No task means the caller is not budgeted."""
    task = _TASK.get()
    if task is None:
        return True
    allowed = task.store.admit(task.id, kind)
    task.refresh()
    return allowed


def note_outcome(outcome: str) -> None:
    """Record an honest outcome on the bound task. No task means the caller only has the report."""
    task = _TASK.get()
    if task is None:
        return
    try:
        task.view = task.store.record_outcome(task.id, outcome)
    except Exception:
        return


def note_search(query: str, hit_count: int) -> None:
    """Record search.completed on the bound task. A search with no task still returns evidence."""
    task = _TASK.get()
    if task is None:
        return
    try:
        task.view = task.store.record_search(task.id, query, hit_count)
    except Exception:
        return


def note_committed_attempt(task_id: str, attempt_id: str) -> None:
    """A successful commit uses up the attempt so a second call does not write again."""
    stores = []
    task = current_task()
    if task is not None and task.id == task_id:
        stores.append(task.store)
    for store in _OPEN.values():
        if store not in stores:
            stores.append(store)
    for store in stores:
        store._writes.add((task_id, attempt_id))
        store._grants.discard((task_id, attempt_id))


def commit_allowed(task_id: str, attempt_id: str, digest: str) -> bool:
    task = current_task()
    if task is None or task.id != task_id:
        for store in _OPEN.values():
            try:
                return store.grant_ok(task_id, attempt_id, digest)
            except TransitionError:
                continue
        return False
    return task.store.grant_ok(task_id, attempt_id, digest)
