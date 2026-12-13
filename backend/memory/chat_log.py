"""Chat log: file-based persistence, same JSON format as Rust (id, title, messages, agent_session_ids).

Default product path: chat JSON / JSONL under ``chats_dir()``.

Opt-in SQLite dual-write via ``PROMETHEUS_CHAT_LOG_SQLITE`` /
``chat_log_sqlite`` (Wave54; default **off**) mirrors committed messages into
MigrationStore ``legacy_chat_messages``. Opt-in JSONL-off via
``PROMETHEUS_CHAT_LOG_JSONL_OFF`` / ``chat_log_jsonl_off`` (default **off**;
fail-closed without sqlite) skips chat file writes and seeds from SQLite.
Wave56: ``list_chats`` under JSONL-off also enumerates SQLite-only chat ids.
Wave57: ``delete_chat`` / ``chat_exists`` honor SQLite-only rows when JSONL-off
is armed (still file-primary when the flag is off).
Wave58: ``create_new_chat`` / ``rename_chat`` under JSONL-off use
``legacy_chat_meta`` (no empty JSONL file; titles survive cache clear).
Does **not** claim S1 Go, flip product defaults, or delete existing chat files.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional

from config import chats_dir

CHAT_EXT = "json"
CHAT_TITLE_MAX_LEN = 48
_CHAT_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
# Filenames that live (or used to live) in the chats directory but are not chats.
RESERVED_CHAT_STEMS = frozenset({"bookmarks", "tasks"})
# Slash-commands and help dumps should not become the permanent title.
_TITLE_SKIP_PREFIXES = ("/",)
# Cache mtime sentinel when JSONL-off keeps SQLite as durable primary.
_SQLITE_PRIMARY_MT = -1

_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()

# In-memory current chat path (per process)
_current_path: Optional[Path] = None
_CHATS_ROOT: Optional[Path] = None
_CHATS_ROOT_KEY: Optional[str] = None
_CHAT_DATA_CACHE: OrderedDict[str, tuple[int, dict]] = OrderedDict()
_CHAT_CACHE_MAX = 80
_HEADER_CACHE: OrderedDict[str, tuple[int, dict]] = OrderedDict()
_HEADER_CACHE_MAX = 400
_LIST_CACHE: Optional[tuple[str, int, int, list]] = None
_JSONL_PATHS: OrderedDict[str, None] = OrderedDict()
_JSONL_MAX = 400
_DIALOGUE_TOTALS: OrderedDict[str, tuple[int, int]] = OrderedDict()
_DIALOGUE_MAX = 400
_JSONL_SCAN: OrderedDict[str, tuple[int, int, dict, int, int]] = OrderedDict()
_JSONL_SCAN_MAX = 64
_PEEK_MAX = 64_000
_CHAT_FILE_MAX = 8_000_000
_TAIL_BYTES = 1_000_000
_TAIL_LINE_MAX = 64_000


def _chat_sqlite_enabled() -> bool:
    try:
        from config import chat_log_sqlite_enabled

        return bool(chat_log_sqlite_enabled())
    except Exception:
        return False


def _jsonl_off_active() -> bool:
    try:
        from config import chat_log_jsonl_off_enabled

        return bool(chat_log_jsonl_off_enabled())
    except Exception:
        return False


def _mirror_chat_to_sqlite(chat_id: str, message: dict[str, Any]) -> None:
    """Best-effort SQLite mirror when ``chat_log_sqlite`` is on."""
    if not _chat_sqlite_enabled():
        return
    if not chat_id or not isinstance(message, dict):
        return
    try:
        from runtime.store_migration import record_product_chat_message

        record_product_chat_message(str(chat_id), message)
    except Exception:
        return


def _mirror_chat_meta_to_sqlite(chat_id: str, title: str) -> None:
    """Best-effort persist chat title into legacy_chat_meta when sqlite is on."""
    if not _chat_sqlite_enabled():
        return
    cid = (chat_id or "").strip()
    if not cid:
        return
    try:
        from runtime.store_migration import open_migration_store

        open_migration_store(reuse=True).upsert_chat_meta(cid, title=str(title or ""))
    except Exception:
        return


def _seed_chat_from_sqlite(chat_id: str) -> Optional[dict]:
    """Rebuild a chat document from MigrationStore (Wave54/58 JSONL-off)."""
    cid = (chat_id or "").strip()
    if not cid:
        return None
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        messages = store.list_chat_messages(cid, limit=5000)
        meta = store.get_chat_meta(cid)
    except Exception:
        return None
    if not messages and meta is None:
        return None
    next_seq = 0
    for msg in messages or []:
        try:
            next_seq = max(next_seq, int(msg.get("seq") or 0))
        except (TypeError, ValueError):
            continue
    title = ""
    if isinstance(meta, dict):
        title = str(meta.get("title") or "")
    return {
        "id": cid,
        "title": title,
        "messages": list(messages or []),
        "agent_session_ids": [],
        "next_seq": next_seq,
    }


def clear_chat_caches_for_tests() -> None:
    """Drop in-process chat caches (Wave54 JSONL-off reload oracles)."""
    global _current_path, _LIST_CACHE
    with _CACHE_LOCK:
        _CHAT_DATA_CACHE.clear()
        _HEADER_CACHE.clear()
        _JSONL_PATHS.clear()
        _DIALOGUE_TOTALS.clear()
        _JSONL_SCAN.clear()
    _LIST_CACHE = None
    _current_path = None
    try:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


def _remember_jsonl(path_key: str) -> None:
    _JSONL_PATHS[path_key] = None
    _JSONL_PATHS.move_to_end(path_key)
    while len(_JSONL_PATHS) > _JSONL_MAX:
        _JSONL_PATHS.popitem(last=False)


def _forget_jsonl(path_key: str) -> None:
    _JSONL_PATHS.pop(path_key, None)


def _remember_dialogue(key: str, value: tuple[int, int]) -> None:
    _DIALOGUE_TOTALS[key] = value
    _DIALOGUE_TOTALS.move_to_end(key)
    while len(_DIALOGUE_TOTALS) > _DIALOGUE_MAX:
        _DIALOGUE_TOTALS.popitem(last=False)


def _chats_root() -> Path:
    """Follow chats_dir() so a storage-path change is visible immediately."""
    global _CHATS_ROOT, _CHATS_ROOT_KEY
    current = chats_dir()
    key = str(current)
    if _CHATS_ROOT is not None and key == _CHATS_ROOT_KEY:
        return _CHATS_ROOT
    resolved = current.resolve()
    if _CHATS_ROOT != resolved:
        _invalidate_list_cache()
    _CHATS_ROOT = resolved
    _CHATS_ROOT_KEY = key
    return _CHATS_ROOT


def _invalidate_list_cache() -> None:
    global _LIST_CACHE
    _LIST_CACHE = None


class InvalidChatId(ValueError):
    """Raised when a chat id is empty, reserved, or not a safe filename."""


def is_valid_chat_id(chat_id: str) -> bool:
    cid = (chat_id or "").strip()
    return bool(cid) and bool(_CHAT_ID_RE.fullmatch(cid)) and cid.lower() not in RESERVED_CHAT_STEMS


def _safe_chat_id(chat_id: str) -> str:
    cid = (chat_id or "").strip()
    if not is_valid_chat_id(cid):
        raise InvalidChatId("chat_id must be letters, digits, '_' or '-' (reserved names are not allowed)")
    return cid


def _chat_path(chat_id: str) -> Path:
    cid = _safe_chat_id(chat_id)
    root = _chats_root()
    path = (root / f"{cid}.{CHAT_EXT}").resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise InvalidChatId("chat_id resolves outside the chats directory") from exc
    return path


def _is_placeholder_title(title: str) -> bool:
    """`create_new_chat` stores "New chat" before any user line. That is not a chosen title."""
    from agents.lifecycles.chat_title import chat_title_is_placeholder

    return chat_title_is_placeholder(title)


def _placeholder_label() -> str:
    from agents.lifecycles.chat_title import PLACEHOLDER_TITLE

    return PLACEHOLDER_TITLE


def _display_title(title: object) -> str:
    """Title shown in lists and meta. Only a missing title is replaced with the placeholder label."""
    if _is_placeholder_title(title) and not title:
        return _placeholder_label()
    if isinstance(title, str):
        return title
    return str(title or _placeholder_label())


def _title_from_messages(messages: list[dict]) -> str:
    """First user line that is not blank and not a slash command."""
    for m in messages:
        if m.get("role") != "user":
            continue
        text = m.get("content") or ""
        if not str(text).strip():
            continue
        for raw in str(text).splitlines():
            line = raw.strip()
            if not line or any(line.startswith(prefix) for prefix in _TITLE_SKIP_PREFIXES):
                continue
            return line[:CHAT_TITLE_MAX_LEN] + ("…" if len(line) > CHAT_TITLE_MAX_LEN else "")
    return _placeholder_label()


def _empty_chat(path: Path) -> dict:
    return {"id": path.stem, "title": "", "messages": [], "agent_session_ids": []}


def _cache_get(key: str, mt: Optional[int]) -> Optional[dict]:
    if mt is None:
        return None
    with _CACHE_LOCK:
        hit = _CHAT_DATA_CACHE.get(key)
        if hit and hit[0] == mt:
            _CHAT_DATA_CACHE.move_to_end(key)
            return hit[1]
    return None


def _cache_put(key: str, mt: Optional[int], data: dict) -> None:
    if mt is None:
        return
    with _CACHE_LOCK:
        _CHAT_DATA_CACHE[key] = (mt, data)
        _CHAT_DATA_CACHE.move_to_end(key)
        while len(_CHAT_DATA_CACHE) > _CHAT_CACHE_MAX:
            _CHAT_DATA_CACHE.popitem(last=False)


def _cache_drop(key: str) -> None:
    with _CACHE_LOCK:
        _CHAT_DATA_CACHE.pop(key, None)


def _normalize_chat(path: Path, data: dict) -> dict:
    data.setdefault("id", path.stem)
    data.setdefault("messages", [])
    data.setdefault("agent_session_ids", [])
    if not isinstance(data.get("messages"), list):
        data["messages"] = []
    stored = data.get("title")
    # A blank header is the placeholder phase and can take a title from messages.
    # A stored "New chat" waits for append, which rewrites the JSONL header.
    if data.get("messages") and stored in (None, "") and _is_placeholder_title(stored):
        data["title"] = _title_from_messages(data["messages"])
    return data


def _dump_line(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _parse_chat_text(path: Path, text: str) -> dict:
    """One JSON object, or a header line plus one JSON object per message."""
    if not text.strip():
        return _empty_chat(path)
    lines = text.splitlines()
    if len(lines) >= 2 and lines[1].lstrip().startswith("{"):
        try:
            header = json.loads(lines[0])
        except json.JSONDecodeError:
            return _empty_chat(path)
        if not isinstance(header, dict):
            return _empty_chat(path)
        messages = []
        for line in lines[1:]:
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict):
                messages.append(msg)
        header["messages"] = messages
        return _normalize_chat(path, header)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return _empty_chat(path)
    if not isinstance(data, dict):
        return _empty_chat(path)
    return _normalize_chat(path, data)


def _file_is_jsonl(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            first = fh.readline(_PEEK_MAX)
            if len(first) >= _PEEK_MAX and not first.endswith((b"\n", b"\r")):
                return False
            second = fh.readline(_PEEK_MAX)
    except OSError:
        return False
    return second.lstrip().startswith(b"{")


def _header_view(data: dict) -> dict:
    """A listing can edit this copy without changing the cached chat."""
    title = data.get("title") or ""
    messages = data.get("messages") if isinstance(data.get("messages"), list) else []
    ids = data.get("agent_session_ids")
    # Blank headers still need message text so a list can name them.
    # The stored placeholder label is already the title that list shows.
    keep_bodies = _is_placeholder_title(title) and title == ""
    return {
        "id": data.get("id"),
        "title": title,
        "messages": list(messages) if keep_bodies else [],
        "parent_id": data.get("parent_id") or "",
        "branch_label": data.get("branch_label") or "",
        "fork_from_index": data.get("fork_from_index"),
        "agent_session_ids": list(ids) if isinstance(ids, list) else [],
    }


def _json_string_field(text: str, key: str) -> str:
    match = re.search(rf'"{re.escape(key)}"\s*:\s*"((?:\\.|[^"\\])*)"', text)
    if not match:
        return ""
    try:
        return json.loads('"' + match.group(1) + '"')
    except json.JSONDecodeError:
        return match.group(1)


def _header_from_prefix(path: Path, raw: bytes) -> dict:
    """Title fields from the start of a chat file that is too large to load."""
    text = raw.decode("utf-8", errors="replace")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        data = {
            "id": path.stem,
            "title": _json_string_field(text, "title"),
            "parent_id": _json_string_field(text, "parent_id"),
            "branch_label": _json_string_field(text, "branch_label"),
            "messages": [],
        }
        fork = re.search(r'"fork_from_index"\s*:\s*(-?\d+)', text)
        if fork:
            data["fork_from_index"] = int(fork.group(1))
    else:
        data.pop("messages", None)
        data["messages"] = []
    return _normalize_chat(path, data)


def _remember_header(key: str, mt: Optional[int], data: dict) -> dict:
    if mt is not None:
        with _CACHE_LOCK:
            _HEADER_CACHE[key] = (mt, data)
            _HEADER_CACHE.move_to_end(key)
            while len(_HEADER_CACHE) > _HEADER_CACHE_MAX:
                _HEADER_CACHE.popitem(last=False)
    return _header_view(data)


def _peek_header(path: Path) -> dict:
    """Title and branch fields. Does not parse message bodies and does not fill the full-text cache.

    The header is reused until the file's modification time changes, so listing
    chats again does not reread every unchanged log. A chat file larger than the
    peek cap is not loaded just to show its title.
    """
    key = str(path)
    try:
        st = path.stat()
        mt = st.st_mtime_ns
        size = int(st.st_size)
    except OSError:
        mt = None
        size = None
    cached = _cache_get(key, mt)
    if cached is not None:
        return _header_view(cached)
    if mt is not None:
        with _CACHE_LOCK:
            hit = _HEADER_CACHE.get(key)
            if hit and hit[0] == mt:
                _HEADER_CACHE.move_to_end(key)
                return _header_view(hit[1])
    limited = False
    prefix = b""
    sample = b""
    try:
        with path.open("rb") as handle:
            first = handle.readline(_PEEK_MAX)
            line_cut = False
            if len(first) >= _PEEK_MAX and not first.endswith((b"\n", b"\r")):
                line_cut = bool(handle.read(1))
            if line_cut:
                prefix = first
                limited = True
            else:
                # The next line is the first message. Only its opening byte is needed
                # to tell a JSONL log from one JSON object.
                sample = handle.read(64)
                if not sample.lstrip().startswith(b"{") and size is not None and size > _PEEK_MAX:
                    budget = _PEEK_MAX - len(first) - len(sample)
                    rest = handle.read(budget) if budget > 0 else b""
                    prefix = first + sample + rest
                    limited = True
    except OSError:
        return _empty_chat(path)
    if limited:
        return _remember_header(key, mt, _header_from_prefix(path, prefix))
    if not sample.lstrip().startswith(b"{"):
        return _header_view(_load(path))
    try:
        data = json.loads(first.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _header_view(_load(path))
    if not isinstance(data, dict):
        return _header_view(_load(path))
    data.pop("messages", None)
    data["messages"] = []
    data = _normalize_chat(path, data)
    if mt is not None:
        with _CACHE_LOCK:
            _HEADER_CACHE[key] = (mt, data)
            _HEADER_CACHE.move_to_end(key)
            while len(_HEADER_CACHE) > _HEADER_CACHE_MAX:
                _HEADER_CACHE.popitem(last=False)
    return _header_view(data)


def _encryption_flag_path():
    from config import data_root

    return data_root() / "chat-encryption.txt"


_ENCRYPT_CACHE: tuple[str, int, int, bool] | None = None
_ENCRYPT_FLAG_MAX = 64


def _write_durable_text(path: Path, text: str) -> None:
    """Same durability as a chat rewrite: flush and fsync before replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        _fsync_handle(handle)
    tmp.replace(path)


