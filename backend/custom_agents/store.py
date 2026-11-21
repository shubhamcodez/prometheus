"""Persist custom agents under the app data directory."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import stat
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from config import data_root

# Re-entrant so a wake can hold this lock across get_agent and save_agent.
# Those two take the same lock. A profile edit waits, then applies on top.
_LOCK = threading.RLock()
_MEMORY_MAX = 8_000
_BRIEF_MAX = 8_000
_FIELD_MAX = {
    "name": 80,
    "title": 120,
    "description": 4_000,
    "brief": _BRIEF_MAX,
    "approval_boundary": 2_000,
    "memory": _MEMORY_MAX,
}
_SKILL_BODY_MAX = 16_000
_SKILL_COUNT_MAX = 20
_ROUTINE_MAX = 20
_ROUTINE_PROMPT_MAX = 4_000
_AGENT_FILE_MAX = 1_000_000
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")
_AGENT_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_CHAT_INDEX: dict[tuple[str, str], str] = {}

DEFAULT_TOOLS = ["coding", "finance"]


def _clip_field(key: str, value: str) -> str:
    text = value or ""
    if key == "brief":
        limit = _BRIEF_MAX
    elif key == "memory":
        limit = _MEMORY_MAX
    else:
        limit = _FIELD_MAX.get(key)
    if limit and len(text) > limit:
        return text[:limit]
    return text


def _brief_is_scoped(text: str) -> bool:
    """A create-time brief can skip the question loop when it already states the job."""
    raw = (text or "").strip()
    if len(raw) < 80:
        return False
    low = raw.lower()
    has_job = any(word in low for word in ("summarize", "draft", "check", "flag", "list", "run", "report", "sort"))
    has_boundary = any(word in low for word in ("never", "without asking", "approval", "ask before", "do not send", "don't send"))
    return has_job and has_boundary


def agents_root() -> Path:
    return data_root() / "custom_agents"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_AGENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def _agent_dir(agent_id: str) -> Path:
    text = str(agent_id or "")
    if _AGENT_ID_RE.fullmatch(text) is None:
        raise ValueError("invalid agent id")
    root = agents_root()
    dest = root / text
    if os.path.normcase(str(dest.resolve().parent)) != os.path.normcase(str(root.resolve())):
        raise ValueError("invalid agent id")
    return dest


def _agent_path(agent_id: str) -> Path:
    return _agent_dir(agent_id) / "agent.json"


def _read(agent_id: str) -> Optional[dict[str, Any]]:
    try:
        path = _agent_path(agent_id)
    except ValueError:
        return None
    key = os.path.normcase(str(path))
    try:
        st = path.stat()
    except OSError:
        _AGENT_CACHE.pop(key, None)
        return None
    stamp = (int(st.st_mtime_ns), int(st.st_size))
    hit = _AGENT_CACHE.get(key)
    if hit is not None and hit[0] == stamp[0] and hit[1] == stamp[1]:
        return copy.deepcopy(hit[2])
    if st.st_size > _AGENT_FILE_MAX:
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_AGENT_FILE_MAX)
            more = handle.read(1)
        if more:
            return None
        data = json.loads(text)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    _AGENT_CACHE.pop(key, None)
    _AGENT_CACHE[key] = (stamp[0], stamp[1], copy.deepcopy(data))
    while len(_AGENT_CACHE) > 32:
        _AGENT_CACHE.pop(next(iter(_AGENT_CACHE)))
    chat_id = str(data.get("chat_id") or "")
    if chat_id:
        _CHAT_INDEX[(os.path.normcase(str(agents_root())), chat_id)] = agent_id
    return copy.deepcopy(data)


def _replace_allowed(path: Path) -> bool:
    """A missing or empty profile can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return False
    if size == 0:
        return True
    if size > _AGENT_FILE_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_AGENT_FILE_MAX)
            more = handle.read(1)
        if more:
            return False
        data = json.loads(text)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(data, dict)


