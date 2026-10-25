"""Read/write `user_profile.json` (long-lived user facts for prompts / memory)."""
from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

from config import data_root

_LEGACY_PROFILE_PATH = Path(__file__).resolve().parent / "user_profile.json"
_LOCK = threading.Lock()
_PROFILE_FILE_MAX = 256_000
_PROFILE_CACHE: dict | None = None
_PROFILE_STAMP: tuple[str, int, int] | None = None
_FORMAT_CACHE: tuple[tuple, str] | None = None
_EMPTY_PROFILE: dict | None = None


def _profile_path(*, create: bool = False) -> Path:
    dest = data_root() / "memory" / "user_profile.json"
    if dest.is_file():
        return dest
    if _LEGACY_PROFILE_PATH.is_file():
        if create:
            try:
                if _LEGACY_PROFILE_PATH.stat().st_size > _PROFILE_FILE_MAX:
                    return _LEGACY_PROFILE_PATH
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(_LEGACY_PROFILE_PATH.read_bytes())
                return dest
            except OSError:
                return _LEGACY_PROFILE_PATH
        return _LEGACY_PROFILE_PATH
    if create:
        dest.parent.mkdir(parents=True, exist_ok=True)
    return dest


def _empty_profile() -> dict:
    global _EMPTY_PROFILE
    if _EMPTY_PROFILE is None:
        _EMPTY_PROFILE = deep_merge_defaults(None)
    return _EMPTY_PROFILE

_DEFAULT: dict = {
    "identity": {"name": None, "pronouns": None, "languages": None},
    "demographics": {"age_range": None, "gender": None, "timezone": None, "location": None},
    "personality": {
        "communication": None,
        "learning_style": None,
        "risk_tolerance": None,
    },
    "preferences": {
        "tools_stack": None,
        "editor_environment": None,
        "code_style": None,
        "docs_comments": None,
    },
    "goals": {"current_projects": None, "standing_goals": None},
    "boundaries": {"topics_avoid": None, "accessibility_needs": None},
    "appendix_notes": [],
    "extra": {},
}


def deep_merge_defaults(data: dict | None) -> dict:
    """Return a full profile dict; missing keys filled from defaults."""
    out = copy.deepcopy(_DEFAULT)
    if not data or not isinstance(data, dict):
        return out
    for k, v in data.items():
        if k not in out:
            extra = out.setdefault("extra", {})
            extra[k] = v
            continue
        if k == "appendix_notes" and isinstance(v, list):
            out[k] = [str(x) for x in v if x is not None and str(x).strip()]
            continue
        if k == "extra" and isinstance(v, dict):
            out["extra"] = {str(sk): sv for sk, sv in v.items()}
            continue
        if isinstance(v, dict) and isinstance(out[k], dict):
            for sk, sv in v.items():
                if sk in out[k]:
                    out[k][sk] = sv
    return out


def _read_profile_shared() -> dict:
    """Cached profile object. Callers must not mutate it."""
    global _PROFILE_CACHE, _PROFILE_STAMP
    path = _profile_path()
    if not path.is_file():
        stamp = (str(path), 0, 0)
        if _PROFILE_CACHE is not None and _PROFILE_STAMP == stamp:
            return _PROFILE_CACHE
        _PROFILE_CACHE = _empty_profile()
        _PROFILE_STAMP = stamp
        return _PROFILE_CACHE
    too_big = False
    try:
        st = path.stat()
        stamp = (str(path), int(st.st_mtime_ns), int(st.st_size))
        too_big = st.st_size > _PROFILE_FILE_MAX
    except OSError:
        stamp = (str(path), 0, 0)
    if _PROFILE_CACHE is not None and stamp == _PROFILE_STAMP:
        return _PROFILE_CACHE
    if too_big:
        _PROFILE_CACHE = _empty_profile()
        _PROFILE_STAMP = stamp
        return _PROFILE_CACHE
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_PROFILE_FILE_MAX)
            more = handle.read(1)
        if more:
            _PROFILE_CACHE = _empty_profile()
            _PROFILE_STAMP = stamp
            return _PROFILE_CACHE
        raw = json.loads(text)
    except (json.JSONDecodeError, OSError):
        return _empty_profile()
    if not isinstance(raw, dict):
        return _empty_profile()
    merged = deep_merge_defaults(raw)
    _PROFILE_CACHE = merged
    _PROFILE_STAMP = stamp
    return merged


def read_user_profile() -> dict:
    return copy.deepcopy(_read_profile_shared())


def _replace_allowed(path: Path) -> bool:
    """Missing or empty may be created. Unreadable or wrong-shaped bytes stay."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return False
    if size == 0:
        return True
    if size > _PROFILE_FILE_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_PROFILE_FILE_MAX)
            more = handle.read(1)
        if more:
            return False
        loaded = json.loads(text)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(loaded, dict)


def write_user_profile(data: dict) -> None:
    global _PROFILE_CACHE, _PROFILE_STAMP, _FORMAT_CACHE
    path = _profile_path(create=True)
    if not _replace_allowed(path):
        return
    merged = deep_merge_defaults(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.json")
    with _LOCK:
        tmp.write_text(
            json.dumps(merged, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp.replace(path)
        _PROFILE_CACHE = merged
        _FORMAT_CACHE = None
        try:
            st = path.stat()
            _PROFILE_STAMP = (str(path), int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            _PROFILE_STAMP = None


def format_user_profile_for_prompt(max_chars: int = 1200) -> str:
    """Stable, compact profile block for the system prefix."""
    global _FORMAT_CACHE
    data = _read_profile_shared()
    key = (_PROFILE_STAMP, int(max_chars))
    if _FORMAT_CACHE is not None and _FORMAT_CACHE[0] == key:
        return _FORMAT_CACHE[1]
    lines: list[str] = []
    for section in ("identity", "demographics", "personality", "preferences", "goals", "boundaries"):
        block = data.get(section) or {}
        if not isinstance(block, dict):
            continue
        filled = [f"{k}={v}" for k, v in block.items() if v not in (None, "", [], {})]
        if filled:
            lines.append(f"{section}: " + "; ".join(filled))
    notes = data.get("appendix_notes") or []
    if isinstance(notes, list) and notes:
        lines.append("notes: " + "; ".join(str(n)[:80] for n in notes[:6]))
    extra = data.get("extra")
    if isinstance(extra, dict) and extra:
        lines.append("extra: " + "; ".join(f"{k}={v}" for k, v in list(extra.items())[:6] if v))
    text = "\n".join(lines).strip()
    if text:
        if len(text) > max_chars:
            text = text[: max_chars - 1] + "…"
        text = "USER PROFILE:\n" + text
    _FORMAT_CACHE = (key, text)
    return text
