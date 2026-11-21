"""SQLite WAL conversation outbox (S1/S2 / PR-08 / PR-09 foundations).

Opt-in durable companion to ``memory.conversation_outbox`` process-local deque.
Feature flag ``PROMETHEUS_CONVERSATION_OUTBOX_SQLITE`` / settings
``conversation_outbox_sqlite`` (default **off**) dual-writes committed chat
events and serves ``after_seq`` peek from this store when enabled.

JSON-off (Wave54) is opt-in via ``conversation_outbox_json_off`` and still
defaults **off** (fail-closed without sqlite): the process-local deque is
skipped and this store is product-authoritative for outbox peek.

Does **not** claim S1/S2 Go, flip the product default, or replace chat JSONL.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

SCHEMA_VERSION = 1
DEFAULT_DB_NAME = "conversation_outbox.sqlite"

_LOCK = threading.Lock()
_OPEN: dict[str, "ConversationOutboxStore"] = {}


def default_db_path(root: Optional[Path] = None) -> Path:
    from config import data_root

    base = Path(root) if root is not None else data_root()
    dest = base / "runtime"
    dest.mkdir(parents=True, exist_ok=True)
    return dest / DEFAULT_DB_NAME


def open_outbox_store(path: Optional[Path] = None, *, reuse: bool = True) -> "ConversationOutboxStore":
    resolved = Path(path) if path else default_db_path()
    key = str(resolved.resolve()) if resolved.exists() else str(resolved)
    if not reuse:
        return ConversationOutboxStore(resolved)
    with _LOCK:
        existing = _OPEN.get(key)
        if existing is not None and not existing.closed:
            return existing
        store = ConversationOutboxStore(resolved)
        _OPEN[key] = store
        return store


def close_all_for_tests() -> None:
    with _LOCK:
        stores = list(_OPEN.values())
        _OPEN.clear()
    for store in stores:
        store.close()


def record_durable(
    chat_id: str,
    message: dict[str, Any],
    *,
    path: Optional[Path] = None,
) -> dict[str, Any]:
    """Insert one committed message. Idempotent on (chat_id, message_id) and idempotency_key."""
    store = open_outbox_store(path, reuse=True)
    return store.enqueue(chat_id, message)


def peek_durable(
    *,
    chat_id: str = "",
    after_seq: int = 0,
    limit: int = 100,
    path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    store = open_outbox_store(path, reuse=True)
    return store.after_seq(chat_id=chat_id, after_seq=after_seq, limit=limit)


class ConversationOutboxStore:
    """Single-process SQLite WAL outbox for server-committed chat events."""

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
                CREATE TABLE IF NOT EXISTS outbox_events (
                    id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    state TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (chat_id, message_id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_outbox_idem
                    ON outbox_events(chat_id, idempotency_key)
                    WHERE idempotency_key != '';
                CREATE INDEX IF NOT EXISTS idx_outbox_chat_seq
                    ON outbox_events(chat_id, seq);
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

    def enqueue(self, chat_id: str, message: dict[str, Any]) -> dict[str, Any]:
        cid = str(chat_id or "").strip()
        if not cid or not isinstance(message, dict):
            return {"created": False, "deduped": False, "reason": "invalid"}
        mid = str(message.get("id") or "").strip() or ("msg_" + uuid.uuid4().hex[:12])
        try:
            seq = int(message.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        ikey = str(message.get("idempotency_key") or "").strip()[:200]
        role = str(message.get("role") or "")
        state = str(message.get("state") or "completed")
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        payload = {
            "chat_id": cid,
            "id": mid,
            "seq": seq,
            "role": role,
            "state": state,
            "idempotency_key": ikey,
        }
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        row_id = "cob_" + uuid.uuid4().hex[:16]
        with self._lock:
            if mid:
                hit = self._conn.execute(
                    "SELECT id FROM outbox_events WHERE chat_id = ? AND message_id = ?",
                    (cid, mid),
                ).fetchone()
                if hit is not None:
                    return {"created": False, "deduped": True, "id": hit["id"], "message_id": mid}
            if ikey:
                hit = self._conn.execute(
                    "SELECT id FROM outbox_events WHERE chat_id = ? AND idempotency_key = ?",
                    (cid, ikey),
                ).fetchone()
                if hit is not None:
                    return {"created": False, "deduped": True, "id": hit["id"], "message_id": mid}
            try:
                self._conn.execute(
                    """
                    INSERT INTO outbox_events(
                        id, chat_id, message_id, seq, role, state,
                        idempotency_key, payload_json, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (row_id, cid, mid, seq, role, state, ikey, body, now),
                )
                self._conn.commit()
                return {"created": True, "deduped": False, "id": row_id, "message_id": mid}
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {"created": False, "deduped": True, "message_id": mid}

    def after_seq(
        self,
        *,
        chat_id: str = "",
        after_seq: int = 0,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        cid = (chat_id or "").strip()
        floor = int(after_seq or 0)
        lim = max(1, min(int(limit or 100), 500))
        with self._lock:
            if cid:
                rows = self._conn.execute(
                    """
                    SELECT payload_json FROM outbox_events
                    WHERE chat_id = ? AND seq > ?
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (cid, floor, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT payload_json FROM outbox_events
                    WHERE seq > ?
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (floor, lim),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                out.append(json.loads(row["payload_json"]))
            except (TypeError, json.JSONDecodeError):
                continue
        return out

    def count(self, chat_id: str = "") -> int:
        cid = (chat_id or "").strip()
        with self._lock:
            if cid:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM outbox_events WHERE chat_id = ?", (cid,)
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM outbox_events").fetchone()
        return int(row["n"] if row else 0)

    def mark_delivered(self, chat_id: str, message_id: str) -> bool:
        cid = (chat_id or "").strip()
        mid = (message_id or "").strip()
        if not cid or not mid:
            return False
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE outbox_events SET status = 'delivered'
                WHERE chat_id = ? AND message_id = ?
                """,
                (cid, mid),
            )
            self._conn.commit()
            return cur.rowcount > 0
