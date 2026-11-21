"""Name, email, and the other personal fields. Passwords are not stored here."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

_FILE_MAX = 32_000
_FIELDS = {
    "name": 80,
    "email": 120,
    "phone": 40,
    "timezone": 80,
    "about": 500,
}


def _path() -> Path:
    from config import data_root

    return data_root() / "personal" / "profile.json"


def _empty() -> dict[str, str]:
    return {key: "" for key in _FIELDS}


def _clean(fields: dict[str, Any]) -> dict[str, str]:
    out = _empty()
    for key, limit in _FIELDS.items():
        text = str(fields.get(key) or "")
        text = text.replace("\r", " ").replace("\n", " ")
        text = re.sub(r"\s+", " ", text).strip()
        out[key] = text[:limit]
    email = out["email"]
    if email and ("@" not in email or " " in email or len(email) < 3):
        raise ValueError("That email does not look right.")
    return out


def read_profile() -> dict[str, str]:
    path = _path()
    if not path.is_file():
        return _empty()
    try:
        if path.stat().st_size > _FILE_MAX:
            return _empty()
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_FILE_MAX)
            if handle.read(1):
                return _empty()
        raw = json.loads(text)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return _empty()
    if not isinstance(raw, dict):
        return _empty()
    try:
        return _clean(raw)
    except ValueError:
        cleaned = _empty()
        cleaned["name"] = str(raw.get("name") or "")[: _FIELDS["name"]]
        return cleaned


def write_profile(fields: dict[str, Any]) -> dict[str, str]:
    cleaned = _clean(fields)
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    text = json.dumps(cleaned, ensure_ascii=False) + "\n"
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)
    return cleaned
