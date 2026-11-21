"""SQLite WAL admission / outbox store (S1 / PR-08 foundations).

Persists admitted TaskSpecs and a transactional outbox under one DB:

- ``tasks`` — idempotent by ``idempotency_key`` (Master Spec §5.2)
- ``task_events`` — ``(task_id, seq)`` unique event journal
- ``outbox`` — ``pending → sending → sent`` with unique ``event_key``

Promise for this foundations cut: at-most-one task per idempotency key and
at-most-one outbox delivery per ``event_key`` after crash reclaim. JSON→SQLite
import foundations live in ``runtime.store_migration`` (dual-read; JSON stays
immutable). Product dual-write cutover is opt-in via
``PROMETHEUS_TASK_STORE_SQLITE`` / settings ``task_store_sqlite`` (default
**off**). JSON-off cutover (Wave52) is a second opt-in
(``PROMETHEUS_TASK_STORE_JSON_OFF``; requires sqlite on). Does **not** claim
S1 Go or flip writers off ``tasks.json`` by default.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

SCHEMA_VERSION = 1
DEFAULT_DB_NAME = "admission.sqlite"

_LOCK = threading.Lock()
_OPEN: dict[str, "AdmissionStore"] = {}

OUTBOX_PENDING = "pending"
OUTBOX_SENDING = "sending"
OUTBOX_SENT = "sent"

TASK_ADMITTED = "admitted"
TASK_QUEUED = "queued"
TASK_RUNNING = "running"
TASK_COMPLETED = "completed_verified"
TASK_FAILED = "failed"
TASK_BLOCKED = "blocked"
TASK_CANCELLED = "cancelled"


@dataclass
class AdmitResult:
    task_id: str
    created: bool
    deduped: bool
    status: str
    outbox_id: str = ""
    event_seq: int = 0
    spec: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "created": self.created,
            "deduped": self.deduped,
            "status": self.status,
            "outbox_id": self.outbox_id,
            "event_seq": self.event_seq,
            "spec": dict(self.spec),
        }


def default_db_path() -> Path:
    from config import data_root

    root = data_root() / "runtime"
    root.mkdir(parents=True, exist_ok=True)
    return root / DEFAULT_DB_NAME


def open_store(path: Optional[Path] = None, *, reuse: bool = True) -> "AdmissionStore":
    """Open (or reuse) an AdmissionStore at ``path``."""
    resolved = Path(path) if path else default_db_path()
    key = str(resolved.resolve()) if resolved.exists() else str(resolved)
    if not reuse:
        return AdmissionStore(resolved)
    with _LOCK:
        existing = _OPEN.get(key)
        if existing is not None and not existing.closed:
            return existing
        store = AdmissionStore(resolved)
        _OPEN[key] = store
        return store


def close_all_for_tests() -> None:
    with _LOCK:
        stores = list(_OPEN.values())
        _OPEN.clear()
    for store in stores:
        store.close()


class AdmissionStore:
    """Single-process SQLite WAL store for admission tasks + outbox."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._conn.close()
            except Exception:
                pass
        with _LOCK:
            for key, store in list(_OPEN.items()):
                if store is self:
                    _OPEN.pop(key, None)

    def __enter__(self) -> "AdmissionStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode").fetchone()
        return str(row[0] if row else "").lower()

    def schema_version(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
        return int(row["value"]) if row else 0

    def _migrate(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    profile_id TEXT,
                    source TEXT NOT NULL,
                    spec_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    status_version INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS task_events (
                    task_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    public_json TEXT NOT NULL,
                    artifact_ref TEXT,
                    schema_version INTEGER NOT NULL,
                    emitted_at TEXT NOT NULL,
                    PRIMARY KEY (task_id, seq),
                    FOREIGN KEY (task_id) REFERENCES tasks(id)
                );
                CREATE TABLE IF NOT EXISTS outbox (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    event_key TEXT NOT NULL UNIQUE,
                    destination TEXT NOT NULL,
                    payload_ref TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    retry_after TEXT,
                    delivered_at TEXT,
                    claimed_at TEXT,
                    FOREIGN KEY (task_id) REFERENCES tasks(id)
                );
                """
            )
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO meta(key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
            self._conn.commit()

    def admit(
        self,
        spec: dict[str, Any],
        *,
        destination: str = "task.admitted",
        enqueue_outbox: bool = True,
    ) -> AdmitResult:
        """Persist a TaskSpec idempotently; optionally enqueue an outbox row.

        Same ``idempotency_key`` returns the existing task (``deduped=True``)
        without inserting a second row or a second outbox event_key.
        """
        payload = dict(spec or {})
        key = str(payload.get("idempotency_key") or "").strip()
        if not key:
            raise ValueError("idempotency_key is required for durable admission")
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM tasks WHERE idempotency_key = ?", (key,)
            ).fetchone()
            if existing is not None:
                task = _row_to_task(existing)
                outbox_id = ""
                if enqueue_outbox:
                    outbox_id = self._ensure_outbox_locked(
                        task_id=task["id"],
                        event_key=f"admit:{key}",
                        destination=destination,
                        payload_ref=task["id"],
                        now=now,
                    )
                return AdmitResult(
                    task_id=task["id"],
                    created=False,
                    deduped=True,
                    status=str(task["status"]),
                    outbox_id=outbox_id,
                    event_seq=self._max_seq_locked(task["id"]),
                    spec=task.get("spec") or payload,
                )

            task_id = str(payload.get("task_id") or "").strip() or ("tsk_" + uuid.uuid4().hex[:16])
            payload["task_id"] = task_id
            payload.setdefault("version", 1)
            payload.setdefault("created_at", now)
            owner = str(payload.get("principal_id") or payload.get("owner_id") or "local")
            profile_id = str(payload.get("profile_id") or "") or None
            source = str(payload.get("source") or "system")
            status = str(payload.get("status") or TASK_ADMITTED)
            spec_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
            try:
                self._conn.execute(
                    """
                    INSERT INTO tasks(
                        id, owner_id, profile_id, source, spec_json, status,
                        status_version, created_at, updated_at, idempotency_key
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (
                        task_id,
                        owner,
                        profile_id,
                        source,
                        spec_json,
                        status,
                        now,
                        now,
                        key,
                    ),
                )
            except sqlite3.IntegrityError:
                # Lost a race on the unique idempotency key — treat as dedupe.
                existing = self._conn.execute(
                    "SELECT * FROM tasks WHERE idempotency_key = ?", (key,)
                ).fetchone()
                if existing is None:
                    raise
                task = _row_to_task(existing)
                outbox_id = ""
                if enqueue_outbox:
                    outbox_id = self._ensure_outbox_locked(
                        task_id=task["id"],
                        event_key=f"admit:{key}",
                        destination=destination,
                        payload_ref=task["id"],
                        now=now,
                    )
                self._conn.commit()
                return AdmitResult(
                    task_id=task["id"],
                    created=False,
                    deduped=True,
                    status=str(task["status"]),
                    outbox_id=outbox_id,
                    event_seq=self._max_seq_locked(task["id"]),
                    spec=task.get("spec") or payload,
                )

            seq = self._append_event_locked(
                task_id=task_id,
                event_type="admitted",
                public={"task_id": task_id, "idempotency_key": key, "source": source},
                now=now,
            )
            outbox_id = ""
            if enqueue_outbox:
                outbox_id = self._ensure_outbox_locked(
                    task_id=task_id,
                    event_key=f"admit:{key}",
                    destination=destination,
                    payload_ref=task_id,
                    now=now,
                )
            self._conn.commit()
            return AdmitResult(
                task_id=task_id,
                created=True,
                deduped=False,
                status=status,
                outbox_id=outbox_id,
                event_seq=seq,
                spec=payload,
            )

    def get_task(self, task_id: str) -> Optional[dict[str, Any]]:
        tid = (task_id or "").strip()
        if not tid:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        return _row_to_task(row) if row else None

    def set_status(
        self,
        task_id: str,
        status: str,
        *,
        event_type: str = "status_changed",
        public: Optional[dict[str, Any]] = None,
        bump_version: bool = True,
        spec: Optional[dict[str, Any]] = None,
    ) -> Optional[dict[str, Any]]:
        """Update task status (+ optional event / spec refresh). Returns refreshed row."""
        tid = (task_id or "").strip()
        nxt = (status or "").strip()
        if not tid or not nxt:
            return None
        now = _iso_now()
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            if row is None:
                return None
            cur_status = str(row["status"] or "")
            cur_version = int(row["status_version"] or 1)
            if cur_status == nxt and not public and spec is None:
                return _row_to_task(row)
            new_version = cur_version + 1 if bump_version and cur_status != nxt else cur_version
            if isinstance(spec, dict) and spec:
                payload = dict(spec)
                payload["status"] = nxt
                payload["task_id"] = tid
                spec_json = json.dumps(
                    payload, ensure_ascii=False, sort_keys=True, default=str
                )
            else:
                existing: dict[str, Any] = {}
                try:
                    loaded = json.loads(row["spec_json"] or "{}")
                    if isinstance(loaded, dict):
                        existing = loaded
                except (TypeError, json.JSONDecodeError):
                    existing = {}
                if existing:
                    existing["status"] = nxt
                spec_json = (
                    json.dumps(existing, ensure_ascii=False, sort_keys=True, default=str)
                    if existing
                    else row["spec_json"]
                )
            self._conn.execute(
                """
                UPDATE tasks
                SET status = ?, status_version = ?, updated_at = ?, spec_json = ?
                WHERE id = ?
                """,
                (nxt, new_version, now, spec_json, tid),
            )
            body = dict(public or {})
            body.setdefault("from", cur_status)
            body.setdefault("to", nxt)
            self._append_event_locked(
                task_id=tid,
                event_type=(event_type or "status_changed")[:80],
                public=body,
                now=now,
            )
            self._conn.commit()
            refreshed = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (tid,)
            ).fetchone()
        return _row_to_task(refreshed) if refreshed else None

    def get_by_idempotency(self, key: str) -> Optional[dict[str, Any]]:
        ik = (key or "").strip()
        if not ik:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE idempotency_key = ?", (ik,)
            ).fetchone()
        return _row_to_task(row) if row else None

    def list_legacy_mirrored_tasks(self, *, limit: int = 200) -> list[dict[str, Any]]:
        """Rows dual-written / migrated from product ``tasks.json`` (``legacy:task:*``).

        Used by Wave52 JSON-off product reads. Ordered newest ``updated_at`` first.
        """
        cap = max(1, min(500, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM tasks
                WHERE idempotency_key LIKE 'legacy:task:%'
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (cap,),
            ).fetchall()
        return [_row_to_task(r) for r in rows]

    def list_events(self, task_id: str, *, limit: int = 80) -> list[dict[str, Any]]:
        tid = (task_id or "").strip()
        if not tid:
            return []
        cap = max(1, min(500, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM task_events
                WHERE task_id = ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (tid, cap),
            ).fetchall()
        return [_row_to_event(r) for r in rows]

    def enqueue_outbox(
        self,
        *,
        task_id: str,
        event_key: str,
        destination: str,
        payload_ref: str = "",
    ) -> str:
        tid = (task_id or "").strip()
        key = (event_key or "").strip()
        if not tid or not key:
            raise ValueError("task_id and event_key are required")
        now = _iso_now()
        with self._lock:
            oid = self._ensure_outbox_locked(
                task_id=tid,
                event_key=key,
                destination=(destination or "task.event")[:120],
                payload_ref=(payload_ref or tid),
                now=now,
            )
            self._conn.commit()
            return oid

    def list_outbox(
        self,
        *,
        status: str = "",
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        cap = max(1, min(200, int(limit)))
        with self._lock:
            if status:
                rows = self._conn.execute(
                    """
                    SELECT * FROM outbox WHERE status = ?
                    ORDER BY id ASC LIMIT ?
                    """,
                    (status, cap),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM outbox ORDER BY id ASC LIMIT ?", (cap,)
                ).fetchall()
        return [_row_to_outbox(r) for r in rows]

    def claim_pending(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """Move ``pending`` rows to ``sending`` and return them."""
        now = _iso_now()
        cap = max(1, min(100, int(limit)))
        claimed: list[dict[str, Any]] = []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM outbox WHERE status = ?
                ORDER BY id ASC LIMIT ?
                """,
                (OUTBOX_PENDING, cap),
            ).fetchall()
            for row in rows:
                cur = self._conn.execute(
                    """
                    UPDATE outbox
                    SET status = ?, attempt = attempt + 1, claimed_at = ?
                    WHERE id = ? AND status = ?
                    """,
                    (OUTBOX_SENDING, now, row["id"], OUTBOX_PENDING),
                )
                if int(cur.rowcount or 0) > 0:
                    refreshed = self._conn.execute(
                        "SELECT * FROM outbox WHERE id = ?", (row["id"],)
                    ).fetchone()
                    if refreshed is not None:
                        claimed.append(_row_to_outbox(refreshed))
            self._conn.commit()
        return claimed

    def mark_sent(self, outbox_id: str) -> bool:
        oid = (outbox_id or "").strip()
        if not oid:
            return False
        now = _iso_now()
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE outbox
                SET status = ?, delivered_at = ?, claimed_at = NULL
                WHERE id = ? AND status IN (?, ?)
                """,
                (OUTBOX_SENT, now, oid, OUTBOX_PENDING, OUTBOX_SENDING),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def reclaim_stale(self, *, older_than_seconds: float = 60.0) -> int:
        """Return ``sending`` rows older than the lease to ``pending``."""
        floor = time.time() - max(0.0, float(older_than_seconds))
        floor_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(floor))
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE outbox
                SET status = ?, claimed_at = NULL
                WHERE status = ? AND claimed_at IS NOT NULL AND claimed_at <= ?
                """,
                (OUTBOX_PENDING, OUTBOX_SENDING, floor_iso),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def ack(self, outbox_id: str) -> bool:
        """Compatibility alias: treat ack as mark_sent."""
        return self.mark_sent(outbox_id)

    def _ensure_outbox_locked(
        self,
        *,
        task_id: str,
        event_key: str,
        destination: str,
        payload_ref: str,
        now: str,
    ) -> str:
        existing = self._conn.execute(
            "SELECT id FROM outbox WHERE event_key = ?", (event_key,)
        ).fetchone()
        if existing is not None:
            return str(existing["id"])
        oid = "out_" + uuid.uuid4().hex[:16]
        try:
            self._conn.execute(
                """
                INSERT INTO outbox(
                    id, task_id, event_key, destination, payload_ref,
                    status, attempt, retry_after, delivered_at, claimed_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, NULL, NULL, NULL)
                """,
                (oid, task_id, event_key, destination, payload_ref, OUTBOX_PENDING),
            )
        except sqlite3.IntegrityError:
            again = self._conn.execute(
                "SELECT id FROM outbox WHERE event_key = ?", (event_key,)
            ).fetchone()
            if again is None:
                raise
            return str(again["id"])
        return oid

    def _append_event_locked(
        self,
        *,
        task_id: str,
        event_type: str,
        public: dict[str, Any],
        now: str,
    ) -> int:
        seq = self._max_seq_locked(task_id) + 1
        self._conn.execute(
            """
            INSERT INTO task_events(
                task_id, seq, event_type, public_json, artifact_ref,
                schema_version, emitted_at
            ) VALUES (?, ?, ?, ?, NULL, ?, ?)
            """,
            (
                task_id,
                seq,
                event_type,
                json.dumps(public, ensure_ascii=False, sort_keys=True, default=str),
                SCHEMA_VERSION,
                now,
            ),
        )
        return seq

    def _max_seq_locked(self, task_id: str) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS m FROM task_events WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        return int(row["m"] if row else 0)


def _iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
    spec: dict[str, Any] = {}
    try:
        loaded = json.loads(row["spec_json"] or "{}")
        if isinstance(loaded, dict):
            spec = loaded
    except (TypeError, json.JSONDecodeError):
        spec = {}
    return {
        "id": row["id"],
        "owner_id": row["owner_id"],
        "profile_id": row["profile_id"],
        "source": row["source"],
        "status": row["status"],
        "status_version": int(row["status_version"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "idempotency_key": row["idempotency_key"],
        "spec": spec,
    }


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    public: dict[str, Any] = {}
    try:
        loaded = json.loads(row["public_json"] or "{}")
        if isinstance(loaded, dict):
            public = loaded
    except (TypeError, json.JSONDecodeError):
        public = {}
    return {
        "task_id": row["task_id"],
        "seq": int(row["seq"]),
        "event_type": row["event_type"],
        "public": public,
        "artifact_ref": row["artifact_ref"],
        "schema_version": int(row["schema_version"]),
        "emitted_at": row["emitted_at"],
    }


def _row_to_outbox(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "event_key": row["event_key"],
        "destination": row["destination"],
        "payload_ref": row["payload_ref"],
        "status": row["status"],
        "attempt": int(row["attempt"]),
        "retry_after": row["retry_after"],
        "delivered_at": row["delivered_at"],
        "claimed_at": row["claimed_at"],
    }
