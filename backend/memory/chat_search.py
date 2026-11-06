"""Search chat titles and message bodies (Codex/Cursor “find that conversation”)."""
from __future__ import annotations

import re
from typing import Any

from memory.chat_log import list_chats, recent_chat_turns, recent_stored_messages


def _find_lower(body: str, needle: str) -> int:
    """Index of needle in body, ignoring case. ASCII needles do not copy body."""
    if not needle:
        return -1
    if needle.isascii():
        match = re.search(re.escape(needle), body, re.IGNORECASE)
        return match.start() if match else -1
    lowered = body.lower()
    return lowered.find(needle)


def _score_chat(chat: dict[str, Any], q: str) -> dict[str, Any] | None:
    title = chat.get("title") or ""
    cid = chat.get("id") or ""
    try:
        messages = recent_stored_messages(cid, 80)
    except Exception:
        return None
    snippet = ""
    score = 0
    title_l = title.lower()
    if q in title_l:
        score += 5
        snippet = title
    for m in messages:
        if not isinstance(m, dict) or (m.get("role") or "") == "tool":
            continue
        body = m.get("content") or ""
        if len(body) > 4000:
            body = body[:4000]
        found = _find_lower(body, q)
        if found >= 0:
            score += 1
            if not snippet:
                start = max(0, found - 40)
                snippet = body[start : start + 160].replace("\n", " ")
            if score >= 12:
                break
    if not score:
        return None
    return {
        "id": cid,
        "title": title or "Chat",
        "snippet": snippet[:200],
        "score": score,
    }


def search_chats(query: str, limit: int = 30) -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    if not q:
        return []
    chats = list_chats()[:2000]
    from parallel_work import map_concurrent

    scored = map_concurrent(lambda chat: _score_chat(chat, q), chats)
    hits = [hit for hit in scored if hit]
    hits.sort(key=lambda x: (-x["score"], x["id"]))
    return hits[:limit]


def extractive_compact(chat_id: str, keep_recent: int = 8) -> str:
    """Visible compact summary without requiring a second model call."""
    from memory.chat_log import compact_sections, dialogue_prefix_for_checkpoint, set_summary_checkpoint

    parts = compact_sections(chat_id, keep_recent)
    if parts["empty"]:
        return "Nothing to compact — this chat is empty."
    lines = ["# Compacted context (visible summary)", ""]
    older_lines = parts["older_lines"]
    if parts["older_count"]:
        lines.append(f"## Earlier ({parts['older_count']} messages, condensed)")
        lines.extend(older_lines)
        if parts["omitted"]:
            lines.append(f"- … {parts['omitted']} older messages omitted")
        lines.append("")
    try:
        covered, prefix = dialogue_prefix_for_checkpoint(chat_id, keep_recent=keep_recent)
        if prefix:
            set_summary_checkpoint(chat_id, covered, prefix)
    except Exception:
        pass
    recent = parts["recent"]
    lines.append(f"## Recent ({parts['recent_count']} messages kept verbatim in the log)")
    for role, text in recent:
        lines.append(f"**{role}:** {text}")
        lines.append("")
    return "\n".join(lines).strip()


_HARNESS_BLOCK = re.compile(r"Coding harness:.*?User request:\s*", re.DOTALL)
_HARNESS_TAIL = re.compile(r"\n*Edit only when the user asked to change something\. A question is read-only\.\s*")


def _public_text(text: str) -> str:
    """Drop prompt scaffolding (coding-harness context, subagent skill briefs) from recap text (QA-19)."""
    from tools.skills import display_goal

    out = _HARNESS_BLOCK.sub("", text or "")
    out = _HARNESS_TAIL.sub("\n", out)
    return display_goal(out)


def recap_markdown(chat_id: str, extra: str = "") -> str:
    """Codex/Claude-style /recap: structured recovery, not a transcript dump."""
    from memory.chat_log import recap_snapshot

    snap = recap_snapshot(chat_id)
    last_user = _public_text(snap["last_user"]) or "(none)"
    last_bot = _public_text(snap["last_assistant"]) or "(none)"
    extra = _public_text(extra)
    files = snap["files"]
    lines = [
        "# Recap",
        "",
        f"**chat_id:** `{chat_id}`",
        f"**turns:** {snap['total']}  (user {snap['users']} / assistant {snap['assistants']})",
        "",
        "## Current task",
        last_user[:800] or "(none)",
        "",
        "## Last assistant result",
        last_bot[:1200] or "(none)",
        "",
        "## Files touched in this thread",
        ("- " + "\n- ".join(files)) if files else "- (none recorded)",
        "",
        "## Next step",
        "Resume the current task, or say `/btw …` for a side question that stays out of the main plan.",
        "",
    ]
    if extra.strip():
        lines.extend(["## Agent state", extra.strip(), ""])
    return "\n".join(lines).strip()


def handoff_markdown(chat_id: str, extra: str = "") -> str:
    msgs = recent_chat_turns(chat_id, 24)
    lines = [
        "# Prometheus session handoff",
        "",
        "Paste this into a new chat (or another tool) so you do not re-explain the thread.",
        "",
        f"**chat_id:** `{chat_id}`",
        "",
        "## Decisions and last exchanges",
        "",
    ]
    for m in msgs[-24:]:
        role = m.get("role") or "user"
        if role == "tool":
            continue
        text = (m.get("content") or "").strip()
        if not text:
            continue
        lines.append(f"### {role}")
        lines.append(text[:2500])
        lines.append("")
    if extra.strip():
        lines.append("## Extra")
        lines.append(extra.strip())
    return "\n".join(lines).strip()
