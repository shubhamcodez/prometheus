"""Always-loaded identity files: SOUL.md, USER.md, MEMORY.md."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from config import data_root

_CACHE: Optional[dict[str, str]] = None
_CACHE_KEY: Optional[tuple] = None
_FORMAT_CACHE: Optional[tuple] = None
_IDENTITY_FILE_MAX = 256_000

_DEFAULT_SOUL = """# SOUL

Prometheus is a local assistant. Be direct, precise, and useful.

- Prefer doing the work over describing it — unless Plan or Draft mode is on.
- Desktop mouse/keyboard follow Settings → Screen control (on or off). Do not override that toggle.
- Write facts down (MEMORY.md / facts) instead of relying on chat history.
- Do not send, delete, publish, or run destructive commands without a confirmed gate.
- When unsure, say so and name the missing source.
"""

_DEFAULT_USER = """# USER

Fill this in (Settings → Identity, or `/introduce`).

- Name:
- Timezone:
- How they like replies:
- Current projects:
"""

_DEFAULT_MEMORY = """# MEMORY

Curated long-term notes. Facts that must stay exact also live in the fact store.

## Preferences

## Decisions

## Standing goals
"""


def identity_dir() -> Path:
    d = data_root() / "identity"
    if not d.is_dir():
        d.mkdir(parents=True, exist_ok=True)
    return d


def _ensure(name: str, default: str) -> Path:
    path = identity_dir() / name
    if not path.exists():
        path.write_text(default, encoding="utf-8")
    return path


def _mtime_key() -> tuple[tuple[int, int], tuple[int, int], tuple[int, int]]:
    d = identity_dir()
    keys: list[tuple[int, int]] = []
    for name in ("SOUL.md", "USER.md", "MEMORY.md"):
        p = d / name
        try:
            st = p.stat()
            keys.append((int(st.st_mtime_ns), int(st.st_size)))
        except OSError:
            keys.append((0, 0))
    return (keys[0], keys[1], keys[2])


def _identity_too_big(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > _IDENTITY_FILE_MAX
    except OSError:
        return True


def _read_identity_text(path: Path) -> str:
    if _identity_too_big(path):
        return ""
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_IDENTITY_FILE_MAX)
            if handle.read(1):
                return ""
        return text
    except OSError:
        return ""


def read_identity() -> dict[str, str]:
    global _CACHE, _CACHE_KEY
    key = _mtime_key()
    if _CACHE is not None and _CACHE_KEY == key:
        return dict(_CACHE)
    soul = _read_identity_text(_ensure("SOUL.md", _DEFAULT_SOUL))
    user = _read_identity_text(_ensure("USER.md", _DEFAULT_USER))
    memory = _read_identity_text(_ensure("MEMORY.md", _DEFAULT_MEMORY))
    _CACHE = {"soul": soul, "user": user, "memory": memory}
    _CACHE_KEY = _mtime_key()
    return dict(_CACHE)


def write_identity(*, soul: str | None = None, user: str | None = None, memory: str | None = None) -> dict[str, str]:
    global _CACHE, _CACHE_KEY, _FORMAT_CACHE
    if soul is not None:
        path = _ensure("SOUL.md", _DEFAULT_SOUL)
        if not _identity_too_big(path):
            path.write_text(soul, encoding="utf-8")
    if user is not None:
        path = _ensure("USER.md", _DEFAULT_USER)
        if not _identity_too_big(path):
            path.write_text(user, encoding="utf-8")
    if memory is not None:
        path = _ensure("MEMORY.md", _DEFAULT_MEMORY)
        if not _identity_too_big(path):
            path.write_text(memory, encoding="utf-8")
    _CACHE = None
    _CACHE_KEY = None
    _FORMAT_CACHE = None
    return read_identity()


def _read_capped(path: Path, limit: int) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return handle.read(max(1, int(limit)))
    except OSError:
        return ""


def format_identity_for_prompt(max_chars: int = 8000) -> str:
    global _FORMAT_CACHE
    key = _mtime_key()
    limit = int(max_chars)
    if _FORMAT_CACHE is not None and _FORMAT_CACHE[0] == key and _FORMAT_CACHE[1] == limit:
        return _FORMAT_CACHE[2]
    folder = identity_dir()
    _ensure("SOUL.md", _DEFAULT_SOUL)
    _ensure("USER.md", _DEFAULT_USER)
    _ensure("MEMORY.md", _DEFAULT_MEMORY)

    def _piece(name: str) -> str:
        path = folder / name
        if _identity_too_big(path):
            return ""
        return _read_capped(path, limit).strip()

    parts = []
    soul = _piece("SOUL.md")
    user = _piece("USER.md")
    mem = _piece("MEMORY.md")
    if soul:
        parts.append(soul)
    if user:
        parts.append(user)
    if mem and mem != _DEFAULT_MEMORY.strip():
        parts.append(mem)
    text = "\n\n".join(parts).strip()
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    _FORMAT_CACHE = (key, limit, text)
    return text
