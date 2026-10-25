"""Read-only catalog of connectors other assistants ship.

Rows come from catalog.json. Installing one copies it into the personal
plugin store. Nothing here is published.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


_CATALOG_MAX = 1_000_000


def catalog_path() -> Path:
    """Shipped catalog next to this module, then the frozen bundle, then data_root."""
    for path in _catalog_candidates():
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return Path(__file__).resolve().parent / "catalog.json"


def _catalog_candidates() -> list[Path]:
    out: list[Path] = [Path(__file__).resolve().parent / "catalog.json"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        out.append(Path(meipass) / "plugins" / "catalog.json")
    try:
        from config import data_root

        out.append(data_root() / "plugins" / "catalog.json")
    except Exception:
        pass
    if getattr(sys, "frozen", False):
        out.append(Path(sys.executable).resolve().parent / "plugins" / "catalog.json")
    # Keep order, drop duplicates.
    seen: set[str] = set()
    unique: list[Path] = []
    for path in out:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def load_catalog() -> list[dict[str, Any]]:
    path = catalog_path()
    try:
        if not path.is_file() or path.stat().st_size > _CATALOG_MAX:
            return []
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_CATALOG_MAX)
            if handle.read(1):
                return []
        data = json.loads(text)
    except (OSError, json.JSONDecodeError):
        return []
    rows = data.get("connectors") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        slug = str(row.get("id") or "").strip()
        name = str(row.get("name") or "").strip()
        if not slug or not name:
            continue
        surfaces = [str(s) for s in (row.get("surfaces") or []) if str(s).strip()]
        out.append(
            {
                "id": slug,
                "name": name,
                "description": str(row.get("description") or "").strip(),
                "publisher": str(row.get("publisher") or "").strip(),
                "surfaces": surfaces,
                "category": str(row.get("category") or "").strip(),
                "transport": _transport(row.get("transport")),
                "url": _http_url(row.get("url")),
                "command": str(row.get("command") or "").strip(),
                "args": _args(row.get("args")),
                "auth": str(row.get("auth") or "none").strip() or "none",
                "source": str(row.get("source") or "").strip(),
                "note": str(row.get("note") or "").strip(),
                "tools": _args(row.get("tools"))[:80],
                "installable": row.get("installable") is not False,
            }
        )
    out.sort(key=lambda row: row["name"].lower())
    return out


def get_connector(connector_id: str) -> dict[str, Any] | None:
    key = (connector_id or "").strip()
    for row in load_catalog():
        if row["id"] == key:
            return row
    return None


def _transport(value: Any) -> str:
    text = str(value or "http").strip().lower()
    return text if text in {"http", "stdio"} else "http"


def _http_url(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith("https://") or text.startswith("http://"):
        return text
    return ""


def _args(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item).strip()]
