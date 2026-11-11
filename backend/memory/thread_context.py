"""Pinned per-chat specialist context so the next turn does not forget an open job."""
from __future__ import annotations

import re
from typing import Any, Optional

_GOAL_RE = re.compile(r"Desktop task \(goal:\s*(.+?)\)\s*\.", re.S)
_UNFINISHED = (
    "loop guard",
    "goal not marked done",
    "stopped after",
    "time budget reached",
    "spend cap",
    "stopped by user",
    "stopped (repeated",
)


def is_agent_trace(text: str) -> bool:
    t = (text or "").lstrip()
    return t.startswith("Desktop task") or t.startswith("### Desktop") or "Agent thought process:" in t[:500]


def desktop_unfinished(text: str) -> bool:
    low = (text or "").lower()
    if "game over" in low and "goal not marked" not in low:
        return False
    return any(p in low for p in _UNFINISHED)


def assertion_line(text: str) -> str:
    """The first ``AssertionError:`` line, from that marker through the line end."""
    for line in (text or "").splitlines():
        at = line.find("AssertionError:")
        if at >= 0:
            return line[at:].strip()
    return ""


_FILENAME_BESIDE = re.compile(
    r"(?i)^(?:[A-Za-z0-9_.-]+[\\/])*"
    r"[A-Za-z0-9_.-]+\."
    r"(?:py|pyi|js|jsx|mjs|cjs|ts|tsx|md|json|css|html|rs|go|java|yml|yaml|toml|sql)$"
)


def _filename_beside(text: str, snippet: str) -> str:
    """The filename token immediately before `snippet`, when that token is a file."""
    if not snippet or not text:
        return ""
    at = text.find(snippet)
    if at < 0:
        return ""
    before = text[:at].rstrip(" \t")
    if not before:
        return ""
    line_break = before.rfind("\n")
    if line_break >= 0 and not before[line_break + 1 :].strip():
        token = ""
        for line in reversed(before[:line_break].splitlines()):
            stripped = line.strip()
            if stripped:
                token = stripped.split()[-1]
                break
    else:
        parts = before.split()
        token = parts[-1] if parts else ""
    token = token.strip("`\"'")
    if token and _FILENAME_BESIDE.fullmatch(token):
        return token
    return ""


def _assertion_snippets(text: str) -> list[str]:
    """Distinct ``AssertionError:`` snippets in order.

    A snippet starts at the marker and runs to the next marker or the end
    of that line. A repeat of an earlier snippet is omitted.
    """
    found: list[str] = []
    seen: set[str] = set()
    mark = "AssertionError:"
    for line in (text or "").splitlines():
        start = 0
        while True:
            at = line.find(mark, start)
            if at < 0:
                break
            nxt = line.find(mark, at + len(mark))
            end = nxt if nxt >= 0 else len(line)
            snippet = line[at:end].strip()
            start = nxt if nxt >= 0 else len(line)
            if not snippet or snippet in seen:
                continue
            seen.add(snippet)
            found.append(snippet)
    return found


def _later_assertion_lines(text: str, first: str) -> list[str]:
    """Distinct AssertionError snippets after `first`, in order."""
    if not first:
        return []
    at = (text or "").find(first)
    rest = text[at + len(first) :] if at >= 0 else ""
    seen = {first}
    later: list[str] = []
    for snippet in _assertion_snippets(rest):
        if snippet in seen:
            continue
        seen.add(snippet)
        later.append(snippet)
    return later


def clip_keeping_assertion(text: str, limit: int, *, line: str = "") -> str:
    """At most `limit` characters. AssertionError lines that fit stay inside it.

    The first AssertionError line is kept when it fits. A filename immediately
    beside that line is kept with it when the two together fit in `limit`.
    Later distinct AssertionError lines are kept, in order, while they still
    fit. The first later line that does not fit stays out, and so does every
    line after it. The filename and the first assertion are not dropped to
    make room. A filename that does not fit stays out. The head clip is
    unchanged when that head already holds the first line, when there is no
    such line, or when that line is longer than `limit`. The limit is not
    raised.
    """
    raw = text or ""
    if limit <= 0:
        return ""
    snippet = line or assertion_line(raw)
    if len(raw) <= limit and (not snippet or snippet in raw):
        return raw
    head = raw[:limit]
    if not snippet or snippet in head or len(snippet) > limit:
        return head
    sep = "\n" if "\n" in raw else " "
    tail = snippet
    filename = _filename_beside(raw, snippet)
    if filename:
        both = filename + sep + snippet
        if len(both) <= limit:
            tail = both
    for extra in _later_assertion_lines(raw, snippet):
        candidate = tail + sep + extra
        if len(candidate) > limit:
            break
        tail = candidate
    room = limit - len(tail) - len(sep)
    if room <= 0:
        return tail
    prefix = raw[:room].rstrip()
    if not prefix:
        return tail
    kept = prefix + sep + tail
    if len(kept) > limit:
        return tail
    return kept


