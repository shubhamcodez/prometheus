"""
Ingest chat history into the memory index: overlapping turn windows, then embed.

Window ids are `{chat_id}:{start}` and do not include the live length. A short
tail used to get a new id on every appended turn (`chat:0:1`, then `chat:0:2`),
and `only_new` left the truncated copy in the index. LongMemEval's indexing
result is that the stored value has to stay the unit you meant to retrieve;
a partial window is a different, lossy value. Message timestamps already live
on the chat log and are copied onto the window so retrieval can see them.
"""
from __future__ import annotations

import time

from .chat_log import stored_messages
from .embeddings import embed_texts
from .schemas import Chunk
from .store import MemoryStore

CHAT_WINDOW_SIZE = 4
CHAT_WINDOW_STRIDE = 2
_WINDOW_MSG_CHARS = 4_000
_WINDOW_CHARS = 12_000
_KEEP_ON_REFRESH = ("strength", "uses", "last_used", "created_at")


def _window_stamps(window: list[dict]) -> tuple[float | None, float | None]:
    stamps: list[float] = []
    for message in window:
        raw = message.get("ts")
        if raw is None:
            continue
        try:
            stamps.append(float(raw))
        except (TypeError, ValueError):
            continue
    if not stamps:
        return None, None
    return min(stamps), max(stamps)


def _chunk_messages(chat_id: str, messages: list[dict]) -> list[Chunk]:
    chunks: list[Chunk] = []
    if not messages:
        return chunks
    step = max(1, CHAT_WINDOW_STRIDE)
    for i in range(0, len(messages), step):
        window = messages[i : i + CHAT_WINDOW_SIZE]
        if not window:
            continue
        parts = []
        for m in window:
            role = (m.get("role") or "user").strip()
            content = (m.get("content") or "").strip()
            if content:
                if len(content) > _WINDOW_MSG_CHARS:
                    content = content[:_WINDOW_MSG_CHARS]
                parts.append(f"{role}: {content}")
        content = "\n".join(parts)
        if len(content) > _WINDOW_CHARS:
            content = content[:_WINDOW_CHARS]
        if not content.strip():
            continue
        # Stable id: the tail grows into this same row instead of leaving a shorter copy behind.
        chunk_id = f"{chat_id}:{i}"
        summary = content[:200] + ("..." if len(content) > 200 else "")
        ts_start, ts_end = _window_stamps(window)
        metadata: dict = {
            "turn_start": i,
            "turn_end": i + len(window),
            "ingested_at": time.time(),
            "chat_id": chat_id,
            "kind": "episodic",
        }
        if ts_start is not None:
            metadata["ts_start"] = ts_start
            metadata["ts_end"] = ts_end
        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                content=content,
                source_type="chat",
                source_id=chat_id,
                summary=summary,
                metadata=metadata,
            )
        )
    return chunks


def ingest_chat(
    store: MemoryStore,
    openai_api_key: str,
    chat_id: str,
    *,
    persist: bool = True,
    only_new: bool = True,
) -> int:
    """
    Chunk the chat, embed new windows, upsert. Returns chunks embedded this call.
    """
    messages = [m for m in stored_messages(chat_id) if isinstance(m, dict)]
    chunks = _chunk_messages(chat_id, messages) if messages else []
    existing = {row["id"]: row for row in store.rows_for_source("chat", chat_id)} if hasattr(store, "rows_for_source") else {}
    current_by_start = {int(c.metadata.get("turn_start") or 0): c.chunk_id for c in chunks}
    pending: list[Chunk] = []
    patched = False
    for chunk in chunks:
        prev = existing.get(chunk.chunk_id)
        donor = prev
        if donor is None:
            for row in existing.values():
                if (row.get("metadata") or {}).get("turn_start") == chunk.metadata.get("turn_start"):
                    donor = row
                    break
        same_text = prev is not None and (prev.get("content") or "") == chunk.content
        if only_new and same_text:
            ts_start = chunk.metadata.get("ts_start")
            prev_meta = prev.get("metadata") or {}
            if ts_start is not None and prev_meta.get("ts_start") != ts_start and hasattr(store, "merge_metadata"):
                patched = store.merge_metadata(
                    chunk.chunk_id,
                    {"ts_start": ts_start, "ts_end": chunk.metadata.get("ts_end")},
                ) or patched
            continue
        if donor is not None:
            prev_meta = donor.get("metadata") or {}
            for key in _KEEP_ON_REFRESH:
                if key in prev_meta:
                    chunk.metadata[key] = prev_meta[key]
        pending.append(chunk)
    added = 0
    if pending:
        embeddings = embed_texts(openai_api_key, [c.content for c in pending])
        if len(embeddings) < len(pending):
            embeddings = list(embeddings) + [[] for _ in range(len(pending) - len(embeddings))]
        for chunk, emb in zip(pending, embeddings):
            if not emb:
                continue
            store.add(chunk, emb)
            added += 1
    removed = 0
    for cid, row in existing.items():
        start = (row.get("metadata") or {}).get("turn_start")
        if cid in current_by_start.values() and store.has(cid):
            continue
        try:
            start_i = int(start) if start is not None else None
        except (TypeError, ValueError):
            start_i = None
        replacement = current_by_start.get(start_i) if start_i is not None else None
        if replacement and store.has(replacement):
            if cid != replacement:
                store.delete(cid)
                removed += 1
            continue
        if start_i not in current_by_start:
            store.delete(cid)
            removed += 1
    if persist and (added or removed or patched) and hasattr(store, "persist"):
        store.persist()
    try:
        from observability.metrics import incr, observe

        incr("memory.ingest.calls")
        observe("memory.ingest.chunks", float(added))
    except Exception:
        pass
    return added
