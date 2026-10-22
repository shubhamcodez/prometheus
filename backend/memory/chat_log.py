"""Chat log: file-based persistence, same JSON format as Rust (id, title, messages, agent_session_ids)."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Optional

from config import chats_dir

CHAT_EXT = "json"
CHAT_TITLE_MAX_LEN = 48
_CHAT_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
# Filenames that live (or used to live) in the chats directory but are not chats.
RESERVED_CHAT_STEMS = frozenset({"bookmarks", "tasks"})
# Slash-commands and help dumps should not become the permanent title.
_TITLE_SKIP_PREFIXES = ("/",)

_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()

# In-memory current chat path (per process)
_current_path: Optional[Path] = None
_CHATS_ROOT: Optional[Path] = None
_CHATS_ROOT_KEY: Optional[str] = None
_CHAT_DATA_CACHE: OrderedDict[str, tuple[int, dict]] = OrderedDict()
_CHAT_CACHE_MAX = 80
_LIST_CACHE: Optional[tuple[str, int, int, list]] = None
_JSONL_PATHS: set[str] = set()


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
    return (title or "").strip() in ("", "New chat")


def _title_from_messages(messages: list[dict]) -> str:
    for m in messages:
        if m.get("role") != "user":
            continue
        t = (m.get("content") or "").strip()
        if not t:
            continue
        first = t.splitlines()[0].strip()
        if any(first.startswith(p) for p in _TITLE_SKIP_PREFIXES):
            continue
        return first[:CHAT_TITLE_MAX_LEN] + ("…" if len(first) > CHAT_TITLE_MAX_LEN else "")
    return "New chat"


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
    if not data.get("title") and data.get("messages"):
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
        with path.open("r", encoding="utf-8") as fh:
            fh.readline()
            second = fh.readline()
    except OSError:
        return False
    return second.lstrip().startswith("{")


def _peek_header(path: Path) -> dict:
    """Title and branch fields. Does not parse message bodies and does not fill the full-text cache."""
    key = str(path)
    try:
        mt = path.stat().st_mtime_ns
    except OSError:
        mt = None
    cached = _cache_get(key, mt)
    if cached is not None:
        return cached
    try:
        with path.open("r", encoding="utf-8") as fh:
            first = fh.readline()
            second = fh.readline()
    except OSError:
        return _empty_chat(path)
    if not second.lstrip().startswith("{"):
        return _load(path)
    try:
        data = json.loads(first)
    except json.JSONDecodeError:
        return _load(path)
    if not isinstance(data, dict):
        return _load(path)
    data.pop("messages", None)
    data["messages"] = []
    return _normalize_chat(path, data)


def _encryption_flag_path():
    from config import data_root

    return data_root() / "chat-encryption.txt"


def set_chat_encryption(enabled: bool) -> dict:
    """Turn chat encryption on or off and rewrite the files already on disk."""
    flag = _encryption_flag_path()
    flag.parent.mkdir(parents=True, exist_ok=True)
    if enabled:
        os.environ["PROMETHEUS_ENCRYPT_CHATS"] = "1"
        flag.write_text("1\n", encoding="utf-8")
    else:
        os.environ.pop("PROMETHEUS_ENCRYPT_CHATS", None)
        flag.unlink(missing_ok=True)
    root = _chats_root()
    rewritten = 0
    if root.is_dir():
        for path in root.glob(f"*.{CHAT_EXT}"):
            if path.stem.lower() in RESERVED_CHAT_STEMS:
                continue
            data = _load(path)
            _save(path, data)
            rewritten += 1
    return {"ok": True, "enabled": enabled, "rewritten": rewritten}


def _chats_encrypted() -> bool:
    env = os.environ.get("PROMETHEUS_ENCRYPT_CHATS", "").strip().lower()
    if env in ("0", "false", "no", "off"):
        return False
    if env in ("1", "true", "yes", "on"):
        return True
    try:
        return _encryption_flag_path().read_text(encoding="utf-8").strip() == "1"
    except OSError:
        return False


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
    if not path.exists():
        return _empty_chat(path)
    key = str(path)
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


def _save(path: Path, data: dict) -> None:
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
        _JSONL_PATHS.discard(str(path))
    else:
        _JSONL_PATHS.add(str(path))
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


def append_chat_log(
    role: str,
    content: str,
    chat_id: Optional[str] = None,
    files: Optional[list[str]] = None,
) -> None:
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
        # `content` stays the last key so an append is a single JSONL line whose
        # bytes end at the message text (callers check that prefix property).
        message = {"role": role, "ts": time.time()}
        clean_files = _clean_file_names(files)
        if clean_files:
            message["files"] = clean_files
        message["content"] = (content or "").strip()
        title_before = data.get("title") or ""
        data.setdefault("messages", []).append(message)
        first_user = role == "user" and sum(1 for m in data["messages"] if m.get("role") == "user") == 1
        if first_user and _is_placeholder_title(title_before):
            generated = _title_from_messages(data["messages"])
            if generated and generated != title_before:
                data["title"] = generated
        path_key = str(path)
        # A placeholder title is a header change once the first user line names the chat,
        # so that write rewrites the file. Later turns append one JSONL line.
        if (
            not _chats_encrypted()
            and (data.get("title") or "") == title_before
            and not _is_placeholder_title(title_before)
            and (path_key in _JSONL_PATHS or (path.is_file() and _file_is_jsonl(path)))
        ):
            _JSONL_PATHS.add(path_key)
            _append_message_line(path, message, data)
        else:
            _save(path, data)


def list_chats() -> list[dict]:
    global _LIST_CACHE
    t0 = time.perf_counter()
    root = chats_dir()
    if not root.is_dir():
        return []
    entries = []
    cached = False
    with _LOCK:
        paths = [p for p in root.glob(f"*.{CHAT_EXT}")]
        stamp_n = len(paths)
        stamp_m = 0
        for p in paths:
            try:
                stamp_m = max(stamp_m, p.stat().st_mtime_ns)
            except OSError:
                continue
        root_key = str(root.resolve()) if root.exists() else str(root)
        if _LIST_CACHE and _LIST_CACHE[0] == root_key and _LIST_CACHE[1] == stamp_n and _LIST_CACHE[2] == stamp_m:
            cached = True
            entries = list(_LIST_CACHE[3])
        else:
            from parallel_work import map_concurrent

            loaded = map_concurrent(_chat_list_entry, paths)
            entries = [entry for entry in loaded if entry]
            entries.sort(key=lambda e: e["id"], reverse=True)
            _LIST_CACHE = (root_key, stamp_n, stamp_m, entries)
    # #region agent log
    try:
        from _perf_log import perf_log

        perf_log(
            "chat_log.py:list_chats",
            "list_chats",
            {"n": len(entries), "cache": cached, "ms": round((time.perf_counter() - t0) * 1000, 2)},
            "A",
        )
    except Exception:
        pass
    # #endregion
    return list(entries)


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
            "title": title or "New chat",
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
        if not (root / f"{chat_id}.{CHAT_EXT}").exists():
            return chat_id
    return uuid.uuid4().hex


def create_new_chat() -> str:
    """Create an empty chat file, set it as current, return its id."""
    global _current_path
    with _LOCK:
        root = chats_dir()
        root.mkdir(parents=True, exist_ok=True)
        chat_id = _new_chat_id(root)
        path = root / f"{chat_id}.{CHAT_EXT}"
        data = {"id": chat_id, "title": "New chat", "messages": [], "agent_session_ids": []}
        _save(path, data)
        _current_path = path
        return chat_id


def delete_chat(chat_id: str) -> bool:
    """Delete a chat by id. If it was the current chat, clear current. Returns True if deleted."""
    global _current_path
    with _LOCK:
        path = _chat_path(chat_id)
        if not path.exists():
            return False
        try:
            path.unlink()
        except OSError:
            return False
        _cache_drop(str(path))
        _invalidate_list_cache()
        if _current_path is not None:
            try:
                if _current_path.resolve() == path.resolve():
                    _current_path = None
            except OSError:
                _current_path = None
        return True


def chat_exists(chat_id: str) -> bool:
    try:
        return _chat_path(chat_id).exists()
    except InvalidChatId:
        return False


def clear_current_chat() -> None:
    """Clear current chat (e.g. after storage path change)."""
    global _current_path
    with _LOCK:
        _current_path = None


def read_chat_log(chat_id: str) -> list[dict]:
    path = _chat_path(chat_id)
    if not path.exists():
        return []
    data = _load(path)
    messages = data.get("messages") or []
    out = []
    for m in messages:
        row = {"role": m.get("role", "user"), "content": m.get("content", "")}
        if m.get("ts") is not None:
            row["ts"] = m.get("ts")
        names = _clean_file_names(m.get("files"))
        if names:
            row["files"] = names
        out.append(row)
    return out


def get_summary_checkpoint(chat_id: str) -> Optional[dict]:
    """Durable extractive summary of a prefix of this chat. Raw turns stay in the file."""
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return None
    if not path.exists():
        return None
    data = _load(path)
    raw = data.get("summary_checkpoint")
    if not isinstance(raw, dict) or not str(raw.get("text") or "").strip():
        return None
    return {
        "through_count": int(raw.get("through_count") or 0),
        "text": str(raw.get("text") or ""),
        "updated_at": raw.get("updated_at"),
    }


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


def prompt_history(chat_id: str, limit: int) -> tuple[list[dict], Optional[dict], int]:
    """Tail of the log for the model, plus the checkpoint and how many dialogue turns were sliced off."""
    try:
        path = _chat_path(chat_id)
    except InvalidChatId:
        return [], None, 0
    if not path.exists():
        return [], None, 0
    data = _load(path)
    messages = []
    for m in data.get("messages") or []:
        if not isinstance(m, dict):
            continue
        row = {"role": m.get("role", "user"), "content": m.get("content", "")}
        if m.get("ts") is not None:
            row["ts"] = m.get("ts")
        messages.append(row)
    raw = data.get("summary_checkpoint")
    checkpoint = None
    if isinstance(raw, dict) and str(raw.get("text") or "").strip():
        checkpoint = {
            "through_count": int(raw.get("through_count") or 0),
            "text": str(raw.get("text") or ""),
            "updated_at": raw.get("updated_at"),
        }
    cap = int(limit or 0)
    if cap > 0 and len(messages) > cap:
        omitted = messages[:-cap]
        offset = sum(1 for m in omitted if (m.get("role") or "") in ("user", "assistant"))
        return messages[-cap:], checkpoint, offset
    return messages, checkpoint, 0


def rename_chat(chat_id: str, title: str = "") -> dict:
    """Set a session title (Claude Code /rename). Empty title auto-generates from history."""
    with _LOCK:
        path = _chat_path(chat_id)
        if not path.exists():
            return {"ok": False, "error": "unknown chat"}
        data = _load(path)
        raw = (title or "").strip()
        if raw:
            data["title"] = raw[:CHAT_TITLE_MAX_LEN]
        else:
            data["title"] = _title_from_messages(data.get("messages") or [])
        _save(path, data)
        return {"ok": True, "id": chat_id, "title": data.get("title") or "New chat"}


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


def last_assistant_text(chat_id: str, nth: int = 1) -> dict:
    """nth=1 is the latest assistant reply."""
    msgs = read_chat_log(chat_id)
    assistants = [m.get("content") or "" for m in msgs if m.get("role") == "assistant"]
    if not assistants:
        return {"ok": False, "error": "no assistant replies"}
    idx = max(1, int(nth or 1))
    if idx > len(assistants):
        return {"ok": False, "error": f"only {len(assistants)} assistant replies"}
    return {"ok": True, "text": assistants[-idx], "nth": idx, "total": len(assistants)}


def chat_context_stats(chat_id: str) -> dict:
    from memory.tokens import estimate_tokens

    msgs = read_chat_log(chat_id)
    by_role: dict[str, int] = {}
    total = 0
    for m in msgs:
        role = m.get("role") or "user"
        n = estimate_tokens(m.get("content") or "")
        by_role[role] = by_role.get(role, 0) + n
        total += n
    return {
        "ok": True,
        "messages": len(msgs),
        "tokens": total,
        "by_role": by_role,
    }


def get_chat_meta(chat_id: str) -> dict:
    path = _chat_path(chat_id)
    with _LOCK:
        if not path.exists():
            return {"ok": False, "error": "unknown chat"}
        data = _load(path)
    return {
        "ok": True,
        "id": data.get("id") or chat_id,
        "title": data.get("title") or "New chat",
        "parent_id": data.get("parent_id") or "",
        "branch_label": data.get("branch_label") or "",
        "fork_from_index": data.get("fork_from_index"),
        "branches": list(data.get("branches") or []),
        "message_count": len(data.get("messages") or []),
        "goal_condition": data.get("goal_condition") or "",
        "plan": list(data.get("plan") or []),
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


def rewind_chat(chat_id: str, keep_count: Optional[int] = None) -> dict:
    """Drop trailing messages. keep_count=None removes the last assistant turn (or last pair)."""
    with _LOCK:
        path = _chat_path(chat_id)
        if not path.exists():
            return {"ok": False, "error": "unknown chat"}
        data = _load(path)
        msgs = list(data.get("messages") or [])
        before = len(msgs)
        if not msgs:
            return {"ok": False, "error": "chat is empty"}
        if keep_count is not None:
            keep = max(0, min(int(keep_count), len(msgs)))
            msgs = msgs[:keep]
        else:
            msgs = msgs[:-1]
        data["messages"] = msgs
        _save(path, data)
        return {"ok": True, "kept": len(msgs), "dropped": before - len(msgs)}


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
