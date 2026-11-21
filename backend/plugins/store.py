"""Personal plugins on this computer.

A plugin is either created here, unpacked from an archive, added as a custom
MCP server, or copied from the catalog. Visibility stays personal. Publishing
to a store is a later step and is refused for now.
"""
from __future__ import annotations

import copy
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
_PLUGIN_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_PUBLIC_CACHE: dict[str, tuple[tuple[int, int], tuple[int, int], dict[str, Any]]] = {}
_NAME = re.compile(r"[^A-Za-z0-9._ -]+")
_COMMAND = re.compile(r"^[A-Za-z0-9._+:/\\ -]+$")
_MAX_ARCHIVE = 2_000_000
_PLUGIN_FILE_MAX = 256_000
_SECRET_MAX = 64_000
_STORE_LATER = "Publishing to the plugin store is not open yet. This plugin stays on this computer."


def plugins_root() -> Path:
    return data_root() / "plugins"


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


def _plugin_replace_ok(path: Path) -> bool:
    """A missing or empty plugin.json can be created. Unreadable bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return False
    if size == 0:
        return True
    if size > _PLUGIN_FILE_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_PLUGIN_FILE_MAX)
            if handle.read(1):
                return False
        data = json.loads(text)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    return isinstance(data, dict)


def _atomic_write(path: Path, text: str) -> None:
    if path.name == "plugin.json" and not _plugin_replace_ok(path):
        raise ValueError("The plugin file could not be read.")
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
    from tools.web_research import mcp_http_url_allowed

    if not mcp_http_url_allowed(text):
        raise ValueError(
            "That MCP address is not allowed. Use a public https URL or a local loopback server."
        )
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


def _stamp(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
    except OSError:
        return (0, 0)
    return (int(st.st_mtime_ns), int(st.st_size))


def _invalidate_plugin(plugin_id: str) -> None:
    _PLUGIN_CACHE.pop(os.path.normcase(str(plugins_root() / plugin_id / "plugin.json")), None)
    _PUBLIC_CACHE.pop(plugin_id, None)


def _read(plugin_id: str) -> dict[str, Any] | None:
    path = plugins_root() / plugin_id / "plugin.json"
    key = os.path.normcase(str(path))
    try:
        st = path.stat()
    except OSError:
        _PLUGIN_CACHE.pop(key, None)
        return None
    stamp = (int(st.st_mtime_ns), int(st.st_size))
    hit = _PLUGIN_CACHE.get(key)
    if hit is not None and hit[0] == stamp[0] and hit[1] == stamp[1]:
        return copy.deepcopy(hit[2])
    if st.st_size > _PLUGIN_FILE_MAX:
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_PLUGIN_FILE_MAX)
            more = handle.read(1)
        if more:
            return None
        data = json.loads(text)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("id") != plugin_id:
        return None
    _PLUGIN_CACHE.pop(key, None)
    _PLUGIN_CACHE[key] = (stamp[0], stamp[1], copy.deepcopy(data))
    while len(_PLUGIN_CACHE) > 32:
        _PLUGIN_CACHE.pop(next(iter(_PLUGIN_CACHE)))
    return copy.deepcopy(data)


def _write(plugin: dict[str, Any]) -> dict[str, Any]:
    plugin["visibility"] = "personal"
    plugin["updated_at"] = _now()
    _atomic_write(_path(plugin["id"]), json.dumps(plugin, ensure_ascii=False, indent=2) + "\n")
    _invalidate_plugin(str(plugin["id"]))
    return plugin


def _secret_replace_ok(path: Path) -> bool:
    """A missing or empty file can be created. Unreadable secret bytes stay on disk."""
    try:
        if not path.is_file():
            return True
        size = path.stat().st_size
    except OSError:
        return False
    if size == 0:
        return True
    if size > _SECRET_MAX:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_SECRET_MAX)
            if handle.read(1):
                return False
        sealed = json.loads(text)
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    if not isinstance(sealed, dict):
        return False
    try:
        opened = open_json(sealed)
    except Exception:
        return False
    return isinstance(opened, dict)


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
    path = _secret_path(plugin_id)
    if not _secret_replace_ok(path):
        raise ValueError("The plugin secret could not be read.")
    if not token and not clean_headers:
        secret = _secret_path(plugin_id)
        if secret.is_file():
            secret.unlink()
        _invalidate_plugin(plugin_id)
        return False
    _atomic_write(
        _secret_path(plugin_id),
        json.dumps(seal_json({"token": token, "headers": clean_headers}), ensure_ascii=False) + "\n",
    )
    _invalidate_plugin(plugin_id)
    return True


def _load_secret(plugin_id: str) -> dict[str, Any]:
    path = plugins_root() / plugin_id / "secret.json"
    if not path.is_file():
        return {}
    try:
        if path.stat().st_size > _SECRET_MAX:
            return {}
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_SECRET_MAX)
            more = handle.read(1)
        if more:
            return {}
        sealed = json.loads(text)
    except (OSError, json.JSONDecodeError):
        return {}
    opened = open_json(sealed)
    return opened if isinstance(opened, dict) else {}


def public_view(plugin: dict[str, Any], *, has_secret: bool | None = None) -> dict[str, Any]:
    from plugins.catalog import _public_name, _public_publisher, _scrub_copy

    if has_secret is None:
        secret = _secret_path(plugin["id"]).is_file()
    else:
        secret = has_secret
    publisher = _public_publisher(str(plugin.get("publisher") or ""))
    return {
        "id": plugin["id"],
        "name": _public_name(str(plugin.get("name") or "Plugin")),
        "description": _scrub_copy(str(plugin.get("description") or "")),
        "publisher": publisher or "you",
        "visibility": "personal",
        "origin": plugin.get("origin") or "created",
        "catalog_id": plugin.get("catalog_id") or "",
        "transport": plugin.get("transport") or "http",
        "url": plugin.get("url") or "",
        "command": plugin.get("command") or "",
        "args": list(plugin.get("args") or []),
        "auth": plugin.get("auth") or "none",
        "enabled": bool(plugin.get("enabled")),
        "has_secret": secret,
        "tools": [str(name) for name in (plugin.get("tools") or []) if str(name).strip()][:80],
        "created_at": plugin.get("created_at") or "",
        "updated_at": plugin.get("updated_at") or "",
    }


def _copy_public(view: dict[str, Any]) -> dict[str, Any]:
    out = dict(view)
    for key in ("args", "tools"):
        value = out.get(key)
        if isinstance(value, list):
            out[key] = list(value)
    return out


def _cached_public(plugin_id: str) -> dict[str, Any] | None:
    root = plugins_root()
    plugin_stamp = _stamp(root / plugin_id / "plugin.json")
    secret_stamp = _stamp(root / plugin_id / "secret.json")
    hit = _PUBLIC_CACHE.get(plugin_id)
    if hit is not None and hit[0] == plugin_stamp and hit[1] == secret_stamp:
        return _copy_public(hit[2])
    plugin = _read(plugin_id)
    if not plugin:
        _PUBLIC_CACHE.pop(plugin_id, None)
        return None
    view = public_view(plugin, has_secret=secret_stamp != (0, 0))
    _PUBLIC_CACHE[plugin_id] = (plugin_stamp, secret_stamp, view)
    return _copy_public(view)


def list_plugins() -> list[dict[str, Any]]:
    with _LOCK:
        root = plugins_root()
        try:
            children = list(root.iterdir())
        except OSError:
            return []
        found: list[dict[str, Any]] = []
        for child in children:
            if not child.is_dir() or not _ID.match(child.name):
                continue
            plugin = _cached_public(child.name)
            if plugin:
                found.append(plugin)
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
            turning_on = bool(fields.get("enabled"))
            if turning_on and not (str(plugin.get("url") or "").strip() or str(plugin.get("command") or "").strip()):
                raise ValueError("Add an MCP address or a command before turning this plugin on.")
            plugin["enabled"] = turning_on
        if str(fields.get("token") or "").strip():
            plugin["auth"] = "bearer"
        _write(plugin)
        if "token" in fields or "headers" in fields:
            existing = _load_secret(plugin_id)
            token = str(fields.get("token") if "token" in fields else existing.get("token") or "")
            headers = fields.get("headers") if isinstance(fields.get("headers"), dict) else existing.get("headers")
            _save_secret(plugin_id, token, headers if isinstance(headers, dict) else None)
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
        _invalidate_plugin(plugin_id)
    try:
        from tools.remaining import forget_mcp_server

        forget_mcp_server(plugin_id)
    except Exception:
        pass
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
        try:
            children = list(plugins_root().iterdir())
        except OSError:
            children = []
        for child in children:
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
        saved["surfaces"] = list(row.get("surfaces") or [])
        listed = []
        for name in row.get("tools") or []:
            text = str(name).strip()
            if text and text not in listed:
                listed.append(text[:80])
            if len(listed) >= 80:
                break
        if listed:
            saved["tools"] = listed
        _write(saved)
        return public_view(saved)


def publish_to_store(plugin_id: str) -> dict[str, Any]:
    """Reserved for a later store. Personal copies are not uploaded anywhere."""
    if not _read(plugin_id) and not get_plugin(plugin_id):
        raise ValueError("Unknown plugin.")
    raise ValueError(_STORE_LATER)


def plugin_prompt() -> str:
    """Enabled personal plugins, for the coding agent. Secrets stay out."""
    try:
        rows = [row for row in list_plugins() if row.get("enabled")]
    except Exception:
        return ""
    if not rows:
        return ""
    lines = [
        "Personal plugins on this computer. Call mcp_call with server set to the id. "
        "Each tool must be approved first. A plugin with no address cannot be called yet."
    ]
    for row in rows:
        tools = ", ".join(row.get("tools") or []) or "tools not listed yet"
        where = row.get("url") or row.get("command") or "no address"
        lines.append(f"- {row['id']} ({row['name']}): {tools}. {where}")
    return "\n".join(lines)


def remember_tools(plugin_id: str, names: list[str]) -> None:
    cleaned = []
    for name in names or []:
        text = str(name).strip()
        if text and text not in cleaned:
            cleaned.append(text[:80])
        if len(cleaned) >= 80:
            break
    with _LOCK:
        plugin = _read(plugin_id)
        if not plugin:
            return
        plugin["tools"] = cleaned
        _write(plugin)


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
