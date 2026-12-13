"""One local memory index for episodic windows, semantic facts, and summaries.

Replaces the split vector_store.jsonl + facts.json pair. On first load, if
items.jsonl is missing, those legacy files are copied in and left on disk
so a crash mid-migration does not destroy them. Runtime item rows live in
items.jsonl. Use-counts (strength, last_used, uses) are written to
strength.json at the moment a hit is reinforced, so a restart keeps them
without rewriting the embedding log. Load applies that file over the rows.

Opt-in SQLite dual-write via ``PROMETHEUS_MEMORY_ITEMS_SQLITE`` /
``memory_items_sqlite`` (Wave59; default **off**) mirrors persist/delete into
MigrationStore ``legacy_memory_items``. Opt-in JSONL-off via
``PROMETHEUS_MEMORY_ITEMS_JSONL_OFF`` / ``memory_items_jsonl_off`` (Wave60;
default **off**; fail-closed without sqlite) skips ``items.jsonl`` and seeds
from SQLite. Opt-in strength overlay dual-write via
``PROMETHEUS_MEMORY_STRENGTH_SQLITE`` / ``memory_strength_sqlite`` (Wave82;
default **off**) mirrors ``strength.json`` into ``legacy_memory_strength``.
Opt-in JSON-off via ``PROMETHEUS_MEMORY_STRENGTH_JSON_OFF`` /
``memory_strength_json_off`` (Wave83; default **off**; fail-closed without
sqlite) skips ``strength.json`` and reloads from SQLite. Does **not** claim
S1 Go, flip product defaults, or delete existing JSON(L).

Ranking (see search):
  0.50 cosine + 0.20 lexical + 0.15 retention + 0.15 importance
Retention is MemoryBank's R = exp(-age_days / S). S starts at 1 and grows by
1 when a hit is actually used in a prompt (reinforce=True). Age is reset by
storing last_used. Low retention changes rank; it does not delete the chat
log or a fact. Generative Agents used equal weights on recency, importance,
and relevance after min-max; the lexical term stays because a desktop
assistant still has to answer when the embedding API returns nothing.

Neighbor ids (links) are the top cosine neighbors at insert time. That is
the cheap part of A-MEM / HippoRAG (associative hops). There is no LLM
rewrite of old notes and no OpenIE graph.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, List, Optional, Set

import numpy as np

from .projection import project_pca
from .schemas import Chunk, SearchResult

logger = logging.getLogger("prometheus.memory")

_WORD = re.compile(r"[a-z0-9]{3,}")
# Weights are part of the retrieval contract. Tests pin them.
W_COSINE = 0.50
W_LEXICAL = 0.20
W_RETENTION = 0.15
W_IMPORTANCE = 0.15
_IMPORTANCE = {
    "decision": 0.9,
    "fact": 0.9,
    "summary": 0.7,
    "note": 0.55,
    "doc": 0.5,
    "code": 0.45,
    "chat": 0.4,
}
_LINK_MIN = 0.25
_JSONL_LINE_MAX = 2_000_000
_LEGACY_FACTS_MAX = 2_000_000
_STRENGTH_MAX = 2_000_000
_MAX_LINKS = 3


def _lex_tokens(text: str) -> Set[str]:
    return set(_WORD.findall((text or "").lower()))


def _as_vec(embedding: List[float]) -> np.ndarray:
    return np.asarray(embedding, dtype=np.float64)


def _memory_dir() -> Path:
    from config import data_root

    folder = data_root() / "memory"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _items_path() -> Path:
    return _memory_dir() / "items.jsonl"


def _strength_path() -> Path:
    """Small absolute overlay. Sits next to items.jsonl so a patched items path covers it."""
    return _items_path().with_name("strength.json")


def _strength_record(meta: dict) -> dict[str, Any]:
    return {
        "strength": float(meta.get("strength") or 1.0),
        "last_used": float(meta.get("last_used") or 0.0),
        "uses": int(meta.get("uses") or 0),
    }


# path -> (mtime_ns, size, records). Reinforce rewrites this file; the next
# read should not parse it again. Size is part of the key so a same-tick
# rewrite still misses. Values are copied on the way out.
# Wave83 JSON-off uses ``_SQLITE_STRENGTH_KEY`` instead of a file stamp.
_STRENGTH_CACHE: "OrderedDict[str, tuple[int, int, dict[str, Any]]]" = OrderedDict()
_STRENGTH_LOCK = threading.Lock()
_SQLITE_STRENGTH_KEY = "__memory_strength_sqlite__"


def _copy_strength(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in data.items():
        out[str(key)] = dict(value) if isinstance(value, dict) else value
    return out


def _remember_strength(path: Path, mtime_ns: int, size: int, data: dict[str, Any]) -> None:
    key = str(path)
    with _STRENGTH_LOCK:
        _STRENGTH_CACHE[key] = (mtime_ns, size, _copy_strength(data))
        _STRENGTH_CACHE.move_to_end(key)
        while len(_STRENGTH_CACHE) > 4:
            _STRENGTH_CACHE.popitem(last=False)


def _remember_strength_sqlite(data: dict[str, Any]) -> None:
    with _STRENGTH_LOCK:
        _STRENGTH_CACHE[_SQLITE_STRENGTH_KEY] = (
            0,
            len(data),
            _copy_strength(data),
        )
        _STRENGTH_CACHE.move_to_end(_SQLITE_STRENGTH_KEY)
        while len(_STRENGTH_CACHE) > 4:
            _STRENGTH_CACHE.popitem(last=False)


def clear_strength_cache_for_tests() -> None:
    """Drop in-process strength overlay cache (Wave82/83 dual-write / JSON-off)."""
    with _STRENGTH_LOCK:
        _STRENGTH_CACHE.clear()


def _load_strength_from_sqlite() -> dict[str, Any]:
    """Seed strength overlay from legacy_memory_strength (Wave83 JSON-off)."""
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        mapped = store.list_product_memory_strength()
    except Exception:
        return {}
    if not isinstance(mapped, dict):
        return {}
    out: dict[str, Any] = {}
    for key, rec in mapped.items():
        if not isinstance(rec, dict):
            continue
        out[str(key)] = dict(rec)
    return out


def _read_strength_file() -> dict[str, Any]:
    # Wave83: when JSON-off is armed, SQLite is product-authoritative.
    if _memory_strength_json_off_active():
        with _STRENGTH_LOCK:
            hit = _STRENGTH_CACHE.get(_SQLITE_STRENGTH_KEY)
            if hit:
                _STRENGTH_CACHE.move_to_end(_SQLITE_STRENGTH_KEY)
                return _copy_strength(hit[2])
        data = _load_strength_from_sqlite()
        _remember_strength_sqlite(data)
        return _copy_strength(data)

    path = _strength_path()
    key = str(path)
    try:
        st = path.stat()
    except OSError:
        with _STRENGTH_LOCK:
            _STRENGTH_CACHE.pop(key, None)
        return {}
    with _STRENGTH_LOCK:
        hit = _STRENGTH_CACHE.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            _STRENGTH_CACHE.move_to_end(key)
            return _copy_strength(hit[2])
    if st.st_size > _STRENGTH_MAX:
        return {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_STRENGTH_MAX)
            more = handle.read(1)
        if more:
            return {}
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    _remember_strength(path, st.st_mtime_ns, st.st_size, data)
    return _copy_strength(data)


def _strength_replace_ok(path: Path) -> bool:
    """A missing or empty strength file can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return False
    if size == 0:
        return True
    if size > _STRENGTH_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_STRENGTH_MAX)
            if handle.read(1):
                return False
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(data, dict)


def _memory_strength_sqlite_on() -> bool:
    try:
        from config import memory_strength_sqlite_enabled

        return bool(memory_strength_sqlite_enabled())
    except Exception:
        return False


def _memory_strength_json_off_active() -> bool:
    try:
        from config import memory_strength_json_off_enabled

        return bool(memory_strength_json_off_enabled())
    except Exception:
        return False


