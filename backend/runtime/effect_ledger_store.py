"""SQLite WAL effect ledger (S2 / PR-17 / ADR-06 foundations).

Opt-in durable companion to ``runtime.effect_ledger`` JSONL
(``<data>/effects/ledger.jsonl``). Feature flag
``PROMETHEUS_EFFECT_LEDGER_SQLITE`` / settings ``effect_ledger_sqlite``
(default **off**) dual-writes intent/status rows and serves dual-read
lookups when enabled.

Schema is product-ledger adjacency to Master Spec §5.2 ``effects``
(operation, args_digest, idempotency_key, effect_status, remote_receipt).
``task_id`` is optional (from meta) — current JSONL rows often omit it.

Does **not** claim S2 Go, flip the product default, or live Google reconcile.
JSONL-off (Wave53) is opt-in via ``effect_ledger_jsonl_off`` and still defaults
**off**.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

SCHEMA_VERSION = 1
DEFAULT_DB_NAME = "effect_ledger.sqlite"

_LOCK = threading.Lock()
_OPEN: dict[str, "EffectLedgerStore"] = {}


def default_db_path(root: Optional[Path] = None) -> Path:
    from config import data_root

    base = Path(root) if root is not None else data_root()
    dest = base / "runtime"
    dest.mkdir(parents=True, exist_ok=True)
    return dest / DEFAULT_DB_NAME


def open_effect_store(path: Optional[Path] = None, *, reuse: bool = True) -> "EffectLedgerStore":
    resolved = Path(path) if path else default_db_path()
    key = str(resolved.resolve()) if resolved.exists() else str(resolved)
    if not reuse:
        return EffectLedgerStore(resolved)
    with _LOCK:
        existing = _OPEN.get(key)
        if existing is not None and not existing.closed:
            return existing
        store = EffectLedgerStore(resolved)
        _OPEN[key] = store
        return store


def close_all_for_tests() -> None:
    with _LOCK:
        stores = list(_OPEN.values())
        _OPEN.clear()
    for store in stores:
        store.close()


def upsert_effect(record: dict[str, Any], *, path: Optional[Path] = None) -> dict[str, Any]:
    """Insert or replace one ledger row by id. Idempotent on id + key."""
    store = open_effect_store(path, reuse=True)
    return store.upsert(record)


def get_effect(
    *,
    idempotency_key: str = "",
    effect_id: str = "",
    path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    store = open_effect_store(path, reuse=True)
    if effect_id:
        return store.get_by_id(effect_id)
    return store.get_by_key(idempotency_key)


def list_effects(
    *,
    channel: str = "",
    limit: int = 100,
    path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    store = open_effect_store(path, reuse=True)
    return store.list_effects(channel=channel, limit=limit)


class EffectLedgerStore:
    """Single-process SQLite WAL store for product effect-ledger dual-write."""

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
                CREATE TABLE IF NOT EXISTS effects (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL DEFAULT '',
                    channel TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    args_digest TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    effect_status TEXT NOT NULL,
                    remote_receipt TEXT NOT NULL DEFAULT '',
                    reconciliation_status TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    record_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                -- Non-unique: JSONL may append duplicate_blocked mirrors under the
                -- same idempotency_key (Master Spec §5.2 effects.idempotency_key
                -- is also non-unique). Lookups take the newest updated_at row.
                CREATE INDEX IF NOT EXISTS idx_effects_idem
                    ON effects(idempotency_key, updated_at);
                CREATE INDEX IF NOT EXISTS idx_effects_channel
                    ON effects(channel, updated_at);
                CREATE INDEX IF NOT EXISTS idx_effects_status
                    ON effects(effect_status);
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

    def upsert(self, record: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(record, dict):
            return {"created": False, "updated": False, "reason": "invalid"}
        eid = str(record.get("id") or "").strip()
        key = str(record.get("idempotency_key") or "").strip()
        if not eid or not key:
            return {"created": False, "updated": False, "reason": "missing_id_or_key"}
        meta = record.get("meta") if isinstance(record.get("meta"), dict) else {}
        task_id = str(record.get("task_id") or meta.get("task_id") or "").strip()
        channel = str(record.get("channel") or "external").strip().lower() or "external"
        operation = str(record.get("operation") or "write").strip().lower() or "write"
        args_digest = str(record.get("args_digest") or "")
        status = str(record.get("status") or record.get("effect_status") or "intent")
        receipt = str(record.get("remote_receipt") or "")
        recon = str(record.get("reconciliation_status") or "")
        if status in {"reconciled_absent", "succeeded"} and not recon:
            recon = status
        error = str(record.get("error") or "")[:500]
        try:
            created_at = float(record.get("created_at") or time.time())
        except (TypeError, ValueError):
            created_at = time.time()
        try:
            updated_at = float(record.get("updated_at") or created_at)
        except (TypeError, ValueError):
            updated_at = created_at
        body = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM effects WHERE id = ?", (eid,)
            ).fetchone()
            try:
                if existing is None:
                    self._conn.execute(
                        """
                        INSERT INTO effects(
                            id, task_id, channel, operation, args_digest,
                            idempotency_key, effect_status, remote_receipt,
                            reconciliation_status, error, record_json,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            eid,
                            task_id,
                            channel,
                            operation,
                            args_digest,
                            key,
                            status,
                            receipt,
                            recon,
                            error,
                            body,
                            created_at,
                            updated_at,
                        ),
                    )
                    self._conn.commit()
                    return {"created": True, "updated": False, "id": eid}
                self._conn.execute(
                    """
                    UPDATE effects SET
                        task_id = ?, channel = ?, operation = ?,
                        args_digest = ?, idempotency_key = ?,
                        effect_status = ?, remote_receipt = ?,
                        reconciliation_status = ?, error = ?,
                        record_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        task_id,
                        channel,
                        operation,
                        args_digest,
                        key,
                        status,
                        receipt,
                        recon,
                        error,
                        body,
                        updated_at,
                        eid,
                    ),
                )
                self._conn.commit()
                return {"created": False, "updated": True, "id": eid}
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return {
                    "created": False,
                    "updated": False,
                    "deduped": True,
                    "id": eid,
                    "reason": "integrity",
                }

    def get_by_id(self, effect_id: str) -> Optional[dict[str, Any]]:
        want = (effect_id or "").strip()
        if not want:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT record_json FROM effects WHERE id = ?", (want,)
            ).fetchone()
        return _row_record(row)

    def get_by_key(self, idempotency_key: str) -> Optional[dict[str, Any]]:
        key = (idempotency_key or "").strip()
        if not key:
            return None
        with self._lock:
            row = self._conn.execute(
                """
                SELECT record_json FROM effects
                WHERE idempotency_key = ?
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (key,),
            ).fetchone()
        return _row_record(row)

    def list_effects(self, *, channel: str = "", limit: int = 100) -> list[dict[str, Any]]:
        chan = (channel or "").strip().lower()
        lim = max(1, min(int(limit or 100), 500))
        with self._lock:
            if chan:
                rows = self._conn.execute(
                    """
                    SELECT record_json FROM effects
                    WHERE channel = ?
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (chan, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT record_json FROM effects
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (lim,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            rec = _row_record(row)
            if rec:
                out.append(rec)
        return out

    def list_for_seed(self, *, limit: int = 2000) -> list[dict[str, Any]]:
        """Chronological rows for JSONL-off in-memory seed (oldest first)."""
        lim = max(1, min(int(limit or 2000), 5000))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT record_json FROM effects
                ORDER BY created_at ASC, updated_at ASC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            rec = _row_record(row)
            if rec and str(rec.get("idempotency_key") or "").strip():
                out.append(rec)
        return out

    def count(self, *, channel: str = "") -> int:
        chan = (channel or "").strip().lower()
        with self._lock:
            if chan:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM effects WHERE channel = ?", (chan,)
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM effects").fetchone()
        return int(row["n"] if row else 0)


def _row_record(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
    if row is None:
        return None
    try:
        data = json.loads(row["record_json"])
    except (TypeError, json.JSONDecodeError, KeyError):
        return None
    return data if isinstance(data, dict) else None
