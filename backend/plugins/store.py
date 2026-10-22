"""Personal plugins on this computer.

A plugin is either created here, unpacked from an archive, added as a custom
MCP server, or copied from the catalog. Visibility stays personal. Publishing
to a store is a later step and is refused for now.
"""
from __future__ import annotations

import io
import json
import os
import re
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from auth.secret_box import open_json, seal_json
from config import data_root

_LOCK = threading.Lock()
_ID = re.compile(r"^plg_[a-f0-9]{32}$")
_NAME = re.compile(r"[^A-Za-z0-9._ -]+")
_COMMAND = re.compile(r"^[A-Za-z0-9._+:/\\ -]+$")
_MAX_ARCHIVE = 2_000_000
_STORE_LATER = "Publishing to the plugin store is not open yet. This plugin stays on this computer."


def plugins_root() -> Path:
    root = data_root() / "plugins"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _new_id() -> str:
    return "plg_" + uuid.uuid4().hex


def _dir(plugin_id: str) -> Path:
    if not _ID.match(plugin_id or ""):
        raise ValueError("Unknown plugin.")
    return plugins_root() / plugin_id


def _path(plugin_id: str) -> Path:
    return _dir(plugin_id) / "plugin.json"


def _secret_path(plugin_id: str) -> Path:
    return _dir(plugin_id) / "secret.json"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)


def _clean_name(name: str) -> str:
    text = _NAME.sub("", (name or "").strip())
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text:
        raise ValueError("Name the plugin.")
    return text[:80]


def _http_url(url: str) -> str:
    text = (url or "").strip()
    if not text:
        return ""
    if not (text.startswith("https://") or text.startswith("http://")):
        raise ValueError("The MCP address has to start with http:// or https://.")
    if "@" in text.split("://", 1)[-1].split("/", 1)[0]:
        raise ValueError("Put the token in the token field, not in the address.")
    return text[:500]


def _command(command: str, args: list[Any] | None) -> tuple[str, list[str]]:
    text = (command or "").strip()
    if not text:
        return "", []
    if not _COMMAND.match(text) or text.startswith("-"):
        raise ValueError("The command has to be a program path, not a shell line.")
    cleaned: list[str] = []
    for item in args or []:
        part = str(item)
        if not part or any(ch in part for ch in "\n\r|&;<>`$"):
            raise ValueError("A command argument has a character a shell would act on.")
        cleaned.append(part[:400])
        if len(cleaned) > 24:
            raise ValueError("Too many command arguments.")
    return text[:300], cleaned


def _blank(plugin_id: str, name: str, *, origin: str) -> dict[str, Any]:
    return {
        "id": plugin_id,
        "name": name,
        "description": "",
        "publisher": "you",
        "visibility": "personal",
        "origin": origin,
        "catalog_id": "",
        "surfaces": [],
        "transport": "http",
        "url": "",
        "command": "",
        "args": [],
        "auth": "none",
        "enabled": False,
        "created_at": _now(),
        "updated_at": _now(),
    }


def _read(plugin_id: str) -> dict[str, Any] | None:
    path = plugins_root() / plugin_id / "plugin.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and data.get("id") == plugin_id else None


def _write(plugin: dict[str, Any]) -> dict[str, Any]:
    plugin["visibility"] = "personal"
    plugin["updated_at"] = _now()
    _atomic_write(_path(plugin["id"]), json.dumps(plugin, ensure_ascii=False, indent=2) + "\n")
    return plugin


def _save_secret(plugin_id: str, token: str, headers: dict[str, Any] | None) -> bool:
    token = (token or "").strip()
    clean_headers: dict[str, str] = {}
    for key, value in (headers or {}).items():
        name = str(key).strip()
        if not name or name.lower() in {"host", "content-length", "transfer-encoding"}:
            continue
        if "\n" in name or "\r" in name or "\n" in str(value) or "\r" in str(value):
            raise ValueError("A header has a line break.")
        clean_headers[name[:80]] = str(value)[:500]
        if len(clean_headers) > 12:
            break
    if not token and not clean_headers:
        secret = _secret_path(plugin_id)
        if secret.is_file():
            secret.unlink()
        return False
    _atomic_write(
        _secret_path(plugin_id),
        json.dumps(seal_json({"token": token, "headers": clean_headers}), ensure_ascii=False) + "\n",
    )
    return True