def _mirror_strength_to_sqlite(data: dict[str, Any]) -> None:
    """Wave82: best-effort sync of the strength overlay into MigrationStore."""
    if not _memory_strength_sqlite_on():
        return
    if not isinstance(data, dict):
        return
    try:
        from runtime.store_migration import sync_product_memory_strength

        sync_product_memory_strength(data)
    except Exception:
        return


def _write_strength_file(data: dict[str, Any]) -> None:
    # Wave83: JSON-off skips strength.json; SQLite remains the durable write.
    if _memory_strength_json_off_active():
        _remember_strength_sqlite(data)
        _mirror_strength_to_sqlite(data)
        return
    path = _strength_path()
    if not _strength_replace_ok(path):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.stem}.{threading.get_ident()}.{int(time.time() * 1000)}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    try:
        st = path.stat()
        _remember_strength(path, st.st_mtime_ns, st.st_size, data)
    except OSError:
        pass
    _mirror_strength_to_sqlite(data)


def _legacy_vector_path() -> Path:
    return _memory_dir() / "vector_store.jsonl"


def _legacy_facts_path() -> Path:
    return _memory_dir() / "facts.json"


def _tombstones_path() -> Path:
    """Persistent deletion ledger. Survives index rebuild and legacy re-import."""
    return _memory_dir() / "tombstones.json"


def _fact_text_hash(text: str) -> str:
    return hashlib.sha1((text or "").strip().lower().encode("utf-8")).hexdigest()


_TOMBSTONE_CACHE: "OrderedDict[str, tuple[int, int, dict[str, Any]]]" = OrderedDict()
_TOMBSTONE_LOCK = threading.Lock()
_TOMBSTONE_MAX = 2_000_000


def _copy_tombstones(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"ids": {}, "texts": {}}
    ids = data.get("ids") if isinstance(data, dict) else None
    texts = data.get("texts") if isinstance(data, dict) else None
    if isinstance(ids, dict):
        out["ids"] = {str(k): dict(v) if isinstance(v, dict) else {"deleted_at": v} for k, v in ids.items()}
    if isinstance(texts, dict):
        out["texts"] = {str(k): dict(v) if isinstance(v, dict) else {"deleted_at": v} for k, v in texts.items()}
    return out


def _read_tombstones() -> dict[str, Any]:
    path = _tombstones_path()
    key = str(path)
    try:
        st = path.stat()
    except OSError:
        with _TOMBSTONE_LOCK:
            _TOMBSTONE_CACHE.pop(key, None)
        return {"ids": {}, "texts": {}}
    with _TOMBSTONE_LOCK:
        hit = _TOMBSTONE_CACHE.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            _TOMBSTONE_CACHE.move_to_end(key)
            return _copy_tombstones(hit[2])
    if st.st_size > _TOMBSTONE_MAX:
        return {"ids": {}, "texts": {}}
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_TOMBSTONE_MAX)
            more = handle.read(1)
        if more:
            return {"ids": {}, "texts": {}}
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return {"ids": {}, "texts": {}}
    if not isinstance(data, dict):
        return {"ids": {}, "texts": {}}
    copied = _copy_tombstones(data)
    with _TOMBSTONE_LOCK:
        _TOMBSTONE_CACHE[key] = (st.st_mtime_ns, st.st_size, copied)
        _TOMBSTONE_CACHE.move_to_end(key)
        while len(_TOMBSTONE_CACHE) > 4:
            _TOMBSTONE_CACHE.popitem(last=False)
    return _copy_tombstones(copied)


