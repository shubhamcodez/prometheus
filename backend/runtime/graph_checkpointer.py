"""SQLite WAL LangGraph checkpointer (S1 foundations).

Implements ``BaseCheckpointSaver`` against a local SQLite WAL database so a
compiled router (or any StateGraph) can resume ``thread_id`` state after
process restart. Schema mirrors the lightweight LangGraph SqliteSaver shape
(checkpoints + writes) without adding ``langgraph-checkpoint-sqlite``.

Promise for this foundations cut:

- ``PRAGMA journal_mode=WAL``
- put → close → reopen → get_tuple round-trip
- pending writes survive reopen
- ``create_router_graph(checkpointer=...)`` can compile against this saver

Does **not** claim S1 Go, product-wide ``ainvoke`` thread_id wiring, automatic
replan *execution*, or full JSON task-snapshot migration.
"""
from __future__ import annotations

import json
import random
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, Optional, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    SerializerProtocol,
    get_checkpoint_id,
    get_checkpoint_metadata,
    writes_sort_key,
)

SCHEMA_VERSION = 1
DEFAULT_DB_NAME = "graph-checkpoints.sqlite"

_LOCK = threading.Lock()
_OPEN: dict[str, "SqliteWalCheckpointer"] = {}


def default_db_path() -> Path:
    from config import data_root

    root = data_root() / "runtime"
    root.mkdir(parents=True, exist_ok=True)
    return root / DEFAULT_DB_NAME


def open_checkpointer(
    path: Optional[Path] = None, *, reuse: bool = True
) -> "SqliteWalCheckpointer":
    """Open (or reuse) a SQLite WAL LangGraph checkpointer."""
    resolved = Path(path) if path else default_db_path()
    # Always resolve so 8.3 TEMP (RUNNER~1) and the long form share one cache key.
    try:
        key = str(resolved.resolve())
    except OSError:
        key = str(resolved)
    if not reuse:
        return SqliteWalCheckpointer(resolved)
    with _LOCK:
        existing = _OPEN.get(key)
        if existing is not None and not existing.closed:
            return existing
        store = SqliteWalCheckpointer(resolved)
        _OPEN[key] = store
        return store


def close_all_for_tests() -> None:
    with _LOCK:
        stores = list(_OPEN.values())
        _OPEN.clear()
    for store in stores:
        store.close()