def summarize_agent_trace(text: str, *, keep_steps: int = 5) -> str:
    """Keep the goal + last actions + stop reason. Drop the middle click-by-click dump."""
    raw = (text or "").strip()
    if not raw:
        return ""
    lines = raw.splitlines()
    head: list[str] = []
    steps: list[str] = []
    footer: list[str] = []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if s.startswith("Desktop task") or s.startswith("### ") or s.startswith("Plan:"):
            head.append(s[:280])
        elif s.startswith("Step ") or s.startswith("Action:") or s.startswith("→") or s.startswith("  Action:") or s.startswith("  →"):
            steps.append(s[:220])
        elif (
            s.startswith("Loop guard")
            or s.startswith("Stopped")
            or "goal not marked" in s.lower()
            or s.startswith("Time budget")
            or s.startswith("Spend cap")
        ):
            footer.append(s[:240])
    if not head and not steps:
        return clip_keeping_assertion(raw, 600)
    out: list[str] = []
    out.extend(head[:8] or [raw.splitlines()[0][:280]])
    if steps:
        out.append("Recent steps:")
        out.extend(f"  {x}" for x in steps[-keep_steps:])
    out.extend(footer[-3:])
    if desktop_unfinished(raw):
        out.append("Status: unfinished. The desktop goal is still open.")
    return "\n".join(out)


def extract_desktop_goal(text: str) -> Optional[str]:
    m = _GOAL_RE.search(text or "")
    if not m:
        return None
    return (m.group(1) or "").strip()[:800] or None


def infer_thread_from_turns(recent_turns: Optional[list]) -> dict[str, Any]:
    for turn in reversed(recent_turns or []):
        if not isinstance(turn, dict):
            continue
        if (turn.get("role") or "") != "assistant":
            continue
        content = str(turn.get("content") or "")
        if not is_agent_trace(content) and "Desktop task" not in content:
            continue
        goal = extract_desktop_goal(content) or ""
        from agents.lifecycles.task import AgentThreadStatus

        return {
            "last_route": "desktop",
            "last_goal": goal,
            "last_status": (
                AgentThreadStatus.UNFINISHED.value
                if desktop_unfinished(content)
                else AgentThreadStatus.COMPLETE.value
            ),
            "last_summary": summarize_agent_trace(content),
        }
    return {}


def thread_from_state(state: Optional[dict]) -> dict[str, Any]:
    st = state or {}
    route = str(st.get("last_route") or "").strip()
    goal = str(st.get("last_goal") or st.get("goal") or "").strip()
    status = str(st.get("last_status") or "").strip()
    summary = str(st.get("last_summary") or "").strip()
    if not route and not goal:
        return {}
    return {
        "last_route": route,
        "last_goal": goal,
        "last_status": status,
        "last_summary": summary,
    }


def merge_thread(state_thread: dict[str, Any], inferred: dict[str, Any]) -> dict[str, Any]:
    out = dict(inferred or {})
    out.update({k: v for k, v in (state_thread or {}).items() if v})
    return out


def format_thread_context(thread: Optional[dict[str, Any]]) -> str:
    t = thread or {}
    if not t.get("last_route") and not t.get("last_goal"):
        return ""
    lines = ["THREAD CONTEXT (authoritative for this chat):"]
    if t.get("last_route"):
        lines.append(f"Last specialist: {t['last_route']}")
    if t.get("last_goal"):
        lines.append(f"Open goal: {t['last_goal']}")
    if t.get("last_status"):
        lines.append(f"Status: {t['last_status']}")
    if t.get("last_summary"):
        lines.append(t["last_summary"])
    if t.get("last_status") == "unfinished" and (t.get("last_route") or "") == "desktop":
        try:
            from agents.execution_policy import gui_is_armed

            armed = gui_is_armed()
        except Exception:
            armed = False
        if armed:
            lines.append(
                "If the user continues or retries, keep the desktop specialist. "
                "Do not deny screen control while Screen control is on."
            )
        else:
            lines.append(
                "Screen control is Off. Do not claim you can click. "
                "Tell the user to set Settings → Screen control on, then retry."
            )
    return "\n".join(lines)
