"""Run one approved call on an enabled personal plugin."""
from __future__ import annotations

import json
import re
from typing import Any


def _named(hay: str, needle: str) -> bool:
    if not needle:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(needle.lower())}(?![a-z0-9])", hay.lower()) is not None


def run_plugin_task(goal: str) -> tuple[str, dict[str, Any] | None]:
    from plugins.store import list_plugins
    from runtime.gateway import check_mcp
    from tools.remaining import call_mcp_tool

    blocked = check_mcp(source="plugins.runtime")
    if blocked:
        return str(blocked.get("error") or "Plugins are not available in this mode."), None

    text = goal or ""
    try:
        from agents.run_control import current_run_id, stop_reason

        rid = current_run_id()
        halt = stop_reason(rid) if rid else None
    except Exception:
        halt = None
    if halt:
        return halt, {"name": "mcp_call", "input": {"goal": text[:500]}, "result": halt}
    rows = [row for row in list_plugins() if row.get("enabled")]
    chosen = None
    for row in sorted(rows, key=lambda item: len(item.get("name") or ""), reverse=True):
        name = str(row.get("name") or "")
        if _named(text, name) or _named(text, str(row.get("id") or "")):
            chosen = row
            break
    if not chosen:
        return "No enabled plugin is named in that request.", None
    if not chosen.get("tools"):
        loaded, error = _load_tools(chosen)
        if error:
            return error, None
        chosen["tools"] = loaded
    tool = ""
    for name in chosen.get("tools") or []:
        if _named(text, name):
            tool = name
            break
    if not tool:
        known = ", ".join(chosen.get("tools") or []) or "none listed yet"
        return f"{chosen['name']} is enabled. Name which tool to call. Known tools: {known}.", None
    arguments = _arguments(text)
    result = call_mcp_tool(".", chosen["id"], tool, arguments)
    meta = {
        "name": "mcp_call",
        "input": {"server": chosen["id"], "tool": tool, "arguments": arguments},
        "result": result,
    }
    if result.get("ask"):
        return (
            f"{result.get('error')}\n\n```choices\n/mcp approve {chosen['id']} {tool}\n```",
            meta,
        )
    if not result.get("ok"):
        return str(result.get("error") or "The plugin did not answer."), meta
    return _text(result.get("result")), meta


def _load_tools(plugin: dict[str, Any]) -> tuple[list[str], str]:
    from plugins.mcp_client import list_tools
    from plugins.store import enabled_mcp_target, remember_tools

    target = enabled_mcp_target(plugin["id"])
    if not target:
        return [], f"{plugin['name']} is enabled, but it has no MCP address or command yet."
    try:
        found = list_tools(target)
    except Exception as exc:
        return [], f"Could not list tools for {plugin['name']}: {exc}"
    names = [str(name) for name in (found.get("tools") or []) if str(name).strip()]
    remember_tools(plugin["id"], names)
    return names, ""


def _arguments(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {}
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _text(result: Any) -> str:
    if isinstance(result, dict):
        content = result.get("content")
        if isinstance(content, list):
            parts = []
            for row in content:
                if isinstance(row, dict) and row.get("text"):
                    parts.append(str(row["text"]))
            if parts:
                return "\n".join(parts)
        return json.dumps(result, ensure_ascii=False)
    return str(result or "")