class SqliteWalCheckpointer(BaseCheckpointSaver[str]):
    """Single-process SQLite WAL checkpointer for local Prometheus runs."""

    def __init__(
        self,
        path: Path,
        *,
        serde: SerializerProtocol | None = None,
    ) -> None:
        super().__init__(serde=serde)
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

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode").fetchone()
            return str(row[0]).lower() if row else ""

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
                CREATE TABLE IF NOT EXISTS checkpoints (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    checkpoint_id TEXT NOT NULL,
                    parent_checkpoint_id TEXT,
                    type TEXT,
                    checkpoint BLOB,
                    metadata BLOB,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
                );
                CREATE TABLE IF NOT EXISTS writes (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    checkpoint_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    task_path TEXT NOT NULL DEFAULT '',
                    idx INTEGER NOT NULL,
                    channel TEXT NOT NULL,
                    type TEXT,
                    value BLOB,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                );
                """
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            self._conn.commit()

    def get_next_version(self, current: str | None, channel: None) -> str:
        if current is None:
            current_v = 0
        elif isinstance(current, int):
            current_v = current
        else:
            current_v = int(str(current).split(".", 1)[0])
        next_v = current_v + 1
        next_h = random.random()
        return f"{next_v:032}.{next_h:016}"

    def _load_pending_writes(
        self, thread_id: str, checkpoint_ns: str, checkpoint_id: str
    ) -> list[tuple[str, str, Any]]:
        rows = self._conn.execute(
            """
            SELECT task_id, channel, type, value, task_path, idx
            FROM writes
            WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
            """,
            (thread_id, checkpoint_ns, checkpoint_id),
        ).fetchall()
        ordered = sorted(
            rows,
            key=lambda r: writes_sort_key(str(r["task_path"] or ""), r["task_id"], int(r["idx"])),
        )
        out: list[tuple[str, str, Any]] = []
        for row in ordered:
            out.append(
                (
                    str(row["task_id"]),
                    str(row["channel"]),
                    self.serde.loads_typed((row["type"], row["value"])),
                )
            )
        return out

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        with self._lock:
            if self._closed:
                raise RuntimeError("checkpointer closed")
            thread_id = str(config["configurable"]["thread_id"])
            checkpoint_ns = str(config["configurable"].get("checkpoint_ns", "") or "")
            checkpoint_id = get_checkpoint_id(config)
            if checkpoint_id:
                row = self._conn.execute(
                    """
                    SELECT thread_id, checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata
                    FROM checkpoints
                    WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
                    """,
                    (thread_id, checkpoint_ns, checkpoint_id),
                ).fetchone()
            else:
                row = self._conn.execute(
                    """
                    SELECT thread_id, checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata
                    FROM checkpoints
                    WHERE thread_id = ? AND checkpoint_ns = ?
                    ORDER BY checkpoint_id DESC
                    LIMIT 1
                    """,
                    (thread_id, checkpoint_ns),
                ).fetchone()
            if row is None:
                return None
            thread_id = str(row["thread_id"])
            checkpoint_id = str(row["checkpoint_id"])
            parent_checkpoint_id = row["parent_checkpoint_id"]
            cfg: RunnableConfig = {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                }
            }
            metadata_raw = row["metadata"]
            if metadata_raw is None:
                metadata: CheckpointMetadata = {}
            else:
                metadata = cast(
                    CheckpointMetadata,
                    json.loads(
                        metadata_raw.decode("utf-8")
                        if isinstance(metadata_raw, (bytes, bytearray))
                        else metadata_raw
                    ),
                )
            return CheckpointTuple(
                config=cfg,
                checkpoint=self.serde.loads_typed((row["type"], row["checkpoint"])),
                metadata=metadata,
                parent_config=(
                    {
                        "configurable": {
                            "thread_id": thread_id,
                            "checkpoint_ns": checkpoint_ns,
                            "checkpoint_id": parent_checkpoint_id,
                        }
                    }
                    if parent_checkpoint_id
                    else None
                ),
                pending_writes=self._load_pending_writes(
                    thread_id, checkpoint_ns, checkpoint_id
                ),
            )

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        del filter  # foundations: thread/before/limit only
        with self._lock:
            if self._closed:
                raise RuntimeError("checkpointer closed")
            params: list[Any] = []
            clauses: list[str] = []
            if config and "configurable" in config:
                thread_id = config["configurable"].get("thread_id")
                checkpoint_ns = config["configurable"].get("checkpoint_ns")
                if thread_id is not None:
                    clauses.append("thread_id = ?")
                    params.append(str(thread_id))
                if checkpoint_ns is not None:
                    clauses.append("checkpoint_ns = ?")
                    params.append(str(checkpoint_ns))
            if before and get_checkpoint_id(before):
                clauses.append("checkpoint_id < ?")
                params.append(str(get_checkpoint_id(before)))
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            sql = (
                "SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, "
                "type, checkpoint, metadata FROM checkpoints"
                f"{where} ORDER BY checkpoint_id DESC"
            )
            if limit is not None:
                sql += " LIMIT ?"
                params.append(int(limit))
            rows = self._conn.execute(sql, tuple(params)).fetchall()
            results: list[CheckpointTuple] = []
            for row in rows:
                thread_id = str(row["thread_id"])
                checkpoint_ns = str(row["checkpoint_ns"] or "")
                checkpoint_id = str(row["checkpoint_id"])
                parent_checkpoint_id = row["parent_checkpoint_id"]
                metadata_raw = row["metadata"]
                if metadata_raw is None:
                    metadata = {}
                else:
                    metadata = json.loads(
                        metadata_raw.decode("utf-8")
                        if isinstance(metadata_raw, (bytes, bytearray))
                        else metadata_raw
                    )
                results.append(
                    CheckpointTuple(
                        config={
                            "configurable": {
                                "thread_id": thread_id,
                                "checkpoint_ns": checkpoint_ns,
                                "checkpoint_id": checkpoint_id,
                            }
                        },
                        checkpoint=self.serde.loads_typed(
                            (row["type"], row["checkpoint"])
                        ),
                        metadata=cast(CheckpointMetadata, metadata),
                        parent_config=(
                            {
                                "configurable": {
                                    "thread_id": thread_id,
                                    "checkpoint_ns": checkpoint_ns,
                                    "checkpoint_id": parent_checkpoint_id,
                                }
                            }
                            if parent_checkpoint_id
                            else None
                        ),
                        pending_writes=self._load_pending_writes(
                            thread_id, checkpoint_ns, checkpoint_id
                        ),
                    )
                )
        yield from results

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        del new_versions  # channel values live inline in the checkpoint blob
        with self._lock:
            if self._closed:
                raise RuntimeError("checkpointer closed")
            thread_id = str(config["configurable"]["thread_id"])
            checkpoint_ns = str(config["configurable"].get("checkpoint_ns", "") or "")
            type_, serialized = self.serde.dumps_typed(checkpoint)
            serialized_metadata = json.dumps(
                get_checkpoint_metadata(config, metadata), ensure_ascii=False
            ).encode("utf-8", "ignore")
            self._conn.execute(
                """
                INSERT OR REPLACE INTO checkpoints (
                    thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                    type, checkpoint, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    thread_id,
                    checkpoint_ns,
                    checkpoint["id"],
                    config["configurable"].get("checkpoint_id"),
                    type_,
                    serialized,
                    serialized_metadata,
                ),
            )
            self._conn.commit()
            return {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint["id"],
                }
            }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("checkpointer closed")
            query = (
                "INSERT OR REPLACE INTO writes "
                "(thread_id, checkpoint_ns, checkpoint_id, task_id, task_path, idx, channel, type, value) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                if all(w[0] in WRITES_IDX_MAP for w in writes)
                else "INSERT OR IGNORE INTO writes "
                "(thread_id, checkpoint_ns, checkpoint_id, task_id, task_path, idx, channel, type, value) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
            )
            rows = []
            for idx, (channel, value) in enumerate(writes):
                type_, blob = self.serde.dumps_typed(value)
                rows.append(
                    (
                        str(config["configurable"]["thread_id"]),
                        str(config["configurable"].get("checkpoint_ns", "") or ""),
                        str(config["configurable"]["checkpoint_id"]),
                        task_id,
                        task_path,
                        WRITES_IDX_MAP.get(channel, idx),
                        channel,
                        type_,
                        blob,
                    )
                )
            self._conn.executemany(query, rows)
            self._conn.commit()

    def delete_thread(self, thread_id: str) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("checkpointer closed")
            tid = str(thread_id)
            self._conn.execute("DELETE FROM checkpoints WHERE thread_id = ?", (tid,))
            self._conn.execute("DELETE FROM writes WHERE thread_id = ?", (tid,))
            self._conn.commit()

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self.get_tuple(config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ):
        for item in self.list(config, filter=filter, before=before, limit=limit):
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self.put(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self.put_writes(config, writes, task_id, task_path=task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        self.delete_thread(thread_id)


__all__ = [
    "SCHEMA_VERSION",
    "DEFAULT_DB_NAME",
    "SqliteWalCheckpointer",
    "close_all_for_tests",
    "default_db_path",
    "open_checkpointer",
]