def set_chat_encryption(enabled: bool) -> dict:
    """Turn chat encryption on or off and rewrite the files already on disk.

    ``_chats_encrypted`` trusts ``chat-encryption.txt`` after the process env is
    gone. A flag that does not reach disk while a chat body was already sealed
    makes the next append write plaintext onto that sealed file. The flag is
    fsynced before the bodies are sealed. Turning encryption off rewrites the
    bodies as plaintext first, while the env forces that write, and only then
    removes the flag.
    """
    global _ENCRYPT_CACHE
    flag = _encryption_flag_path()
    root = _chats_root()
    rewritten = 0

    def _rewrite() -> None:
        nonlocal rewritten
        if not root.is_dir():
            return
        for path in root.glob(f"*.{CHAT_EXT}"):
            if path.stem.lower() in RESERVED_CHAT_STEMS:
                continue
            data = _load(path)
            _save(path, data)
            rewritten += 1

    if enabled:
        os.environ["PROMETHEUS_ENCRYPT_CHATS"] = "1"
        _write_durable_text(flag, "1\n")
        _ENCRYPT_CACHE = None
        _rewrite()
    else:
        os.environ["PROMETHEUS_ENCRYPT_CHATS"] = "0"
        _ENCRYPT_CACHE = None
        _rewrite()
        flag.unlink(missing_ok=True)
        os.environ.pop("PROMETHEUS_ENCRYPT_CHATS", None)
        _ENCRYPT_CACHE = None
    return {"ok": True, "enabled": enabled, "rewritten": rewritten}


def _chats_encrypted() -> bool:
    global _ENCRYPT_CACHE
    env = os.environ.get("PROMETHEUS_ENCRYPT_CHATS", "").strip().lower()
    if env in ("0", "false", "no", "off"):
        return False
    if env in ("1", "true", "yes", "on"):
        return True
    path = _encryption_flag_path()
    try:
        st = path.stat()
    except OSError:
        _ENCRYPT_CACHE = None
        return False
    key = os.path.normcase(str(path))
    stamp = (int(st.st_mtime_ns), int(st.st_size))
    if (
        _ENCRYPT_CACHE is not None
        and _ENCRYPT_CACHE[0] == key
        and _ENCRYPT_CACHE[1] == stamp[0]
        and _ENCRYPT_CACHE[2] == stamp[1]
    ):
        return _ENCRYPT_CACHE[3]
    if int(st.st_size) > _ENCRYPT_FLAG_MAX:
        _ENCRYPT_CACHE = (key, stamp[0], stamp[1], False)
        return False
    try:
        enabled = path.read_text(encoding="utf-8").strip() == "1"
    except OSError:
        _ENCRYPT_CACHE = None
        return False
    _ENCRYPT_CACHE = (key, stamp[0], stamp[1], enabled)
    return enabled


def _decode_chat_file(text: str) -> str:
    stripped = text.lstrip()
    if not stripped.startswith("{") or '"alg"' not in stripped[:240]:
        return text
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return text
    if not isinstance(obj, dict) or "blob" not in obj:
        return text
    from auth.secret_box import open_json

    opened = open_json(obj)
    if isinstance(opened, dict) and isinstance(opened.get("text"), str):
        return opened["text"]
    return text


def _load(path: Path) -> dict:
    """Read a chat file. Safe to call from several threads; writes stay atomic via replace."""
    key = str(path)
    if _jsonl_off_active():
        with _CACHE_LOCK:
            hit = _CHAT_DATA_CACHE.get(key)
            if hit is not None:
                _CHAT_DATA_CACHE.move_to_end(key)
                return hit[1]
        seeded = _seed_chat_from_sqlite(path.stem)
        if seeded is not None:
            data = _normalize_chat(path, seeded)
            _cache_put(key, _SQLITE_PRIMARY_MT, data)
            return data
        if not path.exists():
            return _empty_chat(path)
    if not path.exists():
        return _empty_chat(path)
    try:
        if path.stat().st_size > _CHAT_FILE_MAX:
            return _empty_chat(path)
    except OSError:
        return _empty_chat(path)
    for _attempt in range(2):
        try:
            mt = path.stat().st_mtime_ns
        except OSError:
            mt = None
        cached = _cache_get(key, mt)
        if cached is not None:
            return cached
        try:
            data = _parse_chat_text(path, _decode_chat_file(path.read_text(encoding="utf-8")))
        except OSError:
            return _empty_chat(path)
        try:
            mt2 = path.stat().st_mtime_ns
        except OSError:
            mt2 = None
        if mt is not None and mt == mt2:
            _cache_put(key, mt2, data)
            return data
        fresh = _cache_get(key, mt2)
        if fresh is not None:
            return fresh
    return data


def _chat_text(data: dict) -> str:
    header = {key: value for key, value in data.items() if key != "messages"}
    lines = [_dump_line(header)]
    for msg in data.get("messages") or []:
        if isinstance(msg, dict):
            lines.append(_dump_line(msg))
    return "\n".join(lines) + "\n"


def _remember_saved(path: Path, data: dict) -> None:
    try:
        _cache_put(str(path), path.stat().st_mtime_ns, data)
    except OSError:
        _cache_drop(str(path))
    _invalidate_list_cache()


def _fsync_handle(handle) -> None:
    try:
        os.fsync(handle.fileno())
    except OSError:
        pass


def _chat_text_is_readable(text: str) -> bool:
    """True when the bytes are a chat JSON object or a JSONL header plus messages."""
    if not (text or "").strip():
        return True
    lines = text.splitlines()
    if len(lines) >= 2 and lines[1].lstrip().startswith("{"):
        try:
            header = json.loads(lines[0])
        except json.JSONDecodeError:
            return False
        return isinstance(header, dict)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return False
    return isinstance(data, dict)