def _load_secret(plugin_id: str) -> dict[str, Any]:
    path = plugins_root() / plugin_id / "secret.json"
    if not path.is_file():
        return {}
    try:
        sealed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    opened = open_json(sealed)
    return opened if isinstance(opened, dict) else {}


def public_view(plugin: dict[str, Any]) -> dict[str, Any]:
    secret = _secret_path(plugin["id"]).is_file()
    return {
        "id": plugin["id"],
        "name": plugin.get("name") or "Plugin",
        "description": plugin.get("description") or "",
        "publisher": plugin.get("publisher") or "you",
        "visibility": "personal",
        "origin": plugin.get("origin") or "created",
        "catalog_id": plugin.get("catalog_id") or "",
        "surfaces": list(plugin.get("surfaces") or []),
        "transport": plugin.get("transport") or "http",
        "url": plugin.get("url") or "",
        "command": plugin.get("command") or "",
        "args": list(plugin.get("args") or []),
        "auth": plugin.get("auth") or "none",
        "enabled": bool(plugin.get("enabled")),
        "has_secret": secret,
        "created_at": plugin.get("created_at") or "",
        "updated_at": plugin.get("updated_at") or "",
    }


def list_plugins() -> list[dict[str, Any]]:
    with _LOCK:
        found: list[dict[str, Any]] = []
        for child in plugins_root().iterdir():
            if not child.is_dir() or not _ID.match(child.name):
                continue
            plugin = _read(child.name)
            if plugin:
                found.append(public_view(plugin))
        found.sort(key=lambda row: (row["name"] or "").lower())
        return found


def get_plugin(plugin_id: str) -> dict[str, Any] | None:
    with _LOCK:
        plugin = _read(plugin_id)
        return public_view(plugin) if plugin else None


def _apply_fields(plugin: dict[str, Any], fields: dict[str, Any]) -> None:
    if "name" in fields:
        plugin["name"] = _clean_name(str(fields.get("name") or ""))
    if "description" in fields:
        plugin["description"] = str(fields.get("description") or "").strip()[:400]
    if "transport" in fields:
        transport = str(fields.get("transport") or "http").strip().lower()
        if transport not in {"http", "stdio"}:
            raise ValueError("Transport is http or stdio.")
        plugin["transport"] = transport
    if "url" in fields:
        plugin["url"] = _http_url(str(fields.get("url") or ""))
    if "command" in fields or "args" in fields:
        command, args = _command(
            str(fields.get("command") if "command" in fields else plugin.get("command") or ""),
            fields.get("args") if "args" in fields else plugin.get("args") or [],
        )
        plugin["command"] = command
        plugin["args"] = args
    if "auth" in fields:
        plugin["auth"] = str(fields.get("auth") or "none").strip()[:40] or "none"


def create_plugin(fields: dict[str, Any] | None = None, *, origin: str = "created") -> dict[str, Any]:
    """Create a plugin that stays on this computer."""
    fields = fields or {}
    if str(fields.get("visibility") or "personal").strip().lower() not in {"", "personal"}:
        raise ValueError(_STORE_LATER)
    plugin_id = _new_id()
    plugin = _blank(plugin_id, _clean_name(str(fields.get("name") or "New plugin")), origin=origin)
    _apply_fields(plugin, fields)
    if str(fields.get("token") or "").strip():
        plugin["auth"] = "bearer"
    with _LOCK:
        _write(plugin)
        if fields.get("token") or fields.get("headers"):
            _save_secret(plugin_id, str(fields.get("token") or ""), fields.get("headers") if isinstance(fields.get("headers"), dict) else None)
            plugin = _read(plugin_id) or plugin
        return public_view(plugin)


def add_mcp_server(name: str, url: str = "", *, command: str = "", args: list[Any] | None = None, token: str = "", description: str = "") -> dict[str, Any]:
    transport = "stdio" if (command or "").strip() and not (url or "").strip() else "http"
    return create_plugin(
        {
            "name": name,
            "description": description,
            "transport": transport,
            "url": url,
            "command": command,
            "args": args or [],
            "token": token,
            "auth": "bearer" if token else "none",
        },
        origin="mcp",
    )


