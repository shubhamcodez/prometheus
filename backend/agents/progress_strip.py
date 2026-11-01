"""Quiet progress labels for live runs — name the step, not the tool dump.

SSE and the run strip use these short lines. Full tool payloads stay in
observability / expandable transcript cards, not in the calm status line.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

_PATH = re.compile(
    r"(?P<path>(?:[A-Za-z]:)?(?:[/\\][\w.\-]+)+\.\w{1,12}|[\w.\-]+/[\w./\-]+\.\w{1,12}|[\w.\-]+\.(?:py|js|ts|tsx|jsx|md|json|yaml|yml|toml|rs|go|java|cs|css|html))"
)
_QUOTED = re.compile(r"['\"]([^'\"]{1,180})['\"]")

_ACTION_VERBS = {
    "read_file": "Reading",
    "read": "Reading",
    "grep": "Searching",
    "search": "Searching",
    "apply_patch": "Editing",
    "write_file": "Writing",
    "edit_file": "Editing",
    "run_tests": "Running tests",
    "run_test": "Running tests",
    "pytest": "Running tests",
    "shell": "Running a command",
    "bash": "Running a command",
    "terminal": "Running a command",
    "browser": "Using the browser",
    "desktop": "Using the screen",
    "web_search": "Searching the web",
    "goto_definition": "Finding a definition",
    "localize": "Finding the bug",
    "critic": "Reviewing the change",
    "update_plan": "Updating the plan",
    "mcp_call": "Using a plugin",
    "finish": "Finishing",
    "done": "Done",
}


def clip_text(text: Any, limit: int = 120) -> str:
    raw = " ".join(str(text or "").replace("\r", "\n").split())
    if len(raw) <= limit:
        return raw
    return raw[: max(0, limit - 1)].rstrip() + "…"


def extract_path(text: str) -> str:
    blob = text or ""
    for match in _QUOTED.finditer(blob):
        candidate = match.group(1).strip()
        if "." in candidate and "/" in candidate.replace("\\", "/"):
            return candidate.replace("\\", "/")[-120:]
        if re.search(r"\.\w{1,12}$", candidate) and len(candidate) < 160:
            return candidate.replace("\\", "/")[-120:]
    hit = _PATH.search(blob.replace("\\", "/"))
    if hit:
        return hit.group("path")[-120:]
    return ""


def _result_preview(result: Any, *, limit: int = 160) -> str:
    if result is None:
        return ""
    if isinstance(result, (dict, list)):
        try:
            text = json.dumps(result, ensure_ascii=False)
        except (TypeError, ValueError):
            text = str(result)
    else:
        text = str(result)
    text = text.strip()
    if not text:
        return ""
    low = text.lower()
    if low.startswith("{") and ("\"ok\"" in low or "'ok'" in low):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            if data.get("ok") is False or data.get("error"):
                return clip_text(data.get("error") or "failed", limit)
            for key in ("summary", "message", "path", "file", "stdout"):
                val = data.get(key)
                if isinstance(val, str) and val.strip():
                    return clip_text(val, limit)
            changed = data.get("changed")
            if isinstance(changed, list) and changed:
                return clip_text(f"changed {len(changed)} file(s)", limit)
    # Drop huge dumps / base64.
    if len(text) > 400 and re.fullmatch(r"[A-Za-z0-9+/=\s]+", text[:80] or ""):
        return ""
    return clip_text(text, limit)


def summarize_step(
    *,
    step: int | None = None,
    action: str = "",
    description: str = "",
    thought: str = "",
    result: Any = None,
    plan_index: int | None = None,
    plan_total: int | None = None,
) -> dict[str, Any]:
    """Short label + optional detail for the quiet progress strip."""
    action_key = str(action or "").strip()
    action_l = action_key.lower().replace("-", "_")
    desc = str(description or "").strip()
    thought_s = str(thought or "").strip()
    path = extract_path(desc) or extract_path(thought_s) or extract_path(str(result or ""))
    verb = _ACTION_VERBS.get(action_l)
    if not verb and action_key:
        verb = action_key.replace("_", " ").strip().capitalize() or "Working"
    if not verb:
        verb = "Working"

    if path and action_l in {"read_file", "read", "grep", "search", "apply_patch", "write_file", "edit_file", "goto_definition"}:
        label = f"{verb} {path}"
    elif action_l in {"run_tests", "run_test", "pytest"}:
        label = "Running tests"
    elif action_l == "update_plan":
        label = "Updating the plan"
    elif action_l in {"finish", "done"}:
        label = "Finishing"
    else:
        # Prefer a short human description over the raw action name.
        hint = clip_text(desc or thought_s, 72)
        label = hint if hint and len(hint) > 3 else verb
        if path and path not in label:
            label = f"{label} · {path}" if label != verb else f"{verb} {path}"

    if plan_index and plan_total and plan_total > 0:
        label = f"step {plan_index}/{plan_total} · {label}"
    elif step and int(step) > 0:
        label = f"step {int(step)} · {label}"

    label = clip_text(label, 120)
    detail = _result_preview(result, limit=180)
    if not detail:
        detail = clip_text(desc or thought_s, 180)
    if detail and detail == label:
        detail = ""
    return {
        "label": label,
        "detail": detail,
        "file": path,
        "live_status": label,
        "action": action_key,
        "step": int(step or 0),
    }


def clip_result_for_sse(result: Any, *, limit: int = 400) -> Optional[str]:
    """Keep the live stream light; full dumps belong in expandable cards / logs."""
    if result is None:
        return None
    if isinstance(result, (dict, list)):
        try:
            text = json.dumps(result, ensure_ascii=False)
        except (TypeError, ValueError):
            text = str(result)
    else:
        text = str(result)
    text = text.strip()
    if not text:
        return None
    return clip_text(text, limit)


def progress_payload_for_sse(
    *,
    step: int | None,
    thought: str,
    action: str,
    description: str,
    result: Any,
    done: bool,
) -> dict[str, Any]:
    """SSE event body: short label + clipped result, no screenshot."""
    summary = summarize_step(
        step=step,
        action=action,
        description=description,
        thought=thought,
        result=result,
    )
    return {
        "type": "agent_step",
        "step": step,
        "thought": clip_text(thought, 240),
        "action": action or "",
        "description": clip_text(description, 240),
        "result": clip_result_for_sse(result, limit=400),
        "done": bool(done),
        "label": summary["label"],
        "file": summary.get("file") or "",
        "detail": summary.get("detail") or "",
    }