def _write(agent: dict[str, Any]) -> dict[str, Any]:
    agent["updated_at"] = _now()
    dest = _agent_dir(agent["id"])
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "knowledge").mkdir(exist_ok=True)
    path = dest / "agent.json"
    if not _replace_allowed(path):
        return agent
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(agent, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    try:
        st = path.stat()
        key = os.path.normcase(str(path))
        _AGENT_CACHE.pop(key, None)
        _AGENT_CACHE[key] = (int(st.st_mtime_ns), int(st.st_size), copy.deepcopy(agent))
        while len(_AGENT_CACHE) > 32:
            _AGENT_CACHE.pop(next(iter(_AGENT_CACHE)))
    except OSError:
        _AGENT_CACHE.pop(os.path.normcase(str(path)), None)
    chat_id = str(agent.get("chat_id") or "")
    if chat_id:
        _CHAT_INDEX[(os.path.normcase(str(agents_root())), chat_id)] = str(agent["id"])
    return agent


def list_agents(*, include_hidden: bool = True) -> list[dict[str, Any]]:
    with _LOCK:
        found: list[dict[str, Any]] = []
        root = agents_root()
        try:
            children = list(root.iterdir())
        except OSError:
            return []
        for child in children:
            if not child.is_dir():
                continue
            agent = _read(child.name)
            if not agent:
                continue
            if not include_hidden and agent.get("hidden"):
                continue
            found.append(agent)
        found.sort(key=lambda a: (not a.get("pinned"), (a.get("name") or "").lower()))
        return found


def get_agent(agent_id: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        return _read(agent_id)


def resolve_agent(custom_agent_id: Optional[str], chat_id: Optional[str]) -> Optional[dict[str, Any]]:
    with _LOCK:
        if custom_agent_id:
            found = _read(custom_agent_id)
            if found:
                return found
        if chat_id:
            root_key = os.path.normcase(str(agents_root()))
            cached_id = _CHAT_INDEX.get((root_key, str(chat_id)))
            if cached_id:
                found = _read(cached_id)
                if found and found.get("chat_id") == chat_id:
                    return found
            root = agents_root()
            try:
                children = list(root.iterdir())
            except OSError:
                return None
            for child in children:
                if not child.is_dir():
                    continue
                agent = _read(child.name)
                if agent and agent.get("chat_id") == chat_id:
                    return agent
        return None


def create_agent(
    *,
    name: str = "New Agent",
    brief: str = "",
    title: Optional[str] = None,
    description: Optional[str] = None,
    emoji: Optional[str] = None,
) -> dict[str, Any]:
    from memory.chat_log import create_new_chat, rename_chat

    label = _clip_field("name", (name or "").strip() or "New Agent")
    text = _clip_field("brief", (brief or "").strip())
    if text and label == "New Agent":
        first = text.splitlines()[0].strip()
        label = first[:48].rsplit(" ", 1)[0] if len(first) > 48 else first
        label = label or "New Agent"
    agent_id = uuid.uuid4().hex[:12]
    chat_id = create_new_chat()
    try:
        rename_chat(chat_id, label)
    except Exception:
        pass
    agent = {
        "id": agent_id,
        "name": label,
        "title": _clip_field("title", (title or "").strip()),
        "description": _clip_field("description", (description if description is not None else text).strip()),
        "brief": text,
        "emoji": (emoji or "").strip()[:8],
        "approval_boundary": "",
        "pinned": False,
        "hidden": False,
        "memory_enabled": True,
        "memory": "",
        "chat_id": chat_id,
        "scope_ready": _brief_is_scoped(text),
        "scope": {},
        "tools": list(DEFAULT_TOOLS),
        "skills": [],
        "knowledge": [],
        "routines": [],
        "created_at": _now(),
        "updated_at": _now(),
    }
    with _LOCK:
        return _write(agent)


def update_agent(agent_id: str, patch: dict[str, Any]) -> Optional[dict[str, Any]]:
    allowed = {
        "name",
        "title",
        "description",
        "brief",
        "emoji",
        "approval_boundary",
        "pinned",
        "hidden",
        "memory_enabled",
        "memory",
        "tools",
    }
    with _LOCK:
        agent = _read(agent_id)
        if not agent:
            return None
        for key, value in patch.items():
            if key not in allowed:
                continue
            if key == "emoji" and isinstance(value, str):
                agent[key] = value[:8]
            elif key == "tools" and isinstance(value, list):
                agent[key] = [str(item) for item in value if str(item).strip()]
            elif key in {"pinned", "hidden", "memory_enabled"}:
                agent[key] = bool(value)
            elif key == "memory" and isinstance(value, str):
                agent[key] = _clip_field("memory", value)
            elif isinstance(value, str) or value is None:
                agent[key] = _clip_field(key, value or "")
        if "name" in patch:
            try:
                from memory.chat_log import rename_chat

                rename_chat(agent.get("chat_id") or "", agent.get("name") or "Agent")
            except Exception:
                pass
        return _write(agent)


def duplicate_agent(agent_id: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        source = _read(agent_id)
        if not source:
            return None
        copy = json.loads(json.dumps(source))
    created = create_agent(
        name=f"{source.get('name') or 'Agent'} copy",
        brief=source.get("brief") or "",
        title=source.get("title") or "",
        description=source.get("description") or "",
        emoji=source.get("emoji") or "",
    )
    created.update(
        {
            "approval_boundary": copy.get("approval_boundary") or "",
            "pinned": False,
            "hidden": bool(copy.get("hidden")),
            "memory_enabled": bool(copy.get("memory_enabled", True)),
            "memory": copy.get("memory") or "",
            "tools": list(copy.get("tools") or DEFAULT_TOOLS),
            "skills": list(copy.get("skills") or []),
            "routines": [],
            "knowledge": [],
        }
    )
    src_know = _agent_dir(agent_id) / "knowledge"
    dest_know = _agent_dir(created["id"]) / "knowledge"
    if src_know.is_dir():
        dest_know.mkdir(parents=True, exist_ok=True)
        for item in src_know.iterdir():
            if not item.is_file():
                continue
            # A hard link is a file. os.lstat sees the extra name. Do not copy those bytes.
            try:
                link_info = os.lstat(item)
            except OSError:
                continue
            # A symlink is not a regular file. os.lstat reports S_ISLNK. Do not follow it.
            if stat.S_ISLNK(link_info.st_mode):
                continue
            if stat.S_ISREG(link_info.st_mode) and link_info.st_nlink > 1:
                continue
            shutil.copy2(item, dest_know / item.name)
        created["knowledge"] = list(copy.get("knowledge") or [])
    with _LOCK:
        return _write(created)


def delete_agent(agent_id: str) -> bool:
    with _LOCK:
        agent = _read(agent_id)
        if not agent:
            return False
        chat_id = agent.get("chat_id") or ""
        shutil.rmtree(_agent_dir(agent_id), ignore_errors=True)
        _AGENT_CACHE.pop(os.path.normcase(str(_agent_path(agent_id))), None)
        root_key = os.path.normcase(str(agents_root()))
        for index_key, indexed_id in list(_CHAT_INDEX.items()):
            if index_key[0] == root_key and indexed_id == agent_id:
                _CHAT_INDEX.pop(index_key, None)
    if chat_id:
        try:
            from memory.chat_log import delete_chat

            delete_chat(chat_id)
        except Exception:
            pass
    return True


def append_memory_note(agent_id: str, note: str) -> Optional[dict[str, Any]]:
    text = (note or "").strip()
    if not text:
        return get_agent(agent_id)
    with _LOCK:
        agent = _read(agent_id)
        if not agent or not agent.get("memory_enabled", True):
            return agent
        prior = (agent.get("memory") or "").rstrip()
        merged = f"{prior}\n- {text}".strip() if prior else f"- {text}"
        if len(merged) > _MEMORY_MAX:
            merged = merged[-_MEMORY_MAX:]
        agent["memory"] = merged
        return _write(agent)


def set_memory(agent_id: str, content: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        agent = _read(agent_id)
        if not agent:
            return None
        agent["memory"] = (content or "")[-_MEMORY_MAX:]
        return _write(agent)


def set_scope(agent_id: str, *, ready: bool, scope: dict[str, str]) -> Optional[dict[str, Any]]:
    with _LOCK:
        agent = _read(agent_id)
        if not agent:
            return None
        agent["scope_ready"] = bool(ready)
        agent["scope"] = {str(k): str(v) for k, v in (scope or {}).items()}
        return _write(agent)


def upsert_skill(agent_id: str, *, name: str, description: str, body: str, skill_id: Optional[str]) -> Optional[dict[str, Any]]:
    with _LOCK:
        agent = _read(agent_id)
        if not agent:
            return None
        skills = list(agent.get("skills") or [])
        found = None
        if skill_id:
            for skill in skills:
                if skill.get("id") == skill_id:
                    found = skill
                    break
        if found is None:
            if len(skills) >= _SKILL_COUNT_MAX:
                return agent
            found = {"id": uuid.uuid4().hex[:10]}
            skills.append(found)
        found["name"] = (name or "Skill").strip()[:80] or "Skill"
        found["description"] = (description or "")[:1024]
        found["body"] = (body or "")[:_SKILL_BODY_MAX]
        agent["skills"] = skills
        return _write(agent)


def delete_skill(agent_id: str, skill_id: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        agent = _read(agent_id)
        if not agent:
            return None
        agent["skills"] = [s for s in (agent.get("skills") or []) if s.get("id") != skill_id]
        return _write(agent)


def safe_filename(name: str) -> str:
    base = Path(name or "file").name
    cleaned = _SAFE_NAME.sub("_", base).strip(" .")
    return cleaned[:180] or "file"


_KNOWLEDGE_MAX = 8 * 1024 * 1024


def knowledge_dir(agent_id: str) -> Path:
    dest = _agent_dir(agent_id) / "knowledge"
    dest.mkdir(parents=True, exist_ok=True)
    return dest


def add_knowledge(agent_id: str, filename: str, data: bytes) -> Optional[dict[str, Any]]:
    name = safe_filename(filename)
    if len(data) > _KNOWLEDGE_MAX:
        raise ValueError("File exceeds 8 MB limit.")
    textish = _looks_like_text(name, data)
    with _LOCK:
        agent = _read(agent_id)
        if not agent:
            return None
        path = knowledge_dir(agent_id) / name
        # A hard link is a file. os.lstat sees the extra name before any write.
        try:
            link_info = os.lstat(path)
        except FileNotFoundError:
            link_info = None
        except OSError:
            return {
                "agent": agent,
                "error": "That file has another name outside this check.",
            }
        # A symlink is not a regular file. os.lstat reports S_ISLNK. Do not write through it.
        if link_info is not None and stat.S_ISLNK(link_info.st_mode):
            return {
                "agent": agent,
                "error": "That file has another name outside this check.",
            }
        if link_info is not None and stat.S_ISREG(link_info.st_mode) and link_info.st_nlink > 1:
            return {
                "agent": agent,
                "error": "That file has another name outside this check.",
            }
        path.write_bytes(data)
        files = [f for f in (agent.get("knowledge") or []) if f.get("name") != name]
        entry = {"name": name, "size": len(data), "indexed": textish}
        files.append(entry)
        agent["knowledge"] = files
        saved = _write(agent)
        return {"agent": saved, "added": entry, "files": files}


def delete_knowledge(agent_id: str, filename: str) -> Optional[dict[str, Any]]:
    name = safe_filename(filename)
    with _LOCK:
        agent = _read(agent_id)
        if not agent:
            return None
        path = knowledge_dir(agent_id) / name
        if path.is_file():
            path.unlink()
        agent["knowledge"] = [f for f in (agent.get("knowledge") or []) if f.get("name") != name]
        return _write(agent)


def read_knowledge_text(agent_id: str, filename: str, limit: int = 12000) -> str:
    path = knowledge_dir(agent_id) / safe_filename(filename)
    if not path.is_file():
        return ""
    # A hard link is a file. os.lstat sees the extra name before any open.
    try:
        link_info = os.lstat(path)
    except OSError:
        return ""
    # A symlink is not a regular file. os.lstat reports S_ISLNK. Do not open it.
    if stat.S_ISLNK(link_info.st_mode):
        return ""
    if stat.S_ISREG(link_info.st_mode) and link_info.st_nlink > 1:
        return ""
    try:
        with path.open("rb") as handle:
            raw = handle.read(max(1, int(limit)) * 4)
    except OSError:
        return ""
    if b"\x00" in raw[:512]:
        return ""
    return raw.decode("utf-8", errors="replace")[:limit]


def _looks_like_text(name: str, data: bytes) -> bool:
    if b"\x00" in data[:512]:
        return False
    suffix = Path(name).suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".zip", ".exe", ".dll"}:
        return False
    return True


def upsert_routine(agent_id: str, routine: dict[str, Any], routine_id: Optional[str] = None) -> Optional[dict[str, Any]]:
    from custom_agents.scheduler import schedule_next

    with _LOCK:
        agent = _read(agent_id)
        if not agent:
            return None
        routines = list(agent.get("routines") or [])
        found = None
        if routine_id:
            for item in routines:
                if item.get("id") == routine_id:
                    found = item
                    break
        if found is None:
            if len(routines) >= _ROUTINE_MAX:
                return agent
            found = {"id": uuid.uuid4().hex[:10], "runs": []}
            routines.append(found)
        schedule = routine.get("schedule") if isinstance(routine.get("schedule"), dict) else {}
        from custom_agents.routine_lifecycle import (
            RoutineEnable,
            RoutineKind,
            parse_routine_kind,
            set_routine_enable,
        )

        want_enabled = bool(routine.get("enabled", True))
        enabled = (
            set_routine_enable(found.get("enabled"), enabled=want_enabled) == RoutineEnable.ENABLED
        )
        kind = parse_routine_kind(schedule.get("kind"), default=RoutineKind.DAILY)
        found.update(
            {
                "name": ((routine.get("name") or "Routine").strip() or "Routine")[:80],
                "prompt": (routine.get("prompt") or "")[:_ROUTINE_PROMPT_MAX],
                "enabled": enabled,
                "skill_id": routine.get("skill_id") or "",
                "run_mode": routine.get("run_mode") or "isolated",
                "respect_quiet_hours": routine.get("respect_quiet_hours", True) is not False,
                "schedule": {
                    "kind": kind.value,
                    "time": schedule.get("time") or "08:00",
                    "timezone": schedule.get("timezone") or "local",
                    "weekdays": list(schedule.get("weekdays") or [0, 1, 2, 3, 4]),
                    "at": schedule.get("at") or "",
                    "interval_minutes": int(schedule.get("interval_minutes") or 60),
                },
            }
        )
        found["next_run_at"] = schedule_next(found)
        agent["routines"] = routines
        return _write(agent)


def delete_routine(agent_id: str, routine_id: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        agent = _read(agent_id)
        if not agent:
            return None
        agent["routines"] = [r for r in (agent.get("routines") or []) if r.get("id") != routine_id]
        return _write(agent)


def save_agent(agent: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        return _write(agent)


def mutate_agent(agent_id: str, mutator) -> Optional[dict[str, Any]]:
    """Read, change, and write one agent without another save landing in between.

    The mutator returns False when the loaded agent should stay on disk as it was.
    """
    with _LOCK:
        agent = get_agent(agent_id)
        if agent is None:
            return None
        if mutator(agent) is False:
            return agent
        return save_agent(agent)
