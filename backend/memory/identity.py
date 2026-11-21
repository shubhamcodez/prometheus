"""Always-loaded identity files: SOUL.md, USER.md, MEMORY.md.

Default product path: markdown under ``identity/``.

Opt-in SQLite dual-write via ``PROMETHEUS_PROMPTS_SQLITE`` / ``prompts_sqlite``
(Wave69; default **off**) mirrors ``write_identity`` into MigrationStore
``legacy_prompts``. Opt-in markdown-off via ``PROMETHEUS_PROMPTS_MD_OFF`` /
``prompts_md_off`` (Wave70; default **off**; fail-closed without sqlite)
skips the markdown files and seeds from SQLite. Does **not** claim S1 Go,
flip product defaults, or delete existing markdown.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional

from config import data_root

_CACHE: Optional[dict[str, str]] = None
_CACHE_KEY: Optional[tuple] = None
_FORMAT_CACHE: Optional[tuple] = None
_IDENTITY_FILE_MAX = 256_000
_SQLITE_CACHE_KEY = ("__prompts_sqlite__", 0, 0)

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


def _prompts_sqlite_enabled() -> bool:
    try:
        from config import prompts_sqlite_enabled

        return bool(prompts_sqlite_enabled())
    except Exception:
        return False


def _prompts_md_off_active() -> bool:
    try:
        from config import prompts_md_off_enabled

        return bool(prompts_md_off_enabled())
    except Exception:
        return False


def _mirror_prompt_to_sqlite(*, kind: str, filename: str, body: str) -> None:
    if not _prompts_sqlite_enabled():
        return
    try:
        from runtime.store_migration import mirror_product_prompt

        # Store relative path matching migration_004 inventory (identity/…).
        rel = f"identity/{filename}"
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        mirror_product_prompt(kind=kind, path=rel, body=body, sha256=digest)
    except Exception:
        return


def _load_from_sqlite() -> dict[str, str]:
    """Seed identity prompts from legacy_prompts (Wave70 markdown-off)."""
    defaults = {
        "soul": _DEFAULT_SOUL,
        "user": _DEFAULT_USER,
        "memory": _DEFAULT_MEMORY,
    }
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        rows = store.list_product_prompts(limit=16)
    except Exception:
        return dict(defaults)
    by_kind: dict[str, str] = {}
    for row in rows:
        kind = str(row.get("kind") or "").strip()
        body = row.get("body")
        if kind in defaults and isinstance(body, str):
            by_kind[kind] = body
    out = dict(defaults)
    out.update(by_kind)
    return out


def clear_identity_for_tests() -> None:
    """Drop in-process identity caches (Wave69/70 dual-write / md-off oracles)."""
    global _CACHE, _CACHE_KEY, _FORMAT_CACHE
    _CACHE = None
    _CACHE_KEY = None
    _FORMAT_CACHE = None
    try:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


def read_identity() -> dict[str, str]:
    global _CACHE, _CACHE_KEY
    # Wave70: when markdown-off is armed, SQLite is product-authoritative.
    if _prompts_md_off_active():
        if _CACHE is not None and _CACHE_KEY == _SQLITE_CACHE_KEY:
            return dict(_CACHE)
        loaded = _load_from_sqlite()
        _CACHE = loaded
        _CACHE_KEY = _SQLITE_CACHE_KEY
        return dict(loaded)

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
    md_off = _prompts_md_off_active()
    writes: list[tuple[str, str, str]] = []
    if soul is not None:
        writes.append(("soul", "SOUL.md", soul))
    if user is not None:
        writes.append(("user", "USER.md", user))
    if memory is not None:
        writes.append(("memory", "MEMORY.md", memory))

    if md_off:
        # Wave70: skip identity/*.md; SQLite remains the durable write.
        for kind, filename, body in writes:
            _mirror_prompt_to_sqlite(kind=kind, filename=filename, body=body)
        base = _load_from_sqlite()
        if soul is not None:
            base["soul"] = soul
        if user is not None:
            base["user"] = user
        if memory is not None:
            base["memory"] = memory
        _CACHE = base
        _CACHE_KEY = _SQLITE_CACHE_KEY
        _FORMAT_CACHE = None
        return dict(base)

    for kind, filename, body in writes:
        path = _ensure(filename, {
            "SOUL.md": _DEFAULT_SOUL,
            "USER.md": _DEFAULT_USER,
            "MEMORY.md": _DEFAULT_MEMORY,
        }[filename])
        if not _identity_too_big(path):
            path.write_text(body, encoding="utf-8")
            _mirror_prompt_to_sqlite(kind=kind, filename=filename, body=body)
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
    limit = int(max_chars)

    if _prompts_md_off_active():
        key = (_SQLITE_CACHE_KEY, limit)
        if _FORMAT_CACHE is not None and _FORMAT_CACHE[0] == key[0] and _FORMAT_CACHE[1] == limit:
            return _FORMAT_CACHE[2]
        data = read_identity()
        parts = []
        soul = (data.get("soul") or "").strip()
        user = (data.get("user") or "").strip()
        mem = (data.get("memory") or "").strip()
        if soul:
            parts.append(soul)
        if user:
            parts.append(user)
        if mem and mem != _DEFAULT_MEMORY.strip():
            parts.append(mem)
        text = "\n\n".join(parts).strip()
        if len(text) > limit:
            text = text[: limit - 1] + "…"
        _FORMAT_CACHE = (_SQLITE_CACHE_KEY, limit, text)
        return text

    key = _mtime_key()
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
