"""JSON → SQLite store migration foundations (S1 / PR-08 / §18.3).

Launch-slice packs:

- Wave19: ``migration_000`` inventory/backup; ``migration_001`` tasks + effects
- Wave21: ``migration_002`` chat logs; ``migration_003`` memory items;
  ``migration_004`` prompt/identity overrides; ``migration_005`` approvals;
  durable conversation outbox is opt-in (``PROMETHEUS_CONVERSATION_OUTBOX_SQLITE``)
- Wave22: effect-ledger product dual-write is opt-in
  (``PROMETHEUS_EFFECT_LEDGER_SQLITE``); legacy import stays in this module
- Wave53: effect-ledger JSONL-off is opt-in
  (``PROMETHEUS_EFFECT_LEDGER_JSONL_OFF``; fail-closed without sqlite)
- Wave59: memory-items product dual-write is opt-in
  (``PROMETHEUS_MEMORY_ITEMS_SQLITE``); legacy import stays migration_003
- Wave60: memory-items JSONL-off is opt-in
  (``PROMETHEUS_MEMORY_ITEMS_JSONL_OFF``; fail-closed without sqlite)
- Wave61: bookmarks product dual-write is opt-in
  (``PROMETHEUS_BOOKMARKS_SQLITE``); JSON remains sole default writer
- Wave62: bookmarks JSON-off is opt-in
  (``PROMETHEUS_BOOKMARKS_JSON_OFF``; fail-closed without sqlite)
- Wave63: agent-state product dual-write is opt-in
  (``PROMETHEUS_AGENT_STATE_SQLITE``); JSON remains sole default writer
- Wave64: agent-state JSON-off is opt-in
  (``PROMETHEUS_AGENT_STATE_JSON_OFF``; fail-closed without sqlite)
- Wave65: task-snapshots product dual-write is opt-in
  (``PROMETHEUS_TASK_SNAPSHOTS_SQLITE``); JSON remains sole default writer
- Wave66: task-snapshots JSON-off is opt-in
  (``PROMETHEUS_TASK_SNAPSHOTS_JSON_OFF``; fail-closed without sqlite)
- Wave67: task-events product dual-write is opt-in
  (``PROMETHEUS_TASK_EVENTS_SQLITE``); JSONL remains sole default writer
- Wave68: task-events JSONL-off is opt-in
  (``PROMETHEUS_TASK_EVENTS_JSONL_OFF``; fail-closed without sqlite)
- Wave69: prompts/identity product dual-write is opt-in
  (``PROMETHEUS_PROMPTS_SQLITE``); markdown remains sole default writer
- Wave70: prompts/identity markdown-off is opt-in
  (``PROMETHEUS_PROMPTS_MD_OFF``; fail-closed without sqlite)
- Wave73: learning-store product dual-write is opt-in
  (``PROMETHEUS_LEARNING_SQLITE``); JSONL remains sole default writer
- Wave74: learning-store JSONL-off is opt-in
  (``PROMETHEUS_LEARNING_JSONL_OFF``; fail-closed without sqlite)
- Wave80: learning-consent product dual-write is opt-in
  (``PROMETHEUS_LEARNING_CONSENT_SQLITE``); ``consent.json`` remains sole
  default writer (separate from Wave73 JSONL ``legacy_learning_records``)
- Wave81: learning-consent JSON-off is opt-in
  (``PROMETHEUS_LEARNING_CONSENT_JSON_OFF``; fail-closed without sqlite)
- Wave82: memory-strength product dual-write is opt-in
  (``PROMETHEUS_MEMORY_STRENGTH_SQLITE``); ``strength.json`` remains sole
  default writer (separate from Wave59 ``legacy_memory_items``)
- Wave83: memory-strength JSON-off is opt-in
  (``PROMETHEUS_MEMORY_STRENGTH_JSON_OFF``; fail-closed without sqlite)
- Wave84: orchestrator-schedules product dual-write is opt-in
  (``PROMETHEUS_ORCHESTRATOR_SCHEDULES_SQLITE``); ``orchestrator_schedules.json``
  remains sole default writer (S2 always-on adjacency; separate from
  ``effect_ledger_sqlite``)
- Wave85: orchestrator-schedules JSON-off is opt-in
  (``PROMETHEUS_ORCHESTRATOR_SCHEDULES_JSON_OFF``; fail-closed without sqlite)
- Wave86: schedule-offers product dual-write is opt-in
  (``PROMETHEUS_SCHEDULE_OFFERS_SQLITE``); ``schedule_offers.json`` remains sole
  default writer (S2 standing-check offers; separate from
  ``orchestrator_schedules_sqlite``)
- Wave87: schedule-offers JSON-off is opt-in
  (``PROMETHEUS_SCHEDULE_OFFERS_JSON_OFF``; fail-closed without sqlite)

Does **not** claim S1/S2/S4 Go, auto-run on boot, delete JSON sources, or flip
product flags default-on. Invoke explicitly (tests / operator).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from runtime.admission_store import (
    TASK_ADMITTED,
    TASK_BLOCKED,
    TASK_CANCELLED,
    TASK_COMPLETED,
    TASK_FAILED,
    TASK_QUEUED,
    TASK_RUNNING,
    AdmissionStore,
    open_store,
)

SCHEMA_VERSION = 2
DEFAULT_DB_NAME = "store_migration.sqlite"
MIGRATION_000 = "migration_000"
MIGRATION_001_TASKS = "migration_001_tasks"
MIGRATION_001_EFFECTS = "migration_001_effects"
MIGRATION_002_CHATS = "migration_002_chats"
MIGRATION_003_MEMORY = "migration_003_memory"
MIGRATION_004_PROMPTS = "migration_004_prompts"
MIGRATION_005_APPROVALS = "migration_005_approvals"

_LOCK = threading.Lock()
_OPEN: dict[str, "MigrationStore"] = {}

# Legacy TaskStatus → admission status (Master Spec §5.2 / PR-07 adjacency).
_STATUS_MAP = {
    "pending": TASK_QUEUED,
    "active": TASK_RUNNING,
    "blocked": TASK_BLOCKED,
    "waiting_approval": TASK_BLOCKED,
    "paused": TASK_BLOCKED,
    "complete": TASK_COMPLETED,
    "completed": TASK_COMPLETED,
    "error": TASK_FAILED,
    "cancelled": TASK_CANCELLED,
    "canceled": TASK_CANCELLED,
    "skipped": TASK_CANCELLED,
}

# Records we refuse to import (quarantine; preserve history in report).
_UNSAFE_STATUSES = frozenset({"", "unknown", "undefined", "null"})


@dataclass
class InventoryFile:
    kind: str
    path: str
    exists: bool
    size: int = 0
    sha256: str = ""
    record_count: int = 0
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class InventoryReport:
    migration_step: str
    data_root: str
    created_at: str
    files: list[InventoryFile] = field(default_factory=list)
    conversation_outbox: dict[str, Any] = field(default_factory=dict)
    effect_ledger_product: dict[str, Any] = field(default_factory=dict)
    checksum: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "migration_step": self.migration_step,
            "data_root": self.data_root,
            "created_at": self.created_at,
            "files": [f.as_dict() for f in self.files],
            "conversation_outbox": dict(self.conversation_outbox),
            "effect_ledger_product": dict(self.effect_ledger_product),
            "checksum": self.checksum,
        }


@dataclass
class ImportResult:
    step: str
    imported: int = 0
    deduped: int = 0
    quarantined: int = 0
    skipped: int = 0
    task_ids: list[str] = field(default_factory=list)
    quarantine: list[dict[str, Any]] = field(default_factory=list)
    source_path: str = ""
    source_sha256: str = ""
    source_unchanged: bool = True

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def default_migration_db_path(root: Optional[Path] = None) -> Path:
    from config import data_root

    base = Path(root) if root is not None else data_root()
    dest = base / "runtime"
    dest.mkdir(parents=True, exist_ok=True)
    return dest / DEFAULT_DB_NAME


def open_migration_store(path: Optional[Path] = None, *, reuse: bool = True) -> "MigrationStore":
    resolved = Path(path) if path else default_migration_db_path()
    key = str(resolved.resolve()) if resolved.exists() else str(resolved)
    if not reuse:
        return MigrationStore(resolved)
    with _LOCK:
        existing = _OPEN.get(key)
        if existing is not None and not existing.closed:
            return existing
        store = MigrationStore(resolved)
        _OPEN[key] = store
        return store


def close_all_for_tests() -> None:
    with _LOCK:
        stores = list(_OPEN.values())
        _OPEN.clear()
    for store in stores:
        store.close()


class MigrationStore:
    """Bookkeeping + legacy effect rows for JSON→SQLite foundations."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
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

    def schema_version(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
        return int(row["value"]) if row else 0

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode").fetchone()
        return str(row[0] if row else "").lower()

    def _migrate(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS migration_runs (
                    id TEXT PRIMARY KEY,
                    step TEXT NOT NULL,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    report_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS inventory_files (
                    run_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    path TEXT NOT NULL,
                    exists_flag INTEGER NOT NULL,
                    size INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    record_count INTEGER NOT NULL,
                    note TEXT NOT NULL,
                    PRIMARY KEY (run_id, kind, path)
                );
                CREATE TABLE IF NOT EXISTS legacy_effects (
                    id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    channel TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    status TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS quarantine (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS legacy_chat_messages (
                    id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    role TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    UNIQUE (chat_id, message_id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_legacy_chat_idem
                    ON legacy_chat_messages(chat_id, idempotency_key)
                    WHERE idempotency_key != '';
                CREATE TABLE IF NOT EXISTS legacy_chat_meta (
                    chat_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS legacy_memory_items (
                    id TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL UNIQUE,
                    tombstoned INTEGER NOT NULL,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS legacy_prompts (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    path TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    body TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    UNIQUE (kind, path)
                );
                CREATE TABLE IF NOT EXISTS legacy_approvals (
                    id TEXT PRIMARY KEY,
                    approval_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS legacy_bookmarks (
                    id TEXT PRIMARY KEY,
                    bookmark_id TEXT NOT NULL UNIQUE,
                    chat_id TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS legacy_agent_state (
                    id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL UNIQUE,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS legacy_task_snapshots (
                    id TEXT PRIMARY KEY,
                    snapshot_id TEXT NOT NULL UNIQUE,
                    task_id TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    sequence INTEGER NOT NULL DEFAULT 0,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_legacy_task_snapshots_task
                    ON legacy_task_snapshots(task_id, version DESC, sequence DESC);
                CREATE TABLE IF NOT EXISTS legacy_task_events (
                    id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL UNIQUE,
                    task_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL DEFAULT 0,
                    kind TEXT NOT NULL DEFAULT '',
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_legacy_task_events_task
                    ON legacy_task_events(task_id, sequence ASC, imported_at ASC);
                CREATE TABLE IF NOT EXISTS legacy_learning_records (
                    id TEXT PRIMARY KEY,
                    record_id TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_legacy_learning_owner
                    ON legacy_learning_records(owner_id, kind, imported_at ASC);
                CREATE TABLE IF NOT EXISTS legacy_learning_consents (
                    id TEXT PRIMARY KEY,
                    consent_id TEXT NOT NULL UNIQUE,
                    owner_id TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_legacy_learning_consents_owner
                    ON legacy_learning_consents(owner_id, imported_at ASC);
                CREATE TABLE IF NOT EXISTS legacy_memory_strength (
                    id TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL UNIQUE,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS legacy_orchestrator_schedules (
                    id TEXT PRIMARY KEY,
                    schedule_id TEXT NOT NULL UNIQUE,
                    chat_id TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_legacy_orch_sched_chat
                    ON legacy_orchestrator_schedules(chat_id, imported_at ASC);
                CREATE TABLE IF NOT EXISTS legacy_schedule_offers (
                    id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL UNIQUE,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_legacy_schedule_offers_imported
                    ON legacy_schedule_offers(imported_at ASC);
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
            else:
                try:
                    current = int(row["value"])
                except (TypeError, ValueError):
                    current = 0
                if current < SCHEMA_VERSION:
                    self._conn.execute(
                        "UPDATE meta SET value = ? WHERE key = 'schema_version'",
                        (str(SCHEMA_VERSION),),
                    )
            self._conn.commit()

    def record_run(self, step: str, status: str, report: dict[str, Any]) -> str:
        run_id = "mig_" + uuid.uuid4().hex[:16]
        now = _iso_now()
        body = json.dumps(report, ensure_ascii=False, sort_keys=True, default=str)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO migration_runs(
                    id, step, status, started_at, finished_at, report_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, step, status, now, now, body),
            )
            self._conn.commit()
        return run_id

    def save_inventory(self, run_id: str, report: InventoryReport) -> None:
        with self._lock:
            for item in report.files:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO inventory_files(
                        run_id, kind, path, exists_flag, size, sha256,
                        record_count, note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        item.kind,
                        item.path,
                        1 if item.exists else 0,
                        int(item.size),
                        item.sha256,
                        int(item.record_count),
                        item.note,
                    ),
                )
            self._conn.commit()

    def quarantine(self, *, kind: str, reason: str, payload: dict[str, Any]) -> str:
        qid = "q_" + uuid.uuid4().hex[:12]
        now = _iso_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO quarantine(id, kind, reason, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    qid,
                    kind,
                    reason,
                    json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str),
                    now,
                ),
            )
            self._conn.commit()
        return qid

    def import_effect_row(self, record: dict[str, Any]) -> tuple[bool, bool]:
        """Insert one ledger row. Returns (created, deduped)."""
        key = str(record.get("idempotency_key") or "").strip()
        if not key:
            return False, False
        eid = str(record.get("id") or "").strip() or ("eff_" + uuid.uuid4().hex[:12])
        now = _iso_now()
        body = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_effects WHERE idempotency_key = ?", (key,)
            ).fetchone()
            if existing is not None:
                return False, True
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_effects(
                        id, idempotency_key, channel, operation, status,
                        record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        eid,
                        key,
                        str(record.get("channel") or "external"),
                        str(record.get("operation") or "write"),
                        str(record.get("status") or "unknown"),
                        body,
                        now,
                    ),
                )
                self._conn.commit()
                return True, False
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return False, True

    def count_effects(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM legacy_effects").fetchone()
        return int(row["n"] if row else 0)

    def get_effect(self, idempotency_key: str) -> Optional[dict[str, Any]]:
        key = (idempotency_key or "").strip()
        if not key:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM legacy_effects WHERE idempotency_key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            return {"id": row["id"], "idempotency_key": row["idempotency_key"]}

    def import_chat_message(
        self,
        *,
        chat_id: str,
        message: dict[str, Any],
        provenance: str = "chat_json",
    ) -> tuple[str, Optional[dict[str, Any]]]:
        """Insert one chat message. Returns (outcome, quarantine_entry?).

        outcome: created | deduped | quarantine
        """
        cid = str(chat_id or "").strip()
        if not cid or not isinstance(message, dict):
            return "quarantine", {"reason": "invalid_message", "chat_id": cid, "row": message}
        mid = str(message.get("id") or "").strip()
        if not mid:
            return "quarantine", {"reason": "missing_message_id", "chat_id": cid, "row": message}
        try:
            seq = int(message.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        ikey = str(message.get("idempotency_key") or "").strip()[:200]
        role = str(message.get("role") or "")
        body = json.dumps(message, ensure_ascii=False, sort_keys=True, default=str)
        row_id = f"chat:{cid}:{mid}"
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id, record_json FROM legacy_chat_messages WHERE chat_id = ? AND message_id = ?",
                (cid, mid),
            ).fetchone()
            if existing is not None:
                return "deduped", None
            if ikey:
                by_key = self._conn.execute(
                    "SELECT id, message_id, record_json FROM legacy_chat_messages "
                    "WHERE chat_id = ? AND idempotency_key = ?",
                    (cid, ikey),
                ).fetchone()
                if by_key is not None and str(by_key["message_id"]) != mid:
                    return "quarantine", {
                        "reason": "idempotency_conflict",
                        "chat_id": cid,
                        "message_id": mid,
                        "existing_message_id": by_key["message_id"],
                        "idempotency_key": ikey,
                    }
            if seq > 0:
                by_seq = self._conn.execute(
                    "SELECT message_id FROM legacy_chat_messages WHERE chat_id = ? AND seq = ?",
                    (cid, seq),
                ).fetchone()
                if by_seq is not None and str(by_seq["message_id"]) != mid:
                    return "quarantine", {
                        "reason": "seq_conflict_review",
                        "chat_id": cid,
                        "seq": seq,
                        "message_id": mid,
                        "existing_message_id": by_seq["message_id"],
                    }
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_chat_messages(
                        id, chat_id, message_id, seq, idempotency_key, role,
                        record_json, provenance, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (row_id, cid, mid, seq, ikey, role, body, provenance, now),
                )
                self._conn.commit()
                return "created", None
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return "deduped", None

    def get_chat_message(self, chat_id: str, message_id: str) -> Optional[dict[str, Any]]:
        cid = (chat_id or "").strip()
        mid = (message_id or "").strip()
        if not cid or not mid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json, provenance FROM legacy_chat_messages "
                "WHERE chat_id = ? AND message_id = ?",
                (cid, mid),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"id": mid, "chat_id": cid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
            data["_provenance"] = row["provenance"]
        return data

    def count_chat_messages(self, chat_id: str = "") -> int:
        cid = (chat_id or "").strip()
        with self._lock:
            if cid:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM legacy_chat_messages WHERE chat_id = ?",
                    (cid,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM legacy_chat_messages"
                ).fetchone()
        return int(row["n"] if row else 0)

    def list_chat_messages(
        self, chat_id: str, *, limit: int = 2000
    ) -> list[dict[str, Any]]:
        """Ordered product messages for one chat (Wave54 JSONL-off seed)."""
        cid = (chat_id or "").strip()
        if not cid:
            return []
        lim = max(1, min(int(limit or 2000), 5000))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT record_json FROM legacy_chat_messages
                WHERE chat_id = ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (cid, lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                clean = {
                    k: v
                    for k, v in data.items()
                    if not str(k).startswith("_")
                }
                out.append(clean)
        return out

    def list_chat_ids(self, *, limit: int = 2000) -> list[str]:
        """Distinct chat_ids from messages and/or meta (Wave56/58 list_chats)."""
        lim = max(1, min(int(limit or 2000), 5000))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT chat_id FROM (
                    SELECT DISTINCT chat_id AS chat_id FROM legacy_chat_messages
                    UNION
                    SELECT chat_id AS chat_id FROM legacy_chat_meta
                )
                ORDER BY chat_id DESC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        out: list[str] = []
        for row in rows:
            cid = str(row["chat_id"] or "").strip()
            if cid:
                out.append(cid)
        return out

    def upsert_chat_meta(
        self,
        chat_id: str,
        *,
        title: str = "",
        record: Optional[dict[str, Any]] = None,
    ) -> bool:
        """Insert or replace chat header meta (Wave58 rename / empty create)."""
        cid = (chat_id or "").strip()
        if not cid:
            return False
        title_s = str(title or "")[:200]
        payload = dict(record) if isinstance(record, dict) else {}
        payload.setdefault("id", cid)
        payload["title"] = title_s
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO legacy_chat_meta(chat_id, title, record_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    title = excluded.title,
                    record_json = excluded.record_json,
                    updated_at = excluded.updated_at
                """,
                (cid, title_s, body, now),
            )
            self._conn.commit()
        return True

    def get_chat_meta(self, chat_id: str) -> Optional[dict[str, Any]]:
        """Return stored chat meta header, or None."""
        cid = (chat_id or "").strip()
        if not cid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT title, record_json, updated_at FROM legacy_chat_meta WHERE chat_id = ?",
                (cid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        out = dict(data)
        out["id"] = cid
        out["title"] = str(row["title"] if row["title"] is not None else out.get("title") or "")
        out["updated_at"] = row["updated_at"]
        return out

    def count_chat_meta(self, chat_id: str = "") -> int:
        cid = (chat_id or "").strip()
        with self._lock:
            if cid:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM legacy_chat_meta WHERE chat_id = ?",
                    (cid,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM legacy_chat_meta"
                ).fetchone()
        return int(row["n"] if row else 0)

    def delete_chat_meta(self, chat_id: str) -> int:
        """Remove legacy_chat_meta row for one chat. Returns 1 or 0."""
        cid = (chat_id or "").strip()
        if not cid:
            return 0
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_chat_meta WHERE chat_id = ?",
                (cid,),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def delete_chat_messages(self, chat_id: str) -> int:
        """Remove all legacy_chat_messages rows for one chat (Wave57 delete).

        Returns the number of message rows deleted. Empty/blank chat_id → 0.
        Does not remove ``legacy_chat_meta`` (call ``delete_chat_meta``).
        """
        cid = (chat_id or "").strip()
        if not cid:
            return 0
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_chat_messages WHERE chat_id = ?",
                (cid,),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def import_memory_item(
        self, item: dict[str, Any], *, tombstoned: bool = False
    ) -> tuple[str, Optional[dict[str, Any]]]:
        if not isinstance(item, dict):
            return "quarantine", {"reason": "not_a_dict", "row": item}
        iid = str(item.get("id") or "").strip()
        if not iid:
            return "quarantine", {"reason": "missing_id", "row": item}
        body = json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_memory_items WHERE item_id = ?", (iid,)
            ).fetchone()
            if existing is not None:
                return "deduped", None
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_memory_items(
                        id, item_id, tombstoned, record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    ("mem_" + uuid.uuid4().hex[:12], iid, 1 if tombstoned else 0, body, now),
                )
                self._conn.commit()
                return "created", None
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return "deduped", None

    def get_memory_item(self, item_id: str) -> Optional[dict[str, Any]]:
        iid = (item_id or "").strip()
        if not iid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json, tombstoned FROM legacy_memory_items WHERE item_id = ?",
                (iid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"id": iid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
            data["_tombstoned"] = bool(row["tombstoned"])
        return data

    def count_memory_items(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM legacy_memory_items"
            ).fetchone()
        return int(row["n"] if row else 0)

    def upsert_product_memory_item(
        self, item: dict[str, Any], *, tombstoned: bool = False
    ) -> dict[str, Any]:
        """Insert or replace one product memory row (Wave59 dual-write)."""
        if not isinstance(item, dict):
            return {"created": False, "updated": False, "reason": "not_a_dict"}
        iid = str(item.get("id") or "").strip()
        if not iid:
            return {"created": False, "updated": False, "reason": "missing_id"}
        clean = {
            k: v
            for k, v in item.items()
            if not str(k).startswith("_")
        }
        clean["id"] = iid
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        flag = 1 if tombstoned else 0
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_memory_items WHERE item_id = ?", (iid,)
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_memory_items
                    SET tombstoned = ?, record_json = ?, imported_at = ?
                    WHERE item_id = ?
                    """,
                    (flag, body, now, iid),
                )
                self._conn.commit()
                return {"created": False, "updated": True, "id": iid}
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_memory_items(
                        id, item_id, tombstoned, record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    ("mem_" + uuid.uuid4().hex[:12], iid, flag, body, now),
                )
                self._conn.commit()
                return {"created": True, "updated": False, "id": iid}
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def delete_memory_item(self, item_id: str) -> bool:
        """Remove one product memory row (Wave59 dual-write non-tombstone delete)."""
        iid = (item_id or "").strip()
        if not iid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_memory_items WHERE item_id = ?", (iid,)
            )
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def list_alive_memory_items(self, *, limit: int = 5000) -> list[dict[str, Any]]:
        """Non-tombstoned product memory rows (Wave59 dual-write / Wave60 JSONL-off)."""
        lim = max(1, min(int(limit or 5000), 20000))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT record_json FROM legacy_memory_items
                WHERE tombstoned = 0
                ORDER BY imported_at ASC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and str(data.get("id") or "").strip():
                clean = {
                    k: v
                    for k, v in data.items()
                    if not str(k).startswith("_")
                }
                out.append(clean)
        return out

    def upsert_product_memory_strength(
        self, item_id: str, record: dict[str, Any]
    ) -> dict[str, Any]:
        """Insert or replace one strength overlay row (Wave82 dual-write)."""
        iid = str(item_id or "").strip()
        if not iid:
            return {"created": False, "updated": False, "reason": "missing_id"}
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "not_a_dict"}
        clean = {
            k: v
            for k, v in record.items()
            if not str(k).startswith("_")
        }
        clean["item_id"] = iid
        try:
            clean["strength"] = float(clean.get("strength") or 1.0)
            clean["last_used"] = float(clean.get("last_used") or 0.0)
            clean["uses"] = int(clean.get("uses") or 0)
        except (TypeError, ValueError):
            return {"created": False, "updated": False, "reason": "invalid_fields"}
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_memory_strength WHERE item_id = ?", (iid,)
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_memory_strength
                    SET record_json = ?, imported_at = ?
                    WHERE item_id = ?
                    """,
                    (body, now, iid),
                )
                self._conn.commit()
                return {"created": False, "updated": True, "id": iid}
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_memory_strength(
                        id, item_id, record_json, imported_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    ("mst_" + uuid.uuid4().hex[:12], iid, body, now),
                )
                self._conn.commit()
                return {"created": True, "updated": False, "id": iid}
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def delete_memory_strength(self, item_id: str) -> bool:
        """Remove one strength overlay row (Wave82 dual-write)."""
        iid = (item_id or "").strip()
        if not iid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_memory_strength WHERE item_id = ?", (iid,)
            )
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def get_memory_strength(self, item_id: str) -> Optional[dict[str, Any]]:
        iid = (item_id or "").strip()
        if not iid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM legacy_memory_strength WHERE item_id = ?",
                (iid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"item_id": iid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
        return data

    def count_memory_strength(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM legacy_memory_strength"
            ).fetchone()
        return int(row["n"] if row else 0)

    def list_product_memory_strength(
        self, *, limit: int = 5000
    ) -> dict[str, dict[str, Any]]:
        """Strength overlay map for dual-write / JSON-off (Wave82/83)."""
        lim = max(1, min(int(limit or 5000), 20000))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT item_id, record_json FROM legacy_memory_strength
                ORDER BY imported_at ASC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            iid = str(row["item_id"] or "").strip()
            if not iid:
                continue
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            clean = {
                k: v
                for k, v in data.items()
                if not str(k).startswith("_") and k != "item_id"
            }
            out[iid] = clean
        return out

    def sync_product_memory_strength(
        self, data: dict[str, Any]
    ) -> dict[str, Any]:
        """Upsert strength map and purge SQLite ids not in the set (Wave82)."""
        if not isinstance(data, dict):
            return {"upserted": 0, "deleted": 0, "reason": "not_a_dict"}
        keep: set[str] = set()
        upserted = 0
        for key, rec in data.items():
            iid = str(key or "").strip()
            if not iid or not isinstance(rec, dict):
                continue
            keep.add(iid)
            result = self.upsert_product_memory_strength(iid, rec)
            if result.get("created") or result.get("updated"):
                upserted += 1
        deleted = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT item_id FROM legacy_memory_strength"
            ).fetchall()
            for row in rows:
                iid = str(row["item_id"] or "")
                if iid and iid not in keep:
                    self._conn.execute(
                        "DELETE FROM legacy_memory_strength WHERE item_id = ?",
                        (iid,),
                    )
                    deleted += 1
            if deleted:
                self._conn.commit()
        return {"upserted": upserted, "deleted": deleted, "kept": len(keep)}

    def import_prompt(
        self, *, kind: str, path: str, body: str, sha256: str
    ) -> tuple[str, Optional[dict[str, Any]]]:
        k = str(kind or "").strip()
        p = str(path or "").strip()
        if not k or not p:
            return "quarantine", {"reason": "missing_kind_or_path", "kind": k, "path": p}
        if body is None:
            return "quarantine", {"reason": "missing_body", "kind": k, "path": p}
        text = str(body)
        if "\x00" in text:
            return "quarantine", {"reason": "binary_nul", "kind": k, "path": p}
        now = _iso_now()
        row_id = "prm_" + hashlib.sha256(f"{k}:{p}".encode("utf-8")).hexdigest()[:16]
        with self._lock:
            existing = self._conn.execute(
                "SELECT id, sha256 FROM legacy_prompts WHERE kind = ? AND path = ?",
                (k, p),
            ).fetchone()
            if existing is not None:
                if str(existing["sha256"]) == sha256:
                    return "deduped", None
                # Preserve first approved import; conflict goes to quarantine.
                return "quarantine", {
                    "reason": "prompt_sha_conflict",
                    "kind": k,
                    "path": p,
                    "existing_sha256": existing["sha256"],
                    "new_sha256": sha256,
                }
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_prompts(
                        id, kind, path, sha256, body, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (row_id, k, p, sha256, text, now),
                )
                self._conn.commit()
                return "created", None
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return "deduped", None

    def get_prompt(self, kind: str, path: str = "") -> Optional[dict[str, Any]]:
        k = (kind or "").strip()
        p = (path or "").strip()
        if not k:
            return None
        with self._lock:
            if p:
                row = self._conn.execute(
                    "SELECT * FROM legacy_prompts WHERE kind = ? AND path = ?",
                    (k, p),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM legacy_prompts WHERE kind = ? ORDER BY path LIMIT 1",
                    (k,),
                ).fetchone()
        if row is None:
            return None
        return {
            "kind": row["kind"],
            "path": row["path"],
            "sha256": row["sha256"],
            "body": row["body"],
            "_source": "sqlite",
        }

    def count_prompts(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM legacy_prompts").fetchone()
        return int(row["n"] if row else 0)

    def upsert_product_prompt(
        self, *, kind: str, path: str, body: str, sha256: str = ""
    ) -> dict[str, Any]:
        """Insert or replace one product identity prompt (Wave69 dual-write).

        Unlike ``import_prompt`` (first-sha quarantine), product writes update
        body + sha when the Settings / ``write_identity`` path saves a file.
        """
        k = str(kind or "").strip()
        p = str(path or "").strip()
        if not k or not p:
            return {"created": False, "updated": False, "reason": "missing_kind_or_path"}
        if body is None:
            return {"created": False, "updated": False, "reason": "missing_body"}
        text = str(body)
        if "\x00" in text:
            return {"created": False, "updated": False, "reason": "binary_nul"}
        digest = (sha256 or "").strip() or hashlib.sha256(
            text.encode("utf-8")
        ).hexdigest()
        now = _iso_now()
        row_id = "prm_" + hashlib.sha256(f"{k}:{p}".encode("utf-8")).hexdigest()[:16]
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_prompts WHERE kind = ? AND path = ?",
                (k, p),
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_prompts
                    SET sha256 = ?, body = ?, imported_at = ?
                    WHERE kind = ? AND path = ?
                    """,
                    (digest, text, now, k, p),
                )
                self._conn.commit()
                return {
                    "created": False,
                    "updated": True,
                    "kind": k,
                    "path": p,
                    "sha256": digest,
                }
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_prompts(
                        id, kind, path, sha256, body, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (row_id, k, p, digest, text, now),
                )
                self._conn.commit()
                return {
                    "created": True,
                    "updated": False,
                    "kind": k,
                    "path": p,
                    "sha256": digest,
                }
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def list_product_prompts(self, *, limit: int = 32) -> list[dict[str, Any]]:
        """Return product dual-written identity prompts (Wave69)."""
        cap = max(1, min(int(limit or 32), 64))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT kind, path, sha256, body FROM legacy_prompts
                ORDER BY kind ASC, path ASC LIMIT ?
                """,
                (cap,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            out.append(
                {
                    "kind": row["kind"],
                    "path": row["path"],
                    "sha256": row["sha256"],
                    "body": row["body"],
                    "_source": "sqlite",
                }
            )
        return out

    def import_approval(self, record: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
        if not isinstance(record, dict):
            return "quarantine", {"reason": "not_a_dict", "row": record}
        aid = str(record.get("id") or "").strip()
        if not aid:
            return "quarantine", {"reason": "missing_id", "row": record}
        status = str(record.get("status") or "").strip().lower()
        if status in ("", "unknown", "undefined", "null"):
            return "quarantine", {"reason": f"unsafe_status:{status!r}", "row": record}
        kind = str(record.get("kind") or "")
        body = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_approvals WHERE approval_id = ?", (aid,)
            ).fetchone()
            if existing is not None:
                return "deduped", None
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_approvals(
                        id, approval_id, status, kind, record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    ("apr_" + uuid.uuid4().hex[:12], aid, status, kind, body, now),
                )
                self._conn.commit()
                return "created", None
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return "deduped", None

    def get_approval(self, approval_id: str) -> Optional[dict[str, Any]]:
        aid = (approval_id or "").strip()
        if not aid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM legacy_approvals WHERE approval_id = ?",
                (aid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"id": aid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
        return data

    def count_approvals(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM legacy_approvals"
            ).fetchone()
        return int(row["n"] if row else 0)

    def upsert_product_approval(self, record: dict[str, Any]) -> dict[str, Any]:
        """Insert or replace one product approval row (Wave55 dual-write / JSON-off)."""
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "not_a_dict"}
        aid = str(record.get("id") or "").strip()
        if not aid:
            return {"created": False, "updated": False, "reason": "missing_id"}
        status = str(record.get("status") or "").strip().lower() or "pending"
        kind = str(record.get("kind") or "")
        clean = {k: v for k, v in record.items() if k != "_execute" and not str(k).startswith("_")}
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_approvals WHERE approval_id = ?", (aid,)
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_approvals
                    SET status = ?, kind = ?, record_json = ?, imported_at = ?
                    WHERE approval_id = ?
                    """,
                    (status, kind, body, now, aid),
                )
                self._conn.commit()
                return {"created": False, "updated": True, "id": aid}
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_approvals(
                        id, approval_id, status, kind, record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    ("apr_" + uuid.uuid4().hex[:12], aid, status, kind, body, now),
                )
                self._conn.commit()
                return {"created": True, "updated": False, "id": aid}
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def list_pending_approvals(self, *, limit: int = 200) -> list[dict[str, Any]]:
        """Product pending approvals for JSON-off reload (Wave55)."""
        lim = max(1, min(int(limit or 200), 500))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT record_json FROM legacy_approvals
                WHERE lower(status) = 'pending'
                ORDER BY imported_at ASC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and str(data.get("id") or "").strip():
                clean = {
                    k: v
                    for k, v in data.items()
                    if not str(k).startswith("_")
                }
                out.append(clean)
        return out

    def upsert_product_bookmark(self, record: dict[str, Any]) -> dict[str, Any]:
        """Insert or replace one product bookmark row (Wave61 dual-write)."""
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "not_a_dict"}
        bid = str(record.get("id") or "").strip()
        if not bid:
            return {"created": False, "updated": False, "reason": "missing_id"}
        clean = {
            k: v
            for k, v in record.items()
            if not str(k).startswith("_")
        }
        clean["id"] = bid
        chat_id = str(clean.get("chat_id") or "")
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_bookmarks WHERE bookmark_id = ?", (bid,)
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_bookmarks
                    SET chat_id = ?, record_json = ?, imported_at = ?
                    WHERE bookmark_id = ?
                    """,
                    (chat_id, body, now, bid),
                )
                self._conn.commit()
                return {"created": False, "updated": True, "id": bid}
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_bookmarks(
                        id, bookmark_id, chat_id, record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    ("bmk_" + uuid.uuid4().hex[:12], bid, chat_id, body, now),
                )
                self._conn.commit()
                return {"created": True, "updated": False, "id": bid}
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def delete_bookmark(self, bookmark_id: str) -> bool:
        """Remove one product bookmark row (Wave61 dual-write delete)."""
        bid = (bookmark_id or "").strip()
        if not bid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_bookmarks WHERE bookmark_id = ?", (bid,)
            )
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def get_bookmark(self, bookmark_id: str) -> Optional[dict[str, Any]]:
        bid = (bookmark_id or "").strip()
        if not bid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM legacy_bookmarks WHERE bookmark_id = ?",
                (bid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"id": bid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
        return data

    def count_bookmarks(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM legacy_bookmarks"
            ).fetchone()
        return int(row["n"] if row else 0)

    def list_product_bookmarks(self, *, limit: int = 200) -> list[dict[str, Any]]:
        """Product bookmarks for dual-write / JSON-off reload (Wave61/62)."""
        lim = max(1, min(int(limit or 200), 500))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT record_json FROM legacy_bookmarks
                ORDER BY imported_at DESC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and str(data.get("id") or "").strip():
                clean = {
                    k: v
                    for k, v in data.items()
                    if not str(k).startswith("_")
                }
                out.append(clean)
        return out

    def sync_product_bookmarks(
        self, records: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Upsert current bookmarks and purge SQLite ids not in the set (Wave61)."""
        if not isinstance(records, list):
            return {"upserted": 0, "deleted": 0, "reason": "not_a_list"}
        keep: set[str] = set()
        upserted = 0
        for rec in records:
            if not isinstance(rec, dict):
                continue
            bid = str(rec.get("id") or "").strip()
            if not bid:
                continue
            keep.add(bid)
            result = self.upsert_product_bookmark(rec)
            if result.get("created") or result.get("updated"):
                upserted += 1
        deleted = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT bookmark_id FROM legacy_bookmarks"
            ).fetchall()
            for row in rows:
                bid = str(row["bookmark_id"] or "")
                if bid and bid not in keep:
                    self._conn.execute(
                        "DELETE FROM legacy_bookmarks WHERE bookmark_id = ?",
                        (bid,),
                    )
                    deleted += 1
            if deleted:
                self._conn.commit()
        return {"upserted": upserted, "deleted": deleted, "kept": len(keep)}

    def upsert_product_agent_state(self, record: dict[str, Any]) -> dict[str, Any]:
        """Insert or replace one product agent-state row (Wave63 dual-write)."""
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "not_a_dict"}
        chat_id = str(record.get("chat_id") or "").strip()
        if not chat_id:
            return {"created": False, "updated": False, "reason": "missing_chat_id"}
        clean = {
            k: v
            for k, v in record.items()
            if not str(k).startswith("_")
        }
        clean["chat_id"] = chat_id
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_agent_state WHERE chat_id = ?", (chat_id,)
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_agent_state
                    SET record_json = ?, imported_at = ?
                    WHERE chat_id = ?
                    """,
                    (body, now, chat_id),
                )
                self._conn.commit()
                return {"created": False, "updated": True, "chat_id": chat_id}
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_agent_state(
                        id, chat_id, record_json, imported_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    ("ast_" + uuid.uuid4().hex[:12], chat_id, body, now),
                )
                self._conn.commit()
                return {"created": True, "updated": False, "chat_id": chat_id}
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def delete_agent_state(self, chat_id: str) -> bool:
        """Remove one product agent-state row (Wave63 dual-write delete)."""
        cid = (chat_id or "").strip()
        if not cid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_agent_state WHERE chat_id = ?", (cid,)
            )
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def get_agent_state(self, chat_id: str) -> Optional[dict[str, Any]]:
        cid = (chat_id or "").strip()
        if not cid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM legacy_agent_state WHERE chat_id = ?",
                (cid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"chat_id": cid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
        return data

    def count_agent_states(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM legacy_agent_state"
            ).fetchone()
        return int(row["n"] if row else 0)

    def list_product_agent_states(self, *, limit: int = 200) -> list[dict[str, Any]]:
        """Product agent-state rows for dual-write / JSON-off (Wave63/64)."""
        lim = max(1, min(int(limit or 200), 500))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT record_json FROM legacy_agent_state
                ORDER BY imported_at DESC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and str(data.get("chat_id") or "").strip():
                clean = {
                    k: v
                    for k, v in data.items()
                    if not str(k).startswith("_")
                }
                out.append(clean)
        return out

    def upsert_product_task_snapshot(self, record: dict[str, Any]) -> dict[str, Any]:
        """Insert or replace one product task-snapshot row (Wave65 dual-write)."""
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "not_a_dict"}
        snapshot_id = str(record.get("snapshot_id") or "").strip()
        task_id = str(record.get("task_id") or "").strip()
        if not snapshot_id:
            return {"created": False, "updated": False, "reason": "missing_snapshot_id"}
        if not task_id:
            return {"created": False, "updated": False, "reason": "missing_task_id"}
        try:
            version = max(1, int(record.get("version") or 1))
        except (TypeError, ValueError):
            version = 1
        try:
            sequence = max(0, int(record.get("sequence") or 0))
        except (TypeError, ValueError):
            sequence = 0
        clean = {
            k: v
            for k, v in record.items()
            if not str(k).startswith("_")
        }
        clean["snapshot_id"] = snapshot_id
        clean["task_id"] = task_id
        clean["version"] = version
        clean["sequence"] = sequence
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_task_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_task_snapshots
                    SET task_id = ?, version = ?, sequence = ?,
                        record_json = ?, imported_at = ?
                    WHERE snapshot_id = ?
                    """,
                    (task_id, version, sequence, body, now, snapshot_id),
                )
                self._conn.commit()
                return {
                    "created": False,
                    "updated": True,
                    "snapshot_id": snapshot_id,
                    "task_id": task_id,
                }
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_task_snapshots(
                        id, snapshot_id, task_id, version, sequence,
                        record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "tsp_" + uuid.uuid4().hex[:12],
                        snapshot_id,
                        task_id,
                        version,
                        sequence,
                        body,
                        now,
                    ),
                )
                self._conn.commit()
                return {
                    "created": True,
                    "updated": False,
                    "snapshot_id": snapshot_id,
                    "task_id": task_id,
                }
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def get_task_snapshot(self, snapshot_id: str) -> Optional[dict[str, Any]]:
        sid = (snapshot_id or "").strip()
        if not sid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM legacy_task_snapshots WHERE snapshot_id = ?",
                (sid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"snapshot_id": sid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
        return data

    def latest_task_snapshot(self, task_id: str) -> Optional[dict[str, Any]]:
        """Highest version/sequence snapshot for one task (Wave65 dual-write)."""
        tid = (task_id or "").strip()
        if not tid:
            return None
        with self._lock:
            row = self._conn.execute(
                """
                SELECT record_json FROM legacy_task_snapshots
                WHERE task_id = ?
                ORDER BY version DESC, sequence DESC, imported_at DESC
                LIMIT 1
                """,
                (tid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            return None
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
            return data
        return None

    def count_task_snapshots(self, *, task_id: Optional[str] = None) -> int:
        with self._lock:
            if task_id:
                tid = str(task_id).strip()
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM legacy_task_snapshots WHERE task_id = ?",
                    (tid,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM legacy_task_snapshots"
                ).fetchone()
        return int(row["n"] if row else 0)

    def list_product_task_snapshots(
        self, *, task_id: Optional[str] = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        """Product task-snapshot rows for dual-write / future JSON-off (Wave65)."""
        lim = max(1, min(int(limit or 200), 500))
        with self._lock:
            if task_id:
                tid = str(task_id).strip()
                rows = self._conn.execute(
                    """
                    SELECT record_json FROM legacy_task_snapshots
                    WHERE task_id = ?
                    ORDER BY version DESC, sequence DESC, imported_at DESC
                    LIMIT ?
                    """,
                    (tid, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT record_json FROM legacy_task_snapshots
                    ORDER BY imported_at DESC
                    LIMIT ?
                    """,
                    (lim,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and str(data.get("snapshot_id") or "").strip():
                clean = {
                    k: v
                    for k, v in data.items()
                    if not str(k).startswith("_")
                }
                out.append(clean)
        return out

    def delete_task_snapshot(self, snapshot_id: str) -> bool:
        """Remove one product task-snapshot row (Wave65 dual-write helper)."""
        sid = (snapshot_id or "").strip()
        if not sid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_task_snapshots WHERE snapshot_id = ?", (sid,)
            )
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def upsert_product_task_event(self, record: dict[str, Any]) -> dict[str, Any]:
        """Insert or update one product task-event row (Wave67 dual-write).

        Distinct from ``admission_store.task_events`` (PR-08 admission journal).
        """
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "invalid"}
        event_id = str(record.get("event_id") or "").strip()
        task_id = str(record.get("task_id") or "").strip()
        if not event_id or not task_id:
            return {"created": False, "updated": False, "reason": "invalid"}
        try:
            sequence = max(0, int(record.get("sequence") or 0))
        except (TypeError, ValueError):
            sequence = 0
        kind = str(record.get("kind") or "")[:80]
        clean = {
            k: v
            for k, v in record.items()
            if not str(k).startswith("_")
        }
        clean["event_id"] = event_id
        clean["task_id"] = task_id
        clean["sequence"] = sequence
        clean["kind"] = kind
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_task_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_task_events
                    SET task_id = ?, sequence = ?, kind = ?,
                        record_json = ?, imported_at = ?
                    WHERE event_id = ?
                    """,
                    (task_id, sequence, kind, body, now, event_id),
                )
                self._conn.commit()
                return {
                    "created": False,
                    "updated": True,
                    "event_id": event_id,
                    "task_id": task_id,
                }
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_task_events(
                        id, event_id, task_id, sequence, kind,
                        record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "tev_" + uuid.uuid4().hex[:12],
                        event_id,
                        task_id,
                        sequence,
                        kind,
                        body,
                        now,
                    ),
                )
                self._conn.commit()
                return {
                    "created": True,
                    "updated": False,
                    "event_id": event_id,
                    "task_id": task_id,
                }
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def get_task_event(self, event_id: str) -> Optional[dict[str, Any]]:
        eid = (event_id or "").strip()
        if not eid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM legacy_task_events WHERE event_id = ?",
                (eid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"event_id": eid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
        return data

    def count_task_events(self, *, task_id: Optional[str] = None) -> int:
        with self._lock:
            if task_id:
                tid = str(task_id).strip()
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM legacy_task_events WHERE task_id = ?",
                    (tid,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM legacy_task_events"
                ).fetchone()
        return int(row["n"] if row else 0)

    def list_product_task_events(
        self, *, task_id: Optional[str] = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        """Product task-event rows for dual-write / JSONL-off (Wave67/68)."""
        lim = max(1, min(int(limit or 200), 500))
        with self._lock:
            if task_id:
                tid = str(task_id).strip()
                rows = self._conn.execute(
                    """
                    SELECT record_json FROM legacy_task_events
                    WHERE task_id = ?
                    ORDER BY sequence ASC, imported_at ASC
                    LIMIT ?
                    """,
                    (tid, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT record_json FROM legacy_task_events
                    ORDER BY imported_at ASC
                    LIMIT ?
                    """,
                    (lim,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and str(data.get("event_id") or "").strip():
                clean = {
                    k: v
                    for k, v in data.items()
                    if not str(k).startswith("_")
                }
                out.append(clean)
        return out

    def delete_task_event(self, event_id: str) -> bool:
        """Remove one product task-event row (Wave67 dual-write helper)."""
        eid = (event_id or "").strip()
        if not eid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_task_events WHERE event_id = ?", (eid,)
            )
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def upsert_product_learning_record(
        self, record: dict[str, Any], *, kind: str
    ) -> dict[str, Any]:
        """Insert or update one learning JSONL row (Wave73 dual-write)."""
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "invalid"}
        k = str(kind or "").strip().lower()
        if k not in ("practice", "assessments", "progress", "tombstone"):
            return {"created": False, "updated": False, "reason": "invalid_kind"}
        record_id = _learning_record_id(k, record)
        if not record_id:
            return {"created": False, "updated": False, "reason": "missing_record_id"}
        owner_id = str(record.get("owner_id") or "").strip()
        clean = {
            key: val
            for key, val in record.items()
            if not str(key).startswith("_")
        }
        clean.setdefault("owner_id", owner_id)
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_learning_records WHERE record_id = ?",
                (record_id,),
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_learning_records
                    SET kind = ?, owner_id = ?, record_json = ?, imported_at = ?
                    WHERE record_id = ?
                    """,
                    (k, owner_id, body, now, record_id),
                )
                self._conn.commit()
                return {
                    "created": False,
                    "updated": True,
                    "record_id": record_id,
                    "kind": k,
                    "owner_id": owner_id,
                }
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_learning_records(
                        id, record_id, kind, owner_id, record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "lrn_" + uuid.uuid4().hex[:12],
                        record_id,
                        k,
                        owner_id,
                        body,
                        now,
                    ),
                )
                self._conn.commit()
                return {
                    "created": True,
                    "updated": False,
                    "record_id": record_id,
                    "kind": k,
                    "owner_id": owner_id,
                }
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def get_learning_record(self, record_id: str) -> Optional[dict[str, Any]]:
        rid = (record_id or "").strip()
        if not rid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json, kind FROM legacy_learning_records "
                "WHERE record_id = ?",
                (rid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"record_id": rid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
            data["_kind"] = str(row["kind"] or "")
        return data

    def count_learning_records(
        self, *, owner_id: Optional[str] = None, kind: Optional[str] = None
    ) -> int:
        clauses: list[str] = []
        args: list[Any] = []
        oid = (owner_id or "").strip()
        k = (kind or "").strip().lower()
        if oid:
            clauses.append("owner_id = ?")
            args.append(oid)
        if k:
            clauses.append("kind = ?")
            args.append(k)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._lock:
            row = self._conn.execute(
                f"SELECT COUNT(*) AS n FROM legacy_learning_records{where}",
                tuple(args),
            ).fetchone()
        return int(row["n"] if row else 0)

    def list_product_learning_records(
        self,
        *,
        owner_id: Optional[str] = None,
        kind: Optional[str] = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Product learning rows for dual-write / JSONL-off (Wave73/74)."""
        lim = max(1, min(int(limit or 200), 500))
        clauses: list[str] = []
        args: list[Any] = []
        oid = (owner_id or "").strip()
        k = (kind or "").strip().lower()
        if oid:
            clauses.append("owner_id = ?")
            args.append(oid)
        if k:
            clauses.append("kind = ?")
            args.append(k)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        args.append(lim)
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT record_json, kind, record_id FROM legacy_learning_records
                {where}
                ORDER BY imported_at ASC
                LIMIT ?
                """,
                tuple(args),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            clean = {
                key: val
                for key, val in data.items()
                if not str(key).startswith("_")
            }
            clean["_kind"] = str(row["kind"] or "")
            clean["_record_id"] = str(row["record_id"] or "")
            out.append(clean)
        return out

    def delete_learning_record(self, record_id: str) -> bool:
        """Remove one product learning row (Wave73 dual-write helper)."""
        rid = (record_id or "").strip()
        if not rid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_learning_records WHERE record_id = ?", (rid,)
            )
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def delete_learning_owner(self, owner_id: str) -> int:
        """Remove all product learning rows for one owner (Wave73 cascade)."""
        oid = (owner_id or "").strip()
        if not oid:
            return 0
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_learning_records WHERE owner_id = ?", (oid,)
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def upsert_product_learning_consent(
        self, record: dict[str, Any]
    ) -> dict[str, Any]:
        """Insert or replace one learning consent row (Wave80 dual-write)."""
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "not_a_dict"}
        cid = str(record.get("consent_id") or "").strip()
        if not cid:
            return {"created": False, "updated": False, "reason": "missing_consent_id"}
        owner_id = str(record.get("owner_id") or "").strip()
        clean = {
            key: val
            for key, val in record.items()
            if not str(key).startswith("_")
        }
        clean["consent_id"] = cid
        clean.setdefault("owner_id", owner_id)
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_learning_consents WHERE consent_id = ?",
                (cid,),
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_learning_consents
                    SET owner_id = ?, record_json = ?, imported_at = ?
                    WHERE consent_id = ?
                    """,
                    (owner_id, body, now, cid),
                )
                self._conn.commit()
                return {
                    "created": False,
                    "updated": True,
                    "consent_id": cid,
                    "owner_id": owner_id,
                }
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_learning_consents(
                        id, consent_id, owner_id, record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        "lcn_" + uuid.uuid4().hex[:12],
                        cid,
                        owner_id,
                        body,
                        now,
                    ),
                )
                self._conn.commit()
                return {
                    "created": True,
                    "updated": False,
                    "consent_id": cid,
                    "owner_id": owner_id,
                }
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def get_learning_consent(self, consent_id: str) -> Optional[dict[str, Any]]:
        cid = (consent_id or "").strip()
        if not cid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM legacy_learning_consents "
                "WHERE consent_id = ?",
                (cid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"consent_id": cid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
        return data

    def count_learning_consents(self, *, owner_id: Optional[str] = None) -> int:
        oid = (owner_id or "").strip()
        with self._lock:
            if oid:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM legacy_learning_consents "
                    "WHERE owner_id = ?",
                    (oid,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM legacy_learning_consents"
                ).fetchone()
        return int(row["n"] if row else 0)

    def list_product_learning_consents(
        self, *, owner_id: Optional[str] = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        """Product consent rows for dual-write (Wave80)."""
        lim = max(1, min(int(limit or 200), 500))
        oid = (owner_id or "").strip()
        with self._lock:
            if oid:
                rows = self._conn.execute(
                    """
                    SELECT record_json, consent_id FROM legacy_learning_consents
                    WHERE owner_id = ?
                    ORDER BY imported_at ASC
                    LIMIT ?
                    """,
                    (oid, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT record_json, consent_id FROM legacy_learning_consents
                    ORDER BY imported_at ASC
                    LIMIT ?
                    """,
                    (lim,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            clean = {
                key: val
                for key, val in data.items()
                if not str(key).startswith("_")
            }
            clean["_consent_id"] = str(row["consent_id"] or "")
            out.append(clean)
        return out

    def delete_learning_consent(self, consent_id: str) -> bool:
        """Remove one product consent row (Wave80 dual-write helper)."""
        cid = (consent_id or "").strip()
        if not cid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_learning_consents WHERE consent_id = ?",
                (cid,),
            )
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def sync_product_learning_consents(
        self, records: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Upsert current consents and purge SQLite ids not in the set (Wave80)."""
        if not isinstance(records, list):
            return {"upserted": 0, "deleted": 0, "reason": "not_a_list"}
        keep: set[str] = set()
        upserted = 0
        for rec in records:
            if not isinstance(rec, dict):
                continue
            cid = str(rec.get("consent_id") or "").strip()
            if not cid:
                continue
            keep.add(cid)
            result = self.upsert_product_learning_consent(rec)
            if result.get("created") or result.get("updated"):
                upserted += 1
        deleted = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT consent_id FROM legacy_learning_consents"
            ).fetchall()
            for row in rows:
                cid = str(row["consent_id"] or "")
                if cid and cid not in keep:
                    self._conn.execute(
                        "DELETE FROM legacy_learning_consents WHERE consent_id = ?",
                        (cid,),
                    )
                    deleted += 1
            if deleted:
                self._conn.commit()
        return {"upserted": upserted, "deleted": deleted, "kept": len(keep)}

    def upsert_product_orchestrator_schedule(
        self, record: dict[str, Any]
    ) -> dict[str, Any]:
        """Insert or replace one orchestrator schedule row (Wave84 dual-write)."""
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "not_a_dict"}
        sid = str(record.get("id") or "").strip()
        if not sid:
            return {"created": False, "updated": False, "reason": "missing_id"}
        clean = {
            k: v
            for k, v in record.items()
            if not str(k).startswith("_")
        }
        clean["id"] = sid
        chat_id = str(clean.get("chat_id") or "")
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_orchestrator_schedules WHERE schedule_id = ?",
                (sid,),
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_orchestrator_schedules
                    SET chat_id = ?, record_json = ?, imported_at = ?
                    WHERE schedule_id = ?
                    """,
                    (chat_id, body, now, sid),
                )
                self._conn.commit()
                return {"created": False, "updated": True, "id": sid}
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_orchestrator_schedules(
                        id, schedule_id, chat_id, record_json, imported_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    ("orch_" + uuid.uuid4().hex[:12], sid, chat_id, body, now),
                )
                self._conn.commit()
                return {"created": True, "updated": False, "id": sid}
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def delete_orchestrator_schedule(self, schedule_id: str) -> bool:
        """Remove one orchestrator schedule row (Wave84 dual-write delete)."""
        sid = (schedule_id or "").strip()
        if not sid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_orchestrator_schedules WHERE schedule_id = ?",
                (sid,),
            )
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def get_orchestrator_schedule(self, schedule_id: str) -> Optional[dict[str, Any]]:
        sid = (schedule_id or "").strip()
        if not sid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM legacy_orchestrator_schedules "
                "WHERE schedule_id = ?",
                (sid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"id": sid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
        return data

    def count_orchestrator_schedules(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM legacy_orchestrator_schedules"
            ).fetchone()
        return int(row["n"] if row else 0)

    def list_product_orchestrator_schedules(
        self, *, chat_id: Optional[str] = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        """Product schedule rows for dual-write / future JSON-off (Wave84)."""
        lim = max(1, min(int(limit or 500), 2000))
        cid = (chat_id or "").strip()
        with self._lock:
            if cid:
                rows = self._conn.execute(
                    """
                    SELECT record_json FROM legacy_orchestrator_schedules
                    WHERE chat_id = ?
                    ORDER BY imported_at ASC
                    LIMIT ?
                    """,
                    (cid, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT record_json FROM legacy_orchestrator_schedules
                    ORDER BY imported_at ASC
                    LIMIT ?
                    """,
                    (lim,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and str(data.get("id") or "").strip():
                clean = {
                    k: v
                    for k, v in data.items()
                    if not str(k).startswith("_")
                }
                out.append(clean)
        return out

    def sync_product_orchestrator_schedules(
        self, records: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Upsert current schedules and purge SQLite ids not in the set (Wave84)."""
        if not isinstance(records, list):
            return {"upserted": 0, "deleted": 0, "reason": "not_a_list"}
        keep: set[str] = set()
        upserted = 0
        for rec in records:
            if not isinstance(rec, dict):
                continue
            sid = str(rec.get("id") or "").strip()
            if not sid:
                continue
            keep.add(sid)
            result = self.upsert_product_orchestrator_schedule(rec)
            if result.get("created") or result.get("updated"):
                upserted += 1
        deleted = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT schedule_id FROM legacy_orchestrator_schedules"
            ).fetchall()
            for row in rows:
                sid = str(row["schedule_id"] or "")
                if sid and sid not in keep:
                    self._conn.execute(
                        "DELETE FROM legacy_orchestrator_schedules "
                        "WHERE schedule_id = ?",
                        (sid,),
                    )
                    deleted += 1
            if deleted:
                self._conn.commit()
        return {"upserted": upserted, "deleted": deleted, "kept": len(keep)}

    def upsert_product_schedule_offer(
        self, chat_id: str, record: dict[str, Any]
    ) -> dict[str, Any]:
        """Insert or replace one schedule-offer row (Wave86 dual-write)."""
        cid = str(chat_id or "").strip()
        if not cid:
            return {"created": False, "updated": False, "reason": "missing_chat_id"}
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "not_a_dict"}
        clean = {
            k: v
            for k, v in record.items()
            if not str(k).startswith("_")
        }
        clean["chat_id"] = cid
        body = json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM legacy_schedule_offers WHERE chat_id = ?",
                (cid,),
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE legacy_schedule_offers
                    SET record_json = ?, imported_at = ?
                    WHERE chat_id = ?
                    """,
                    (body, now, cid),
                )
                self._conn.commit()
                return {"created": False, "updated": True, "id": cid}
            try:
                self._conn.execute(
                    """
                    INSERT INTO legacy_schedule_offers(
                        id, chat_id, record_json, imported_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    ("off_" + uuid.uuid4().hex[:12], cid, body, now),
                )
                self._conn.commit()
                return {"created": True, "updated": False, "id": cid}
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "updated": False, "reason": "integrity"}

    def delete_schedule_offer(self, chat_id: str) -> bool:
        """Remove one schedule-offer row (Wave86 dual-write delete)."""
        cid = (chat_id or "").strip()
        if not cid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM legacy_schedule_offers WHERE chat_id = ?",
                (cid,),
            )
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def get_schedule_offer(self, chat_id: str) -> Optional[dict[str, Any]]:
        cid = (chat_id or "").strip()
        if not cid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM legacy_schedule_offers WHERE chat_id = ?",
                (cid,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["record_json"])
        except (TypeError, json.JSONDecodeError):
            data = {"chat_id": cid}
        if isinstance(data, dict):
            data = dict(data)
            data["_source"] = "sqlite"
        return data

    def count_schedule_offers(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM legacy_schedule_offers"
            ).fetchone()
        return int(row["n"] if row else 0)

    def list_product_schedule_offers(
        self, *, limit: int = 500
    ) -> dict[str, dict[str, Any]]:
        """Offer map for dual-write / JSON-off reload (Wave86/87)."""
        lim = max(1, min(int(limit or 500), 2000))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT chat_id, record_json FROM legacy_schedule_offers
                ORDER BY imported_at ASC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            cid = str(row["chat_id"] or "").strip()
            if not cid:
                continue
            try:
                data = json.loads(row["record_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            clean = {
                k: v
                for k, v in data.items()
                if not str(k).startswith("_")
            }
            clean["chat_id"] = cid
            out[cid] = clean
        return out

    def sync_product_schedule_offers(
        self, data: dict[str, Any]
    ) -> dict[str, Any]:
        """Upsert offer map and purge SQLite chat_ids not in the set (Wave86)."""
        if not isinstance(data, dict):
            return {"upserted": 0, "deleted": 0, "reason": "not_a_dict"}
        keep: set[str] = set()
        upserted = 0
        for key, rec in data.items():
            cid = str(key or "").strip()
            if not cid or not isinstance(rec, dict):
                continue
            keep.add(cid)
            result = self.upsert_product_schedule_offer(cid, rec)
            if result.get("created") or result.get("updated"):
                upserted += 1
        deleted = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT chat_id FROM legacy_schedule_offers"
            ).fetchall()
            for row in rows:
                cid = str(row["chat_id"] or "")
                if cid and cid not in keep:
                    self._conn.execute(
                        "DELETE FROM legacy_schedule_offers WHERE chat_id = ?",
                        (cid,),
                    )
                    deleted += 1
            if deleted:
                self._conn.commit()
        return {"upserted": upserted, "deleted": deleted, "kept": len(keep)}


# ---------------------------------------------------------------------------
# migration_000 — inventory + backup (no live JSON writes)
# ---------------------------------------------------------------------------


def inventory_json_stores(root: Path) -> InventoryReport:
    """Read-only inventory of launch-slice JSON stores (Master Spec migration_000)."""
    root = Path(root)
    files = [
        _inventory_tasks(root),
        _inventory_effect_ledger(root),
        _inventory_approvals(root),
        _inventory_bookmarks(root),
        _inventory_agent_state(root),
        _inventory_task_snapshots(root),
        _inventory_task_events(root),
        _inventory_chats(root),
        _inventory_memory_items(root),
        _inventory_memory_strength(root),
        _inventory_orchestrator_schedules(root),
        _inventory_schedule_offers(root),
        _inventory_prompts(root),
        _inventory_learning(root),
    ]
    outbox_note = {
        "durable_file": False,
        "implementation": (
            "memory.conversation_outbox (process-local deque + opt-in SQLite WAL "
            "+ opt-in JSON-off)"
        ),
        "sqlite_store": "runtime.conversation_outbox_store",
        "flag": "PROMETHEUS_CONVERSATION_OUTBOX_SQLITE (default off)",
        "json_off_flag": (
            "PROMETHEUS_CONVERSATION_OUTBOX_JSON_OFF (default off; fail-closed without sqlite)"
        ),
        "migration_status": (
            "durable SQLite + JSON-off foundations available; product default "
            "remains process-local"
        ),
    }
    effect_note = {
        "durable_file": True,
        "implementation": (
            "runtime.effect_ledger (JSONL + opt-in SQLite WAL dual-write "
            "+ opt-in JSONL-off)"
        ),
        "jsonl_path": "effects/ledger.jsonl",
        "sqlite_store": "runtime.effect_ledger_store",
        "flag": "PROMETHEUS_EFFECT_LEDGER_SQLITE (default off)",
        "jsonl_off_flag": "PROMETHEUS_EFFECT_LEDGER_JSONL_OFF (default off; fail-closed without sqlite)",
        "migration_status": (
            "product dual-write + JSONL-off foundations available; legacy import "
            "via import_effect_ledger; product default remains JSONL-only"
        ),
    }
    report = InventoryReport(
        migration_step=MIGRATION_000,
        data_root=str(root),
        created_at=_iso_now(),
        files=files,
        conversation_outbox=outbox_note,
        effect_ledger_product=effect_note,
    )
    blob = json.dumps(report.as_dict(), ensure_ascii=False, sort_keys=True, default=str)
    report.checksum = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    return report


def backup_json_stores(root: Path, backup_dir: Path) -> dict[str, Any]:
    """Copy inventoried files into ``backup_dir``. Never mutates sources."""
    root = Path(root)
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    report = inventory_json_stores(root)
    copied: list[dict[str, Any]] = []
    for item in report.files:
        if not item.exists or not item.path:
            continue
        src = Path(item.path)
        if not src.is_file():
            continue
        rel = src.relative_to(root) if _is_relative_to(src, root) else Path(src.name)
        dest = backup_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied.append(
            {
                "kind": item.kind,
                "source": str(src),
                "backup": str(dest),
                "sha256": item.sha256,
            }
        )
    manifest = {
        "migration_step": MIGRATION_000,
        "created_at": _iso_now(),
        "data_root": str(root),
        "backup_dir": str(backup_dir),
        "inventory_checksum": report.checksum,
        "copied": copied,
    }
    (backup_dir / "MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def run_migration_000(
    root: Path,
    *,
    backup_dir: Optional[Path] = None,
    migration_db: Optional[Path] = None,
) -> dict[str, Any]:
    """Execute inventory (+ optional backup) and persist the run report."""
    root = Path(root)
    report = inventory_json_stores(root)
    manifest: dict[str, Any] = {}
    if backup_dir is not None:
        manifest = backup_json_stores(root, Path(backup_dir))
    store = open_migration_store(migration_db, reuse=False)
    try:
        run_id = store.record_run(
            MIGRATION_000,
            "completed",
            {"inventory": report.as_dict(), "backup": manifest},
        )
        store.save_inventory(run_id, report)
        return {
            "ok": True,
            "run_id": run_id,
            "inventory": report.as_dict(),
            "backup": manifest,
        }
    finally:
        store.close()


# ---------------------------------------------------------------------------
# migration_001 / 005 slice — tasks.json → AdmissionStore
# ---------------------------------------------------------------------------


def map_legacy_task_status(status: str) -> Optional[str]:
    raw = (status or "").strip().lower()
    if raw in _UNSAFE_STATUSES:
        return None
    mapped = _STATUS_MAP.get(raw)
    return mapped


def legacy_task_to_spec(task: dict[str, Any]) -> tuple[Optional[dict[str, Any]], str]:
    """Convert a tasks.json row into an AdmissionStore TaskSpec payload.

    Returns ``(spec, reason)``. ``spec`` is None when the row is quarantined.
    Embeds a full ``legacy.product`` blob so JSON-off cutover can round-trip
    product fields without tasks.json (Wave52).
    """
    if not isinstance(task, dict):
        return None, "not_a_dict"
    tid = str(task.get("id") or "").strip()
    if not tid:
        return None, "missing_id"
    mapped = map_legacy_task_status(str(task.get("status") or ""))
    if mapped is None:
        return None, f"unsafe_status:{task.get('status')!r}"
    objective = str(task.get("goal") or task.get("title") or "").strip() or f"Legacy task {tid}"
    created = task.get("created_at")
    if isinstance(created, (int, float)):
        created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(created)))
    else:
        created_at = str(created or _iso_now())
    budget = {
        "max_steps": 20,
        "max_specialists": 5,
        "max_replans": 2,
        "max_cost_tokens": 0,
    }
    pin = task.get("pin") if isinstance(task.get("pin"), dict) else {}
    product = {k: v for k, v in task.items() if not str(k).startswith("_")}
    return {
        "task_id": tid,
        "version": int(task.get("version") or 1),
        "principal_id": str(task.get("owner") or "local"),
        "source": "system",
        "profile_id": None,
        "profile_revision": None,
        "conversation_id": str(task.get("chat_id") or "") or None,
        "objective": objective[:2000],
        "acceptance_criteria": ["Migrated legacy task preserved"],
        "policy_snapshot_id": "policy:legacy-migration",
        "context_refs": [f"run:{task['run_id']}"] if task.get("run_id") else [],
        "model_manifest_id": str((pin or {}).get("model") or ""),
        "prompt_bundle_hash": "",
        "workspace_refs": [],
        "budget": budget,
        "idempotency_key": f"legacy:task:{tid}",
        "created_at": created_at,
        "transport": "migration",
        "trigger": MIGRATION_001_TASKS,
        "status": mapped or TASK_ADMITTED,
        "legacy": {
            "status": task.get("status"),
            "snapshot_id": task.get("snapshot_id") or "",
            "sequence": task.get("sequence"),
            "resumable": task.get("resumable"),
            "plan": task.get("plan") if isinstance(task.get("plan"), list) else [],
            "product": product,
        },
    }, ""


def product_task_from_spec(spec: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Rebuild a product ``tasks.json``-shaped row from an AdmissionStore spec.

    Prefers ``legacy.product`` (Wave52 JSON-off). Falls back to a thin
    reconstruction from objective / conversation_id / legacy fields.
    """
    if not isinstance(spec, dict):
        return None
    legacy = spec.get("legacy") if isinstance(spec.get("legacy"), dict) else {}
    product = legacy.get("product") if isinstance(legacy.get("product"), dict) else None
    if isinstance(product, dict):
        tid = str(product.get("id") or spec.get("task_id") or "").strip()
        if tid:
            out = dict(product)
            out["id"] = tid
            return out
    tid = str(spec.get("task_id") or "").strip()
    if not tid:
        return None
    status = str(legacy.get("status") or "active").strip() or "active"
    objective = str(spec.get("objective") or "").strip()
    run_ref = ""
    for ref in spec.get("context_refs") or []:
        text = str(ref or "")
        if text.startswith("run:"):
            run_ref = text[4:]
            break
    return {
        "id": tid,
        "chat_id": str(spec.get("conversation_id") or "") or "",
        "run_id": run_ref,
        "title": objective[:160] or f"Task {tid}",
        "goal": objective[:2000],
        "owner": str(spec.get("principal_id") or "prometheus")[:80],
        "status": status,
        "next_action": "",
        "artifact": "",
        "plan": list(legacy.get("plan") or []) if isinstance(legacy.get("plan"), list) else [],
        "error": "",
        "resumable": legacy.get("resumable", True),
        "version": int(spec.get("version") or 1),
        "sequence": int(legacy.get("sequence") or 0),
        "snapshot_id": str(legacy.get("snapshot_id") or ""),
        "created_at": spec.get("created_at") or _iso_now(),
        "updated_at": time.time(),
    }


def product_task_from_admission_row(row: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Convert an AdmissionStore ``get_task`` / list row into a product task."""
    if not isinstance(row, dict):
        return None
    spec = row.get("spec") if isinstance(row.get("spec"), dict) else {}
    return product_task_from_spec(spec)


def import_legacy_tasks(
    tasks_path: Path,
    *,
    admission: AdmissionStore,
    migration: Optional[MigrationStore] = None,
    enqueue_outbox: bool = False,
) -> ImportResult:
    """Idempotent import of ``tasks.json`` into AdmissionStore. Source is read-only."""
    path = Path(tasks_path)
    before = _file_stamp(path)
    result = ImportResult(step=MIGRATION_001_TASKS, source_path=str(path))
    if not path.is_file():
        result.skipped = 0
        result.source_unchanged = True
        return result
    result.source_sha256 = _sha256_file(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        if migration is not None:
            migration.quarantine(
                kind="tasks_file",
                reason=f"unreadable:{exc}",
                payload={"path": str(path)},
            )
        result.quarantined = 1
        result.quarantine.append({"reason": f"unreadable:{exc}", "path": str(path)})
        result.source_unchanged = _file_stamp(path) == before
        return result
    rows = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        if migration is not None:
            migration.quarantine(
                kind="tasks_file",
                reason="missing_tasks_list",
                payload={"path": str(path)},
            )
        result.quarantined = 1
        result.quarantine.append({"reason": "missing_tasks_list", "path": str(path)})
        result.source_unchanged = _file_stamp(path) == before
        return result

    for row in rows:
        spec, reason = legacy_task_to_spec(row if isinstance(row, dict) else {})
        if spec is None:
            result.quarantined += 1
            entry = {"reason": reason, "row": row if isinstance(row, dict) else {"raw": row}}
            result.quarantine.append(entry)
            if migration is not None:
                migration.quarantine(kind="task", reason=reason, payload=entry)
            continue
        admitted = admission.admit(spec, enqueue_outbox=enqueue_outbox)
        if admitted.created:
            result.imported += 1
            result.task_ids.append(admitted.task_id)
        elif admitted.deduped:
            result.deduped += 1
            result.task_ids.append(admitted.task_id)
        else:
            result.skipped += 1

    after = _file_stamp(path)
    result.source_unchanged = after == before and _sha256_file(path) == result.source_sha256
    if migration is not None:
        migration.record_run(MIGRATION_001_TASKS, "completed", result.as_dict())
    return result


def dual_read_task(
    task_id: str,
    *,
    admission: AdmissionStore,
    tasks_path: Path,
) -> Optional[dict[str, Any]]:
    """Prefer SQLite after migration; fall back to immutable JSON (dual-read)."""
    tid = (task_id or "").strip()
    if not tid:
        return None
    hit = admission.get_task(tid)
    if hit is not None:
        out = dict(hit)
        out["_source"] = "sqlite"
        return out
    path = Path(tasks_path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    for row in data.get("tasks") or []:
        if isinstance(row, dict) and str(row.get("id") or "") == tid:
            return {"id": tid, "spec": row, "status": row.get("status"), "_source": "json"}
    return None


# ---------------------------------------------------------------------------
# effect ledger import (foundations table in migration DB)
# ---------------------------------------------------------------------------


def import_effect_ledger(
    ledger_path: Path,
    *,
    migration: MigrationStore,
) -> ImportResult:
    path = Path(ledger_path)
    before = _file_stamp(path)
    result = ImportResult(step=MIGRATION_001_EFFECTS, source_path=str(path))
    if not path.is_file():
        result.source_unchanged = True
        return result
    result.source_sha256 = _sha256_file(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        migration.quarantine(
            kind="effects_file",
            reason=f"unreadable:{exc}",
            payload={"path": str(path)},
        )
        result.quarantined = 1
        result.source_unchanged = _file_stamp(path) == before
        return result
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            result.quarantined += 1
            migration.quarantine(
                kind="effect",
                reason="json_decode",
                payload={"line": line[:200]},
            )
            continue
        if not isinstance(row, dict) or not str(row.get("idempotency_key") or "").strip():
            result.quarantined += 1
            migration.quarantine(
                kind="effect",
                reason="missing_idempotency_key",
                payload=row if isinstance(row, dict) else {"raw": row},
            )
            continue
        created, deduped = migration.import_effect_row(row)
        if created:
            result.imported += 1
            result.task_ids.append(str(row.get("id") or ""))
        elif deduped:
            result.deduped += 1
        else:
            result.skipped += 1
    result.source_unchanged = (
        _file_stamp(path) == before and _sha256_file(path) == result.source_sha256
    )
    migration.record_run(MIGRATION_001_EFFECTS, "completed", result.as_dict())
    return result


def run_migration_001(
    root: Path,
    *,
    admission_db: Optional[Path] = None,
    migration_db: Optional[Path] = None,
) -> dict[str, Any]:
    """Import tasks + effect ledger. JSON sources stay immutable (dual-read)."""
    root = Path(root)
    tasks_path = root / "memory" / "tasks.json"
    ledger_path = root / "effects" / "ledger.jsonl"
    admission = open_store(admission_db or (root / "runtime" / "admission.sqlite"), reuse=False)
    migration = open_migration_store(
        migration_db or (root / "runtime" / DEFAULT_DB_NAME), reuse=False
    )
    try:
        tasks = import_legacy_tasks(
            tasks_path, admission=admission, migration=migration, enqueue_outbox=False
        )
        effects = import_effect_ledger(ledger_path, migration=migration)
        return {
            "ok": True,
            "tasks": tasks.as_dict(),
            "effects": effects.as_dict(),
            "admission_db": str(admission.path),
            "migration_db": str(migration.path),
        }
    finally:
        admission.close()
        migration.close()


# ---------------------------------------------------------------------------
# migration_002 — chat logs → legacy_chat_messages (dual-read)
# ---------------------------------------------------------------------------


def _parse_chat_file(path: Path) -> tuple[Optional[dict[str, Any]], str]:
    """Load a chat JSON / JSONL file. Returns (data, reason)."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"unreadable:{exc}"
    if not text.strip():
        return {"id": path.stem, "messages": []}, ""
    lines = text.splitlines()
    try:
        first = json.loads(lines[0])
    except json.JSONDecodeError:
        return None, "json_decode_header"
    if isinstance(first, dict) and "messages" in first and len(lines) == 1:
        data = dict(first)
        data.setdefault("id", path.stem)
        return data, ""
    if not isinstance(first, dict):
        return None, "header_not_object"
    header = dict(first)
    header.setdefault("id", path.stem)
    messages: list[dict[str, Any]] = []
    if isinstance(header.get("messages"), list) and len(lines) == 1:
        return header, ""
    # Prefer trailing JSONL message lines when present.
    for line in lines[1:]:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(msg, dict):
            messages.append(msg)
    if messages:
        header["messages"] = messages
    elif not isinstance(header.get("messages"), list):
        header["messages"] = []
    return header, ""


def import_legacy_chats(
    chats_dir: Path,
    *,
    migration: MigrationStore,
) -> ImportResult:
    """Idempotent import of chat JSON/JSONL into migration DB. Sources immutable."""
    folder = Path(chats_dir)
    result = ImportResult(step=MIGRATION_002_CHATS, source_path=str(folder))
    if not folder.is_dir():
        result.source_unchanged = True
        return result
    stamps_before: dict[str, tuple[tuple[int, int], str]] = {}
    files = sorted(p for p in folder.glob("*.json") if p.is_file())
    for path in files:
        stamps_before[str(path)] = (_file_stamp(path), _sha256_file(path))
    for path in files:
        data, reason = _parse_chat_file(path)
        if data is None:
            result.quarantined += 1
            entry = {"reason": reason, "path": str(path)}
            result.quarantine.append(entry)
            migration.quarantine(kind="chat_file", reason=reason, payload=entry)
            continue
        chat_id = str(data.get("id") or path.stem).strip() or path.stem
        for msg in data.get("messages") or []:
            if not isinstance(msg, dict):
                result.quarantined += 1
                entry = {"reason": "message_not_dict", "chat_id": chat_id, "row": msg}
                result.quarantine.append(entry)
                migration.quarantine(kind="chat_message", reason="message_not_dict", payload=entry)
                continue
            outcome, q = migration.import_chat_message(
                chat_id=chat_id, message=msg, provenance=f"file:{path.name}"
            )
            if outcome == "created":
                result.imported += 1
                result.task_ids.append(f"{chat_id}:{msg.get('id')}")
            elif outcome == "deduped":
                result.deduped += 1
            else:
                result.quarantined += 1
                if q:
                    result.quarantine.append(q)
                    migration.quarantine(
                        kind="chat_message",
                        reason=str(q.get("reason") or "quarantine"),
                        payload=q,
                    )
    unchanged = True
    for path_s, (stamp, digest) in stamps_before.items():
        path = Path(path_s)
        if _file_stamp(path) != stamp or _sha256_file(path) != digest:
            unchanged = False
            break
    result.source_unchanged = unchanged
    if files:
        result.source_sha256 = stamps_before[str(files[0])][1]
    migration.record_run(MIGRATION_002_CHATS, "completed", result.as_dict())
    return result


def dual_read_chat_message(
    chat_id: str,
    message_id: str,
    *,
    migration: MigrationStore,
    chats_dir: Path,
) -> Optional[dict[str, Any]]:
    """Prefer SQLite after migration; fall back to chat JSON (dual-read)."""
    hit = migration.get_chat_message(chat_id, message_id)
    if hit is not None:
        return hit
    folder = Path(chats_dir)
    path = folder / f"{(chat_id or '').strip()}.json"
    if not path.is_file():
        return None
    data, _reason = _parse_chat_file(path)
    if data is None:
        return None
    mid = (message_id or "").strip()
    for msg in data.get("messages") or []:
        if isinstance(msg, dict) and str(msg.get("id") or "") == mid:
            out = dict(msg)
            out["_source"] = "json"
            return out
    return None


def record_product_chat_message(
    chat_id: str,
    message: dict[str, Any],
    *,
    path: Optional[Path] = None,
) -> dict[str, Any]:
    """Best-effort product dual-write of one committed chat message (Wave54)."""
    cid = str(chat_id or "").strip()
    if not cid or not isinstance(message, dict):
        return {"created": False, "deduped": False, "reason": "invalid"}
    try:
        store = open_migration_store(path, reuse=True)
        outcome, _q = store.import_chat_message(
            chat_id=cid,
            message=message,
            provenance="product:commit",
        )
        if outcome == "created":
            return {"created": True, "deduped": False, "id": str(message.get("id") or "")}
        if outcome == "deduped":
            return {"created": False, "deduped": True, "id": str(message.get("id") or "")}
        return {"created": False, "deduped": False, "reason": outcome}
    except Exception as exc:
        return {"created": False, "deduped": False, "reason": f"error:{exc}"}


# ---------------------------------------------------------------------------
# migration_003 — memory items + tombstones
# ---------------------------------------------------------------------------


def import_legacy_memory(
    items_path: Path,
    *,
    migration: MigrationStore,
    tombstones_path: Optional[Path] = None,
) -> ImportResult:
    path = Path(items_path)
    before = _file_stamp(path)
    result = ImportResult(step=MIGRATION_003_MEMORY, source_path=str(path))
    tombstoned_ids: set[str] = set()
    tpath = Path(tombstones_path) if tombstones_path else path.with_name("tombstones.json")
    t_before = _file_stamp(tpath) if tpath.is_file() else (0, 0)
    t_sha = _sha256_file(tpath) if tpath.is_file() else ""
    if tpath.is_file():
        try:
            ledger = json.loads(tpath.read_text(encoding="utf-8"))
            ids = ledger.get("ids") if isinstance(ledger, dict) else None
            if isinstance(ids, dict):
                tombstoned_ids = {str(k) for k in ids.keys()}
        except (OSError, json.JSONDecodeError):
            migration.quarantine(
                kind="tombstones_file",
                reason="unreadable",
                payload={"path": str(tpath)},
            )
    if not path.is_file():
        result.source_unchanged = True
        return result
    result.source_sha256 = _sha256_file(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        migration.quarantine(
            kind="memory_file",
            reason=f"unreadable:{exc}",
            payload={"path": str(path)},
        )
        result.quarantined = 1
        result.source_unchanged = _file_stamp(path) == before
        return result
    for line in text.splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            result.quarantined += 1
            migration.quarantine(
                kind="memory_item",
                reason="json_decode",
                payload={"line": raw[:200]},
            )
            continue
        if not isinstance(row, dict):
            result.quarantined += 1
            migration.quarantine(
                kind="memory_item", reason="not_a_dict", payload={"raw": row}
            )
            continue
        iid = str(row.get("id") or "").strip()
        outcome, q = migration.import_memory_item(
            row, tombstoned=bool(iid and iid in tombstoned_ids)
        )
        if outcome == "created":
            result.imported += 1
            result.task_ids.append(iid)
        elif outcome == "deduped":
            result.deduped += 1
        else:
            result.quarantined += 1
            if q:
                result.quarantine.append(q)
                migration.quarantine(
                    kind="memory_item",
                    reason=str(q.get("reason") or "quarantine"),
                    payload=q,
                )
    result.source_unchanged = (
        _file_stamp(path) == before
        and _sha256_file(path) == result.source_sha256
        and (not tpath.is_file() or (_file_stamp(tpath) == t_before and _sha256_file(tpath) == t_sha))
    )
    migration.record_run(MIGRATION_003_MEMORY, "completed", result.as_dict())
    return result


def dual_read_memory_item(
    item_id: str,
    *,
    migration: MigrationStore,
    items_path: Path,
) -> Optional[dict[str, Any]]:
    hit = migration.get_memory_item(item_id)
    if hit is not None:
        return hit
    path = Path(items_path)
    if not path.is_file():
        return None
    want = (item_id or "").strip()
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            raw = line.strip()
            if not raw:
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and str(row.get("id") or "") == want:
                out = dict(row)
                out["_source"] = "json"
                return out
    except OSError:
        return None
    return None


# ---------------------------------------------------------------------------
# migration_004 — prompt / identity overrides
# ---------------------------------------------------------------------------


_PROMPT_FILES = (
    ("soul", "identity/SOUL.md"),
    ("user", "identity/USER.md"),
    ("memory", "identity/MEMORY.md"),
)


def import_legacy_prompts(
    root: Path,
    *,
    migration: MigrationStore,
) -> ImportResult:
    root = Path(root)
    result = ImportResult(step=MIGRATION_004_PROMPTS, source_path=str(root))
    stamps: list[tuple[Path, tuple[int, int], str]] = []
    for kind, rel in _PROMPT_FILES:
        path = root / rel
        if not path.is_file():
            result.skipped += 1
            continue
        before = _file_stamp(path)
        digest = _sha256_file(path)
        stamps.append((path, before, digest))
        try:
            body = path.read_text(encoding="utf-8")
        except OSError as exc:
            result.quarantined += 1
            entry = {"reason": f"unreadable:{exc}", "path": str(path), "kind": kind}
            result.quarantine.append(entry)
            migration.quarantine(kind="prompt", reason=entry["reason"], payload=entry)
            continue
        if not body.strip():
            # Empty is valid but still imported (preserve approved empty override).
            pass
        outcome, q = migration.import_prompt(
            kind=kind, path=str(path), body=body, sha256=digest
        )
        if outcome == "created":
            result.imported += 1
            result.task_ids.append(kind)
        elif outcome == "deduped":
            result.deduped += 1
        else:
            result.quarantined += 1
            if q:
                result.quarantine.append(q)
                migration.quarantine(
                    kind="prompt",
                    reason=str(q.get("reason") or "quarantine"),
                    payload=q,
                )
    result.source_unchanged = all(
        _file_stamp(path) == stamp and _sha256_file(path) == digest
        for path, stamp, digest in stamps
    )
    if stamps:
        result.source_sha256 = stamps[0][2]
    migration.record_run(MIGRATION_004_PROMPTS, "completed", result.as_dict())
    return result


# ---------------------------------------------------------------------------
# migration_005 — pending approvals → legacy_approvals
# ---------------------------------------------------------------------------


def import_legacy_approvals(
    approvals_path: Path,
    *,
    migration: MigrationStore,
) -> ImportResult:
    path = Path(approvals_path)
    before = _file_stamp(path)
    result = ImportResult(step=MIGRATION_005_APPROVALS, source_path=str(path))
    if not path.is_file():
        result.source_unchanged = True
        return result
    result.source_sha256 = _sha256_file(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        migration.quarantine(
            kind="approvals_file",
            reason=f"unreadable:{exc}",
            payload={"path": str(path)},
        )
        result.quarantined = 1
        result.source_unchanged = _file_stamp(path) == before
        return result
    rows: list[Any]
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        pending = data.get("pending") or data.get("approvals") or data.get("items")
        rows = pending if isinstance(pending, list) else [data]
    else:
        migration.quarantine(
            kind="approvals_file",
            reason="unexpected_shape",
            payload={"path": str(path)},
        )
        result.quarantined = 1
        result.source_unchanged = _file_stamp(path) == before
        return result
    for row in rows:
        outcome, q = migration.import_approval(row if isinstance(row, dict) else {})
        if outcome == "created":
            result.imported += 1
            if isinstance(row, dict):
                result.task_ids.append(str(row.get("id") or ""))
        elif outcome == "deduped":
            result.deduped += 1
        else:
            result.quarantined += 1
            if q:
                result.quarantine.append(q)
                migration.quarantine(
                    kind="approval",
                    reason=str(q.get("reason") or "quarantine"),
                    payload=q,
                )
    result.source_unchanged = (
        _file_stamp(path) == before and _sha256_file(path) == result.source_sha256
    )
    migration.record_run(MIGRATION_005_APPROVALS, "completed", result.as_dict())
    return result


def dual_read_approval(
    approval_id: str,
    *,
    migration: MigrationStore,
    approvals_path: Path,
) -> Optional[dict[str, Any]]:
    hit = migration.get_approval(approval_id)
    if hit is not None:
        return hit
    path = Path(approvals_path)
    if not path.is_file():
        return None
    want = (approval_id or "").strip()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    rows: list[Any]
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        pending = data.get("pending") or data.get("approvals") or data.get("items")
        rows = pending if isinstance(pending, list) else [data]
    else:
        return None
    for row in rows:
        if isinstance(row, dict) and str(row.get("id") or "") == want:
            out = dict(row)
            out["_source"] = "json"
            return out
    return None


def run_migration_002_005(
    root: Path,
    *,
    migration_db: Optional[Path] = None,
) -> dict[str, Any]:
    """Import chats, memory, prompts, approvals. JSON sources stay immutable."""
    root = Path(root)
    migration = open_migration_store(
        migration_db or (root / "runtime" / DEFAULT_DB_NAME), reuse=False
    )
    try:
        chats = import_legacy_chats(root / "chats", migration=migration)
        memory = import_legacy_memory(
            root / "memory" / "items.jsonl",
            migration=migration,
            tombstones_path=root / "memory" / "tombstones.json",
        )
        prompts = import_legacy_prompts(root, migration=migration)
        approvals = import_legacy_approvals(
            root / "memory" / "pending_approvals.json", migration=migration
        )
        return {
            "ok": True,
            "chats": chats.as_dict(),
            "memory": memory.as_dict(),
            "prompts": prompts.as_dict(),
            "approvals": approvals.as_dict(),
            "migration_db": str(migration.path),
            "schema_version": migration.schema_version(),
        }
    finally:
        migration.close()


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _file_stamp(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        return (0, 0)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _inventory_tasks(root: Path) -> InventoryFile:
    path = root / "memory" / "tasks.json"
    if not path.is_file():
        return InventoryFile(kind="tasks", path=str(path), exists=False, note="absent")
    count = 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("tasks"), list):
            count = len(data["tasks"])
    except (OSError, json.JSONDecodeError):
        return InventoryFile(
            kind="tasks",
            path=str(path),
            exists=True,
            size=path.stat().st_size,
            sha256=_sha256_file(path),
            note="unreadable_json",
        )
    st = path.stat()
    return InventoryFile(
        kind="tasks",
        path=str(path),
        exists=True,
        size=int(st.st_size),
        sha256=_sha256_file(path),
        record_count=count,
    )


def _inventory_effect_ledger(root: Path) -> InventoryFile:
    path = root / "effects" / "ledger.jsonl"
    note = (
        "JSONL product writer; opt-in dual-write via "
        "PROMETHEUS_EFFECT_LEDGER_SQLITE (default off); "
        "opt-in JSONL-off via PROMETHEUS_EFFECT_LEDGER_JSONL_OFF "
        "(default off; fail-closed without sqlite)"
    )
    if not path.is_file():
        return InventoryFile(
            kind="effect_ledger", path=str(path), exists=False, note=f"absent; {note}"
        )
    count = 0
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                count += 1
    except OSError:
        count = 0
    st = path.stat()
    return InventoryFile(
        kind="effect_ledger",
        path=str(path),
        exists=True,
        size=int(st.st_size),
        sha256=_sha256_file(path),
        record_count=count,
        note=note,
    )


def _inventory_approvals(root: Path) -> InventoryFile:
    path = root / "memory" / "pending_approvals.json"
    if not path.is_file():
        return InventoryFile(kind="pending_approvals", path=str(path), exists=False, note="absent")
    count = 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            count = len(data)
        elif isinstance(data, dict):
            pending = data.get("pending") or data.get("approvals") or data.get("items")
            if isinstance(pending, list):
                count = len(pending)
            else:
                count = 1
    except (OSError, json.JSONDecodeError):
        return InventoryFile(
            kind="pending_approvals",
            path=str(path),
            exists=True,
            size=path.stat().st_size,
            sha256=_sha256_file(path),
            note="unreadable_json",
        )
    st = path.stat()
    return InventoryFile(
        kind="pending_approvals",
        path=str(path),
        exists=True,
        size=int(st.st_size),
        sha256=_sha256_file(path),
        record_count=count,
        note=(
            "import via migration_005 (dual-read; JSON immutable); "
            "PROMETHEUS_APPROVALS_SQLITE / PROMETHEUS_APPROVALS_JSON_OFF "
            "(default off; json_off fail-closed without sqlite)"
        ),
    )


def _inventory_bookmarks(root: Path) -> InventoryFile:
    path = root / "memory" / "bookmarks.json"
    note = (
        "PROMETHEUS_BOOKMARKS_SQLITE / PROMETHEUS_BOOKMARKS_JSON_OFF "
        "(default off; json_off fail-closed without sqlite)"
    )
    if not path.is_file():
        return InventoryFile(
            kind="bookmarks", path=str(path), exists=False, note=f"absent; {note}"
        )
    count = 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            count = len(data)
    except (OSError, json.JSONDecodeError):
        return InventoryFile(
            kind="bookmarks",
            path=str(path),
            exists=True,
            size=path.stat().st_size,
            sha256=_sha256_file(path),
            note=f"unreadable_json; {note}",
        )
    st = path.stat()
    return InventoryFile(
        kind="bookmarks",
        path=str(path),
        exists=True,
        size=int(st.st_size),
        sha256=_sha256_file(path),
        record_count=count,
        note=note,
    )


def _inventory_agent_state(root: Path) -> InventoryFile:
    folder = root / "chats" / "agent-state"
    note = (
        "PROMETHEUS_AGENT_STATE_SQLITE / PROMETHEUS_AGENT_STATE_JSON_OFF "
        "(default off; json_off fail-closed without sqlite)"
    )
    if not folder.is_dir():
        return InventoryFile(
            kind="agent_state", path=str(folder), exists=False, note=f"absent; {note}"
        )
    files = 0
    total = 0
    for child in folder.glob("*.json"):
        if child.is_file():
            files += 1
            try:
                total += child.stat().st_size
            except OSError:
                pass
    return InventoryFile(
        kind="agent_state",
        path=str(folder),
        exists=True,
        size=total,
        record_count=files,
        note=note,
    )


def _inventory_task_snapshots(root: Path) -> InventoryFile:
    folder = root / "memory" / "task-snapshots"
    note = (
        "PROMETHEUS_TASK_SNAPSHOTS_SQLITE / PROMETHEUS_TASK_SNAPSHOTS_JSON_OFF "
        "(default off; json_off fail-closed without sqlite)"
    )
    if not folder.is_dir():
        return InventoryFile(
            kind="task_snapshots",
            path=str(folder),
            exists=False,
            note=f"absent; {note}",
        )
    files = 0
    total = 0
    for child in folder.rglob("*.json"):
        if child.is_file():
            files += 1
            try:
                total += child.stat().st_size
            except OSError:
                pass
    return InventoryFile(
        kind="task_snapshots",
        path=str(folder),
        exists=True,
        size=total,
        record_count=files,
        note=note,
    )


def _inventory_task_events(root: Path) -> InventoryFile:
    folder = root / "memory" / "task-events"
    note = (
        "PROMETHEUS_TASK_EVENTS_SQLITE (default off; JSONL still written under "
        "dual-write) + PROMETHEUS_TASK_EVENTS_JSONL_OFF (default off; "
        "fail-closed without sqlite; distinct from admission_store.task_events)"
    )
    if not folder.is_dir():
        return InventoryFile(
            kind="task_events",
            path=str(folder),
            exists=False,
            note=f"absent; {note}",
        )
    files = 0
    lines = 0
    total = 0
    for child in folder.glob("*.jsonl"):
        if not child.is_file():
            continue
        files += 1
        try:
            total += child.stat().st_size
        except OSError:
            pass
        try:
            with child.open("r", encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        lines += 1
        except OSError:
            pass
    return InventoryFile(
        kind="task_events",
        path=str(folder),
        exists=True,
        size=total,
        record_count=lines if lines else files,
        note=note,
    )


def _inventory_chats(root: Path) -> InventoryFile:
    folder = root / "chats"
    if not folder.is_dir():
        return InventoryFile(kind="chats", path=str(folder), exists=False, note="absent")
    files = 0
    messages = 0
    total = 0
    for child in folder.glob("*.json"):
        if not child.is_file():
            continue
        files += 1
        try:
            total += child.stat().st_size
        except OSError:
            pass
        data, _reason = _parse_chat_file(child)
        if data is None:
            continue
        msgs = data.get("messages") or []
        if isinstance(msgs, list):
            messages += len(msgs)
    return InventoryFile(
        kind="chats",
        path=str(folder),
        exists=True,
        size=total,
        record_count=messages,
        note=(
            f"files={files}; import via migration_002; "
            "PROMETHEUS_CHAT_LOG_SQLITE / PROMETHEUS_CHAT_LOG_JSONL_OFF "
            "(default off; jsonl_off fail-closed without sqlite; "
            "list_chats enumerates SQLite-only when jsonl_off armed; "
            "delete_chat/chat_exists SQLite-only CRUD when jsonl_off armed; "
            "rename_chat/create_new_chat SQLite meta when jsonl_off armed)"
        ),
    )


def _inventory_memory_items(root: Path) -> InventoryFile:
    path = root / "memory" / "items.jsonl"
    note = (
        "import via migration_003 (tombstones applied); opt-in product dual-write via "
        "PROMETHEUS_MEMORY_ITEMS_SQLITE / memory_items_sqlite (default off); "
        "PROMETHEUS_MEMORY_ITEMS_JSONL_OFF / memory_items_jsonl_off "
        "(default off; jsonl_off fail-closed without sqlite; "
        "SQLite-primary reload skips items.jsonl when armed)"
    )
    if not path.is_file():
        return InventoryFile(
            kind="memory_items", path=str(path), exists=False, note=f"absent; {note}"
        )
    count = 0
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                count += 1
    except OSError:
        count = 0
    st = path.stat()
    return InventoryFile(
        kind="memory_items",
        path=str(path),
        exists=True,
        size=int(st.st_size),
        sha256=_sha256_file(path),
        record_count=count,
        note=note,
    )


def _inventory_memory_strength(root: Path) -> InventoryFile:
    path = root / "memory" / "strength.json"
    note = (
        "PROMETHEUS_MEMORY_STRENGTH_SQLITE / memory_strength_sqlite "
        "(default off; dual-write into legacy_memory_strength; Wave82 S1); "
        "PROMETHEUS_MEMORY_STRENGTH_JSON_OFF / memory_strength_json_off "
        "(default off; fail-closed without sqlite; Wave83 S1); "
        "JSON remains sole default writer; S1 gate still Not Go"
    )
    if not path.is_file():
        return InventoryFile(
            kind="memory_strength",
            path=str(path),
            exists=False,
            note=f"absent; {note}",
        )
    count = 0
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            count = len(raw)
    except (OSError, json.JSONDecodeError, UnicodeError):
        count = 0
    st = path.stat()
    return InventoryFile(
        kind="memory_strength",
        path=str(path),
        exists=True,
        size=int(st.st_size),
        sha256=_sha256_file(path),
        record_count=count,
        note=note,
    )


def _inventory_orchestrator_schedules(root: Path) -> InventoryFile:
    path = root / "memory" / "orchestrator_schedules.json"
    note = (
        "PROMETHEUS_ORCHESTRATOR_SCHEDULES_SQLITE / orchestrator_schedules_sqlite "
        "(default off; dual-write into legacy_orchestrator_schedules; Wave84 S2); "
        "PROMETHEUS_ORCHESTRATOR_SCHEDULES_JSON_OFF / orchestrator_schedules_json_off "
        "(default off; fail-closed without sqlite; Wave85 S2); "
        "JSON remains sole default writer; S2 gate still Not Go"
    )
    if not path.is_file():
        return InventoryFile(
            kind="orchestrator_schedules",
            path=str(path),
            exists=False,
            note=f"absent; {note}",
        )
    count = 0
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            count = len(raw)
        elif isinstance(raw, dict) and isinstance(raw.get("schedules"), list):
            count = len(raw["schedules"])
    except (OSError, json.JSONDecodeError, UnicodeError):
        count = 0
    st = path.stat()
    return InventoryFile(
        kind="orchestrator_schedules",
        path=str(path),
        exists=True,
        size=int(st.st_size),
        sha256=_sha256_file(path),
        record_count=count,
        note=note,
    )


def _inventory_schedule_offers(root: Path) -> InventoryFile:
    path = root / "memory" / "schedule_offers.json"
    note = (
        "PROMETHEUS_SCHEDULE_OFFERS_SQLITE / schedule_offers_sqlite "
        "(default off; dual-write into legacy_schedule_offers; Wave86 S2); "
        "PROMETHEUS_SCHEDULE_OFFERS_JSON_OFF / schedule_offers_json_off "
        "(default off; fail-closed without sqlite; Wave87 S2); "
        "JSON remains sole default writer; S2 gate still Not Go"
    )
    if not path.is_file():
        return InventoryFile(
            kind="schedule_offers",
            path=str(path),
            exists=False,
            note=f"absent; {note}",
        )
    count = 0
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            count = sum(1 for v in raw.values() if isinstance(v, dict))
    except (OSError, json.JSONDecodeError, UnicodeError):
        count = 0
    st = path.stat()
    return InventoryFile(
        kind="schedule_offers",
        path=str(path),
        exists=True,
        size=int(st.st_size),
        sha256=_sha256_file(path),
        record_count=count,
        note=note,
    )


def mirror_product_memory_item(
    item: dict[str, Any],
    *,
    tombstoned: bool = False,
    path: Optional[Path] = None,
) -> dict[str, Any]:
    """Best-effort product dual-write of one memory item (Wave59)."""
    if not isinstance(item, dict) or not str(item.get("id") or "").strip():
        return {"created": False, "updated": False, "reason": "invalid"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.upsert_product_memory_item(item, tombstoned=tombstoned)
    except Exception as exc:
        return {"created": False, "updated": False, "reason": f"error:{exc}"}


def purge_product_memory_item(
    item_id: str, *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort remove one dual-written memory row (Wave59 non-tombstone delete)."""
    iid = str(item_id or "").strip()
    if not iid:
        return {"deleted": False, "reason": "missing_id"}
    try:
        store = open_migration_store(path, reuse=True)
        return {"deleted": bool(store.delete_memory_item(iid)), "id": iid}
    except Exception as exc:
        return {"deleted": False, "reason": f"error:{exc}"}


def sync_product_memory_strength(
    data: dict[str, Any], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort sync of the strength overlay map into SQLite (Wave82)."""
    if not isinstance(data, dict):
        return {"upserted": 0, "deleted": 0, "reason": "not_a_dict"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.sync_product_memory_strength(data)
    except Exception as exc:
        return {"upserted": 0, "deleted": 0, "reason": f"error:{exc}"}


def mirror_product_memory_strength(
    item_id: str, record: dict[str, Any], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort product dual-write of one strength overlay row (Wave82)."""
    iid = str(item_id or "").strip()
    if not iid or not isinstance(record, dict):
        return {"created": False, "updated": False, "reason": "invalid"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.upsert_product_memory_strength(iid, record)
    except Exception as exc:
        return {"created": False, "updated": False, "reason": f"error:{exc}"}


def purge_product_memory_strength(
    item_id: str, *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort remove one dual-written strength overlay row (Wave82)."""
    iid = str(item_id or "").strip()
    if not iid:
        return {"deleted": False, "reason": "missing_id"}
    try:
        store = open_migration_store(path, reuse=True)
        return {
            "deleted": bool(store.delete_memory_strength(iid)),
            "id": iid,
        }
    except Exception as exc:
        return {"deleted": False, "reason": f"error:{exc}"}


def mirror_product_bookmark(
    record: dict[str, Any], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort product dual-write of one bookmark (Wave61)."""
    if not isinstance(record, dict) or not str(record.get("id") or "").strip():
        return {"created": False, "updated": False, "reason": "invalid"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.upsert_product_bookmark(record)
    except Exception as exc:
        return {"created": False, "updated": False, "reason": f"error:{exc}"}


def purge_product_bookmark(
    bookmark_id: str, *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort remove one dual-written bookmark (Wave61)."""
    bid = str(bookmark_id or "").strip()
    if not bid:
        return {"deleted": False, "reason": "missing_id"}
    try:
        store = open_migration_store(path, reuse=True)
        return {"deleted": bool(store.delete_bookmark(bid)), "id": bid}
    except Exception as exc:
        return {"deleted": False, "reason": f"error:{exc}"}


def sync_product_bookmarks(
    records: list[dict[str, Any]], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort sync of the full bookmark list into SQLite (Wave61)."""
    if not isinstance(records, list):
        return {"upserted": 0, "deleted": 0, "reason": "not_a_list"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.sync_product_bookmarks(records)
    except Exception as exc:
        return {"upserted": 0, "deleted": 0, "reason": f"error:{exc}"}


def sync_product_orchestrator_schedules(
    records: list[dict[str, Any]], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort sync of the full orchestrator schedule list into SQLite (Wave84)."""
    if not isinstance(records, list):
        return {"upserted": 0, "deleted": 0, "reason": "not_a_list"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.sync_product_orchestrator_schedules(records)
    except Exception as exc:
        return {"upserted": 0, "deleted": 0, "reason": f"error:{exc}"}


def sync_product_schedule_offers(
    data: dict[str, Any], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort sync of the schedule-offers map into SQLite (Wave86)."""
    if not isinstance(data, dict):
        return {"upserted": 0, "deleted": 0, "reason": "not_a_dict"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.sync_product_schedule_offers(data)
    except Exception as exc:
        return {"upserted": 0, "deleted": 0, "reason": f"error:{exc}"}


def mirror_product_agent_state(
    record: dict[str, Any], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort product dual-write of one agent-state blob (Wave63)."""
    if not isinstance(record, dict) or not str(record.get("chat_id") or "").strip():
        return {"created": False, "updated": False, "reason": "invalid"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.upsert_product_agent_state(record)
    except Exception as exc:
        return {"created": False, "updated": False, "reason": f"error:{exc}"}


def purge_product_agent_state(
    chat_id: str, *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort remove one dual-written agent-state row (Wave63)."""
    cid = str(chat_id or "").strip()
    if not cid:
        return {"deleted": False, "reason": "missing_chat_id"}
    try:
        store = open_migration_store(path, reuse=True)
        return {"deleted": bool(store.delete_agent_state(cid)), "chat_id": cid}
    except Exception as exc:
        return {"deleted": False, "reason": f"error:{exc}"}


def mirror_product_task_snapshot(
    record: dict[str, Any], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort product dual-write of one task snapshot (Wave65)."""
    if not isinstance(record, dict) or not str(record.get("snapshot_id") or "").strip():
        return {"created": False, "updated": False, "reason": "invalid"}
    if not str(record.get("task_id") or "").strip():
        return {"created": False, "updated": False, "reason": "invalid"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.upsert_product_task_snapshot(record)
    except Exception as exc:
        return {"created": False, "updated": False, "reason": f"error:{exc}"}


def purge_product_task_snapshot(
    snapshot_id: str, *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort remove one dual-written task-snapshot row (Wave65)."""
    sid = str(snapshot_id or "").strip()
    if not sid:
        return {"deleted": False, "reason": "missing_snapshot_id"}
    try:
        store = open_migration_store(path, reuse=True)
        return {"deleted": bool(store.delete_task_snapshot(sid)), "snapshot_id": sid}
    except Exception as exc:
        return {"deleted": False, "reason": f"error:{exc}"}


def mirror_product_task_event(
    record: dict[str, Any], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort product dual-write of one task event (Wave67)."""
    if not isinstance(record, dict) or not str(record.get("event_id") or "").strip():
        return {"created": False, "updated": False, "reason": "invalid"}
    if not str(record.get("task_id") or "").strip():
        return {"created": False, "updated": False, "reason": "invalid"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.upsert_product_task_event(record)
    except Exception as exc:
        return {"created": False, "updated": False, "reason": f"error:{exc}"}


def purge_product_task_event(
    event_id: str, *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort remove one dual-written task-event row (Wave67)."""
    eid = str(event_id or "").strip()
    if not eid:
        return {"deleted": False, "reason": "missing_event_id"}
    try:
        store = open_migration_store(path, reuse=True)
        return {"deleted": bool(store.delete_task_event(eid)), "event_id": eid}
    except Exception as exc:
        return {"deleted": False, "reason": f"error:{exc}"}


def mirror_product_prompt(
    *,
    kind: str,
    path: str,
    body: str,
    sha256: str = "",
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Best-effort product dual-write of one identity prompt (Wave69)."""
    k = str(kind or "").strip()
    p = str(path or "").strip()
    if not k or not p:
        return {"created": False, "updated": False, "reason": "invalid"}
    try:
        store = open_migration_store(db_path, reuse=True)
        return store.upsert_product_prompt(
            kind=k, path=p, body=body, sha256=sha256
        )
    except Exception as exc:
        return {"created": False, "updated": False, "reason": f"error:{exc}"}


def _inventory_prompts(root: Path) -> InventoryFile:
    note = (
        "import via migration_004; opt-in product dual-write via "
        "PROMETHEUS_PROMPTS_SQLITE / prompts_sqlite (default off; markdown "
        "still written under dual-write; product upsert updates sha — distinct "
        "from import first-sha quarantine); opt-in markdown-off via "
        "PROMETHEUS_PROMPTS_MD_OFF / prompts_md_off (default off; fail-closed "
        "without sqlite; SQLite-primary identity reload; existing .md not wiped)"
    )
    present = 0
    total = 0
    paths: list[str] = []
    for _kind, rel in _PROMPT_FILES:
        path = root / rel
        if path.is_file():
            present += 1
            paths.append(str(path))
            try:
                total += path.stat().st_size
            except OSError:
                pass
    if present == 0:
        return InventoryFile(
            kind="prompts",
            path=str(root / "identity"),
            exists=False,
            note=f"absent; {note}",
        )
    return InventoryFile(
        kind="prompts",
        path=str(root / "identity"),
        exists=True,
        size=total,
        record_count=present,
        note=note + "; paths=" + ",".join(paths),
    )


def _learning_record_id(kind: str, record: dict[str, Any]) -> str:
    """Stable id for a learning JSONL row (Wave73 dual-write)."""
    explicit = str(
        record.get("record_id") or record.get("id") or ""
    ).strip()
    if explicit:
        return explicit
    k = str(kind or "").strip().lower()
    owner = str(record.get("owner_id") or "").strip()
    item_id = str(record.get("item_id") or "").strip()
    assessment_id = str(record.get("assessment_id") or "").strip()
    scored_at = str(record.get("scored_at") or record.get("created_at") or "").strip()
    row_kind = str(record.get("kind") or "").strip()
    if k == "practice":
        if row_kind == "practice_grade" and item_id:
            return f"practice_grade:{item_id}:{scored_at or 'na'}"
        if item_id:
            return f"practice_item:{item_id}"
    if k == "assessments" and assessment_id:
        return f"assessment:{assessment_id}"
    if k == "progress":
        if assessment_id:
            return f"progress:{row_kind or 'row'}:{assessment_id}"
        if owner and scored_at:
            return f"progress:{row_kind or 'row'}:{owner}:{scored_at}"
    if k == "tombstone" and owner:
        return f"tombstone:{owner}:{scored_at or uuid.uuid4().hex[:12]}"
    digest = hashlib.sha256(
        json.dumps(record, ensure_ascii=False, sort_keys=True, default=str).encode(
            "utf-8"
        )
    ).hexdigest()[:24]
    return f"{k or 'learning'}:{digest}"


def mirror_product_learning_record(
    record: dict[str, Any],
    *,
    kind: str,
    path: Optional[Path] = None,
) -> dict[str, Any]:
    """Best-effort product dual-write of one learning JSONL row (Wave73)."""
    if not isinstance(record, dict):
        return {"created": False, "updated": False, "reason": "invalid"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.upsert_product_learning_record(record, kind=kind)
    except Exception as exc:
        return {"created": False, "updated": False, "reason": f"error:{exc}"}


def purge_product_learning_record(
    record_id: str, *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort remove one dual-written learning row (Wave73)."""
    rid = str(record_id or "").strip()
    if not rid:
        return {"deleted": False, "reason": "missing_record_id"}
    try:
        store = open_migration_store(path, reuse=True)
        return {"deleted": bool(store.delete_learning_record(rid)), "record_id": rid}
    except Exception as exc:
        return {"deleted": False, "reason": f"error:{exc}"}


def purge_product_learning_owner(
    owner_id: str, *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort remove all dual-written learning rows for one owner (Wave73)."""
    oid = str(owner_id or "").strip()
    if not oid:
        return {"deleted": 0, "reason": "missing_owner_id"}
    try:
        store = open_migration_store(path, reuse=True)
        n = store.delete_learning_owner(oid)
        return {"deleted": n, "owner_id": oid}
    except Exception as exc:
        return {"deleted": 0, "reason": f"error:{exc}"}


def mirror_product_learning_consent(
    record: dict[str, Any], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort product dual-write of one learning consent (Wave80)."""
    if not isinstance(record, dict) or not str(
        record.get("consent_id") or ""
    ).strip():
        return {"created": False, "updated": False, "reason": "invalid"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.upsert_product_learning_consent(record)
    except Exception as exc:
        return {"created": False, "updated": False, "reason": f"error:{exc}"}


def sync_product_learning_consents(
    records: list[dict[str, Any]], *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort sync of the full consent list into SQLite (Wave80)."""
    if not isinstance(records, list):
        return {"upserted": 0, "deleted": 0, "reason": "not_a_list"}
    try:
        store = open_migration_store(path, reuse=True)
        return store.sync_product_learning_consents(records)
    except Exception as exc:
        return {"upserted": 0, "deleted": 0, "reason": f"error:{exc}"}


def purge_product_learning_consent(
    consent_id: str, *, path: Optional[Path] = None
) -> dict[str, Any]:
    """Best-effort remove one dual-written learning consent (Wave80)."""
    cid = str(consent_id or "").strip()
    if not cid:
        return {"deleted": False, "reason": "missing_consent_id"}
    try:
        store = open_migration_store(path, reuse=True)
        return {
            "deleted": bool(store.delete_learning_consent(cid)),
            "consent_id": cid,
        }
    except Exception as exc:
        return {"deleted": False, "reason": f"error:{exc}"}


def _inventory_learning(root: Path) -> InventoryFile:
    folder = root / "learning"
    note = (
        "PROMETHEUS_LEARNING_SQLITE / learning_sqlite (default off; dual-write "
        "into legacy_learning_records; Wave73 S4) + "
        "PROMETHEUS_LEARNING_JSONL_OFF / learning_jsonl_off (default off; "
        "fail-closed without sqlite; Wave74; skip learning/*.jsonl; "
        "SQLite-primary reload) + "
        "PROMETHEUS_LEARNING_CONSENT_SQLITE / learning_consent_sqlite "
        "(default off; dual-write learning/consent.json into "
        "legacy_learning_consents; Wave80) + "
        "PROMETHEUS_LEARNING_CONSENT_JSON_OFF / learning_consent_json_off "
        "(default off; fail-closed without sqlite; Wave81; skip consent.json; "
        "SQLite-primary reload; S4 gate / attested pilot still Not Go)"
    )
    if not folder.is_dir():
        return InventoryFile(
            kind="learning",
            path=str(folder),
            exists=False,
            note=f"absent; {note}",
        )
    files = 0
    lines = 0
    total = 0
    for child in folder.glob("*.jsonl"):
        if not child.is_file():
            continue
        files += 1
        try:
            total += child.stat().st_size
        except OSError:
            pass
        try:
            with child.open("r", encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        lines += 1
        except OSError:
            pass
    consent_path = folder / "consent.json"
    consent_count = 0
    if consent_path.is_file():
        files += 1
        try:
            total += consent_path.stat().st_size
        except OSError:
            pass
        try:
            raw = json.loads(consent_path.read_text(encoding="utf-8"))
            rows = raw.get("consents") if isinstance(raw, dict) else []
            if isinstance(rows, list):
                consent_count = len(rows)
        except (OSError, json.JSONDecodeError, TypeError):
            consent_count = 0
    record_count = lines + consent_count
    if record_count == 0:
        record_count = files
    return InventoryFile(
        kind="learning",
        path=str(folder),
        exists=True,
        size=total,
        record_count=record_count,
        note=note,
    )
