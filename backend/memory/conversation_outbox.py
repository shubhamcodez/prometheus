"""Transactional conversation outbox (PR-08/PR-09 foundations).

Default path: process-local deque (safe/off product default).

Opt-in SQLite WAL dual-path via ``PROMETHEUS_CONVERSATION_OUTBOX_SQLITE`` /
settings ``conversation_outbox_sqlite`` (default **off**). When enabled,
``record_committed_message`` dual-writes and ``peek_outbox`` prefers SQLite.

Opt-in JSON-off via ``PROMETHEUS_CONVERSATION_OUTBOX_JSON_OFF`` /
``conversation_outbox_json_off`` (Wave54; default **off**; fail-closed without
sqlite): SQLite is product-authoritative and the process-local deque is not
written. Does **not** claim S1/S2 Go or flip the product default on.
"""
from __future__ import annotations

import threading
from collections import deque
from typing import Any, Optional

_LOCK = threading.Lock()
_BUFFER: deque[dict[str, Any]] = deque(maxlen=4096)


def _sqlite_enabled() -> bool:
    try:
        from config import conversation_outbox_sqlite_enabled

        return bool(conversation_outbox_sqlite_enabled())
    except Exception:
        return False


def _json_off_active() -> bool:
    try:
        from config import conversation_outbox_json_off_enabled

        return bool(conversation_outbox_json_off_enabled())
    except Exception:
        return False


def record_committed_message(chat_id: str, message: dict[str, Any]) -> None:
    """Enqueue a committed chat message after durable chat_log write."""
    if not chat_id or not isinstance(message, dict):
        return
    row = {
        "chat_id": str(chat_id),
        "id": str(message.get("id") or ""),
        "seq": message.get("seq"),
        "role": message.get("role"),
        "state": message.get("state") or "completed",
        "idempotency_key": message.get("idempotency_key") or "",
    }
    json_off = _json_off_active()
    if not json_off:
        with _LOCK:
            _BUFFER.append(row)
    if not _sqlite_enabled():
        return
    try:
        from runtime.conversation_outbox_store import record_durable

        record_durable(str(chat_id), message)
    except Exception:
        pass


def peek_outbox(*, chat_id: str = "", after_seq: int = 0, limit: int = 100) -> list[dict[str, Any]]:
    """Replay foundation: recent committed rows (SQLite when flag on, else process-local)."""
    if _sqlite_enabled():
        try:
            from runtime.conversation_outbox_store import peek_durable

            return peek_durable(chat_id=chat_id, after_seq=after_seq, limit=limit)
        except Exception:
            if _json_off_active():
                return []
    cid = (chat_id or "").strip()
    floor = int(after_seq or 0)
    lim = max(1, min(int(limit or 100), 500))
    with _LOCK:
        rows = list(_BUFFER)
    out: list[dict[str, Any]] = []
    for row in rows:
        if cid and row.get("chat_id") != cid:
            continue
        try:
            seq = int(row.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        if seq <= floor:
            continue
        out.append(dict(row))
        if len(out) >= lim:
            break
    return out


def clear_outbox_for_tests() -> None:
    with _LOCK:
        _BUFFER.clear()
    try:
        from runtime.conversation_outbox_store import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


class ConversationOutbox:
    """Interface matching the SQLite-backed outbox (process-local until flag on)."""

    def enqueue(self, chat_id: str, message: dict[str, Any]) -> None:
        record_committed_message(chat_id, message)

    def after_seq(self, chat_id: str, after_seq: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        return peek_outbox(chat_id=chat_id, after_seq=after_seq, limit=limit)
