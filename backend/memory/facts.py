"""Semantic facts. Stored in the unified memory index, not a second JSON file.

facts.json is read once by MemoryStore.load when items.jsonl does not exist yet.
"""
from __future__ import annotations

from typing import Any, Optional


def _store():
    from memory import get_memory_store

    return get_memory_store()


def _revision_path():
    from config import data_root
    from pathlib import Path

    return Path(data_root()) / "memory-revisions.jsonl"


def _snapshot() -> list[dict[str, Any]]:
    return [
        {"id": item.get("id"), "text": item.get("text") or "", "key": item.get("key") or ""}
        for item in list_facts(limit=200)
    ]


def _remember_snapshot(before: list[dict[str, Any]]) -> None:
    import json

    path = _revision_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"before": before}, ensure_ascii=False) + "\n")


def fact_diff(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[dict[str, str]]:
    old = {str(item.get("id")): item.get("text") or "" for item in before}
    new = {str(item.get("id")): item.get("text") or "" for item in after}
    rows: list[dict[str, str]] = []
    for fid, text in new.items():
        if fid not in old:
            rows.append({"op": "add", "id": fid, "text": text})
        elif old[fid] != text:
            rows.append({"op": "change", "id": fid, "text": text, "before": old[fid]})
    for fid, text in old.items():
        if fid not in new:
            rows.append({"op": "remove", "id": fid, "text": text})
    return rows


def _last_revision(path) -> tuple[dict[str, Any] | None, int]:
    """Last revision record and the byte offset of its line. Older lines stay unread."""
    import json

    try:
        size = path.stat().st_size
    except OSError:
        return None, 0
    if size <= 0:
        return None, 0
    window = min(size, 65_536)
    while True:
        try:
            with path.open("rb") as fh:
                fh.seek(size - window)
                data = fh.read()
        except OSError:
            return None, 0
        base = size - window
        if base > 0:
            cut = data.find(b"\n")
            if cut < 0:
                if window >= size:
                    return None, 0
                window = min(size, window * 4)
                continue
            base += cut + 1
            data = data[cut + 1 :]
        stripped = data.rstrip(b"\n")
        if not stripped:
            return None, base
        rel = stripped.rfind(b"\n")
        if rel >= 0:
            line = stripped[rel + 1 :]
            start = base + rel + 1
        else:
            line = stripped
            start = base
        try:
            item = json.loads(line.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            if window >= size:
                return None, 0
            window = min(size, window * 4)
            continue
        if not isinstance(item, dict):
            return None, start
        return item, start


def preview_fact_diff() -> dict[str, Any]:
    """Show the last fact change without restoring it."""
    path = _revision_path()
    if not path.is_file():
        return {"ok": True, "diff": []}
    item, _start = _last_revision(path)
    if not item:
        return {"ok": True, "diff": []}
    snap = item.get("before") or []
    return {"ok": True, "diff": fact_diff(snap, list_facts(limit=200))}


def revert_last_facts() -> dict[str, Any]:
    """Restore the fact list to the snapshot taken before the last add or delete."""
    path = _revision_path()
    if not path.is_file():
        return {"ok": False, "error": "no memory revision"}
    item, start = _last_revision(path)
    if not item:
        return {"ok": False, "error": "no memory revision"}
    snap = item.get("before") or []
    current = list_facts(limit=200)
    diff = fact_diff(snap, current)
    try:
        with path.open("r+b") as fh:
            fh.truncate(start)
    except OSError:
        return {"ok": False, "error": "could not update the revision log"}
    from memory.store import is_fact_tombstoned

    current_by_id = {str(item.get("id")): item for item in current}
    wanted = {
        str(item.get("id")): item
        for item in snap
        if item.get("id")
        and not is_fact_tombstoned(
            chunk_id=str(item.get("id") or ""),
            text=str(item.get("text") or ""),
            key=str(item.get("key") or ""),
        )
    }
    for fid in list(current_by_id):
        if fid not in wanted:
            _store().delete(fid)
    store = _store()
    restored = 0
    for fid, item in wanted.items():
        text = str(item.get("text") or "")
        key = str(item.get("key") or "")
        current_item = current_by_id.get(fid)
        if current_item is None:
            if store.add_fact(text, key=key, source="revert"):
                restored += 1
        elif str(current_item.get("text") or "") != text:
            store.delete(fid)
            if store.add_fact(text, key=key, source="revert"):
                restored += 1
        else:
            restored += 1
    return {"ok": True, "restored": restored, "diff": diff}


def add_fact(
    text: str,
    *,
    key: str = "",
    source: str = "user",
    confidence: float = 0.8,
    embedding: Optional[list[float]] = None,
) -> Optional[dict[str, Any]]:
    before = _snapshot()
    created = _store().add_fact(
        text,
        key=key,
        source=source,
        confidence=confidence,
        embedding=embedding,
    )
    if created:
        _remember_snapshot(before)
    return created


def fact_count() -> int:
    return _store().fact_count()


def list_facts(limit: int = 40) -> list[dict[str, Any]]:
    return _store().list_facts(limit)


def delete_fact(fact_id: str) -> bool:
    fid = (fact_id or "").strip()
    if not fid:
        return False
    before = _snapshot()
    # Tombstone so restarts, legacy re-import, and write-back cannot revive it.
    removed = _store().delete(fid, tombstone=True)
    if removed:
        _remember_snapshot(before)
    return removed


def _core_sort_key(item: dict[str, Any]) -> tuple[int, str, str]:
    key = str(item.get("key") or "")
    return (0 if key else 1, key, str(item.get("id") or ""))


def stable_core_facts(limit: int = 5) -> list[dict[str, Any]]:
    """Facts for the cacheable prompt prefix.

    Order is keyed slots first, then id. It does not follow the query or the
    retention clock, so two turns with the same fact store share a prefix.
    The ordered list is reused until the store generation changes, so a chat
    turn does not rescan every memory row to rebuild the same five facts.
    """
    cap = max(1, min(20, int(limit)))
    store = None
    gen = None
    try:
        store = _store()
        with store._lock:
            gen = store._gen
            cached = getattr(store, "_stable_core_cache", None)
            if isinstance(cached, tuple) and cached[0] == gen:
                return [dict(item) for item in cached[1][:cap]]
    except Exception:
        store = None
    rows = list_facts(limit=200)
    rows.sort(key=_core_sort_key)
    full = rows[:20]
    if store is not None and gen is not None:
        try:
            with store._lock:
                if store._gen == gen:
                    store._stable_core_cache = (gen, [dict(item) for item in full])
        except Exception:
            pass
    return [dict(item) for item in full[:cap]]


def retrieve_facts(query: str, *, limit: int = 8, reinforce: bool = True) -> list[dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return []
    hits = _store().search(
        [],
        top_k=max(1, min(20, int(limit))),
        query_text=q,
        source_types=["fact"],
        reinforce=reinforce,
    )
    views = []
    for hit in hits:
        meta = hit.metadata or {}
        views.append(
            {
                "id": hit.chunk_id,
                "key": meta.get("key") or "",
                "text": hit.raw_content or "",
                "source": hit.source_id,
                "confidence": meta.get("confidence") or 0.8,
                "uses": int(meta.get("uses") or 0),
                "created_at": meta.get("created_at"),
                "last_used": meta.get("last_used"),
            }
        )
    return views


def format_facts_for_prompt(
    items: list[dict[str, Any]],
    *,
    heading: str = "KNOWN FACTS (exact; prefer these over guesses):",
) -> str:
    if not items:
        return ""
    lines = [heading]
    for item in items:
        lines.append(f"- {item.get('text')}")
    return "\n".join(lines)
