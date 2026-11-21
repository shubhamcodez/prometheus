"""Post history. Rows never include a password."""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_ID = re.compile(r"^post_[a-f0-9]{32}$")
_FILE_MAX = 400_000
_MAX_POSTS = 40


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _path() -> Path:
    from config import data_root

    return data_root() / "personal" / "posts.json"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)


def _load() -> list[dict[str, Any]]:
    path = _path()
    if not path.is_file():
        return []
    try:
        if path.stat().st_size > _FILE_MAX:
            return []
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_FILE_MAX)
            if handle.read(1):
                return []
        raw = json.loads(text)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return []
    rows = raw.get("posts") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _write(rows: list[dict[str, Any]]) -> None:
    _atomic_write(_path(), json.dumps({"posts": rows[:_MAX_POSTS]}, ensure_ascii=False) + "\n")


def list_posts() -> list[dict[str, Any]]:
    with _LOCK:
        return [dict(row) for row in _load()]


def new_id() -> str:
    return "post_" + uuid.uuid4().hex


def add_post(row: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        rows = _load()
        rows.insert(0, row)
        _write(rows)
        return dict(row)


def update_post(post_id: str, **fields: Any) -> dict[str, Any] | None:
    if not _ID.match(post_id or ""):
        return None
    with _LOCK:
        rows = _load()
        found = None
        for row in rows:
            if row.get("id") == post_id:
                row.update(fields)
                found = row
                break
        if found is None:
            return None
        _write(rows)
        return dict(found)


def claim_due(now: datetime | None = None) -> list[dict[str, Any]]:
    """Mark due scheduled posts as sending so two ticks do not publish them twice."""
    moment = now or _now()
    claimed: list[dict[str, Any]] = []
    with _LOCK:
        rows = _load()
        changed = False
        for row in rows:
            if row.get("status") != "scheduled":
                continue
            raw = str(row.get("post_at") or "")
            try:
                when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                continue
            if when.tzinfo is None:
                continue
            if when <= moment:
                row["status"] = "sending"
                claimed.append(dict(row))
                changed = True
        if changed:
            _write(rows)
    return claimed
