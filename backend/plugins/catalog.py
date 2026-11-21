"""Read-only catalog of connectors.

Rows come from catalog.json. Installing one copies it into the personal
plugin store. Nothing here is published. Directory names and links that
point at another assistant's site are dropped before a row is shown.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


_CATALOG_MAX = 1_000_000
# Product names of other assistants. Possessives ("Claude's") go with the name.
_ASSISTANT = r"ChatGPT|Claude(?:\s+Code)?|Grok|OpenAI|Anthropic|Gemini"
_ASSISTANT_WORD = re.compile(rf"\b(?:{_ASSISTANT})(?:'s)?\b", re.IGNORECASE)
_TURN_INTO = re.compile(rf"\bTurn\s+(?:{_ASSISTANT})\s+into\s+", re.IGNORECASE)
_MAKE_YOUR = re.compile(rf"\bMake\s+(?:{_ASSISTANT})\s+your\s+", re.IGNORECASE)
_LEADING_ASSISTANT = re.compile(
    r"^(?:ChatGPT|Claude|Grok|OpenAI|Anthropic|Gemini)\s+",
    re.IGNORECASE,
)
_TRAILING_ASSISTANT = re.compile(
    r"\s+(?:for|by|from|in|with)\s+(?:ChatGPT|Claude|Grok|OpenAI|Anthropic|Gemini)\b",
    re.IGNORECASE,
)
_PAREN_ASSISTANT = re.compile(
    r"\s*\(\s*(?:by\s+)?(?:ChatGPT|Claude|Grok|OpenAI|Anthropic|Gemini)\s*\)",
    re.IGNORECASE,
)
_DANGLING = re.compile(
    r"(?:\s+(?:directly\s+)?(?:in|on|with|via|from|for|into|inside|using)"
    r"|\s+without(?:\s+ever)?(?:\s+leaving)?)"
    r"\s*(?=[.,;:!?)]|$)",
    re.IGNORECASE,
)
_ASSISTANT_PUBLISHERS = {"openai", "anthropic", "xai", "x.ai"}
_ASSISTANT_HOSTS = (
    "openai.com",
    "chatgpt.com",
    "claude.com",
    "claude.ai",
    "anthropic.com",
    "x.ai",
)
# A name that is only the leftover word is too vague on its own.
_NAME_FILL = {"admin": "Workspace admin", "developers": "Developer platform"}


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
        tools = _args(row.get("tools"))[:80]
        url = _http_url(row.get("url"))
        out.append(
            {
                "id": slug,
                "name": _public_name(name),
                "description": _scrub_copy(str(row.get("description") or "")),
                "publisher": _public_publisher(str(row.get("publisher") or "")),
                "category": _scrub_copy(str(row.get("category") or "")),
                "transport": _transport(row.get("transport")),
                "url": url,
                "command": str(row.get("command") or "").strip(),
                "args": _args(row.get("args")),
                "auth": str(row.get("auth") or "none").strip() or "none",
                "source": _public_source(str(row.get("source") or "")),
                "note": _scrub_copy(str(row.get("note") or "")),
                "tools": tools,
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


def _public_name(name: str) -> str:
    text = _PAREN_ASSISTANT.sub("", name)
    text = _TRAILING_ASSISTANT.sub("", text)
    text = _LEADING_ASSISTANT.sub("", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" -–—")
    return _NAME_FILL.get(text.lower()) or text or name


def _scrub_copy(text: str) -> str:
    cleaned = _TURN_INTO.sub("", text or "")
    cleaned = _MAKE_YOUR.sub("", cleaned)
    cleaned = _ASSISTANT_WORD.sub("", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    for _ in range(3):
        nxt = _DANGLING.sub("", cleaned)
        if nxt == cleaned:
            break
        cleaned = nxt
    cleaned = re.sub(r"^[a-z][^,]{0,80},\s+(?=[A-Z])", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"\s+,", ",", cleaned)
    cleaned = cleaned.strip(" -–—|·").strip()
    if cleaned[:1].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def _public_publisher(value: str) -> str:
    text = (value or "").strip()
    if text.lower() in _ASSISTANT_PUBLISHERS or _ASSISTANT_WORD.fullmatch(text):
        return ""
    return _scrub_copy(text)


def _public_source(value: str) -> str:
    text = (value or "").strip()
    host = (urlparse(text).hostname or "").lower().removeprefix("www.")
    if any(host == item or host.endswith("." + item) for item in _ASSISTANT_HOSTS):
        return ""
    if text.startswith("https://") or text.startswith("http://"):
        return text
    return ""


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