def update_plugin(plugin_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    if str(fields.get("visibility") or "personal").strip().lower() not in {"", "personal"}:
        raise ValueError(_STORE_LATER)
    with _LOCK:
        plugin = _read(plugin_id)
        if not plugin:
            raise ValueError("Unknown plugin.")
        _apply_fields(plugin, fields)
        if "enabled" in fields:
            plugin["enabled"] = bool(fields.get("enabled"))
        if str(fields.get("token") or "").strip():
            plugin["auth"] = "bearer"
        _write(plugin)
        if "token" in fields or "headers" in fields:
            _save_secret(
                plugin_id,
                str(fields.get("token") or ""),
                fields.get("headers") if isinstance(fields.get("headers"), dict) else None,
            )
        saved = _read(plugin_id)
        return public_view(saved or plugin)


def delete_plugin(plugin_id: str) -> dict[str, Any]:
    with _LOCK:
        folder = _dir(plugin_id)
        if not folder.is_dir():
            raise ValueError("Unknown plugin.")
        for child in folder.iterdir():
            if child.is_file():
                child.unlink()
        folder.rmdir()
        return {"ok": True, "id": plugin_id}


def install_archive(blob: bytes) -> dict[str, Any]:
    """Read plugin.json from a zip. Other files in the archive are ignored."""
    if not blob:
        raise ValueError("The archive is empty.")
    if len(blob) > _MAX_ARCHIVE:
        raise ValueError("The archive is too large.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as exc:
        raise ValueError("That file is not a zip archive.") from exc
    manifest = _manifest_from_zip(archive)
    return create_plugin(manifest, origin="archive")


def _manifest_from_zip(archive: zipfile.ZipFile) -> dict[str, Any]:
    chosen = ""
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ".." in name.split("/"):
            raise ValueError("The archive has an unsafe path.")
        if name == "plugin.json" or name.endswith("/plugin.json"):
            if chosen and chosen.count("/") <= name.count("/"):
                continue
            chosen = name
        if info.file_size > _MAX_ARCHIVE:
            raise ValueError("A file in the archive is too large.")
    if not chosen:
        raise ValueError("The archive needs a plugin.json.")
    try:
        raw = archive.read(chosen)
    except Exception as exc:
        raise ValueError("Could not read plugin.json.") from exc
    if len(raw) > 100_000:
        raise ValueError("plugin.json is too large.")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("plugin.json is not JSON.") from exc
    if not isinstance(data, dict):
        raise ValueError("plugin.json has to be an object.")
    data.pop("visibility", None)
    data.pop("id", None)
    return data


def install_catalog_connector(connector_id: str) -> dict[str, Any]:
    from plugins.catalog import get_connector

    row = get_connector(connector_id)
    if not row:
        raise ValueError("That connector is not in the catalog.")
    if row.get("installable") is False:
        raise ValueError("That entry is a built-in tool, not an MCP server to add.")
    with _LOCK:
        for child in plugins_root().iterdir():
            if not child.is_dir():
                continue
            existing = _read(child.name)
            if existing and existing.get("catalog_id") == row["id"]:
                return public_view(existing)
    plugin = create_plugin(
        {
            "name": row["name"],
            "description": row["description"],
            "transport": row["transport"],
            "url": row["url"],
            "command": row["command"],
            "args": row["args"],
            "auth": row["auth"],
        },
        origin="catalog",
    )
    with _LOCK:
        saved = _read(plugin["id"])
        if not saved:
            return plugin
        saved["catalog_id"] = row["id"]
        saved["publisher"] = row["publisher"] or saved["publisher"]
        saved["surfaces"] = list(row["surfaces"])
        _write(saved)
        return public_view(saved)


def publish_to_store(plugin_id: str) -> dict[str, Any]:
    """Reserved for a later store. Personal copies are not uploaded anywhere."""
    if not _read(plugin_id) and not get_plugin(plugin_id):
        raise ValueError("Unknown plugin.")
    raise ValueError(_STORE_LATER)


def enabled_mcp_target(server: str) -> dict[str, Any] | None:
    """Runtime view for an enabled personal plugin. Includes the unsealed token."""
    plugin_id = (server or "").strip()
    if not _ID.match(plugin_id):
        return None
    with _LOCK:
        plugin = _read(plugin_id)
        if not plugin or not plugin.get("enabled"):
            return None
        secret = _load_secret(plugin_id)
        return {
            "id": plugin_id,
            "transport": plugin.get("transport") or "http",
            "url": plugin.get("url") or "",
            "command": plugin.get("command") or "",
            "args": list(plugin.get("args") or []),
            "token": str(secret.get("token") or ""),
            "headers": secret.get("headers") if isinstance(secret.get("headers"), dict) else {},
        }
