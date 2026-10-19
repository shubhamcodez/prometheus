"""Persistent vector store with hybrid (cosine + lexical + recency) ranking."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import List, Optional, Set

import numpy as np

from .schemas import Chunk, SearchResult

_WORD = re.compile(r"[a-z0-9]{3,}")
_SOURCE_BOOST = {
    "decision": 0.08,
    "fact": 0.08,
    "note": 0.05,
    "summary": 0.04,
    "chat": 0.0,
    "code": 0.02,
    "doc": 0.03,
}
_RECENCY_SCALE = 86400.0 * 7


def _lex_tokens(text: str) -> Set[str]:
    return set(_WORD.findall((text or "").lower()))


def _as_vec(embedding: List[float]) -> np.ndarray:
    return np.asarray(embedding, dtype=np.float64)


def _store_path() -> Path:
    from config import data_root

    d = data_root() / "memory"
    d.mkdir(parents=True, exist_ok=True)
    return d / "vector_store.jsonl"


class VectorStore:
    """
    Upserts by chunk_id. Persists under data_root()/memory so restart keeps retrieval.
    Hybrid search: 0.62 cosine + 0.26 lexical + 0.08 recency + source boost.

    Embeddings live in one float64 matrix so a query is a single BLAS dot product
    instead of a Python loop over every dimension.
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
        self._lock = threading.Lock()
        self._mat: Optional[np.ndarray] = None
        self._norms: Optional[np.ndarray] = None
        self._boost: Optional[np.ndarray] = None
        self._ingested: Optional[np.ndarray] = None

    def _lex_for(self, chunk: Chunk) -> Set[str]:
        return _lex_tokens(f"{chunk.content} {chunk.summary or ''}")

    def _grow(self, needed: int) -> None:
        dim = self._dim or 0
        if self._mat is not None and needed <= int(self._mat.shape[0]) and int(self._mat.shape[1]) == dim:
            return
        cap = 32 if self._mat is None else int(self._mat.shape[0])
        while cap < needed:
            cap = max(needed, int(cap * 1.5) + 1)
        mat = np.empty((cap, dim), dtype=np.float64)
        norms = np.empty((cap,), dtype=np.float64)
        boost = np.empty((cap,), dtype=np.float64)
        ingested = np.empty((cap,), dtype=np.float64)
        n = self._count
        if n and self._mat is not None and self._norms is not None and self._boost is not None and self._ingested is not None:
            mat[:n] = self._mat[:n]
            norms[:n] = self._norms[:n]
            boost[:n] = self._boost[:n]
            ingested[:n] = self._ingested[:n]
        self._mat = mat
        self._norms = norms
        self._boost = boost
        self._ingested = ingested

    def _write_row(self, index: int, vec: np.ndarray, chunk: Chunk) -> None:
        assert self._mat is not None and self._norms is not None
        assert self._boost is not None and self._ingested is not None
        self._mat[index] = vec
        self._norms[index] = float(np.linalg.norm(vec))
        self._boost[index] = _SOURCE_BOOST.get(chunk.source_type, 0.0)
        self._ingested[index] = float((chunk.metadata or {}).get("ingested_at") or 0.0)

    def _touch(self) -> None:
        self._dirty = True
        self._gen += 1

    def _evict(self) -> None:
        overflow = self._count - self._max_chunks
        if overflow <= 0 or self._ingested is None or self._boost is None or self._mat is None:
            return
        n = self._count
        rank = self._ingested[:n] + self._boost[:n] * _RECENCY_SCALE
        order = np.lexsort((np.arange(n), rank))
        drop = order[:overflow]
        keep = np.ones(n, dtype=bool)
        keep[drop] = False
        keep_idx = np.flatnonzero(keep)
        self._chunks = [self._chunks[i] for i in keep_idx]
        self._lex = [self._lex[i] for i in keep_idx]
        self._count = len(self._chunks)
        self._mat[: self._count] = self._mat[keep_idx].copy()
        self._norms[: self._count] = self._norms[keep_idx].copy()
        self._boost[: self._count] = self._boost[keep_idx].copy()
        self._ingested[: self._count] = self._ingested[keep_idx].copy()
        self._index = {c.chunk_id: i for i, c in enumerate(self._chunks)}

    def add(self, chunk: Chunk, embedding: List[float]) -> None:
        if not embedding:
            return
        vec = _as_vec(embedding)
        if vec.ndim != 1 or vec.size == 0:
            return
        with self._lock:
            if self._dim is None:
                self._dim = int(vec.size)
            elif int(vec.size) != self._dim:
                import logging

                logging.getLogger("prometheus.memory").warning(
                    "drop chunk %s: embedding dim %s != store %s",
                    chunk.chunk_id,
                    int(vec.size),
                    self._dim,
                )
                return
            meta = dict(chunk.metadata or {})
            meta.setdefault("ingested_at", time.time())
            chunk.metadata = meta
            lex = self._lex_for(chunk)
            existing = self._index.get(chunk.chunk_id)
            if existing is not None:
                self._chunks[existing] = chunk
                self._lex[existing] = lex
                self._write_row(existing, vec, chunk)
            else:
                self._grow(self._count + 1)
                index = self._count
                self._index[chunk.chunk_id] = index
                self._chunks.append(chunk)
                self._lex.append(lex)
                self._write_row(index, vec, chunk)
                self._count += 1
            if self._count > self._max_chunks:
                self._evict()
            self._touch()

    def has(self, chunk_id: str) -> bool:
        with self._lock:
            return chunk_id in self._index

    def search(
        self,
        query_embedding: List[float],
        top_k: int = 10,
        min_score: Optional[float] = None,
        source_types: Optional[List[str]] = None,
        query_text: str = "",
    ) -> List[SearchResult]:
        with self._lock:
            n = self._count
            if n == 0 or not query_embedding or self._mat is None or self._norms is None:
                return []
            if self._dim is not None and len(query_embedding) != self._dim:
                return []
            t0 = time.perf_counter()
            q = _as_vec(query_embedding)
            q_norm = float(np.linalg.norm(q))
            mat = self._mat[:n]
            norms = self._norms[:n]
            if q_norm == 0.0:
                cosine = np.zeros(n, dtype=np.float64)
            else:
                denom = norms * q_norm
                cosine = np.divide(
                    mat @ q,
                    denom,
                    out=np.zeros(n, dtype=np.float64),
                    where=denom > 0.0,
                )
            q_words = _lex_tokens(query_text) if query_text else set()
            if q_words:
                qn = float(len(q_words))
                lex = np.empty(n, dtype=np.float64)
                for i, tokens in enumerate(self._lex):
                    lex[i] = len(q_words & tokens) / qn
            else:
                lex = 0.0
            now = time.time()
            ingested = self._ingested[:n] if self._ingested is not None else np.zeros(n, dtype=np.float64)
            age = np.where(ingested > 0.0, np.maximum(0.0, (now - ingested) / 86400.0), 30.0)
            recency = np.power(0.5, age / 21.0)
            boost = self._boost[:n] if self._boost is not None else 0.0
            scores = 0.62 * cosine + 0.26 * lex + 0.08 * recency + boost
            if source_types is not None:
                st_set = set(source_types)
                for i, chunk in enumerate(self._chunks):
                    if chunk.source_type not in st_set:
                        scores[i] = np.nan
            if min_score is not None:
                scores = np.where(scores >= float(min_score), scores, np.nan)
            finite = np.flatnonzero(~np.isnan(scores))
            if finite.size == 0:
                return []
            k = max(1, int(top_k))
            sub_scores = scores[finite]
            order = np.lexsort((-finite.astype(np.int64, copy=False), -sub_scores))
            chosen = finite[order[:k]]
            # #region agent log
            try:
                from _perf_log import perf_log

                perf_log(
                    "vector_store.py:search",
                    "vector search",
                    {
                        "n": n,
                        "kept": int(finite.size),
                        "ms": round((time.perf_counter() - t0) * 1000, 2),
                    },
                    "D",
                )
            except Exception:
                pass
            # #endregion
            out: List[SearchResult] = []
            for idx in chosen:
                i = int(idx)
                c = self._chunks[i]
                out.append(
                    SearchResult(
                        chunk_id=c.chunk_id,
                        score=round(float(scores[i]), 4),
                        summary=c.summary,
                        metadata=c.metadata.copy(),
                        raw_content=c.content,
                        source_type=c.source_type,
                        source_id=c.source_id,
                    )
                )
            return out

    def persist(self) -> None:
        with self._lock:
            if not self._dirty:
                return
            gen = self._gen
            path = _store_path()
            rows = []
            for i, chunk in enumerate(self._chunks):
                emb = np.round(self._mat[i], 6).tolist()
                rows.append(
                    {
                        "chunk": {
                            "chunk_id": chunk.chunk_id,
                            "content": chunk.content,
                            "source_type": chunk.source_type,
                            "source_id": chunk.source_id,
                            "summary": chunk.summary,
                            "metadata": chunk.metadata,
                        },
                        "embedding": emb,
                    }
                )
        tmp = path.with_name(f"{path.stem}.{threading.get_ident()}.{int(time.time() * 1000)}.tmp")
        try:
            with tmp.open("w", encoding="utf-8") as f:
                for rec in rows:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                try:
                    import os

                    os.fsync(f.fileno())
                except OSError:
                    pass
            tmp.replace(path)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        with self._lock:
            if self._gen == gen:
                self._dirty = False

    def load(self) -> int:
        path = _store_path()
        if not path.exists():
            return 0
        n = 0
        with self._lock:
            try:
                with path.open("r", encoding="utf-8") as fh:
                    for line in fh:
                        if not line.strip():
                            continue
                        try:
                            rec = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        raw = rec.get("chunk") or {}
                        emb = rec.get("embedding") or []
                        if not raw.get("chunk_id") or not emb:
                            continue
                        chunk = Chunk(
                            chunk_id=str(raw["chunk_id"]),
                            content=str(raw.get("content") or ""),
                            source_type=str(raw.get("source_type") or "chat"),
                            source_id=str(raw.get("source_id") or ""),
                            summary=raw.get("summary"),
                            metadata=dict(raw.get("metadata") or {}),
                        )
                        vec = _as_vec(emb)
                        if vec.ndim != 1 or vec.size == 0:
                            continue
                        if self._dim is None:
                            self._dim = int(vec.size)
                        elif int(vec.size) != self._dim:
                            import logging

                            logging.getLogger("prometheus.memory").warning(
                                "skip persisted chunk %s: dim %s != %s",
                                chunk.chunk_id,
                                int(vec.size),
                                self._dim,
                            )
                            continue
                        lex = self._lex_for(chunk)
                        existing = self._index.get(chunk.chunk_id)
                        if existing is not None:
                            self._chunks[existing] = chunk
                            self._lex[existing] = lex
                            self._write_row(existing, vec, chunk)
                        else:
                            self._grow(self._count + 1)
                            index = self._count
                            self._index[chunk.chunk_id] = index
                            self._chunks.append(chunk)
                            self._lex.append(lex)
                            self._write_row(index, vec, chunk)
                            self._count += 1
                        n += 1
            except OSError:
                return 0
            self._dirty = False
        return n

    def __len__(self) -> int:
        return self._count
