"""Saved logins. The password is sealed on disk and left out of every public row."""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from personal.channels import get_channel

_LOCK = threading.Lock()
_ID = re.compile(r"^acc_[a-f0-9]{32}$")
_COMMUNITY = re.compile(r"^[A-Za-z0-9_]{2,50}$")
_FILE_MAX = 256_000
_MAX_ACCOUNTS = 40


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _path() -> Path:
    from config import data_root

    return data_root() / "secrets" / "personal-logins.json"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)


def _load() -> dict[str, Any]:
    from auth.secret_box import open_json

    path = _path()
    if not path.is_file():
        return {"accounts": []}
    try:
        if path.stat().st_size > _FILE_MAX:
            raise ValueError("The password file is too large to read.")
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_FILE_MAX)
            if handle.read(1):
                raise ValueError("The password file is too large to read.")
        sealed = json.loads(text)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("The password file could not be read.") from exc
    opened = open_json(sealed)
    if not isinstance(opened, dict):
        raise ValueError("The password file could not be opened.")
    accounts = opened.get("accounts")
    if not isinstance(accounts, list):
        return {"accounts": []}
    return {"accounts": [row for row in accounts if isinstance(row, dict)]}


def _save(data: dict[str, Any]) -> None:
    from auth.secret_box import seal_json

    _atomic_write(_path(), json.dumps(seal_json(data), ensure_ascii=False) + "\n")


def _public(row: dict[str, Any]) -> dict[str, Any]:
    extra = row.get("extra") if isinstance(row.get("extra"), dict) else {}
    return {
        "id": row.get("id") or "",
        "channel": row.get("channel") or "",
        "username": row.get("username") or "",
        "label": row.get("label") or "",
        "has_password": bool(row.get("password")),
        "extra": {"instance": extra.get("instance") or "", "community": extra.get("community") or ""},
        "updated_at": row.get("updated_at") or "",
    }


def list_accounts() -> list[dict[str, Any]]:
    with _LOCK:
        return [_public(row) for row in _load()["accounts"]]


def get_secret(account_id: str) -> dict[str, Any] | None:
    if not _ID.match(account_id or ""):
        return None
    with _LOCK:
        for row in _load()["accounts"]:
            if row.get("id") == account_id:
                return dict(row)
    return None


def _instance(value: str) -> str:
    text = (value or "").strip().rstrip("/")
    if not text:
        raise ValueError("Mastodon needs the instance URL, such as https://mastodon.social.")
    parsed = urlparse(text)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("The instance URL has to be an https address with no password in it.")
    if parsed.hostname in {"0.0.0.0"}:
        raise ValueError("That instance URL is not valid.")
    return text[:300]


def _community(value: str) -> str:
    text = (value or "").strip()
    if text.lower().startswith("r/"):
        text = text[2:]
    if not text:
        return ""
    if not _COMMUNITY.match(text):
        raise ValueError("A community name is letters, numbers, and underscores.")
    return text


def _extra(channel_id: str, fields: dict[str, Any]) -> dict[str, str]:
    extra: dict[str, str] = {}
    if channel_id == "mastodon":
        extra["instance"] = _instance(str(fields.get("instance") or ""))
    if channel_id == "reddit":
        community = _community(str(fields.get("community") or ""))
        if community:
            extra["community"] = community
    return extra


def save_login(fields: dict[str, Any]) -> dict[str, Any]:
    channel = get_channel(str(fields.get("channel") or ""))
    if not channel:
        raise ValueError("Choose a network.")
    username = str(fields.get("username") or "").strip()[:120]
    password = str(fields.get("password") or "")
    if "\n" in password or "\r" in password or len(password) > 200:
        raise ValueError("That password is too long.")
    label = re.sub(r"\s+", " ", str(fields.get("label") or "").strip())[:80]
    if channel["id"] == "other" and not label:
        raise ValueError("Name the site.")
    if channel["id"] != "mastodon" and not username:
        raise ValueError("Username is required.")
    extra = _extra(channel["id"], fields)
    account_id = str(fields.get("id") or "").strip()
    with _LOCK:
        data = _load()
        accounts: list[dict[str, Any]] = data["accounts"]
        current = None
        if account_id:
            if not _ID.match(account_id):
                raise ValueError("Unknown login.")
            for row in accounts:
                if row.get("id") == account_id:
                    current = row
                    break
            if current is None:
                raise ValueError("Unknown login.")
        elif len(accounts) >= _MAX_ACCOUNTS:
            raise ValueError("Too many saved logins.")
        if current is None and not password:
            raise ValueError("Password is required.")
        if channel["id"] == "mastodon" and not username and not password:
            if current is None or current.get("username"):
                raise ValueError("Paste an access token into the password field when the username is blank.")
        now = _now()
        if current is None:
            current = {
                "id": "acc_" + uuid.uuid4().hex,
                "created_at": now,
            }
            accounts.append(current)
        current["channel"] = channel["id"]
        current["username"] = username
        current["label"] = label
        current["extra"] = extra
        if password:
            current["password"] = password
        current["updated_at"] = now
        _save({"accounts": accounts})
        return _public(current)


def delete_login(account_id: str) -> None:
    if not _ID.match(account_id or ""):
        raise ValueError("Unknown login.")
    with _LOCK:
        data = _load()
        kept = [row for row in data["accounts"] if row.get("id") != account_id]
        if len(kept) == len(data["accounts"]):
            raise ValueError("Unknown login.")
        _save({"accounts": kept})
