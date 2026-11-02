"""Encrypted-at-rest LLM API keys (same box as OAuth). Env vars still win."""
from __future__ import annotations

import json
import os
from pathlib import Path
from threading import Lock
from typing import Any

_LOCK = Lock()
_KEY_CACHE: tuple[int, int, dict[str, Any]] | None = None
_KEY_FILE_MAX = 64_000


def _path() -> Path:
    try:
        from config import data_root

        return data_root() / "secrets" / "llm-keys.json"
    except Exception:
        return Path(__file__).resolve().parents[2] / "user_data" / "secrets" / "llm-keys.json"


def _load() -> dict[str, Any]:
    global _KEY_CACHE
    p = _path()
    try:
        st = p.stat()
    except OSError:
        _KEY_CACHE = None
        return {}
    stamp = (int(st.st_mtime_ns), int(st.st_size))
    if _KEY_CACHE is not None and _KEY_CACHE[0] == stamp[0] and _KEY_CACHE[1] == stamp[1]:
        return dict(_KEY_CACHE[2])
    if st.st_size > _KEY_FILE_MAX:
        _KEY_CACHE = (stamp[0], stamp[1], {})
        return {}
    try:
        with p.open("r", encoding="utf-8") as handle:
            text = handle.read(_KEY_FILE_MAX)
            more = handle.read(1)
        if more:
            _KEY_CACHE = (stamp[0], stamp[1], {})
            return {}
        raw = json.loads(text)
    except Exception:
        _KEY_CACHE = None
        return {}
    if not isinstance(raw, dict):
        _KEY_CACHE = None
        return {}
    if "blob" in raw:
        from auth.secret_box import open_json

        opened = open_json(raw)
        data = opened if isinstance(opened, dict) else {}
    else:
        data = raw
    _KEY_CACHE = (stamp[0], stamp[1], data)
    return dict(data)


def _replace_allowed(path: Path) -> bool:
    """A missing or empty file can be created. Unreadable key bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return True
    if size == 0:
        return True
    if size > _KEY_FILE_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_KEY_FILE_MAX)
            if handle.read(1):
                return False
        raw = json.loads(text)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    if not isinstance(raw, dict):
        return False
    if "blob" not in raw:
        return True
    try:
        from auth.secret_box import open_json

        opened = open_json(raw)
    except Exception:
        return False
    return isinstance(opened, dict)


def _cache_matches(path: Path) -> bool:
    if _KEY_CACHE is None:
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    return _KEY_CACHE[0] == int(st.st_mtime_ns) and _KEY_CACHE[1] == int(st.st_size)


def _save(data: dict[str, Any], *, checked: bool = False) -> bool:
    global _KEY_CACHE
    from auth.secret_box import seal_json

    p = _path()
    if not checked and not _replace_allowed(p):
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = seal_json(data)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    _KEY_CACHE = None
    return True


def get_key(name: str) -> str:
    with _LOCK:
        data = _load()
    return str((data or {}).get(name) or "").strip()


def set_keys(
    *,
    openai: str | None = None,
    xai: str | None = None,
    anthropic: str | None = None,
    deepseek: str | None = None,
    glm: str | None = None,
    kimi: str | None = None,
) -> bool:
    """Store keys. False leaves the file untouched when it cannot be read."""
    updates = {
        "OPENAI_API_KEY": openai,
        "XAI_API_KEY": xai,
        "ANTHROPIC_API_KEY": anthropic,
        "DEEPSEEK_API_KEY": deepseek,
        "ZAI_API_KEY": glm,
        "MOONSHOT_API_KEY": kimi,
    }
    with _LOCK:
        data = _load()
        path = _path()
        writable = (bool(data) and _cache_matches(path)) or _replace_allowed(path)
        if not writable:
            return False
        for name, value in updates.items():
            if value is None:
                continue
            if value.strip():
                data[name] = value.strip()
            else:
                data.pop(name, None)
        if xai is not None:
            data.pop("xAI_API_KEY", None)
        return _save(data, checked=True)
