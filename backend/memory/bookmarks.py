"""Pinned assistant replies — message-level bookmarks users asked for on Grok/Cursor.

Default product path: ``memory/bookmarks.json`` (legacy chats-dir copy still readable).

Opt-in SQLite dual-write via ``PROMETHEUS_BOOKMARKS_SQLITE`` / ``bookmarks_sqlite``
(Wave61; default **off**) mirrors add/remove/store into MigrationStore
``legacy_bookmarks``. Opt-in JSON-off via ``PROMETHEUS_BOOKMARKS_JSON_OFF`` /
``bookmarks_json_off`` (Wave62; default **off**; fail-closed without sqlite)
skips the JSON file and seeds from SQLite. Does **not** claim S1 Go, flip
product defaults, or delete existing JSON.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from config import chats_dir, data_root

_LOCK = threading.Lock()
_BOOKMARKS_MAX = 2_000_000
_CACHE: list[dict[str, Any]] | None = None
_CACHE_STAMP: tuple[str, int, int] | None = None
_PATH: tuple[str, Path] | None = None
_SQLITE_CACHE_KEY = "__bookmarks_sqlite__"


def _bookmarks_sqlite_enabled() -> bool:
    try:
        from config import bookmarks_sqlite_enabled

        return bool(bookmarks_sqlite_enabled())
    except Exception:
        return False


def _bookmarks_json_off_active() -> bool:
    try:
        from config import bookmarks_json_off_enabled

        return bool(bookmarks_json_off_enabled())
    except Exception:
        return False


def _sync_bookmarks_to_sqlite(items: list[dict[str, Any]]) -> None:
    if not _bookmarks_sqlite_enabled():
        return
    try:
        from runtime.store_migration import sync_product_bookmarks

        sync_product_bookmarks(items)
    except Exception:
        return


def _load_from_sqlite() -> list[dict[str, Any]]:
    """Seed bookmarks from legacy_bookmarks (Wave62 JSON-off)."""
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        rows = store.list_product_bookmarks(limit=200)
    except Exception:
        return []
    items = _copy_items(rows)
    items.sort(key=lambda row: float(row.get("created_at") or 0), reverse=True)
    return items


def clear_bookmarks_for_tests() -> None:
    """Drop in-process bookmark cache (Wave61/62 dual-write / JSON-off oracles)."""
    global _CACHE, _CACHE_STAMP, _PATH
    with _LOCK:
        _CACHE = None
        _CACHE_STAMP = None
        _PATH = None
    try:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


def _path(*, create: bool = False) -> Path:
    """Bookmark file. Listing does not create the directory."""
    global _PATH
    root = data_root()
    key = os.path.normcase(str(root))
    if _PATH is not None and _PATH[0] == key:
        dest = _PATH[1]
    else:
        dest = root / "memory" / "bookmarks.json"
        _PATH = (key, dest)
    if create:
        dest.parent.mkdir(parents=True, exist_ok=True)
    return dest


def _read_path() -> Path:
    dest = _path()
    if dest.is_file():
        return dest
    legacy = Path(chats_dir()) / "bookmarks.json"
    if legacy.is_file():
        return legacy
    return dest


def _atomic_write(path: Path, items: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _copy_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(row) for row in items if isinstance(row, dict)]


def _load() -> list[dict[str, Any]]:
    global _CACHE, _CACHE_STAMP
    # Wave62: when JSON-off is armed, SQLite is product-authoritative.
    if _bookmarks_json_off_active():
        if (
            _CACHE is not None
            and _CACHE_STAMP is not None
            and _CACHE_STAMP[0] == _SQLITE_CACHE_KEY
        ):
            return _copy_items(_CACHE)
        items = _load_from_sqlite()
        _CACHE = items
        _CACHE_STAMP = (_SQLITE_CACHE_KEY, len(items), 0)
        return _copy_items(items)

    path = _read_path()
    key = os.path.normcase(str(path))
    try:
        st = path.stat()
    except OSError:
        if _CACHE_STAMP is not None and _CACHE_STAMP[0] == key:
            _CACHE = None
            _CACHE_STAMP = None
        return []
    stamp = (key, int(st.st_mtime_ns), int(st.st_size))
    if _CACHE is not None and stamp == _CACHE_STAMP:
        return _copy_items(_CACHE)
    if st.st_size > _BOOKMARKS_MAX:
        return []
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_BOOKMARKS_MAX)
            more = handle.read(1)
        if more:
            return []
        data = json.loads(raw)
        if not isinstance(data, list):
            return []
        items = _copy_items(data)
    except (OSError, json.JSONDecodeError):
        return []
    _CACHE = items
    _CACHE_STAMP = stamp
    return _copy_items(items)


def _cache_matches(path: Path) -> bool:
    if _CACHE is None or _CACHE_STAMP is None:
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    return _CACHE_STAMP == (os.path.normcase(str(path)), int(st.st_mtime_ns), int(st.st_size))


def _replace_allowed(path: Path) -> bool:
    """A missing or empty file can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return True
    if size == 0:
        return True
    if size > _BOOKMARKS_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = handle.read(_BOOKMARKS_MAX)
            if handle.read(1):
                return False
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(data, list)


def _store(items: list[dict[str, Any]]) -> bool:
    global _CACHE, _CACHE_STAMP
    kept = items[:200]
    # Wave62: JSON-off skips bookmarks.json; SQLite remains the durable write.
    if _bookmarks_json_off_active():
        _CACHE = _copy_items(kept)
        _CACHE_STAMP = (_SQLITE_CACHE_KEY, len(kept), 0)
        _sync_bookmarks_to_sqlite(kept)
        return True
    path = _path(create=True)
    if not _cache_matches(path) and not _replace_allowed(path):
        return False
    _atomic_write(path, kept)
    _CACHE = _copy_items(kept)
    try:
        st = path.stat()
        _CACHE_STAMP = (os.path.normcase(str(path)), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        _CACHE_STAMP = None
    _sync_bookmarks_to_sqlite(kept)
    return True


def list_bookmarks() -> list[dict[str, Any]]:
    with _LOCK:
        return _load()


def add_bookmark(chat_id: str, content: str, title: str = "") -> dict[str, Any]:
    rec = {
        "id": f"{int(time.time() * 1000)}-{int(time.perf_counter_ns() % 10000):04d}",
        "chat_id": chat_id or "",
        "title": (title or content or "Pin")[:80],
        "content": (content or "")[:4000],
        "created_at": time.time(),
    }
    with _LOCK:
        if not _bookmarks_json_off_active():
            existing = _read_path()
            try:
                if existing.is_file() and existing.stat().st_size > _BOOKMARKS_MAX:
                    return {"id": "", "error": "The bookmark file is too large."}
            except OSError:
                pass
        items = _load()
        items.insert(0, rec)
        if not _store(items):
            return {"id": "", "error": "The bookmark file could not be read."}
    return dict(rec)


def remove_bookmark(bookmark_id: str) -> bool:
    with _LOCK:
        items = _load()
        nxt = [row for row in items if str(row.get("id")) != str(bookmark_id)]
        if len(nxt) == len(items):
            return False
        return _store(nxt)