def _write_tombstones(data: dict[str, Any]) -> None:
    path = _tombstones_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = _copy_tombstones(data)
    tmp = path.with_name(f"{path.stem}.{threading.get_ident()}.{int(time.time() * 1000)}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    try:
        st = path.stat()
        with _TOMBSTONE_LOCK:
            _TOMBSTONE_CACHE[key := str(path)] = (st.st_mtime_ns, st.st_size, _copy_tombstones(payload))
            _TOMBSTONE_CACHE.move_to_end(key)
            while len(_TOMBSTONE_CACHE) > 4:
                _TOMBSTONE_CACHE.popitem(last=False)
    except OSError:
        pass


def is_fact_tombstoned(
    *,
    chunk_id: str = "",
    text: str = "",
    key: str = "",
) -> bool:
    """True when a deleted fact id or exact text must stay gone."""
    ledger = _read_tombstones()
    cid = (chunk_id or "").strip()
    if cid and cid in (ledger.get("ids") or {}):
        return True
    body = (text or "").strip()
    if body:
        digest = _fact_text_hash(body)
        if digest in (ledger.get("texts") or {}):
            return True
    slot = (key or "").strip()
    if slot and not body:
        # Key-only check: any tombstone that recorded this key blocks keyed revive
        # of the same deleted row id shape.
        expected = _fact_id(slot, "")
        if expected in (ledger.get("ids") or {}):
            return True
    return False


def record_fact_tombstone(
    *,
    chunk_id: str,
    text: str = "",
    key: str = "",
) -> None:
    """Append a durable deletion record so restarts and migrations cannot revive it."""
    cid = (chunk_id or "").strip()
    if not cid:
        return
    ledger = _read_tombstones()
    now = time.time()
    ids = ledger.setdefault("ids", {})
    texts = ledger.setdefault("texts", {})
    body = (text or "").strip()
    slot = (key or "").strip()
    ids[cid] = {
        "deleted_at": now,
        "key": slot,
        "text_hash": _fact_text_hash(body) if body else "",
    }
    if body:
        texts[_fact_text_hash(body)] = {
            "deleted_at": now,
            "id": cid,
            "key": slot,
        }
    _write_tombstones(ledger)


def clear_fact_id_tombstone(chunk_id: str) -> None:
    """Allow a keyed slot to accept a *new* value after the old text was deleted."""
    cid = (chunk_id or "").strip()
    if not cid:
        return
    ledger = _read_tombstones()
    ids = ledger.get("ids") or {}
    if cid not in ids:
        return
    ids.pop(cid, None)
    ledger["ids"] = ids
    _write_tombstones(ledger)


def _fact_id(key: str, body: str) -> str:
    """Stable id so the same key or the same sentence updates one row across restarts."""
    if key:
        # Keep word breaks so "foo bar" and "foobar" do not share a row.
        slug = re.sub(r"[^A-Za-z0-9]+", "_", key).strip("_")[:40]
        if slug:
            return f"fact_{slug}"
        return "fact_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    return "fact_" + hashlib.sha1(body.lower().encode("utf-8")).hexdigest()[:12]


def _kind_for(source_type: str, metadata: dict) -> str:
    named = str((metadata or {}).get("kind") or "").strip()
    if named:
        return named
    if source_type in ("fact", "decision"):
        return "semantic"
    if source_type == "summary":
        return "summary"
    return "episodic"


def _copy_embedding_map(payload: dict[str, Any]) -> dict[str, Any]:
    points: list[dict[str, Any]] = []
    for point in payload.get("points") or []:
        if not isinstance(point, dict):
            continue
        row = dict(point)
        links = row.get("links")
        if isinstance(links, list):
            row["links"] = list(links)
        points.append(row)
    return {
        "method": payload.get("method"),
        "points": points,
        "unprojected": payload.get("unprojected"),
        "count": payload.get("count"),
    }


def _embedding_list(row: np.ndarray) -> list:
    return np.round(row, 6).tolist()


def _persist_line(fields: tuple[Any, ...], embedding: list | None) -> str:
    rec = {
        "id": fields[0],
        "text": fields[1],
        "summary": fields[2],
        "source_type": fields[3],
        "source_id": fields[4],
        "metadata": fields[5],
        "embedding": embedding,
    }
    return json.dumps(rec, ensure_ascii=False) + "\n"


def _record_from_fields(fields: tuple[Any, ...], embedding: list | None) -> dict[str, Any]:
    return {
        "id": fields[0],
        "text": fields[1],
        "summary": fields[2],
        "source_type": fields[3],
        "source_id": fields[4],
        "metadata": fields[5],
        "embedding": embedding,
    }


def _memory_sqlite_enabled() -> bool:
    try:
        from config import memory_items_sqlite_enabled

        return bool(memory_items_sqlite_enabled())
    except Exception:
        return False


def _memory_jsonl_off_active() -> bool:
    try:
        from config import memory_items_jsonl_off_enabled

        return bool(memory_items_jsonl_off_enabled())
    except Exception:
        return False


def _mirror_records_to_sqlite(records: list[dict[str, Any]]) -> None:
    """Best-effort dual-write of current memory rows (Wave59/60)."""
    if not _memory_sqlite_enabled() or not records:
        return
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        for rec in records:
            if not isinstance(rec, dict) or not str(rec.get("id") or "").strip():
                continue
            store.upsert_product_memory_item(rec, tombstoned=False)
    except Exception:
        return


def _mirror_memory_delete_to_sqlite(
    item_id: str,
    *,
    tombstoned: bool,
    record: Optional[dict[str, Any]] = None,
) -> None:
    """Best-effort SQLite purge or tombstone when a row leaves the product index."""
    if not _memory_sqlite_enabled():
        return
    iid = str(item_id or "").strip()
    if not iid:
        return
    try:
        if tombstoned:
            from runtime.store_migration import mirror_product_memory_item

            payload = dict(record) if isinstance(record, dict) else {"id": iid}
            payload["id"] = iid
            mirror_product_memory_item(payload, tombstoned=True)
        else:
            from runtime.store_migration import purge_product_memory_item

            purge_product_memory_item(iid)
    except Exception:
        return


def _ingest_product_record(store: "MemoryStore", rec: dict[str, Any]) -> bool:
    """Load one product record dict into ``store`` (JSONL or SQLite seed)."""
    if not isinstance(rec, dict):
        return False
    emb = rec.get("embedding") or []
    chunk_id = rec.get("id")
    content = rec.get("text") or ""
    source_type = rec.get("source_type") or "chat"
    source_id = rec.get("source_id") or ""
    summary = rec.get("summary")
    metadata = dict(rec.get("metadata") or {})
    if not chunk_id:
        return False
    if str(source_type or "") == "fact" and is_fact_tombstoned(
        chunk_id=str(chunk_id),
        text=str(content or ""),
        key=str((metadata or {}).get("key") or ""),
    ):
        return False
    chunk = Chunk(
        chunk_id=str(chunk_id),
        content=str(content or ""),
        source_type=str(source_type or "chat"),
        source_id=str(source_id or ""),
        summary=summary,
        metadata=metadata,
    )
    store.add(chunk, list(emb) if emb else [], relink=False, journal=False)
    return True


class MemoryStore:
    """
    Upserts by chunk_id. Embeddings live in one float64 matrix.

    Items with no embedding (a fact saved before the embedding API answered)
    sit in a side list and are retrieved on lexical overlap only, so a missing
    key does not drop them.
    """

    def __init__(self, *, max_chunks: int = 4000) -> None:
        self._chunks: List[Chunk] = []
        self._lex: List[Set[str]] = []
        self._index: dict[str, int] = {}
        self._dim: Optional[int] = None
        self._max_chunks = max_chunks
        self._count = 0
        self._gen = 0
        self._dirty = False
        self._lock = threading.RLock()
        self._mat: Optional[np.ndarray] = None
        self._norms: Optional[np.ndarray] = None
        self._strength: Optional[np.ndarray] = None
        self._importance: Optional[np.ndarray] = None
        self._last_used: Optional[np.ndarray] = None
        self._source: Optional[np.ndarray] = None
        self._source_ids: dict[str, int] = {}
        self._postings: dict[str, list[int]] = {}
        self._plain: List[Chunk] = []
        self._plain_lex: List[Set[str]] = []
        self._plain_index: dict[str, int] = {}
        self._plain_postings: dict[str, list[int]] = {}
        self._by_source: dict[tuple[str, str], list[str]] = {}
        self._ids_by_type: dict[str, list[str]] = {}
        self._proj_gen = -1
        self._proj: Optional[dict[str, Any]] = None

    def _chunk(self, chunk_id: str) -> Optional[Chunk]:
        index = self._index.get(chunk_id)
        if index is not None and index < len(self._chunks):
            return self._chunks[index]
        plain_i = self._plain_index.get(chunk_id)
        if plain_i is not None and plain_i < len(self._plain):
            return self._plain[plain_i]
        return None

    def _index_source(self, chunk: Chunk) -> None:
        key = (chunk.source_type or "", chunk.source_id or "")
        bucket = self._by_source.setdefault(key, [])
        if chunk.chunk_id not in bucket:
            bucket.append(chunk.chunk_id)
        typed = self._ids_by_type.setdefault(chunk.source_type or "", [])
        if chunk.chunk_id not in typed:
            typed.append(chunk.chunk_id)

    def _unindex_source(self, chunk: Chunk) -> None:
        key = (chunk.source_type or "", chunk.source_id or "")
        bucket = self._by_source.get(key)
        if bucket:
            try:
                bucket.remove(chunk.chunk_id)
            except ValueError:
                pass
            if not bucket:
                del self._by_source[key]
        typed = self._ids_by_type.get(chunk.source_type or "")
        if typed:
            try:
                typed.remove(chunk.chunk_id)
            except ValueError:
                pass
            if not typed:
                del self._ids_by_type[chunk.source_type or ""]

    def _lex_for(self, chunk: Chunk) -> Set[str]:
        return _lex_tokens(f"{chunk.content} {chunk.summary or ''}")

    def _grow(self, needed: int) -> None:
        dim = self._dim or 0
        source_ok = self._source is not None and int(self._source.shape[0]) >= needed
        if (
            self._mat is not None
            and needed <= int(self._mat.shape[0])
            and int(self._mat.shape[1]) == dim
            and source_ok
        ):
            return
        cap = 32 if self._mat is None else int(self._mat.shape[0])
        while cap < needed:
            cap = max(needed, int(cap * 1.5) + 1)
        mat = np.empty((cap, dim), dtype=np.float32)
        norms = np.empty((cap,), dtype=np.float64)
        strength = np.empty((cap,), dtype=np.float64)
        importance = np.empty((cap,), dtype=np.float64)
        last_used = np.empty((cap,), dtype=np.float64)
        source = np.empty((cap,), dtype=np.int32)
        n = self._count
        if n and self._mat is not None and self._norms is not None:
            mat[:n] = self._mat[:n]
            norms[:n] = self._norms[:n]
            strength[:n] = self._strength[:n]
            importance[:n] = self._importance[:n]
            last_used[:n] = self._last_used[:n]
            if self._source is not None:
                source[:n] = self._source[:n]
        self._mat = mat
        self._norms = norms
        self._strength = strength
        self._importance = importance
        self._last_used = last_used
        self._source = source

    def _write_row(self, index: int, vec: np.ndarray, chunk: Chunk) -> None:
        assert self._mat is not None and self._norms is not None
        assert self._strength is not None and self._importance is not None and self._last_used is not None
        meta = chunk.metadata or {}
        stored = np.asarray(vec, dtype=np.float32)
        self._mat[index] = stored
        self._norms[index] = float(np.linalg.norm(np.asarray(stored, dtype=np.float64)))
        self._strength[index] = float(meta.get("strength") or 1.0)
        self._importance[index] = float(meta.get("importance") if meta.get("importance") is not None else _IMPORTANCE.get(chunk.source_type, 0.4))
        used = meta.get("last_used") or meta.get("ingested_at") or 0.0
        self._last_used[index] = float(used or 0.0)
        assert self._source is not None
        self._source[index] = self._source_code(chunk.source_type)

    def _prepare(self, chunk: Chunk) -> None:
        meta = dict(chunk.metadata or {})
        now = time.time()
        meta.setdefault("ingested_at", now)
        meta.setdefault("created_at", meta["ingested_at"])
        meta.setdefault("last_used", meta["created_at"])
        meta.setdefault("strength", 1.0)
        meta.setdefault("importance", _IMPORTANCE.get(chunk.source_type, 0.4))
        meta.setdefault("kind", _kind_for(chunk.source_type, meta))
        meta.setdefault("links", [])
        chunk.metadata = meta

    def _add_postings(self, index: int, tokens: Set[str]) -> None:
        postings = self._postings
        for token in tokens:
            bucket = postings.get(token)
            if bucket is None:
                postings[token] = [index]
            else:
                bucket.append(index)

    def _remove_postings(self, index: int, tokens: Set[str]) -> None:
        postings = self._postings
        for token in tokens:
            bucket = postings.get(token)
            if not bucket:
                continue
            try:
                bucket.remove(index)
            except ValueError:
                continue
            if not bucket:
                del postings[token]

    def _rebuild_postings(self) -> None:
        self._postings = {}
        for index, tokens in enumerate(self._lex):
            self._add_postings(index, tokens)

    def _touch(self) -> None:
        self._dirty = True
        self._gen += 1
        self._proj = None
        self._proj_gen = -1

    def _dots(self, query: np.ndarray) -> np.ndarray:
        """Float64 dots against the stored float32 rows, in small blocks.

        The index stays half the size of a float64 matrix. A search does not
        allocate a second full copy of it.
        """
        n = self._count
        out = np.empty((n,), dtype=np.float64)
        mat = self._mat
        if mat is None or n == 0:
            return out
        q = np.asarray(query, dtype=np.float64)
        step = 256
        for start in range(0, n, step):
            stop = min(n, start + step)
            out[start:stop] = np.asarray(mat[start:stop], dtype=np.float64) @ q
        return out

    def _relink(self, index: int) -> None:
        if self._count < 2 or self._mat is None or self._norms is None:
            return
        norm = float(self._norms[index])
        if norm == 0.0:
            return
        vec = np.asarray(self._mat[index], dtype=np.float64)
        denom = self._norms[: self._count] * norm
        sims = np.divide(
            self._dots(vec),
            denom,
            out=np.full(self._count, -1.0, dtype=np.float64),
            where=denom > 0.0,
        )
        sims[index] = -1.0
        k = min(_MAX_LINKS, self._count - 1)
        if k <= 0:
            return
        top = np.argpartition(-sims, k - 1)[:k]
        linked = [self._chunks[int(i)].chunk_id for i in top if float(sims[int(i)]) >= _LINK_MIN]
        linked.sort(key=lambda cid: -float(sims[self._index[cid]]))
        self._chunks[index].metadata["links"] = linked[:_MAX_LINKS]

    def _evict(self) -> None:
        overflow = (self._count + len(self._plain)) - self._max_chunks
        if overflow <= 0:
            return
        dropped_plain = False
        # Drop unembedded episodic rows first. Semantic facts stay until the
        # embedded pool itself has to shrink.
        while overflow > 0 and self._plain:
            episodic = [
                i
                for i, chunk in enumerate(self._plain)
                if chunk.source_type not in ("fact", "decision")
            ]
            if not episodic:
                break
            drop_at = min(episodic, key=lambda i: float((self._plain[i].metadata or {}).get("ingested_at") or 0.0))
            gone = self._plain.pop(drop_at)
            self._unindex_source(gone)
            self._plain_lex.pop(drop_at)
            self._plain_index.pop(gone.chunk_id, None)
            self._plain_index = {c.chunk_id: i for i, c in enumerate(self._plain)}
            dropped_plain = True
            overflow -= 1
        if dropped_plain:
            self._rebuild_plain_postings()
        if overflow <= 0 or self._count == 0 or self._importance is None or self._last_used is None or self._strength is None:
            return
        n = self._count
        strength = np.maximum(self._strength[:n], 1.0)
        age = np.where(self._last_used[:n] > 0.0, np.maximum(0.0, (time.time() - self._last_used[:n]) / 86400.0), 30.0)
        retention = np.exp(-age / strength)
        rank = self._importance[:n] * retention
        # Lowest rank leaves first; older ingested_at breaks ties.
        ingested = np.array(
            [float((c.metadata or {}).get("ingested_at") or 0.0) for c in self._chunks],
            dtype=np.float64,
        )
        order = np.lexsort((ingested, rank))
        drop = order[: min(overflow, n)]
        keep = np.ones(n, dtype=bool)
        keep[drop] = False
        self._apply_keep(keep)

    def _apply_keep(self, keep: np.ndarray) -> None:
        keep_idx = np.flatnonzero(keep)
        for index in np.flatnonzero(~keep):
            if int(index) < len(self._chunks):
                self._unindex_source(self._chunks[int(index)])
        self._chunks = [self._chunks[i] for i in keep_idx]
        self._lex = [self._lex[i] for i in keep_idx]
        self._count = len(self._chunks)
        if self._count and self._mat is not None:
            self._mat[: self._count] = self._mat[keep_idx].copy()
            self._norms[: self._count] = self._norms[keep_idx].copy()
            self._strength[: self._count] = self._strength[keep_idx].copy()
            self._importance[: self._count] = self._importance[keep_idx].copy()
            self._last_used[: self._count] = self._last_used[keep_idx].copy()
            if self._source is not None:
                self._source[: self._count] = self._source[keep_idx].copy()
        self._index = {c.chunk_id: i for i, c in enumerate(self._chunks)}
        self._rebuild_postings()

    def _drop_embedded(self, index: int) -> None:
        keep = np.ones(self._count, dtype=bool)
        keep[index] = False
        self._apply_keep(keep)

    def _drop_plain_id(self, chunk_id: str) -> bool:
        index = self._plain_index.get(chunk_id)
        if index is None:
            return False
        self._unindex_source(self._plain[index])
        self._plain.pop(index)
        self._plain_lex.pop(index)
        self._plain_index = {c.chunk_id: i for i, c in enumerate(self._plain)}
        self._rebuild_plain_postings()
        return True

    def _journal_strength(self, chunk_id: str) -> None:
        """Keep strength.json in step with a row that was reinforced or just inherited S."""
        index = self._index.get(chunk_id)
        chunk = self._chunks[index] if index is not None else None
        if chunk is None:
            plain_i = self._plain_index.get(chunk_id)
            if plain_i is None:
                return
            chunk = self._plain[plain_i]
        meta = chunk.metadata or {}
        carried = float(meta.get("strength") or 1.0) > 1.0 or int(meta.get("uses") or 0) > 0
        if carried or chunk_id in _read_strength_file():
            self._flush_strength([chunk_id])

    def _flush_strength(self, ids: list[str]) -> None:
        current = _read_strength_file()
        for cid in ids:
            index = self._index.get(cid)
            if index is not None:
                current[cid] = _strength_record(self._chunks[index].metadata or {})
                continue
            plain_i = self._plain_index.get(cid)
            if plain_i is not None:
                current[cid] = _strength_record(self._plain[plain_i].metadata or {})
                continue
            current.pop(cid, None)
        _write_strength_file(current)

    def _forget_strength(self, chunk_id: str) -> None:
        current = _read_strength_file()
        if chunk_id not in current:
            return
        current.pop(chunk_id, None)
        _write_strength_file(current)

    def _overlay_strength(self) -> None:
        data = _read_strength_file()
        if not data:
            return
        with self._lock:
            for cid, rec in data.items():
                if not isinstance(rec, dict):
                    continue
                try:
                    strength = float(rec.get("strength") or 1.0)
                    last_used = float(rec.get("last_used") or 0.0)
                    uses = int(rec.get("uses") or 0)
                except (TypeError, ValueError):
                    continue
                index = self._index.get(str(cid))
                if index is not None and self._strength is not None and self._last_used is not None:
                    self._strength[index] = strength
                    self._last_used[index] = last_used
                    meta = self._chunks[index].metadata
                    meta["strength"] = strength
                    meta["last_used"] = last_used
                    meta["uses"] = uses
                    continue
                plain_i = self._plain_index.get(str(cid))
                if plain_i is None:
                    continue
                meta = self._plain[plain_i].metadata
                meta["strength"] = strength
                meta["last_used"] = last_used
                meta["uses"] = uses

    def add(self, chunk: Chunk, embedding: List[float], *, relink: bool = True, journal: bool = True) -> None:
        vec = _as_vec(embedding) if embedding else np.zeros((0,), dtype=np.float64)
        embedded = vec.ndim == 1 and vec.size > 0
        with self._lock:
            self._prepare(chunk)
            if not embedded:
                self._drop_embedded(self._index[chunk.chunk_id]) if chunk.chunk_id in self._index else None
                self._put_plain(chunk)
                if self._count + len(self._plain) > self._max_chunks:
                    self._evict()
                self._touch()
                if journal:
                    self._journal_strength(chunk.chunk_id)
                return
            if self._dim is None:
                self._dim = int(vec.size)
            elif int(vec.size) != self._dim:
                logger.warning(
                    "drop chunk %s: embedding dim %s != store %s",
                    chunk.chunk_id,
                    int(vec.size),
                    self._dim,
                )
                return
            self._drop_plain_id(chunk.chunk_id)
            lex = self._lex_for(chunk)
            existing = self._index.get(chunk.chunk_id)
            if existing is not None:
                self._unindex_source(self._chunks[existing])
                self._remove_postings(existing, self._lex[existing])
                self._chunks[existing] = chunk
                self._lex[existing] = lex
                self._add_postings(existing, lex)
                self._write_row(existing, vec, chunk)
                self._index_source(chunk)
                if relink:
                    self._relink(existing)
            else:
                self._grow(self._count + 1)
                index = self._count
                self._index[chunk.chunk_id] = index
                self._chunks.append(chunk)
                self._lex.append(lex)
                self._add_postings(index, lex)
                self._write_row(index, vec, chunk)
                self._count += 1
                self._index_source(chunk)
                if relink:
                    self._relink(index)
            if self._count + len(self._plain) > self._max_chunks:
                self._evict()
            self._touch()
            if journal:
                self._journal_strength(chunk.chunk_id)

    def _put_plain(self, chunk: Chunk) -> None:
        lex = self._lex_for(chunk)
        existing = self._plain_index.get(chunk.chunk_id)
        if existing is not None:
            self._unindex_source(self._plain[existing])
            self._remove_plain_postings(existing, self._plain_lex[existing])
            self._plain[existing] = chunk
            self._plain_lex[existing] = lex
            self._add_plain_postings(existing, lex)
            self._index_source(chunk)
            return
        index = len(self._plain)
        self._plain_index[chunk.chunk_id] = index
        self._plain.append(chunk)
        self._plain_lex.append(lex)
        self._add_plain_postings(index, lex)
        self._index_source(chunk)

    def _add_plain_postings(self, index: int, tokens: Set[str]) -> None:
        postings = self._plain_postings
        for token in tokens:
            bucket = postings.get(token)
            if bucket is None:
                postings[token] = [index]
            else:
                bucket.append(index)

    def _remove_plain_postings(self, index: int, tokens: Set[str]) -> None:
        postings = self._plain_postings
        for token in tokens:
            bucket = postings.get(token)
            if not bucket:
                continue
            try:
                bucket.remove(index)
            except ValueError:
                continue
            if not bucket:
                del postings[token]

    def _rebuild_plain_postings(self) -> None:
        self._plain_postings = {}
        for index, tokens in enumerate(self._plain_lex):
            self._add_plain_postings(index, tokens)

    def has(self, chunk_id: str) -> bool:
        with self._lock:
            return chunk_id in self._index or chunk_id in self._plain_index

    def rows_for_source(self, source_type: str, source_id: str) -> list[dict[str, Any]]:
        """Id, text, and metadata for one source. Used to refresh episodic windows in place."""
        with self._lock:
            rows = []
            for chunk_id in self._by_source.get((source_type, source_id), ()):
                chunk = self._chunk(chunk_id)
                if chunk is None:
                    continue
                rows.append(
                    {
                        "id": chunk.chunk_id,
                        "content": chunk.content or "",
                        "metadata": dict(chunk.metadata or {}),
                    }
                )
            return rows

    def merge_metadata(self, chunk_id: str, updates: dict[str, Any]) -> bool:
        """Write metadata fields onto an existing row without touching its embedding."""
        if not updates:
            return False
        with self._lock:
            index = self._index.get(chunk_id)
            chunk = self._chunks[index] if index is not None else None
            if chunk is None:
                plain_i = self._plain_index.get(chunk_id)
                if plain_i is None:
                    return False
                chunk = self._plain[plain_i]
            meta = chunk.metadata
            changed = False
            for key, value in updates.items():
                if meta.get(key) != value:
                    meta[key] = value
                    changed = True
            if changed:
                self._touch()
            return changed

    def delete(self, chunk_id: str, *, tombstone: bool = False) -> bool:
        """Remove a row. When tombstone=True (user fact delete), persist a lineage marker."""
        removed = False
        text = ""
        key = ""
        source_type = ""
        with self._lock:
            chunk = None
            if chunk_id in self._plain_index:
                chunk = self._plain[self._plain_index[chunk_id]]
            else:
                index = self._index.get(chunk_id)
                if index is not None:
                    chunk = self._chunks[index]
            if chunk is None:
                return False
            text = chunk.content or ""
            key = str((chunk.metadata or {}).get("key") or "")
            source_type = chunk.source_type or ""
            if chunk_id in self._plain_index:
                self._drop_plain_id(chunk_id)
                self._touch()
                self._forget_strength(chunk_id)
                removed = True
            else:
                index = self._index.get(chunk_id)
                if index is None:
                    return False
                self._drop_embedded(index)
                self._touch()
                self._forget_strength(chunk_id)
                removed = True
        if not removed:
            return False
        fact_tomb = bool(tombstone and source_type == "fact")
        if fact_tomb:
            record_fact_tombstone(chunk_id=chunk_id, text=text, key=key)
        if source_type == "fact":
            try:
                from ontology.memory_graph import ontology_store_for_memory

                ont = ontology_store_for_memory(self)
                if ont is not None:
                    ont.retract_claims_for_chunk(chunk_id, tombstone=fact_tomb)
            except Exception:
                pass
        # Always flush so a restart cannot resurrect a deleted row from items.jsonl.
        self.persist()
        tomb_rec = None
        if fact_tomb:
            tomb_rec = {
                "id": chunk_id,
                "text": text,
                "source_type": source_type,
                "metadata": {"key": key} if key else {},
            }
        _mirror_memory_delete_to_sqlite(
            chunk_id, tombstoned=fact_tomb, record=tomb_rec
        )
        return True

    def _retention(self, strength: float, last_used: float, now: float) -> float:
        span = max(float(strength or 1.0), 1.0)
        if last_used > 0.0:
            age_days = max(0.0, (now - last_used) / 86400.0)
        else:
            age_days = 30.0
        return math.exp(-age_days / span)

    def _plain_score(self, index: int, q_words: Set[str], now: float) -> float:
        chunk = self._plain[index]
        lex = (len(q_words & self._plain_lex[index]) / len(q_words)) if q_words else 0.0
        if lex <= 0.0:
            return float("nan")
        meta = chunk.metadata or {}
        retention = self._retention(float(meta.get("strength") or 1.0), float(meta.get("last_used") or 0.0), now)
        importance = float(meta.get("importance") if meta.get("importance") is not None else _IMPORTANCE.get(chunk.source_type, 0.4))
        return 0.55 * lex + 0.20 * retention + 0.25 * importance

    def _source_code(self, source_type: str) -> int:
        name = source_type or ""
        code = self._source_ids.get(name)
        if code is None:
            code = len(self._source_ids) + 1
            self._source_ids[name] = code
        return code

    def _source_mask(
        self,
        n: int,
        source_types: Optional[List[str]],
        exclude: Optional[List[str]],
    ) -> Optional[np.ndarray]:
        """Rows the source filter keeps. None means the filter is off."""
        if source_types is None and not exclude:
            return None
        if n == 0 or self._source is None:
            return np.zeros((n,), dtype=bool)
        row = self._source[:n]
        if source_types is None:
            mask = np.ones((n,), dtype=bool)
        else:
            allowed = [self._source_ids[name] for name in source_types if name in self._source_ids]
            if not allowed:
                return np.zeros((n,), dtype=bool)
            mask = np.isin(row, np.asarray(allowed, dtype=np.int32))
        if exclude:
            banned = [self._source_ids[name] for name in exclude if name in self._source_ids]
            if banned:
                mask = mask & ~np.isin(row, np.asarray(banned, dtype=np.int32))
        return mask

    def _allow(self, chunk: Chunk, source_types: Optional[List[str]], exclude: Optional[List[str]]) -> bool:
        if source_types is not None and chunk.source_type not in source_types:
            return False
        if exclude and chunk.source_type in exclude:
            return False
        return True

    def search(
        self,
        query_embedding: List[float],
        top_k: int = 10,
        min_score: Optional[float] = None,
        source_types: Optional[List[str]] = None,
        exclude_source_types: Optional[List[str]] = None,
        query_text: str = "",
        reinforce: bool = False,
    ) -> List[SearchResult]:
        with self._lock:
            n = self._count
            q_words = _lex_tokens(query_text) if query_text else set()
            now = time.time()
            scores = np.full(n, np.nan, dtype=np.float64)
            has_query = bool(query_embedding) and self._dim is not None and len(query_embedding) == self._dim
            if n and self._mat is not None and self._norms is not None and (has_query or q_words):
                if has_query:
                    q = _as_vec(query_embedding)
                    q_norm = float(np.linalg.norm(q))
                    norms = self._norms[:n]
                    if q_norm == 0.0:
                        cosine = np.zeros(n, dtype=np.float64)
                    else:
                        denom = norms * q_norm
                        cosine = np.divide(
                            self._dots(q),
                            denom,
                            out=np.zeros(n, dtype=np.float64),
                            where=denom > 0.0,
                        )
                else:
                    cosine = np.zeros(n, dtype=np.float64)
                if q_words:
                    lex = np.zeros(n, dtype=np.float64)
                    for token in q_words:
                        for index in self._postings.get(token, ()):
                            if index < n:
                                lex[index] += 1.0
                    lex /= float(len(q_words))
                else:
                    lex = np.zeros(n, dtype=np.float64)
                strength = np.maximum(self._strength[:n], 1.0)
                used = self._last_used[:n]
                age = np.where(used > 0.0, np.maximum(0.0, (now - used) / 86400.0), 30.0)
                retention = np.exp(-age / strength)
                importance = self._importance[:n]
                if has_query:
                    scores = (
                        W_COSINE * cosine
                        + W_LEXICAL * lex
                        + W_RETENTION * retention
                        + W_IMPORTANCE * importance
                    )
                else:
                    scores = np.where(lex > 0.0, 0.55 * lex + 0.20 * retention + 0.25 * importance, np.nan)
                mask = self._source_mask(n, source_types, exclude_source_types)
                if mask is not None:
                    scores = np.where(mask, scores, np.nan)
                if min_score is not None:
                    scores = np.where(scores >= float(min_score), scores, np.nan)
            chosen: list[int] = []
            out: List[SearchResult] = []
            finite = np.flatnonzero(~np.isnan(scores)) if n else np.zeros((0,), dtype=np.int64)
            if finite.size:
                k = max(1, int(top_k))
                sub_scores = scores[finite]
                order = np.lexsort((-finite.astype(np.int64, copy=False), -sub_scores))
                picked = finite[order[:k]]
                chosen = [int(i) for i in picked]
                for i in chosen:
                    out.append(self._result(self._chunks[i], float(scores[i])))
            plain_hits: List[tuple[float, int]] = []
            if q_words and self._plain:
                candidates: set[int] = set()
                for token in q_words:
                    candidates.update(self._plain_postings.get(token, ()))
                for i in sorted(candidates):
                    if i >= len(self._plain):
                        continue
                    chunk = self._plain[i]
                    if not self._allow(chunk, source_types, exclude_source_types):
                        continue
                    score = self._plain_score(i, q_words, now)
                    if math.isnan(score):
                        continue
                    if min_score is not None and score < float(min_score):
                        continue
                    plain_hits.append((score, i))
            if plain_hits:
                plain_hits.sort(key=lambda row: row[0], reverse=True)
                for score, i in plain_hits:
                    out.append(self._result(self._plain[i], score))
                out.sort(key=lambda hit: hit.score, reverse=True)
                out = out[: max(1, int(top_k))]
            if reinforce and out:
                self._reinforce_ids([hit.chunk_id for hit in out], now)
            return out

    def _result(self, chunk: Chunk, score: float) -> SearchResult:
        meta = dict(chunk.metadata or {})
        links = meta.get("links")
        if isinstance(links, list):
            meta["links"] = list(links)
        return SearchResult(
            chunk_id=chunk.chunk_id,
            score=round(float(score), 4),
            summary=chunk.summary,
            metadata=meta,
            raw_content=chunk.content,
            source_type=chunk.source_type,
            source_id=chunk.source_id,
        )

    def _reinforce_ids(self, ids: List[str], now: float) -> None:
        for cid in ids:
            index = self._index.get(cid)
            if index is not None and self._strength is not None and self._last_used is not None:
                self._strength[index] = float(self._strength[index]) + 1.0
                self._last_used[index] = now
                meta = self._chunks[index].metadata
                meta["strength"] = float(self._strength[index])
                meta["last_used"] = now
                meta["uses"] = int(meta.get("uses") or 0) + 1
                continue
            plain_i = self._plain_index.get(cid)
            if plain_i is None:
                continue
            meta = self._plain[plain_i].metadata
            meta["strength"] = float(meta.get("strength") or 1.0) + 1.0
            meta["last_used"] = now
            meta["uses"] = int(meta.get("uses") or 0) + 1
        # Persist S now. strength.json is a few fields per id, not the embedding log.
        self._flush_strength(ids)

    def reinforce(self, chunk_ids: list[str]) -> None:
        """Grow strength for hits that were actually placed in the prompt."""
        ids = [cid for cid in chunk_ids if cid]
        if not ids:
            return
        with self._lock:
            self._reinforce_ids(ids, time.time())

    def expand_links(
        self,
        hits: List[SearchResult],
        query_embedding: List[float],
        *,
        limit: int = 2,
        min_cosine: float = 0.35,
    ) -> List[SearchResult]:
        """One associative hop along insert-time neighbor ids. Skips facts (they have their own block)."""
        if not hits or not query_embedding or self._mat is None or self._norms is None:
            return []
        if self._dim is None or len(query_embedding) != self._dim:
            return []
        with self._lock:
            q = _as_vec(query_embedding)
            q_norm = float(np.linalg.norm(q))
            if q_norm == 0.0 or self._count == 0:
                return []
            seen = {hit.chunk_id for hit in hits}
            found: list[tuple[float, int]] = []
            for hit in hits:
                index = self._index.get(hit.chunk_id)
                if index is None:
                    continue
                for cid in (self._chunks[index].metadata or {}).get("links") or []:
                    if cid in seen:
                        continue
                    other = self._index.get(cid)
                    if other is None:
                        continue
                    chunk = self._chunks[other]
                    if chunk.source_type in ("fact", "decision"):
                        continue
                    norm = float(self._norms[other])
                    if norm == 0.0:
                        continue
                    cosine = float(np.dot(self._mat[other], q) / (norm * q_norm))
                    if cosine < min_cosine:
                        continue
                    seen.add(cid)
                    found.append((cosine, other))
            found.sort(key=lambda row: row[0], reverse=True)
            return [self._result(self._chunks[i], score) for score, i in found[: max(0, int(limit))]]

    def rerank_mmr(
        self,
        hits: List[SearchResult],
        *,
        limit: int | None = None,
        lam: float = 0.7,
    ) -> List[SearchResult]:
        """Reorder hits by maximal marginal relevance (Carbonell & Goldstein, SIGIR 1998).

        argmax λ·Sim1(d, q) − (1−λ)·max_{selected} Sim2(d, s).
        Sim1 is the hybrid score already on the hit. Sim2 is the cosine of stored
        embeddings, clamped to [0, 1] so it matches their non-negative document
        similarity. Unembedded rows fall back to token Jaccard. λ=1 keeps
        relevance order. The hybrid weights themselves are unchanged.
        """
        rows = [hit for hit in hits if hit is not None and hit.chunk_id]
        if len(rows) <= 1:
            return rows
        lam = min(1.0, max(0.0, float(lam)))
        cap = len(rows) if limit is None else max(0, min(len(rows), int(limit)))
        if cap <= 0:
            return []
        with self._lock:
            sim = self._mmr_sim_matrix(rows)
        selected: list[int] = []
        remaining = set(range(len(rows)))
        while remaining and len(selected) < cap:
            def key(i: int, selected=selected) -> tuple[float, float, int]:
                if not selected or lam >= 1.0:
                    penalty = 0.0
                else:
                    penalty = max(sim[i][j] for j in selected)
                marginal = lam * float(rows[i].score) - (1.0 - lam) * penalty
                return (marginal, float(rows[i].score), -i)

            pick = max(remaining, key=key)
            selected.append(pick)
            remaining.remove(pick)
        return [rows[i] for i in selected]

    def _mmr_sim_matrix(self, rows: List[SearchResult]) -> list[list[float]]:
        n = len(rows)
        sim = [[0.0] * n for _ in range(n)]
        for i in range(n):
            for j in range(i + 1, n):
                value = self._mmr_sim(rows[i].chunk_id, rows[j].chunk_id)
                sim[i][j] = value
                sim[j][i] = value
        return sim

    def _mmr_sim(self, left: str, right: str) -> float:
        ia = self._index.get(left)
        ib = self._index.get(right)
        if ia is not None and ib is not None and self._mat is not None and self._norms is not None:
            na = float(self._norms[ia])
            nb = float(self._norms[ib])
            if na > 0.0 and nb > 0.0:
                cosine = float(np.dot(self._mat[ia], self._mat[ib]) / (na * nb))
                if cosine <= 0.0:
                    return 0.0
                return 1.0 if cosine > 1.0 else cosine
        ta = self._tokens_of(left)
        tb = self._tokens_of(right)
        if not ta or not tb:
            return 0.0
        union = ta | tb
        return len(ta & tb) / float(len(union))

    def _tokens_of(self, chunk_id: str) -> Set[str]:
        index = self._index.get(chunk_id)
        if index is not None and index < len(self._lex):
            return self._lex[index]
        plain = self._plain_index.get(chunk_id)
        if plain is not None and plain < len(self._plain_lex):
            return self._plain_lex[plain]
        return set()

    def add_fact(
        self,
        text: str,
        *,
        key: str = "",
        source: str = "user",
        confidence: float = 0.8,
        embedding: Optional[List[float]] = None,
    ) -> Optional[dict[str, Any]]:
        body = (text or "").strip()[:500]
        if not body:
            return None
        key = (key or "")[:80]
        cid = _fact_id(key, body)
        # Exact deleted text never returns. A keyed slot may accept a *new* value.
        if is_fact_tombstoned(text=body):
            return None
        if is_fact_tombstoned(chunk_id=cid):
            if key:
                clear_fact_id_tombstone(cid)
            else:
                return None
        now = time.time()
        chunk = Chunk(
            chunk_id=cid,
            content=body,
            source_type="fact",
            source_id=(source or "user")[:40],
            summary=body[:200],
            metadata={
                "key": key,
                "confidence": max(0.1, min(1.0, float(confidence))),
                "kind": "semantic",
                "importance": _IMPORTANCE["fact"],
                "strength": 1.0,
                "uses": 0,
                "created_at": now,
                "last_used": now,
                "ingested_at": now,
            },
        )
        with self._lock:
            drop_ids = []
            for fact_id in list(self._ids_by_type.get("fact", ())):
                if fact_id == cid:
                    continue
                existing = self._chunk(fact_id)
                if existing is None or existing.source_type != "fact":
                    continue
                meta = existing.metadata or {}
                same_key = bool(key) and str(meta.get("key") or "") == key
                same_text = (existing.content or "").lower() == body.lower()
                if same_key or same_text:
                    drop_ids.append(existing.chunk_id)
            self.add(chunk, list(embedding or []))
            stored = self._chunk(cid)
            if stored is None or (stored.content or "") != body:
                return None
            for drop_id in drop_ids:
                self.delete(drop_id)
        self.persist()
        try:
            from ontology.memory_graph import sync_fact_to_ontology

            sync_fact_to_ontology(
                text=body,
                key=key,
                chunk_id=cid,
                source=source,
                confidence=confidence,
                memory_store=self,
            )
        except Exception:
            pass
        return self._fact_view(stored)

    def _fact_view(self, chunk: Chunk) -> dict[str, Any]:
        meta = chunk.metadata or {}
        return {
            "id": chunk.chunk_id,
            "key": meta.get("key") or "",
            "text": chunk.content,
            "source": chunk.source_id,
            "confidence": meta.get("confidence") or 0.8,
            "uses": int(meta.get("uses") or 0),
            "created_at": meta.get("created_at"),
            "last_used": meta.get("last_used"),
        }

    def list_facts(self, limit: int = 40) -> list[dict[str, Any]]:
        cap = max(1, min(200, int(limit)))
        now = time.time()
        with self._lock:
            rows = []
            for chunk_id in self._ids_by_type.get("fact", ()):
                chunk = self._chunk(chunk_id)
                if chunk is not None and chunk.source_type == "fact":
                    rows.append(chunk)
        rows.sort(
            key=lambda c: self._retention(
                float((c.metadata or {}).get("strength") or 1.0),
                float((c.metadata or {}).get("last_used") or 0.0),
                now,
            )
            * float((c.metadata or {}).get("confidence") or 0.7),
            reverse=True,
        )
        return [self._fact_view(c) for c in rows[:cap]]

    def fact_count(self) -> int:
        with self._lock:
            return sum(1 for fact_id in self._ids_by_type.get("fact", ()) if self._chunk(fact_id) is not None)

    def embedding_map(self) -> dict[str, Any]:
        """PCA coordinates of embedded items. Unembedded facts are counted, not plotted."""
        with self._lock:
            if self._proj is not None and self._proj_gen == self._gen:
                return _copy_embedding_map(self._proj)
            points: list[dict[str, Any]] = []
            if self._count and self._mat is not None:
                coords = project_pca(np.array(self._mat[: self._count], dtype=np.float64, copy=True))
                for i, chunk in enumerate(self._chunks):
                    meta = chunk.metadata or {}
                    points.append(
                        {
                            "id": chunk.chunk_id,
                            "x": round(float(coords[i, 0]), 4),
                            "y": round(float(coords[i, 1]), 4),
                            "kind": _kind_for(chunk.source_type, meta),
                            "label": (chunk.summary or chunk.content or "")[:80],
                            "text": (chunk.content or "")[:500],
                            "source_type": chunk.source_type,
                            "source_id": chunk.source_id,
                            "chat_id": str(meta.get("chat_id") or (chunk.source_id if chunk.source_type == "chat" else "") or ""),
                            "created_at": meta.get("created_at") or meta.get("ingested_at"),
                            "turn_start": meta.get("turn_start"),
                            "turn_end": meta.get("turn_end"),
                            "links": list(meta.get("links") or []),
                        }
                    )
            payload = {
                "method": "pca",
                "points": points,
                "unprojected": len(self._plain),
                "count": self._count + len(self._plain),
            }
            self._proj = payload
            self._proj_gen = self._gen
            return _copy_embedding_map(payload)

    def persist(self) -> None:
        with self._lock:
            if not self._dirty:
                return
            gen = self._gen
            path = _items_path()
            count = self._count
            embedded: list[tuple[Any, ...]] = []
            for chunk in self._chunks[:count]:
                meta = dict(chunk.metadata or {})
                links = meta.get("links")
                if isinstance(links, list):
                    meta["links"] = list(links)
                embedded.append(
                    (chunk.chunk_id, chunk.content, chunk.summary, chunk.source_type, chunk.source_id, meta)
                )
            plain_rows: list[tuple[Any, ...]] = []
            for chunk in self._plain:
                meta = dict(chunk.metadata or {})
                links = meta.get("links")
                if isinstance(links, list):
                    meta["links"] = list(links)
                plain_rows.append(
                    (chunk.chunk_id, chunk.content, chunk.summary, chunk.source_type, chunk.source_id, meta)
                )
            mat = None
            if count and self._mat is not None:
                mat = self._mat[:count].copy()
        # One embedding list at a time: convert, mirror, dump, then drop.
        mirror_rows: list[dict[str, Any]] = []
        # Wave60: JSONL-off skips items.jsonl; SQLite remains the durable write.
        if _memory_jsonl_off_active():
            for index, fields in enumerate(embedded):
                embedding = _embedding_list(mat[index]) if mat is not None else None
                mirror_rows.append(_record_from_fields(fields, embedding))
            for fields in plain_rows:
                mirror_rows.append(_record_from_fields(fields, None))
            stale = False
            with self._lock:
                if self._gen != gen:
                    stale = True
                else:
                    self._dirty = False
            if stale:
                return
            _mirror_records_to_sqlite(mirror_rows)
            return
        tmp = path.with_name(f"{path.stem}.{threading.get_ident()}.{int(time.time() * 1000)}.tmp")
        try:
            with tmp.open("w", encoding="utf-8") as handle:
                for index, fields in enumerate(embedded):
                    embedding = _embedding_list(mat[index]) if mat is not None else None
                    mirror_rows.append(_record_from_fields(fields, embedding))
                    handle.write(_persist_line(fields, embedding))
                for fields in plain_rows:
                    mirror_rows.append(_record_from_fields(fields, None))
                    handle.write(_persist_line(fields, None))
                handle.flush()
                try:
                    import os

                    os.fsync(handle.fileno())
                except OSError:
                    pass
            stale = False
            with self._lock:
                if self._gen != gen:
                    stale = True
                else:
                    tmp.replace(path)
                    self._dirty = False
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        if stale:
            tmp.unlink(missing_ok=True)
            return
        _mirror_records_to_sqlite(mirror_rows)

    def load(self) -> int:
        # Wave60: when JSONL-off is armed, SQLite is product-authoritative.
        if _memory_jsonl_off_active():
            n = self._load_from_sqlite()
            self._overlay_strength()
            with self._lock:
                self._dirty = False
            return n
        path = _items_path()
        if path.exists():
            n = self._read_jsonl(path, legacy_wrapper=False)
            self._overlay_strength()
            with self._lock:
                self._dirty = False
            return n
        n = self._migrate_legacy()
        self._overlay_strength()
        if n:
            with self._lock:
                self._dirty = True
            self.persist()
        return n

    def _load_from_sqlite(self) -> int:
        """Seed the in-memory index from legacy_memory_items (Wave60 JSONL-off)."""
        try:
            from runtime.store_migration import open_migration_store

            store = open_migration_store(reuse=True)
            rows = store.list_alive_memory_items()
        except Exception:
            return 0
        n = 0
        for rec in rows:
            if _ingest_product_record(self, rec):
                n += 1
        return n

    def _migrate_legacy(self) -> int:
        """Read vector_store.jsonl and facts.json once. Does not delete them."""
        n = 0
        vector_path = _legacy_vector_path()
        if vector_path.exists():
            n += self._read_jsonl(vector_path, legacy_wrapper=True)
        facts_path = _legacy_facts_path()
        if facts_path.exists():
            data = []
            try:
                if facts_path.stat().st_size <= _LEGACY_FACTS_MAX:
                    with facts_path.open("r", encoding="utf-8") as handle:
                        raw = handle.read(_LEGACY_FACTS_MAX)
                        more = handle.read(1)
                    if not more:
                        data = json.loads(raw)
            except (OSError, json.JSONDecodeError):
                data = []
            if isinstance(data, list):
                for item in data:
                    if not isinstance(item, dict) or not (item.get("text") or "").strip():
                        continue
                    created = float(item.get("created_at") or time.time())
                    uses = int(item.get("uses") or 0)
                    fact_text = str(item.get("text") or "")[:500]
                    fact_id = str(item.get("id") or f"fact_{n}")
                    fact_key = str(item.get("key") or "")
                    if is_fact_tombstoned(chunk_id=fact_id, text=fact_text, key=fact_key):
                        continue
                    chunk = Chunk(
                        chunk_id=fact_id,
                        content=fact_text,
                        source_type="fact",
                        source_id=str(item.get("source") or "user")[:40],
                        summary=fact_text[:200],
                        metadata={
                            "key": fact_key,
                            "confidence": item.get("confidence") or 0.8,
                            "kind": "semantic",
                            "importance": _IMPORTANCE["fact"],
                            "strength": float(1 + uses),
                            "uses": uses,
                            "created_at": created,
                            "last_used": float(item.get("last_used") or created),
                            "ingested_at": created,
                        },
                    )
                    self.add(chunk, [], relink=False, journal=False)
                    n += 1
        return n

    def _read_jsonl(self, path: Path, *, legacy_wrapper: bool) -> int:
        n = 0
        try:
            handle = path.open("r", encoding="utf-8")
        except OSError:
            return 0
        with handle:
            while True:
                try:
                    line = handle.readline(_JSONL_LINE_MAX)
                except OSError:
                    break
                if not line:
                    break
                if len(line) >= _JSONL_LINE_MAX and not line.endswith(("\n", "\r")):
                    while True:
                        try:
                            extra = handle.readline(_JSONL_LINE_MAX)
                        except OSError:
                            extra = ""
                        if not extra or len(extra) < _JSONL_LINE_MAX or extra.endswith(("\n", "\r")):
                            break
                    continue
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if legacy_wrapper:
                    raw = rec.get("chunk") or {}
                    emb = rec.get("embedding") or []
                    chunk_id = raw.get("chunk_id")
                    content = raw.get("content") or ""
                    source_type = raw.get("source_type") or "chat"
                    source_id = raw.get("source_id") or ""
                    summary = raw.get("summary")
                    metadata = dict(raw.get("metadata") or {})
                    if not chunk_id:
                        continue
                    if str(source_type or "") == "fact" and is_fact_tombstoned(
                        chunk_id=str(chunk_id),
                        text=str(content or ""),
                        key=str((metadata or {}).get("key") or ""),
                    ):
                        continue
                    chunk = Chunk(
                        chunk_id=str(chunk_id),
                        content=str(content or ""),
                        source_type=str(source_type or "chat"),
                        source_id=str(source_id or ""),
                        summary=summary,
                        metadata=metadata,
                    )
                    self.add(chunk, list(emb) if emb else [], relink=False, journal=False)
                    n += 1
                elif _ingest_product_record(self, rec):
                    n += 1
        return n

    def __len__(self) -> int:
        return self._count + len(self._plain)
