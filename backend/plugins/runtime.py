"""Run one approved call on an enabled personal plugin."""
from __future__ import annotations

import json
import re
from typing import Any


def _named(hay: str, needle: str) -> bool:
    if not needle:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(needle.lower())}(?![a-z0-9])", hay.lower()) is not None


def _select_plugin_and_tool(text: str, rows: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str, str]:
    chosen = None
    for row in sorted(rows, key=lambda item: len(item.get("name") or ""), reverse=True):
        name = str(row.get("name") or "")
        if _named(text, name) or _named(text, str(row.get("id") or "")):
            chosen = row
            break
    if not chosen:
        return None, "", "No enabled plugin is named in that request."
    if not chosen.get("tools"):
        loaded, error = _load_tools(chosen)
        if error:
            return chosen, "", error
        chosen["tools"] = loaded
    tool = ""
    for name in chosen.get("tools") or []:
        if _named(text, name):
            tool = name
            break
    return chosen, tool, ""


def run_plugin_task(goal: str) -> tuple[str, dict[str, Any] | None]:
    from ontology.actions import _DYNAMIC_MCP_ACTIONS, authorize_action, resolve_mcp_action
    from plugins.store import list_plugins
    from runtime.gateway import check_mcp
    from tools.remaining import call_mcp_tool

    blocked = check_mcp(source="plugins.runtime")
    if blocked:
        # Preserve strict Ask/Plan/Unattended block unless an explicit read-attested
        # MCP ActionSpec was registered for the named enabled plugin tool.
        if blocked.get("unattended") or blocked.get("revoked") or not _DYNAMIC_MCP_ACTIONS:
            return str(blocked.get("error") or "Plugins are not available in this mode."), None
        rows_probe = [row for row in list_plugins() if row.get("enabled")]
        chosen_probe, tool_probe, _err = _select_plugin_and_tool(goal or "", rows_probe)
        if not chosen_probe or not tool_probe:
            return str(blocked.get("error") or "Plugins are not available in this mode."), None
        action_decision = authorize_action(
            f"mcp:{chosen_probe['id']}:{tool_probe}",
            source="plugins.runtime",
        )
        if not action_decision.allowed:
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
    chosen, tool, load_err = _select_plugin_and_tool(text, rows)
    if not chosen:
        return load_err or "No enabled plugin is named in that request.", None
    if load_err:
        return load_err, None
    if not tool:
        known = ", ".join(chosen.get("tools") or []) or "none listed yet"
        return f"{chosen['name']} is enabled. Name which tool to call. Known tools: {known}.", None
    action_spec = resolve_mcp_action(chosen["id"], tool)
    arguments = _arguments(text)
    result = call_mcp_tool(".", chosen["id"], tool, arguments)
    meta = {
        "name": "mcp_call",
        "input": {"server": chosen["id"], "tool": tool, "arguments": arguments},
        "ontology_action": action_spec.as_dict(),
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


_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", re.I)
_KV_PAIR_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_-]*)\s*=\s*("[^"]*"|\'[^\']*\'|-?\d+(?:\.\d+)?|true|false)', re.I)


def _arguments(text: str) -> dict[str, Any]:
    """Deterministically extract structured JSON arguments without greedy brace corruption."""
    raw = text or ""
    if not raw:
        return {}
    # 1. Prefer explicit fenced JSON object.
    fenced = _FENCED_JSON_RE.search(raw)
    if fenced:
        try:
            parsed = json.loads(fenced.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    # 2. Scan balanced JSON objects via JSONDecoder.raw_decode so trailing '{...}' notes don't break parsing.
    decoder = json.JSONDecoder()
    idx = 0
    while True:
        brace = raw.find("{", idx)
        if brace < 0:
            break
        try:
            obj, end = decoder.raw_decode(raw, brace)
            if isinstance(obj, dict):
                return obj
            idx = max(brace + 1, end)
        except json.JSONDecodeError:
            idx = brace + 1

    # 3. Fallback: explicit args:/arguments: key=value pairs.
    kv_sec = re.search(r"(?i)\b(?:args|arguments)\s*:\s*([^\n]+)", raw)
    if kv_sec:
        out: dict[str, Any] = {}
        for k, v in _KV_PAIR_RE.findall(kv_sec.group(1)):
            v_str = v.strip()
            if (v_str.startswith('"') and v_str.endswith('"')) or (v_str.startswith("'") and v_str.endswith("'")):
                out[k] = v_str[1:-1]
            elif v_str.lower() == "true":
                out[k] = True
            elif v_str.lower() == "false":
                out[k] = False
            else:
                try:
                    out[k] = int(v_str) if "." not in v_str else float(v_str)
                except ValueError:
                    out[k] = v_str
        if out:
            return out
    return {}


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