def _replace_allowed(path: Path) -> bool:
    """A missing or empty chat can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return False
    if size == 0:
        return True
    if size > _CHAT_FILE_MAX:
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    stripped = text.lstrip()
    if stripped.startswith("{") and '"alg"' in stripped[:240]:
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return False
        if isinstance(obj, dict) and "blob" in obj:
            from auth.secret_box import open_json

            opened = open_json(obj)
            if not (isinstance(opened, dict) and isinstance(opened.get("text"), str)):
                return False
            text = opened["text"]
    return _chat_text_is_readable(text)


def _save(path: Path, data: dict) -> None:
    if not _replace_allowed(path):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    body = _chat_text(data)
    sealed = _chats_encrypted()
    if sealed:
        from auth.secret_box import seal_json

        body = json.dumps(seal_json({"text": body}), ensure_ascii=False)
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(body)
        fh.flush()
        _fsync_handle(fh)
    tmp.replace(path)
    if sealed or not data.get("messages"):
        _forget_jsonl(str(path))
    else:
        _remember_jsonl(str(path))
    _remember_saved(path, data)


def _append_message_line(path: Path, message: dict, data: dict) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(_dump_line(message) + "\n")
        fh.flush()
        _fsync_handle(fh)
    _remember_saved(path, data)


def _clean_file_names(files: Optional[list] = None) -> list[str]:
    if not isinstance(files, list):
        return []
    names: list[str] = []
    for item in files:
        name = str(item or "").replace("\n", " ").replace("\r", " ").strip()
        if not name:
            continue
        names.append(name[:180])
        if len(names) >= 8:
            break
    return names


def _allocate_seq(data: dict) -> int:
    """Monotonic per-chat sequence for server-owned messages (F09 / PR-09)."""
    try:
        current = int(data.get("next_seq") or 0)
    except (TypeError, ValueError):
        current = 0
    if current < 1:
        # Legacy chats: continue after the densest existing seq, else message count.
        high = 0
        for msg in data.get("messages") or []:
            if not isinstance(msg, dict):
                continue
            try:
                high = max(high, int(msg.get("seq") or 0))
            except (TypeError, ValueError):
                continue
        if high < 1:
            high = len([m for m in (data.get("messages") or []) if isinstance(m, dict)])
        current = high
    nxt = current + 1
    data["next_seq"] = nxt
    return nxt


def _find_by_idempotency(messages: list, key: str) -> Optional[dict]:
    if not key:
        return None
    for msg in reversed(messages):
        if isinstance(msg, dict) and str(msg.get("idempotency_key") or "") == key:
            return msg
    return None


def _build_message(
    role: str,
    content: str,
    *,
    seq: int,
    files: Optional[list[str]] = None,
    state: str = "completed",
    idempotency_key: str = "",
    message_id: Optional[str] = None,
) -> dict:
    # `content` stays the last key so an append is a single JSONL line whose
    # bytes end at the message text (callers check that prefix property).
    message: dict[str, Any] = {
        "role": role,
        "ts": time.time(),
        "id": (message_id or "").strip() or str(uuid.uuid4()),
        "seq": int(seq),
        "state": (state or "completed").strip() or "completed",
    }
    if idempotency_key:
        message["idempotency_key"] = str(idempotency_key)[:200]
    clean_files = _clean_file_names(files)
    if clean_files:
        message["files"] = clean_files
    message["content"] = (content or "").strip()
    return message


def append_chat_log(
    role: str,
    content: str,
    chat_id: Optional[str] = None,
    files: Optional[list[str]] = None,
    *,
    idempotency_key: str = "",
    state: str = "completed",
    message_id: Optional[str] = None,
) -> str:
    """Append one message. Returns the chat id used (creates one when chat_id is None).

    Server-owned fields ``id`` and ``seq`` are always assigned. Pass
    ``idempotency_key`` so a reconnect/retry does not double-append (F09).
    """
    committed = commit_chat_message(
        role,
        content,
        chat_id=chat_id,
        files=files,
        idempotency_key=idempotency_key,
        state=state,
        message_id=message_id,
    )
    return str(committed.get("chat_id") or "")


def commit_chat_message(
    role: str,
    content: str,
    chat_id: Optional[str] = None,
    files: Optional[list[str]] = None,
    *,
    idempotency_key: str = "",
    state: str = "completed",
    message_id: Optional[str] = None,
) -> dict[str, Any]:
    """Server-owned append with durable id/seq. Safe under disconnect retry."""
    global _current_path
    if role not in ("user", "assistant", "tool"):
        raise ValueError("role must be 'user', 'assistant', or 'tool'")
    with _LOCK:
        root = chats_dir()
        root.mkdir(parents=True, exist_ok=True)
        if chat_id:
            path = _chat_path(chat_id)
            _current_path = path
        else:
            if _current_path is None:
                new_id = _new_chat_id(root)
                _current_path = root / f"{new_id}.{CHAT_EXT}"
            path = _current_path
        data = _load(path)
        data.setdefault("id", path.stem)
        messages = data.setdefault("messages", [])
        key = (idempotency_key or "").strip()
        existing = _find_by_idempotency(messages, key) if key else None
        if existing is not None:
            return {
                "chat_id": path.stem,
                "message": dict(existing),
                "deduped": True,
                "seq": existing.get("seq"),
                "id": existing.get("id"),
            }
        seq = _allocate_seq(data)
        message = _build_message(
            role,
            content,
            seq=seq,
            files=files,
            state=state,
            idempotency_key=key,
            message_id=message_id,
        )
        title_before = data.get("title") or ""
        messages.append(message)
        _bump_dialogue_total(path, messages, message)
        # A slash line is not a title. The placeholder stays until a later user line names the chat.
        if role == "user" and _is_placeholder_title(title_before):
            generated = _title_from_messages(data["messages"])
            if generated and not _is_placeholder_title(generated):
                data["title"] = generated
        path_key = str(path)
        # A placeholder title is a header change once the first user line names the chat,
        # so that write rewrites the file. Later turns append one JSONL line.
        # Seq is on each message line; next_seq is recovered from max(seq) on load.
        if _jsonl_off_active():
            _cache_put(path_key, _SQLITE_PRIMARY_MT, data)
            _invalidate_list_cache()
            if (data.get("title") or "") != title_before:
                _mirror_chat_meta_to_sqlite(path.stem, str(data.get("title") or ""))
        elif (
            not _chats_encrypted()
            and (data.get("title") or "") == title_before
            and not _is_placeholder_title(title_before)
            and (path_key in _JSONL_PATHS or (path.is_file() and _file_is_jsonl(path)))
        ):
            _remember_jsonl(path_key)
            _append_message_line(path, message, data)
        else:
            _save(path, data)
        _mirror_chat_to_sqlite(path.stem, message)
        try:
            from memory.conversation_outbox import record_committed_message

            record_committed_message(path.stem, message)
        except Exception:
            pass
        return {
            "chat_id": path.stem,
            "message": dict(message),
            "deduped": False,
            "seq": seq,
            "id": message["id"],
        }


def commit_turn_pair(
    chat_id: Optional[str],
    *,
    user_content: str = "",
    assistant_content: Optional[str] = None,
    user_files: Optional[list[str]] = None,
    run_id: str = "",
    skip_user: bool = False,
    commit_assistant: bool = True,
) -> dict[str, Any]:
    """Commit user then assistant under run-scoped idempotency keys (disconnect-safe)."""
    rid = (run_id or "").strip() or str(uuid.uuid4())
    cid = chat_id
    user_meta: Optional[dict] = None
    if not skip_user and (user_content or "").strip():
        user_meta = commit_chat_message(
            "user",
            user_content,
            chat_id=cid,
            files=user_files,
            idempotency_key=f"run:{rid}:user",
        )
        cid = str(user_meta.get("chat_id") or cid or "")
    assistant_meta: Optional[dict] = None
    if commit_assistant:
        # Empty assistant still commits on cancel/stop so the turn is durable.
        assistant_meta = commit_chat_message(
            "assistant",
            "" if assistant_content is None else assistant_content,
            chat_id=cid,
            idempotency_key=f"run:{rid}:assistant",
        )
        cid = str(assistant_meta.get("chat_id") or cid or "")
    return {
        "chat_id": cid,
        "run_id": rid,
        "user": user_meta,
        "assistant": assistant_meta,
        "server_committed": True,
    }


def messages_after_seq(chat_id: str, after_seq: int = 0) -> dict[str, Any]:
    """Replay hook: messages with seq > after_seq (PR-09 SSE/replay foundation)."""
    cid = _safe_chat_id(chat_id)
    with _LOCK:
        data = _load(_chat_path(cid))
    rows: list[dict] = []
    floor = int(after_seq or 0)
    for idx, msg in enumerate(data.get("messages") or []):
        if not isinstance(msg, dict):
            continue
        try:
            seq = int(msg.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        if seq < 1:
            # Legacy row: synthesize a stable display seq from 1-based index.
            seq = idx + 1
        if seq > floor:
            row = dict(msg)
            row.setdefault("seq", seq)
            rows.append(row)
    try:
        next_seq = int(data.get("next_seq") or 0)
    except (TypeError, ValueError):
        next_seq = 0
    if next_seq < 1 and rows:
        next_seq = max(int(r.get("seq") or 0) for r in rows)
    return {
        "chat_id": cid,
        "after_seq": floor,
        "messages": rows,
        "next_seq": next_seq,
    }


def latest_seq(chat_id: str) -> int:
    info = messages_after_seq(chat_id, 0)
    try:
        return int(info.get("next_seq") or 0)
    except (TypeError, ValueError):
        return 0


def list_chats() -> list[dict]:
    global _LIST_CACHE
    root = chats_dir()
    jsonl_off = _jsonl_off_active()
    if not root.is_dir() and not jsonl_off:
        return []
    entries = []
    with _LOCK:
        paths: list[Path] = []
        stamp_n = 0
        stamp_mix = 0
        suffix = f".{CHAT_EXT}"
        if root.is_dir():
            try:
                scanned = list(os.scandir(root))
            except OSError:
                scanned = []
            for ent in scanned:
                if not ent.name.endswith(suffix):
                    continue
                try:
                    if not ent.is_file(follow_symlinks=False):
                        continue
                    modified = ent.stat(follow_symlinks=False).st_mtime_ns
                except OSError:
                    continue
                stamp_n += 1
                stamp_mix ^= hash((ent.name, modified))
                paths.append(Path(ent.path))
        sqlite_stamp = -1
        if jsonl_off:
            try:
                from runtime.store_migration import open_migration_store

                store = open_migration_store(reuse=True)
                sqlite_stamp = int(store.count_chat_messages()) + (
                    int(store.count_chat_meta()) * 1_000_000
                )
            except Exception:
                sqlite_stamp = 0
            stamp_mix ^= hash(("sqlite", sqlite_stamp))
        root_key = str(root.resolve()) if root.exists() else str(root)
        if (
            _LIST_CACHE
            and len(_LIST_CACHE) >= 5
            and _LIST_CACHE[0] == root_key
            and _LIST_CACHE[1] == stamp_n
            and _LIST_CACHE[2] == stamp_mix
            and _LIST_CACHE[4] == sqlite_stamp
        ):
            entries = list(_LIST_CACHE[3])
        else:
            from parallel_work import map_concurrent

            loaded = map_concurrent(_chat_list_entry, paths)
            entries = [entry for entry in loaded if entry]
            if jsonl_off:
                seen = {str(e.get("id") or "") for e in entries}
                for cid in _sqlite_chat_ids():
                    if cid in seen:
                        continue
                    entry = _sqlite_list_entry(cid)
                    if entry is None:
                        continue
                    entries.append(entry)
                    seen.add(cid)
            entries.sort(key=lambda e: e["id"], reverse=True)
            _LIST_CACHE = (root_key, stamp_n, stamp_mix, entries, sqlite_stamp)
    return [dict(entry) for entry in entries]


def _sqlite_chat_ids() -> list[str]:
    """Chat ids present in MigrationStore (Wave56 JSONL-off list)."""
    try:
        from runtime.store_migration import open_migration_store

        return list(open_migration_store(reuse=True).list_chat_ids())
    except Exception:
        return []


def _sqlite_list_entry(chat_id: str) -> Optional[dict]:
    """Build a list row for a SQLite-only chat (no JSONL file)."""
    cid = (chat_id or "").strip()
    if cid.lower() in RESERVED_CHAT_STEMS or not is_valid_chat_id(cid):
        return None
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        messages = store.list_chat_messages(cid, limit=32)
        meta = store.get_chat_meta(cid)
    except Exception:
        return None
    if not messages and meta is None:
        return None
    meta_title = ""
    if isinstance(meta, dict):
        meta_title = str(meta.get("title") or "")
    if meta_title.strip():
        title = meta_title
    elif messages:
        title = _title_from_messages(messages)
    else:
        title = _placeholder_label()
    parent_id = ""
    branch_label = ""
    fork_from_index = None
    if isinstance(meta, dict):
        parent_id = str(meta.get("parent_id") or "")
        branch_label = str(meta.get("branch_label") or "")
        fork_from_index = meta.get("fork_from_index")
    return {
        "id": cid,
        "title": _display_title(title),
        "parent_id": parent_id,
        "branch_label": branch_label,
        "fork_from_index": fork_from_index,
    }


def _chat_list_entry(path: Path) -> Optional[dict]:
    if path.stem.lower() in RESERVED_CHAT_STEMS or not is_valid_chat_id(path.stem):
        return None
    try:
        data = _peek_header(path)
        if not isinstance(data.get("messages"), list):
            return None
        title = data.get("title") or _title_from_messages(data.get("messages", []))
        return {
            "id": path.stem,
            "title": _display_title(title),
            "parent_id": data.get("parent_id") or "",
            "branch_label": data.get("branch_label") or "",
            "fork_from_index": data.get("fork_from_index"),
        }
    except Exception:
        return None


def set_current_chat(chat_id: str) -> None:
    global _current_path
    with _LOCK:
        _current_path = _chat_path(chat_id)


def get_current_chat_id() -> Optional[str]:
    if _current_path is None:
        return None
    return _current_path.stem


def _new_chat_id(root: Path) -> str:
    for _ in range(8):
        chat_id = f"{int(time.time())}_{uuid.uuid4().hex[:8]}"
        if (root / f"{chat_id}.{CHAT_EXT}").exists():
            continue
        if _jsonl_off_active():
            try:
                from runtime.store_migration import open_migration_store

                store = open_migration_store(reuse=True)
                if store.count_chat_messages(chat_id) > 0 or store.get_chat_meta(chat_id) is not None:
                    continue
            except Exception:
                pass
        return chat_id
    return uuid.uuid4().hex


def create_new_chat() -> str:
    """Create an empty chat, set it as current, return its id.

    Default: writes a placeholder JSONL/JSON file.
    When ``chat_log_jsonl_off`` is armed: skips the file and upserts
    ``legacy_chat_meta`` with the placeholder title (Wave58).
    """
    global _current_path
    with _LOCK:
        root = chats_dir()
        root.mkdir(parents=True, exist_ok=True)
        chat_id = _new_chat_id(root)
        path = root / f"{chat_id}.{CHAT_EXT}"
        title = _placeholder_label()
        data = {"id": chat_id, "title": title, "messages": [], "agent_session_ids": []}
        if _jsonl_off_active():
            try:
                from runtime.store_migration import open_migration_store

                open_migration_store(reuse=True).upsert_chat_meta(chat_id, title=title)
            except Exception:
                pass
            _cache_put(str(path), _SQLITE_PRIMARY_MT, data)
            _invalidate_list_cache()
        else:
            _save(path, data)
        _current_path = path
        return chat_id


def delete_chat(chat_id: str, *, cascade_lineage: bool = True) -> bool:
    """Delete a chat by id. If it was the current chat, clear current. Returns True if deleted.

    Default (jsonl_off off): file-primary — missing file → False (SQLite-only
    rows stay invisible, matching ``list_chats`` / ``chat_exists``).

    When ``chat_log_jsonl_off`` is armed: also deletes MigrationStore messages
    and meta for the id; returns True if the file existed and/or SQLite had
    rows. Dual-write (sqlite on, jsonl_off off) still cleans SQLite when a
    file is removed so mirrors do not orphan.
    """
    global _current_path
    with _LOCK:
        try:
            path = _chat_path(chat_id)
        except InvalidChatId:
            return False
        file_deleted = False
        if path.exists():
            try:
                path.unlink()
                file_deleted = True
            except OSError:
                return False

        sqlite_deleted = False
        jsonl_off = _jsonl_off_active()
        # Under jsonl_off, SQLite may be the only durable copy. Under dual-write
        # (sqlite on, file present), purge the mirror so list/exists stay clean.
        if jsonl_off or (file_deleted and _chat_sqlite_enabled()):
            try:
                from runtime.store_migration import open_migration_store

                store = open_migration_store(reuse=True)
                n = store.delete_chat_messages(chat_id)
                m = store.delete_chat_meta(chat_id)
                sqlite_deleted = int(n or 0) > 0 or int(m or 0) > 0
            except Exception:
                sqlite_deleted = False

        if not file_deleted and not sqlite_deleted:
            return False

        _cache_drop(str(path))
        _invalidate_list_cache()
        if _current_path is not None:
            try:
                if _current_path.resolve() == path.resolve():
                    _current_path = None
            except OSError:
                _current_path = None

    if cascade_lineage:
        try:
            from ontology.provenance import cascade_retract_source, chat_uri

            cascade_retract_source(chat_uri(chat_id), tombstone_facts=False)
        except Exception:
            pass
    return True


def chat_exists(chat_id: str) -> bool:
    """True when the chat file exists, or (jsonl_off only) SQLite has rows."""
    try:
        if _chat_path(chat_id).exists():
            return True
    except InvalidChatId:
        return False
    if not _jsonl_off_active():
        return False
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        if store.count_chat_messages(chat_id) > 0:
            return True
        return store.get_chat_meta(chat_id) is not None
    except Exception:
        return False


def clear_current_chat() -> None:
    """Clear current chat (e.g. after storage path change)."""
    global _current_path
    with _LOCK:
        _current_path = None


def _view_messages(messages: list) -> list:
    """Shallow copies so a reader cannot edit the cached chat."""
    out = []
    for message in messages:
        if not isinstance(message, dict):
            out.append(message)
            continue
        row = dict(message)
        files = row.get("files")
        if isinstance(files, list):
            row["files"] = list(files)
        out.append(row)
    return out


def stored_messages(chat_id: str) -> list:
    """Messages already in the cache. Callers may read them and must not change them."""
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return []
    if not path.exists() and not _jsonl_off_active():
        return []
    data = _load(path)
    messages = data.get("messages") or []
    if not isinstance(messages, list):
        return []
    return _view_messages(messages)


def _tail_jsonl_messages(path: Path, limit: int) -> list[dict] | None:
    """Last JSONL message lines. None when the file is one JSON object."""
    cap = max(1, int(limit))
    try:
        with path.open("rb") as handle:
            first = handle.readline(_PEEK_MAX)
            if len(first) >= _PEEK_MAX and not first.endswith((b"\n", b"\r")):
                return []
            sample = handle.read(64)
            if not sample.lstrip().startswith(b"{"):
                return None
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            data = b""
            pos = size
            aligned = False
            while pos > 0 and data.count(b"\n") <= cap and len(data) < _TAIL_BYTES:
                room = _TAIL_BYTES - len(data)
                step = min(65536, pos, room)
                pos -= step
                handle.seek(pos)
                data = handle.read(step) + data
                first_nl = data.find(b"\n")
                if first_nl < 0 and len(data) > _TAIL_LINE_MAX:
                    data = b""
                    aligned = True
                    break
                if first_nl > _TAIL_LINE_MAX:
                    data = data[first_nl + 1 :]
                    aligned = True
                    break
            if not aligned and pos > 0:
                newline = data.find(b"\n")
                if newline >= 0:
                    data = data[newline + 1 :]
            elif not aligned:
                newline = data.find(b"\n")
                if newline >= 0:
                    data = data[newline + 1 :]
    except OSError:
        return []
    lines = [line for line in data.splitlines() if line.strip()]
    out: list[dict] = []
    for line in lines[-cap:]:
        if len(line) > _TAIL_LINE_MAX:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(message, dict):
            out.append(message)
    return out


def recent_stored_messages(chat_id: str, limit: int = 80) -> list:
    """The last `limit` stored messages. A JSONL log is not read from the start."""
    cap = max(1, int(limit))
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return []
    if not path.exists():
        return []
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        messages = cached.get("messages") or []
        if not isinstance(messages, list):
            return []
        window = messages[-cap:] if len(messages) > cap else messages
        return _view_messages(window)
    tail = _tail_jsonl_messages(path, cap)
    if tail is not None:
        return tail
    messages = stored_messages(chat_id)
    return messages[-cap:] if len(messages) > cap else messages


def read_chat_log(chat_id: str) -> list[dict]:
    """Full messages for the open chat. Model history is clipped elsewhere."""
    return stored_messages(chat_id)


def recent_chat_turns(chat_id: str, limit: int = 8) -> list[dict]:
    """Copy the last `limit` turns. `limit` 0 copies the whole log.

    A cached chat reuses the rows already in memory. A cold JSONL log reads
    only the tail. Earlier messages stay on disk.
    """
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return []
    if not path.exists():
        return []
    cap = int(limit or 0)
    messages: list[dict] | None = None
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        raw = cached.get("messages") or []
        messages = [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []
    elif cap > 0 and not _chats_encrypted():
        tail = _tail_jsonl_messages(path, cap)
        if tail is not None:
            scanned = _jsonl_scan(path) if len(tail) < cap else None
            dicts = scanned[1] if scanned is not None else len(tail)
            if len(tail) >= cap or dicts <= len(tail):
                messages = tail
    if messages is None:
        data = _load(path)
        messages = [m for m in (data.get("messages") or []) if isinstance(m, dict)]
    if cap > 0 and len(messages) > cap:
        messages = messages[-cap:]
    out = []
    for m in messages:
        row = {"role": m.get("role", "user"), "content": _history_content(m.get("content", ""))}
        if m.get("ts") is not None:
            row["ts"] = m.get("ts")
        names = _clean_file_names(m.get("files"))
        if names:
            row["files"] = names
        out.append(row)
    return out


def _jsonl_header(path: Path) -> Optional[dict]:
    """First line of a JSONL chat. Message lines are not read."""
    try:
        with path.open("rb") as handle:
            first = handle.readline(_PEEK_MAX)
            if not first or (len(first) >= _PEEK_MAX and not first.endswith((b"\n", b"\r"))):
                return None
            sample = handle.read(64)
    except OSError:
        return None
    if not sample.lstrip().startswith(b"{"):
        return None
    try:
        header = json.loads(first.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(header, dict):
        return None
    header.pop("messages", None)
    return header


def get_summary_checkpoint(chat_id: str) -> Optional[dict]:
    """Durable extractive summary of a prefix of this chat. Raw turns stay in the file."""
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return None
    if not path.exists():
        return None
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        return _checkpoint_from(cached)
    if not _chats_encrypted():
        header = _jsonl_header(path)
        if header is not None:
            return _checkpoint_from(header)
    return _checkpoint_from(_load(path))


def set_summary_checkpoint(chat_id: str, through_count: int, text: str) -> bool:
    """Rewrite the header with a summary of the first `through_count` dialogue turns.

    The message lines are not deleted. This is the MemGPT recursive summary: the
    recall log stays append-only, and the prompt can use the checkpoint instead
    of re-reading the prefix.
    """
    body = (text or "").strip()
    if not body:
        return False
    with _LOCK:
        path = _chat_path(chat_id)
        if not path.exists():
            return False
        data = _load(path)
        data["summary_checkpoint"] = {
            "through_count": max(0, int(through_count)),
            "text": body[:4000],
            "updated_at": time.time(),
        }
        _save(path, data)
    return True


_ROLE_IN_PREFIX = re.compile(br'"role"\s*:\s*"([^"\\]{0,40})"')


def _prefix_role(prefix: bytes) -> str:
    match = _ROLE_IN_PREFIX.search(prefix[:512])
    if not match:
        return ""
    return match.group(1).decode("utf-8", errors="replace")


def _prefix_is_dialogue(prefix: bytes) -> bool:
    """Role at the start of a message line. A missing role counts as the user."""
    match = _ROLE_IN_PREFIX.search(prefix[:512])
    if not match:
        return True
    return match.group(1) in (b"user", b"assistant")


def _read_capped_head(handle, limit: int) -> Optional[tuple[bytes, bool]]:
    """At most `limit` bytes of the next line. The remainder stays unread."""
    chunk = handle.readline(limit)
    if not chunk:
        return None
    truncated = len(chunk) >= limit and not chunk.endswith((b"\n", b"\r"))
    return chunk, truncated


def _skip_line_remainder(handle, limit: int) -> None:
    """Discard the unread tail of a line. Each read stays within `limit` bytes."""
    while True:
        more = handle.readline(limit)
        if not more or more.endswith((b"\n", b"\r")):
            break


def _read_capped_line(handle, limit: int) -> Optional[tuple[bytes, bool]]:
    """One line, keeping at most `limit` bytes. The rest of a longer line is discarded."""
    got = _read_capped_head(handle, limit)
    if got is None:
        return None
    chunk, truncated = got
    if truncated:
        _skip_line_remainder(handle, limit)
    return chunk, truncated


def _capped_message_text(chunk: bytes) -> str:
    """Content still visible when a JSONL line is cut at the read cap.

    A closed string is decoded. A cut that lands inside the content string
    keeps the opened prefix. The rest of that line is not read.
    """
    text = chunk.decode("utf-8", errors="replace")
    closed = _json_string_field(text, "content")
    if closed:
        return closed.replace("\n", " ").strip()
    match = re.search(r'"content"\s*:\s*"', text)
    if not match:
        return ""
    raw = text[match.end() :].replace("\n", " ")
    if (len(raw) - len(raw.rstrip("\\"))) % 2 == 1:
        raw = raw[:-1]
    try:
        decoded = json.loads('"' + raw + '"')
    except json.JSONDecodeError:
        decoded = raw
    if not isinstance(decoded, str):
        return ""
    return decoded.replace("\n", " ").strip()


def _checkpoint_from(header: dict) -> Optional[dict]:
    raw = header.get("summary_checkpoint")
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("text") or "").strip()
    if not text:
        return None
    try:
        through = int(raw.get("through_count") or 0)
    except (TypeError, ValueError):
        through = 0
    return {"through_count": through, "text": text, "updated_at": raw.get("updated_at")}


def _jsonl_scan(path: Path) -> Optional[tuple[dict, int, int]]:
    """Header plus how many message rows and dialogue turns are in a JSONL log.

    The rows themselves are not kept. A repeat call reuses the count until the
    file's time or size changes.
    """
    try:
        st = path.stat()
    except OSError:
        return None
    key = str(path)
    stamp = (int(st.st_mtime_ns), int(st.st_size))
    hit = _JSONL_SCAN.get(key)
    if hit is not None and hit[0] == stamp[0] and hit[1] == stamp[1]:
        _JSONL_SCAN.move_to_end(key)
        return hit[2], hit[3], hit[4]
    try:
        with path.open("rb") as handle:
            first = handle.readline(_PEEK_MAX)
            if not first or (len(first) >= _PEEK_MAX and not first.endswith((b"\n", b"\r"))):
                return None
            sample = handle.read(64)
            if not sample.lstrip().startswith(b"{"):
                return None
            try:
                header = json.loads(first.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None
            if not isinstance(header, dict):
                return None
            header.pop("messages", None)
            dicts = 0
            dialogue = 0
            handle.seek(0)
            handle.readline(_PEEK_MAX)
            while True:
                got = _read_capped_line(handle, _TAIL_LINE_MAX)
                if got is None:
                    break
                chunk, truncated = got
                if not chunk.strip():
                    continue
                stripped = chunk.lstrip()
                if not stripped.startswith(b"{"):
                    continue
                if truncated:
                    dicts += 1
                    if _prefix_is_dialogue(stripped):
                        dialogue += 1
                    continue
                try:
                    message = json.loads(chunk)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if not isinstance(message, dict):
                    continue
                dicts += 1
                if _dialogue_role(message):
                    dialogue += 1
    except OSError:
        return None
    _JSONL_SCAN[key] = (stamp[0], stamp[1], header, dicts, dialogue)
    _JSONL_SCAN.move_to_end(key)
    while len(_JSONL_SCAN) > _JSONL_SCAN_MAX:
        _JSONL_SCAN.popitem(last=False)
    return header, dicts, dialogue


def _history_from_loaded(path: Path, data: dict, limit: int) -> tuple[list[dict], Optional[dict], int]:
    checkpoint = _checkpoint_from(data)
    messages = data.get("messages") or []
    if not isinstance(messages, list):
        messages = []
    cap = int(limit or 0)
    if cap <= 0:
        return [_history_row(m) for m in messages if isinstance(m, dict)], checkpoint, 0
    kept_rev: list[dict] = []
    index = len(messages)
    while index > 0 and len(kept_rev) < cap:
        index -= 1
        message = messages[index]
        if isinstance(message, dict):
            kept_rev.append(message)
    offset = 0
    kept_rev.reverse()
    if len(kept_rev) == cap and index > 0:
        offset = _dialogue_total(path, messages) - sum(1 for message in kept_rev if _dialogue_role(message))
    return [_history_row(m) for m in kept_rev], checkpoint, offset


def prompt_history(chat_id: str, limit: int) -> tuple[list[dict], Optional[dict], int]:
    """Tail of the log for the model, plus the checkpoint and how many dialogue turns were sliced off.

    A cached chat reuses the rows already in memory. A cold JSONL log reads the
    tail and counts the earlier turns without keeping those messages.
    """
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return [], None, 0
    if not path.exists():
        return [], None, 0
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        return _history_from_loaded(path, cached, limit)
    cap = int(limit or 0)
    if cap > 0 and not _chats_encrypted():
        scanned = _jsonl_scan(path)
        if scanned is not None:
            header, dicts, dialogue = scanned
            tail = _tail_jsonl_messages(path, cap)
            if tail is not None and not (len(tail) < cap and len(tail) < dicts):
                offset = 0
                if len(tail) == cap and dicts > cap:
                    offset = dialogue - sum(1 for message in tail if _dialogue_role(message))
                    if offset < 0:
                        offset = 0
                return [_history_row(message) for message in tail], _checkpoint_from(header), offset
    return _history_from_loaded(path, _load(path), limit)


def _dialogue_role(message: dict) -> bool:
    """Same role rule as a copied history row: a missing role counts as the user."""
    return (message.get("role", "user") or "") in ("user", "assistant")


def _dialogue_total(path: Path, messages: list) -> int:
    """How many user and assistant turns are stored. Reused until the length changes."""
    key = str(path)
    count = len(messages)
    hit = _DIALOGUE_TOTALS.get(key)
    if hit is not None and hit[0] == count:
        _DIALOGUE_TOTALS.move_to_end(key)
        return hit[1]
    total = 0
    for message in messages:
        if isinstance(message, dict) and _dialogue_role(message):
            total += 1
    _remember_dialogue(key, (count, total))
    return total


def _bump_dialogue_total(path: Path, messages: list, added: dict) -> None:
    key = str(path)
    count = len(messages)
    hit = _DIALOGUE_TOTALS.get(key)
    extra = 1 if _dialogue_role(added) else 0
    if hit is not None and hit[0] == count - 1:
        _remember_dialogue(key, (count, hit[1] + extra))
        return
    _dialogue_total(path, messages)


_HISTORY_CHARS = 8000


def _history_content(content: str) -> str:
    text = content if isinstance(content, str) else str(content or "")
    if len(text) <= _HISTORY_CHARS:
        return text
    return text[: _HISTORY_CHARS - 1] + "…"


def _clip_text(text: str, limit: int) -> str:
    raw = text.strip() if isinstance(text, str) else str(text or "").strip()
    if len(raw) <= limit:
        return raw
    return raw[: limit - 1] + "…"


def _history_row(message: dict) -> dict:
    row = {"role": message.get("role", "user"), "content": _history_content(message.get("content", ""))}
    if message.get("ts") is not None:
        row["ts"] = message.get("ts")
    return row


def rename_chat(chat_id: str, title: str = "") -> dict:
    """Set a session title (Claude Code /rename). Empty title auto-generates from history.

    When ``chat_log_jsonl_off`` is armed and no file exists, renames via
    ``legacy_chat_meta`` if the chat is known in SQLite (Wave58).
    """
    with _LOCK:
        try:
            path = _chat_path(chat_id)
        except InvalidChatId:
            return {"ok": False, "error": "unknown chat"}
        jsonl_off = _jsonl_off_active()
        if path.exists():
            data = _load(path)
            raw = (title or "").strip()
            if raw:
                data["title"] = raw[:CHAT_TITLE_MAX_LEN]
            else:
                data["title"] = _title_from_messages(data.get("messages") or [])
            if jsonl_off:
                _cache_put(str(path), _SQLITE_PRIMARY_MT, data)
                _invalidate_list_cache()
                _mirror_chat_meta_to_sqlite(chat_id, str(data.get("title") or ""))
            else:
                _save(path, data)
                if _chat_sqlite_enabled():
                    _mirror_chat_meta_to_sqlite(chat_id, str(data.get("title") or ""))
            return {"ok": True, "id": chat_id, "title": _display_title(data.get("title"))}

        if not jsonl_off:
            return {"ok": False, "error": "unknown chat"}
        try:
            from runtime.store_migration import open_migration_store

            store = open_migration_store(reuse=True)
            meta = store.get_chat_meta(chat_id)
            messages = store.list_chat_messages(chat_id, limit=5000)
        except Exception:
            return {"ok": False, "error": "unknown chat"}
        if meta is None and not messages:
            return {"ok": False, "error": "unknown chat"}
        raw = (title or "").strip()
        if raw:
            new_title = raw[:CHAT_TITLE_MAX_LEN]
        else:
            new_title = _title_from_messages(messages or [])
        try:
            store.upsert_chat_meta(
                chat_id,
                title=new_title,
                record=meta if isinstance(meta, dict) else {"id": chat_id},
            )
        except Exception:
            return {"ok": False, "error": "unknown chat"}
        data = {
            "id": chat_id,
            "title": new_title,
            "messages": list(messages or []),
            "agent_session_ids": [],
        }
        if isinstance(meta, dict):
            for key in ("parent_id", "branch_label", "fork_from_index", "agent_session_ids", "next_seq"):
                if key in meta and key not in ("title", "id"):
                    data[key] = meta[key]
        _cache_put(str(path), _SQLITE_PRIMARY_MT, data)
        _invalidate_list_cache()
        return {"ok": True, "id": chat_id, "title": _display_title(new_title)}


def export_chat_markdown(chat_id: str) -> dict:
    """Full transcript as Markdown (OpenHands / Claude /export)."""
    path = _chat_path(chat_id)
    with _LOCK:
        if not path.exists():
            return {"ok": False, "error": "unknown chat"}
        data = _load(path)
    title = data.get("title") or _title_from_messages(data.get("messages") or []) or "chat"
    lines = [f"# {title}", "", f"id: `{chat_id}`", ""]
    if data.get("parent_id"):
        lines.append(f"parent: `{data.get('parent_id')}`")
        lines.append("")
    for m in data.get("messages") or []:
        role = m.get("role") or "user"
        text = (m.get("content") or "").rstrip()
        lines.append(f"## {role}")
        lines.append(text or "_(empty)_")
        lines.append("")
    return {
        "ok": True,
        "id": chat_id,
        "title": title,
        "filename": f"prometheus-{chat_id}.md",
        "markdown": "\n".join(lines).strip() + "\n",
        "message_count": len(data.get("messages") or []),
    }


def _prefix_clip(text: str, limit: int = 180) -> str:
    """`limit` characters, or a finished goal sentence and a later last word.

    When ``GOAL:`` is already in the first `limit` characters and that sentence
    runs past `limit`, the clip keeps the opening and the last word inside the
    same `limit`. When that sentence ends at or before `limit` and the message
    runs past `limit`, a last word that is not already in the head stays with
    the whole sentence inside the same `limit`, and the middle is dropped.
    When ``GOAL:`` plus that whole word is longer than `limit`, the clip keeps
    the goal opening and the end of the word inside the same `limit` when the
    opening fits beside that end, and otherwise ``GOAL:`` and that end. A last
    word that already fits beside ``GOAL:`` inside `limit` stays whole. When
    that last word is already in the head, or the message does not extend past
    `limit`, the line stays ``text[:limit]``. When the marker sits past the
    cut, a sentence that fits in `limit` stays ``text[mark:mark + limit]``. A
    longer sentence keeps its opening and its last word. Callers that omit
    `limit` stay on 180 characters.
    """
    head = text[:limit]
    if "GOAL:" not in text:
        return head
    from memory.compaction import (
        _clip_goal_sentence_and_later_word,
        _clip_goal_sentence_ends,
        _clip_overlong_last_word,
        _goal_opening_text,
        _goal_sentence,
        _last_word,
    )

    mark = text.find("GOAL:")
    tail = text[mark:]
    sentence = _goal_sentence(tail)
    if "GOAL:" in head:
        rel = tail.find(sentence)
        if rel >= 0 and mark + rel + len(sentence) > limit:
            return _clip_goal_sentence_ends(sentence, limit)
        if rel >= 0:
            kept = _clip_goal_sentence_and_later_word(text, sentence, limit)
            if kept is not None:
                return kept
            last = _last_word(text)
            if last and last not in head.split():
                overlong = _clip_overlong_last_word(
                    _goal_opening_text(sentence), last, limit
                )
                if overlong:
                    return overlong
        return head
    if len(sentence) <= limit:
        return tail[:limit]
    return _clip_goal_sentence_ends(sentence, limit)


def _goal_body_in_next_window(handle, limit: int, carry: bytes = b"") -> str:
    """One more `limit`-byte window of the current line.

    `carry` is the tail of the previous window. The scan keeps the last
    ``len(b"GOAL:") - 1`` bytes of that tail, so the windows overlap and a
    marker that crosses the boundary is visible. When the overlapped span
    contains ``GOAL:``, the result is the prefix clip of that sentence, at
    most 180 characters. Bytes before the marker are not stored. The rest of
    the line is discarded and is not returned. A goal that starts after this
    window is discarded with the remainder.
    """
    window = handle.readline(limit)
    if window and len(window) >= limit and not window.endswith((b"\n", b"\r")):
        _skip_line_remainder(handle, limit)
    overlap = len(b"GOAL:") - 1
    if overlap and carry:
        window = carry[-overlap:] + (window or b"")
    if not window or b"GOAL:" not in window:
        return ""
    text = window.decode("utf-8", errors="replace").replace("\r", " ").replace("\n", " ")
    mark = text.find("GOAL:")
    if mark < 0:
        return ""
    body = _prefix_clip(text[mark:])
    if "GOAL:" not in body:
        return ""
    return body


def _finish_truncated_line(handle, chunk: bytes, *, past_cap: bool) -> str:
    """Consume the rest of a truncated line. Maybe return one goal sentence.

    Past the cap, a first window with no ``GOAL:`` yields the prefix clip of
    a goal in the next window. That window overlaps the first by
    ``len(b"GOAL:") - 1`` bytes, so a marker split across the boundary is
    visible. The capped chunk is not stored with that sentence. Inside the
    cap, or when the capped text already holds ``GOAL:``, the remainder is
    discarded the same way an ordinary capped read discards it.
    """
    text = _capped_message_text(chunk) if past_cap else ""
    if past_cap and "GOAL:" not in text:
        overlap = len(b"GOAL:") - 1
        carry = chunk[-overlap:] if chunk and overlap else b""
        return _goal_body_in_next_window(handle, _TAIL_LINE_MAX, carry)
    _skip_line_remainder(handle, _TAIL_LINE_MAX)
    if "GOAL:" not in text:
        return ""
    return _prefix_clip(text)


def _replace_trailing_fillers(lines: list[str], goals: list[str]) -> None:
    """Replace fillers with distinct omitted goals. The line cap stays put.

    ``goals`` is oldest first. The newest kept goal ends up closest to the end.
    A line that already contains ``GOAL:`` is not replaced. A later goal whose
    ``GOAL:`` text is already contained in a kept line is left omitted. The
    filler may sit anywhere in the kept lines, including ahead of a kept goal.
    The new goals are placed at the end, in encounter order, so a kept goal
    stays ahead of them. Fewer fillers than goals keeps the earlier goals and
    leaves the rest omitted. No filler at all leaves the later goals omitted.
    """
    if not lines or not goals:
        return
    pending: list[str] = []
    for goal in goals:
        mark = goal.find("GOAL:")
        if mark < 0:
            continue
        text = goal[mark:]
        if any(text in line for line in lines):
            continue
        pending.append(goal)
    if not pending:
        return
    filler_at = [index for index, line in enumerate(lines) if "GOAL:" not in line]
    take = min(len(pending), len(filler_at))
    if not take:
        return
    drop = set(filler_at[-take:])
    kept = [line for index, line in enumerate(lines) if index not in drop]
    lines[:] = [*kept, *pending[:take]]


def _prefix_from_messages(messages: list, keep_recent: int, max_lines: int) -> tuple[int, str]:
    """Older dialogue lines. Later omitted ``GOAL:`` rows replace fillers.

    The content cap stays `max_lines`. A later omitted row whose ``GOAL:``
    text is not already contained in a kept line replaces one filler anywhere
    in the kept lines. The new goals are placed at the end. A kept line that
    contains ``GOAL:`` is not removed. The newest kept goal stays closest to
    the end. The omitted count is still `older_count - max_lines` when that
    is positive, so every displaced filler remains in the count.
    """
    count = sum(1 for m in messages if isinstance(m, dict) and (m.get("role") or "") in ("user", "assistant"))
    if count <= keep_recent + 8:
        return 0, ""
    older_count = count - keep_recent
    lines: list[str] = []
    seen = 0
    goals: list[str] = []
    seen_goals: set[str] = set()
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = message.get("role") or ""
        if role not in ("user", "assistant"):
            continue
        if seen >= older_count:
            break
        text = (message.get("content") or "").replace("\n", " ").strip()
        if seen < max_lines:
            if text:
                lines.append(f"- {role}: {_prefix_clip(text)}")
            seen += 1
            continue
        seen += 1
        if not text or "GOAL:" not in text:
            continue
        body = _prefix_clip(text)
        if "GOAL:" not in body or body in seen_goals:
            continue
        seen_goals.add(body)
        goals.append(f"- {role}: {body}")
    if goals and lines:
        _replace_trailing_fillers(lines, goals)
    extra = older_count - max_lines
    if extra > 0:
        lines.append(f"- … {extra} older lines omitted")
    if not lines:
        return 0, ""
    return older_count, "\n".join(lines)


def _prefix_from_jsonl(path: Path, keep_recent: int, max_lines: int) -> Optional[tuple[int, str]]:
    """Older-dialogue excerpt for a cold JSONL log.

    At most `max_lines` content lines are kept. A later omitted older row
    whose ``GOAL:`` text is not already contained in a kept line replaces one
    filler anywhere in those lines. The new goals are placed at the end. A
    kept line that contains ``GOAL:`` is not removed. The newest kept goal
    stays closest to the end. The omitted count stays
    `older_count - max_lines` when that is positive. Other later message text
    is not kept. A truncated line inside the cap returns None. A truncated
    line past the cap can still supply an omitted goal from the capped text.
    When that capped text has no ``GOAL:``, one more window of the same line
    can supply the goal sentence. That window overlaps the first by
    ``len(b"GOAL:") - 1`` bytes, so a marker split across the boundary is
    visible. The rest of that line is discarded. A goal that starts after
    the second window stays discarded.
    """
    if _jsonl_header(path) is None:
        return None
    dialogue = 0
    excerpts: list[str] = []
    goals: list[tuple[int, str]] = []
    seen_goals: set[str] = set()
    try:
        with path.open("rb") as handle:
            handle.readline(_PEEK_MAX)
            while True:
                got = _read_capped_head(handle, _TAIL_LINE_MAX)
                if got is None:
                    break
                chunk, truncated = got
                if not chunk.strip():
                    if truncated:
                        _finish_truncated_line(handle, chunk, past_cap=False)
                    continue
                stripped = chunk.lstrip()
                if not stripped.startswith(b"{"):
                    if truncated:
                        _finish_truncated_line(handle, chunk, past_cap=False)
                    continue
                if truncated:
                    role = _prefix_role(stripped)
                    if role not in ("user", "assistant"):
                        _finish_truncated_line(handle, chunk, past_cap=False)
                        continue
                    dialogue += 1
                    if len(excerpts) < max_lines:
                        _finish_truncated_line(handle, chunk, past_cap=False)
                        return None
                    index = dialogue - 1
                    body = _finish_truncated_line(handle, chunk, past_cap=True)
                    if "GOAL:" not in body or body in seen_goals:
                        continue
                    seen_goals.add(body)
                    goals.append((index, f"- {role}: {body}"))
                    continue
                try:
                    message = json.loads(chunk)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if not isinstance(message, dict):
                    continue
                role = message.get("role") or ""
                if role not in ("user", "assistant"):
                    continue
                dialogue += 1
                index = dialogue - 1
                if len(excerpts) < max_lines:
                    text = (message.get("content") or "").replace("\n", " ").strip()
                    line = f"- {role}: {_prefix_clip(text)}" if text else ""
                    excerpts.append(line)
                    continue
                text = (message.get("content") or "").replace("\n", " ").strip()
                if not text or "GOAL:" not in text:
                    continue
                body = _prefix_clip(text)
                if "GOAL:" not in body or body in seen_goals:
                    continue
                seen_goals.add(body)
                goals.append((index, f"- {role}: {body}"))
    except OSError:
        return None
    if dialogue <= keep_recent + 8:
        return 0, ""
    older_count = dialogue - keep_recent
    lines = [line for line in excerpts[:older_count] if line]
    extra = older_count - max_lines
    usable = [line for index, line in goals if index < older_count]
    if extra > 0 and lines and usable:
        _replace_trailing_fillers(lines, usable)
    if extra > 0:
        lines.append(f"- … {extra} older lines omitted")
    if not lines:
        return 0, ""
    return older_count, "\n".join(lines)


def dialogue_prefix_for_checkpoint(chat_id: str, *, keep_recent: int = 12, max_lines: int = 40) -> tuple[int, str]:
    """Summary of the older dialogue. Short chats return no text and copy no message bodies."""
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return 0, ""
    if not path.exists():
        return 0, ""
    keep = max(0, int(keep_recent))
    cap = max(0, int(max_lines))
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        raw = cached.get("messages") or []
        messages = raw if isinstance(raw, list) else []
        return _prefix_from_messages(messages, keep, cap)
    if not _chats_encrypted():
        found = _prefix_from_jsonl(path, keep, cap)
        if found is not None:
            return found
    data = _load(path)
    raw = data.get("messages") or []
    messages = raw if isinstance(raw, list) else []
    return _prefix_from_messages(messages, keep, cap)


def _assistant_from_messages(messages: list, idx: int) -> dict:
    seen = 0
    chosen = ""
    for message in reversed(messages):
        if not isinstance(message, dict) or (message.get("role") or "") != "assistant":
            continue
        seen += 1
        if seen == idx:
            chosen = message.get("content") or ""
    if seen == 0:
        return {"ok": False, "error": "no assistant replies"}
    if idx > seen:
        return {"ok": False, "error": f"only {seen} assistant replies"}
    return {"ok": True, "text": chosen, "nth": idx, "total": seen}


def _assistant_from_jsonl(path: Path, nth: int) -> Optional[dict]:
    """Latest assistant replies and the full count. Older reply text is not kept."""
    if _jsonl_header(path) is None:
        return None
    total = 0
    recent: list[tuple[bool, str]] = []
    try:
        with path.open("rb") as handle:
            handle.readline(_PEEK_MAX)
            while True:
                got = _read_capped_line(handle, _TAIL_LINE_MAX)
                if got is None:
                    break
                chunk, truncated = got
                if not chunk.strip():
                    continue
                stripped = chunk.lstrip()
                if not stripped.startswith(b"{"):
                    continue
                if truncated:
                    if _prefix_role(stripped) != "assistant":
                        continue
                    total += 1
                    recent.append((True, ""))
                else:
                    try:
                        message = json.loads(chunk)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if not isinstance(message, dict) or (message.get("role") or "") != "assistant":
                        continue
                    total += 1
                    recent.append((False, message.get("content") or ""))
                if len(recent) > nth:
                    del recent[:-nth]
    except OSError:
        return None
    if total == 0:
        return {"ok": False, "error": "no assistant replies"}
    if nth > total:
        return {"ok": False, "error": f"only {total} assistant replies"}
    cut, text = recent[-nth]
    if cut:
        return None
    return {"ok": True, "text": text, "nth": nth, "total": total}


def last_assistant_text(chat_id: str, nth: int = 1) -> dict:
    """nth=1 is the latest assistant reply. Earlier replies are counted, not copied."""
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return {"ok": False, "error": "no assistant replies"}
    if not path.exists():
        return {"ok": False, "error": "no assistant replies"}
    idx = max(1, int(nth or 1))
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        raw = cached.get("messages") or []
        messages = [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []
        return _assistant_from_messages(messages, idx)
    if not _chats_encrypted():
        found = _assistant_from_jsonl(path, idx)
        if found is not None:
            return found
    data = _load(path)
    raw = data.get("messages") or []
    messages = [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []
    return _assistant_from_messages(messages, idx)


def _dialogue_tail(messages: list, cap: int) -> tuple[list[dict[str, str]], bool]:
    kept: list[dict[str, str]] = []
    filled = False
    for message in reversed(messages):
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        if role not in {"user", "assistant"}:
            continue
        kept.append({"role": role, "content": str(message.get("content") or "")[:4000]})
        if len(kept) >= cap:
            filled = True
            break
    kept.reverse()
    return kept, filled


def recent_dialogue_turns(chat_id: str, limit: int = 12) -> list[dict[str, str]]:
    """Last user and assistant lines. Older lines and tool rows are not copied.

    A cached chat reuses the rows already in memory. A cold JSONL log reads
    the tail until enough dialogue lines are found.
    """
    cap = max(1, int(limit or 1))
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return []
    if not path.exists():
        return []
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        raw = cached.get("messages") or []
        messages = raw if isinstance(raw, list) else []
        return _dialogue_tail(messages, cap)[0]
    need = cap + 16
    if not _chats_encrypted():
        tail = _tail_jsonl_messages(path, need)
        if tail is not None:
            scanned = _jsonl_scan(path) if len(tail) < need else None
            dicts = scanned[1] if scanned is not None else len(tail)
            if len(tail) >= need or dicts <= len(tail):
                rows, filled = _dialogue_tail(tail, cap)
                if filled or dicts <= len(tail):
                    return rows
    data = _load(path)
    return _dialogue_tail(data.get("messages") or [], cap)[0]


def _file_markers(content: str) -> list[str]:
    found = []
    for line in content.splitlines():
        if "```prometheus-file:" in line:
            found.append(line.split("-file:", 1)[-1].strip())
    return found


def _recap_from_messages(messages: list) -> dict[str, Any]:
    users = 0
    assistants = 0
    last_user = ""
    last_assistant = ""
    for message in messages:
        role = message.get("role") or ""
        text = (message.get("content") or "").strip()
        if role == "user" and text:
            users += 1
            if not text.startswith("/"):
                last_user = text[:800]
        elif role == "assistant" and text:
            assistants += 1
            last_assistant = text[:1200]
    files: list[str] = []
    for message in messages[-40:]:
        files.extend(_file_markers(message.get("content") or ""))
    return {
        "total": len(messages),
        "users": users,
        "assistants": assistants,
        "last_user": last_user,
        "last_assistant": last_assistant,
        "files": list(dict.fromkeys(files))[:12],
    }


def _stream_recap(path: Path) -> Optional[dict[str, Any]]:
    """Count a cold JSONL log without keeping message bodies.

    A long line in the recent window, or a long line that is still the latest
    user or assistant text, makes this return None so the caller can load the file.
    """
    if _jsonl_header(path) is None:
        return None
    users = 0
    assistants = 0
    total = 0
    last_user = ""
    last_assistant = ""
    last_user_cut = False
    last_assistant_cut = False
    recent: list[tuple[bool, list[str]]] = []
    try:
        with path.open("rb") as handle:
            handle.readline(_PEEK_MAX)
            while True:
                got = _read_capped_line(handle, _TAIL_LINE_MAX)
                if got is None:
                    break
                chunk, truncated = got
                if not chunk.strip():
                    continue
                stripped = chunk.lstrip()
                if not stripped.startswith(b"{"):
                    continue
                if truncated:
                    total += 1
                    role = _prefix_role(stripped)
                    if role == "user":
                        users += 1
                        last_user_cut = True
                    elif role == "assistant":
                        assistants += 1
                        last_assistant_cut = True
                    recent.append((True, []))
                else:
                    try:
                        message = json.loads(chunk)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if not isinstance(message, dict):
                        continue
                    total += 1
                    role = message.get("role") or ""
                    text = (message.get("content") or "").strip()
                    if role == "user" and text:
                        users += 1
                        if not text.startswith("/"):
                            last_user = text[:800]
                            last_user_cut = False
                    elif role == "assistant" and text:
                        assistants += 1
                        last_assistant = text[:1200]
                        last_assistant_cut = False
                    recent.append((False, _file_markers(message.get("content") or "")))
                if len(recent) > 40:
                    del recent[:-40]
    except OSError:
        return None
    if last_user_cut or last_assistant_cut or any(flag for flag, _names in recent):
        return None
    files: list[str] = []
    for _flag, names in recent:
        files.extend(names)
    return {
        "total": total,
        "users": users,
        "assistants": assistants,
        "last_user": last_user,
        "last_assistant": last_assistant,
        "files": list(dict.fromkeys(files))[:12],
    }


def recap_snapshot(chat_id: str) -> dict[str, Any]:
    """Counts and the latest lines for /recap. Other message bodies are not copied."""
    empty = {
        "total": 0,
        "users": 0,
        "assistants": 0,
        "last_user": "",
        "last_assistant": "",
        "files": [],
    }
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return empty
    if not path.exists():
        return empty
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        raw = cached.get("messages") or []
        messages = [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []
        return _recap_from_messages(messages)
    if not _chats_encrypted():
        streamed = _stream_recap(path)
        if streamed is not None:
            return streamed
    data = _load(path)
    raw = data.get("messages") or []
    messages = [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []
    return _recap_from_messages(messages)


def _compact_from_messages(messages: list, keep_recent: int) -> dict[str, Any]:
    rows = [m for m in messages if isinstance(m, dict)]
    if not rows:
        return {"empty": True, "older_count": 0, "older_lines": [], "omitted": 0, "recent_count": 0, "recent": []}
    keep = max(0, int(keep_recent))
    older = rows[:-keep] if keep and len(rows) > keep else []
    recent = rows[-keep:] if keep else rows
    older_lines: list[str] = []
    condensed = 0
    goals: list[str] = []
    seen_goals: set[str] = set()
    for message in older:
        role = message.get("role") or "user"
        text = (message.get("content") or "").replace("\n", " ").strip()
        if not text or role == "tool":
            continue
        body = _prefix_clip(text)
        line = f"- **{role}:** {body}"
        if condensed < 40:
            older_lines.append(line)
            condensed += 1
            continue
        if "GOAL:" not in text or "GOAL:" not in body or body in seen_goals:
            continue
        seen_goals.add(body)
        goals.append(line)
    if goals and older_lines:
        _replace_trailing_fillers(older_lines, goals)
    omitted = len(older) - condensed if condensed >= 40 else 0
    recent_rows: list[tuple[str, str]] = []
    for message in recent:
        role = message.get("role") or "user"
        if role == "tool":
            continue
        text = (message.get("content") or "").strip()
        if text:
            recent_rows.append((role, _prefix_clip(text, 400)))
    return {
        "empty": False,
        "older_count": len(older),
        "older_lines": older_lines,
        "omitted": omitted,
        "recent_count": len(recent),
        "recent": recent_rows,
    }


def _compact_from_jsonl(path: Path, keep_recent: int) -> Optional[dict[str, Any]]:
    """Older excerpts and the recent tail. The middle of a cold log is not kept.

    A later omitted row whose ``GOAL:`` text is not already contained in a
    kept line replaces one filler anywhere in the kept lines. The new goals
    are placed at the end. A kept line that contains ``GOAL:`` is not
    removed. The newest kept goal stays closest to the end. The omitted
    count stays `older_count - condensed`. A truncated line inside the first
    40 content lines returns None. A truncated line past that cap can still
    supply an omitted goal from the capped text. When that capped text has
    no ``GOAL:``, one more window of the same line can supply the goal
    sentence. That window overlaps the first by ``len(b"GOAL:") - 1`` bytes,
    so a marker split across the boundary is visible. The rest of that line
    is discarded. A goal that starts after the second window stays discarded.
    """
    scanned = _jsonl_scan(path)
    if scanned is None:
        return None
    dicts = scanned[1]
    keep = max(0, int(keep_recent))
    if keep <= 0 or dicts <= keep:
        return None
    tail = _tail_jsonl_messages(path, keep)
    if tail is None or len(tail) < keep:
        return None
    older_count = dicts - keep
    older_lines: list[str] = []
    seen = 0
    condensed = 0
    goals: list[str] = []
    seen_goals: set[str] = set()
    try:
        with path.open("rb") as handle:
            handle.readline(_PEEK_MAX)
            while seen < older_count:
                got = _read_capped_head(handle, _TAIL_LINE_MAX)
                if got is None:
                    break
                chunk, truncated = got
                if not chunk.strip():
                    if truncated:
                        _finish_truncated_line(handle, chunk, past_cap=False)
                    continue
                stripped = chunk.lstrip()
                if not stripped.startswith(b"{"):
                    if truncated:
                        _finish_truncated_line(handle, chunk, past_cap=False)
                    continue
                if truncated:
                    if condensed < 40:
                        _finish_truncated_line(handle, chunk, past_cap=False)
                        return None
                    seen += 1
                    role = _prefix_role(stripped) or "user"
                    if role == "tool":
                        _finish_truncated_line(handle, chunk, past_cap=False)
                        continue
                    body = _finish_truncated_line(handle, chunk, past_cap=True)
                    if "GOAL:" not in body or body in seen_goals:
                        continue
                    seen_goals.add(body)
                    goals.append(f"- **{role}:** {body}")
                    continue
                try:
                    message = json.loads(chunk)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if not isinstance(message, dict):
                    continue
                seen += 1
                role = message.get("role") or "user"
                text = (message.get("content") or "").replace("\n", " ").strip()
                if not text or role == "tool":
                    continue
                body = _prefix_clip(text)
                line = f"- **{role}:** {body}"
                if condensed < 40:
                    older_lines.append(line)
                    condensed += 1
                    continue
                if "GOAL:" not in text or "GOAL:" not in body or body in seen_goals:
                    continue
                seen_goals.add(body)
                goals.append(line)
    except OSError:
        return None
    if goals and older_lines:
        _replace_trailing_fillers(older_lines, goals)
    recent_rows: list[tuple[str, str]] = []
    for message in tail:
        role = message.get("role") or "user"
        if role == "tool":
            continue
        text = (message.get("content") or "").strip()
        if text:
            recent_rows.append((role, _prefix_clip(text, 400)))
    omitted = older_count - condensed if condensed >= 40 else 0
    return {
        "empty": False,
        "older_count": older_count,
        "older_lines": older_lines,
        "omitted": omitted,
        "recent_count": len(tail),
        "recent": recent_rows,
    }


def compact_sections(chat_id: str, keep_recent: int = 8) -> dict[str, Any]:
    """Excerpt for /compact. Only the condensed prefix and the recent tail are copied."""
    empty = {"empty": True, "older_count": 0, "older_lines": [], "omitted": 0, "recent_count": 0, "recent": []}
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return empty
    if not path.exists():
        return empty
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        raw = cached.get("messages") or []
        messages = raw if isinstance(raw, list) else []
        return _compact_from_messages(messages, keep_recent)
    if not _chats_encrypted():
        found = _compact_from_jsonl(path, keep_recent)
        if found is not None:
            return found
    data = _load(path)
    raw = data.get("messages") or []
    messages = raw if isinstance(raw, list) else []
    return _compact_from_messages(messages, keep_recent)


def _feedback_from_messages(
    messages: list,
    turn_cap: int,
    tool_cap: int,
) -> tuple[dict[str, Any], bool]:
    if not messages:
        return {
            "empty": True,
            "last_role": "",
            "last_content": "",
            "dialogue": [],
            "tools": [],
            "trigger_user": None,
            "bad_assistant": None,
        }, True
    last = messages[-1]
    dialogue: list[dict[str, str]] = []
    tools: list[dict[str, str]] = []
    bad_assistant: Optional[str] = None
    trigger_user: Optional[str] = None
    filled = False
    for message in reversed(messages[:-1]):
        role = message.get("role") or ""
        if role in ("user", "assistant"):
            content = message.get("content") or ""
            if bad_assistant is None and role == "assistant":
                bad_assistant = _clip_text(content, 12000)
            elif trigger_user is None and bad_assistant is not None and role == "user":
                trigger_user = _clip_text(content, 12000)
            if len(dialogue) < turn_cap:
                text = content.strip()
                if len(text) > 8000:
                    text = text[:7997] + "…"
                dialogue.append({"role": role, "content": text})
        elif role == "tool" and len(tools) < tool_cap:
            tools.append({"role": "tool", "content": (message.get("content") or "")[:2000]})
        if (
            len(dialogue) >= turn_cap
            and len(tools) >= tool_cap
            and bad_assistant is not None
            and trigger_user is not None
        ):
            filled = True
            break
    dialogue.reverse()
    tools.reverse()
    return {
        "empty": False,
        "last_role": last.get("role") or "",
        "last_content": _clip_text(last.get("content") or "", 400),
        "dialogue": dialogue,
        "tools": tools,
        "trigger_user": trigger_user,
        "bad_assistant": bad_assistant,
    }, filled


def feedback_window(chat_id: str, *, transcript_turns: int = 50, tool_tail: int = 5) -> dict[str, Any]:
    """The complaint, the dialogue before it, and the latest tool rows.

    A cached chat reuses the rows already in memory. A cold JSONL log reads
    the tail until those rows are filled. Older message bodies stay on disk.
    """
    turn_cap = max(1, int(transcript_turns))
    tool_cap = max(0, int(tool_tail))
    need = turn_cap + tool_cap + 8
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return _feedback_from_messages([], turn_cap, tool_cap)[0]
    if not path.exists():
        return _feedback_from_messages([], turn_cap, tool_cap)[0]
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        raw = cached.get("messages") or []
        messages = [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []
        return _feedback_from_messages(messages, turn_cap, tool_cap)[0]
    if not _chats_encrypted():
        tail = _tail_jsonl_messages(path, need)
        if tail is not None:
            scanned = _jsonl_scan(path) if len(tail) < need else None
            dicts = scanned[1] if scanned is not None else len(tail)
            if len(tail) >= need or dicts <= len(tail):
                window, filled = _feedback_from_messages(tail, turn_cap, tool_cap)
                if filled or dicts <= len(tail):
                    return window
    data = _load(path)
    raw = data.get("messages") or []
    messages = [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []
    return _feedback_from_messages(messages, turn_cap, tool_cap)[0]


def _stats_from_messages(messages: list) -> dict:
    from memory.tokens import estimate_tokens

    by_role: dict[str, int] = {}
    total = 0
    count = 0
    for message in messages:
        if not isinstance(message, dict):
            continue
        count += 1
        role = message.get("role") or "user"
        n = estimate_tokens(message.get("content") or "")
        by_role[role] = by_role.get(role, 0) + n
        total += n
    return {"ok": True, "messages": count, "tokens": total, "by_role": by_role}


def _stats_from_jsonl(path: Path) -> Optional[dict]:
    """Token totals for a cold JSONL log. Message text is not kept.

    A line too long to parse exactly returns None so the caller can load the file.
    """
    from memory.tokens import estimate_tokens

    if _jsonl_header(path) is None:
        return None
    by_role: dict[str, int] = {}
    total = 0
    count = 0
    try:
        with path.open("rb") as handle:
            handle.readline(_PEEK_MAX)
            while True:
                got = _read_capped_line(handle, _TAIL_LINE_MAX)
                if got is None:
                    break
                chunk, truncated = got
                if truncated:
                    return None
                if not chunk.strip():
                    continue
                if not chunk.lstrip().startswith(b"{"):
                    continue
                try:
                    message = json.loads(chunk)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if not isinstance(message, dict):
                    continue
                count += 1
                role = message.get("role") or "user"
                n = estimate_tokens(message.get("content") or "")
                by_role[role] = by_role.get(role, 0) + n
                total += n
    except OSError:
        return None
    return {"ok": True, "messages": count, "tokens": total, "by_role": by_role}


def chat_context_stats(chat_id: str) -> dict:
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return _stats_from_messages([])
    if not path.exists():
        return _stats_from_messages([])
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = None
    cached = _cache_get(str(path), modified)
    if cached is not None:
        raw = cached.get("messages") or []
        messages = raw if isinstance(raw, list) else []
        return _stats_from_messages(messages)
    if not _chats_encrypted():
        stats = _stats_from_jsonl(path)
        if stats is not None:
            return stats
    data = _load(path)
    raw = data.get("messages") or []
    messages = raw if isinstance(raw, list) else []
    return _stats_from_messages(messages)


def get_chat_meta(chat_id: str) -> dict:
    path = _chat_path(chat_id)
    with _LOCK:
        if not path.exists():
            return {"ok": False, "error": "unknown chat"}
        try:
            modified = path.stat().st_mtime_ns
        except OSError:
            modified = None
        cached = _cache_get(str(path), modified)
        if cached is not None:
            data = cached
            count = len(data.get("messages") or [])
        elif not _chats_encrypted():
            scanned = _jsonl_scan(path)
            if scanned is None:
                data = _load(path)
                count = len(data.get("messages") or [])
            else:
                data, count, _dialogue = scanned
        else:
            data = _load(path)
            count = len(data.get("messages") or [])
    branches = data.get("branches") or []
    plan = data.get("plan") or []
    return {
        "ok": True,
        "id": data.get("id") or chat_id,
        "title": _display_title(data.get("title")),
        "parent_id": data.get("parent_id") or "",
        "branch_label": data.get("branch_label") or "",
        "fork_from_index": data.get("fork_from_index"),
        "branches": list(branches) if isinstance(branches, list) else [],
        "message_count": count,
        "goal_condition": data.get("goal_condition") or "",
        "plan": [dict(item) if isinstance(item, dict) else item for item in plan] if isinstance(plan, list) else [],
    }


def set_chat_plan(chat_id: str, plan) -> dict:
    with _LOCK:
        path = _chat_path(chat_id)
        if not path.exists():
            return {"ok": False, "error": "unknown chat"}
        data = _load(path)
        clean = []
        for it in (plan or [])[:16]:
            if not isinstance(it, dict):
                continue
            clean.append(
                {
                    "id": str(it.get("id") or len(clean) + 1),
                    "status": str(it.get("status") or "pending")[:20],
                    "text": str(it.get("text") or "")[:300],
                }
            )
        data["plan"] = clean
        _save(path, data)
    return get_chat_meta(chat_id)


def set_chat_goal(chat_id: str, condition: str) -> dict:
    with _LOCK:
        path = _chat_path(chat_id)
        if not path.exists():
            return {"ok": False, "error": "unknown chat"}
        data = _load(path)
        data["goal_condition"] = (condition or "").strip()[:400]
        _save(path, data)
    return get_chat_meta(chat_id)


def fork_chat(parent_id: str, message_index: int, label: str = "") -> dict:
    """Copy messages through message_index into a new child chat."""
    global _current_path
    with _LOCK:
        parent_path = _chat_path(parent_id)
        if not parent_path.exists():
            return {"ok": False, "error": "unknown parent chat"}
        parent = _load(parent_path)
        msgs = list(parent.get("messages") or [])
        if not msgs:
            return {"ok": False, "error": "parent chat is empty"}
        idx = max(0, min(int(message_index), len(msgs) - 1))
        prefix = [dict(m) for m in msgs[: idx + 1]]
        root = chats_dir()
        child_id = _new_chat_id(root)
        child_path = root / f"{child_id}.{CHAT_EXT}"
        tag = (label or "").strip() or f"fork@{idx}"
        child = {
            "id": child_id,
            "title": f"{tag} · {parent.get('title') or 'chat'}"[:CHAT_TITLE_MAX_LEN],
            "messages": prefix,
            "agent_session_ids": [],
            "parent_id": parent_id,
            "fork_from_index": idx,
            "branch_label": tag,
            "branches": [],
        }
        branches = list(parent.get("branches") or [])
        branches.append(child_id)
        parent["branches"] = branches
        _save(parent_path, parent)
        _save(child_path, child)
        _current_path = child_path
        return {
            "ok": True,
            "id": child_id,
            "parent_id": parent_id,
            "fork_from_index": idx,
            "branch_label": tag,
            "title": child["title"],
        }


def list_branches(chat_id: str) -> list[dict]:
    meta = get_chat_meta(chat_id)
    if not meta.get("ok"):
        return []
    root_id = meta.get("parent_id") or chat_id
    try:
        root_meta = get_chat_meta(root_id)
    except Exception:
        root_meta = meta
    ids = [root_id] + list(root_meta.get("branches") or [])
    seen: set[str] = set()
    out: list[dict] = []
    for cid in ids:
        if cid in seen:
            continue
        seen.add(cid)
        try:
            info = get_chat_meta(cid)
        except Exception:
            continue
        if info.get("ok"):
            out.append(info)
    return out


def rewind_chat(
    chat_id: str,
    keep_count: Optional[int] = None,
    *,
    restore_prompt: bool = False,
) -> dict:
    """Drop trailing messages. keep_count=None removes the last assistant turn.

    With restore_prompt=True, drop from the last user message through the end and
    return that prompt so the composer can restore it as a draft.
    """
    with _LOCK:
        path = _chat_path(chat_id)
        if not path.exists():
            return {"ok": False, "error": "unknown chat"}
        data = _load(path)
        msgs = list(data.get("messages") or [])
        before = len(msgs)
        if not msgs:
            return {"ok": False, "error": "chat is empty"}
        prompt = ""
        if keep_count is not None:
            keep = max(0, min(int(keep_count), len(msgs)))
            msgs = msgs[:keep]
        elif restore_prompt:
            idx = next(
                (i for i in range(len(msgs) - 1, -1, -1) if (msgs[i] or {}).get("role") == "user"),
                None,
            )
            if idx is None:
                return {"ok": False, "error": "no user message to restore"}
            prompt = str((msgs[idx] or {}).get("content") or "")
            msgs = msgs[:idx]
        else:
            msgs = msgs[:-1]
        data["messages"] = msgs
        _save(path, data)
        out = {"ok": True, "kept": len(msgs), "dropped": before - len(msgs)}
        if restore_prompt:
            out["prompt"] = prompt
        return out


def undo_to_prompt(chat_id: str, index: Optional[int] = None, *, apply: bool = False) -> dict:
    """Restore files touched after a user message, drop that message and everything after it, and return the prompt to edit."""
    with _LOCK:
        path = _chat_path(chat_id)
        if not path.exists():
            return {"ok": False, "error": "unknown chat"}
        data = _load(path)
        msgs = list(data.get("messages") or [])
        if index is None:
            index = next((i for i in range(len(msgs) - 1, -1, -1) if (msgs[i] or {}).get("role") == "user"), None)
        if index is None or index < 0 or index >= len(msgs):
            return {"ok": False, "error": "no user message at that index"}
        chosen = msgs[index] or {}
        if chosen.get("role") != "user":
            return {"ok": False, "error": "that message is not a user prompt"}
        prompt = str(chosen.get("content") or "")
        since = float(chosen.get("ts") or 0)
        from agents.run_control import undo_files_since

        files = undo_files_since(since, apply=apply)
        if apply and not files.get("ok"):
            return files
        if apply:
            data["messages"] = msgs[:index]
            _save(path, data)
        return {
            "ok": True,
            "prompt": prompt,
            "index": index,
            "kept": index if apply else len(msgs),
            "files": files.get("files") or [],
            "restored": files.get("restored") or [],
            "skipped": files.get("skipped") or [],
            "applied": bool(apply),
        }


def merge_branch(source_id: str, target_id: str = "") -> dict:
    """Append post-fork messages from source onto the parent (or target)."""
    with _LOCK:
        source_path = _chat_path(source_id)
        if not source_path.exists():
            return {"ok": False, "error": "unknown source chat"}
        source = _load(source_path)
        dest_id = (target_id or source.get("parent_id") or "").strip()
        if not dest_id:
            return {"ok": False, "error": "source has no parent to merge into"}
        dest_path = _chat_path(dest_id)
        if not dest_path.exists():
            return {"ok": False, "error": "unknown target chat"}
        dest = _load(dest_path)
        fork_idx = int(source.get("fork_from_index") or 0)
        extra = list(source.get("messages") or [])[fork_idx + 1 :]
        blocks = [
            f"# Merged branch `{source.get('branch_label') or source_id}`",
            f"From chat `{source_id}` into `{dest_id}`.",
            "",
        ]
        copied = 0
        for m in extra:
            role = m.get("role") or "assistant"
            if role == "tool":
                continue
            text = (m.get("content") or "").strip()
            if not text:
                continue
            blocks.append(f"### {role}")
            blocks.append(text[:2500])
            blocks.append("")
            copied += 1
        if copied == 0:
            blocks.append("_No new messages after the fork point._")
        dest.setdefault("messages", []).append({"role": "assistant", "content": "\n".join(blocks).strip()})
        _save(dest_path, dest)
        return {
            "ok": True,
            "source_id": source_id,
            "target_id": dest_id,
            "merged": copied,
        }
