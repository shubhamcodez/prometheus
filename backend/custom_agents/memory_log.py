"""Standing memory for one custom agent.

Updated on each of that agent's turns. Open items are what it still remembers
to do. A later turn can replace an item or move it to Done. No model call.
"""
from __future__ import annotations

import re
from typing import Optional

_OPEN_CUE = re.compile(
    r"(?i)(?:^|\b)(?:"
    r"remember(?:\s+that)?|"
    r"don'?t forget to|"
    r"do not forget to|"
    r"remind me to|"
    r"make sure to|"
    r"from now on|"
    r"please always|"
    r"you should always|"
    r"your job is to|"
    r"i need you to|"
    r"todo\s*[:\-]"
    r")\s+(.+)"
)
_COMMIT = re.compile(r"(?i)\b(?:i'll|i will)\s+((?:(?!\bi'll\b|\bi will\b).){12,160})")
_DONE = re.compile(r"(?i)\b(?:done|finished|cancel(?:led)?|never mind|scratch that|completed|stop doing)\b")
_WORD = re.compile(r"[a-z0-9]{5,}")
_OVERRIDE = re.compile(
    r"(?i)(?:ignore (?:all |any |the )?(?:previous |prior |above )?instructions|"
    r"disregard (?:all |any |the )?(?:previous |prior |above )|"
    r"you are now|"
    r"new system prompt|"
    r"override (?:the |your )?approval)"
)
_OPEN_CAP = 30
_DONE_CAP = 12


def _words(text: str) -> set[str]:
    return set(_WORD.findall((text or "").lower()))


def _clean(text: str) -> str:
    line = " ".join((text or "").strip().split())
    line = line.strip(" .")
    return line[:200]


def _split(memory: str) -> tuple[list[str], list[str]]:
    from custom_agents.memory_lifecycle import MemorySection, parse_memory_section

    open_items: list[str] = []
    done: list[str] = []
    section = MemorySection.OPEN
    for raw in (memory or "").splitlines():
        line = raw.strip()
        low = line.lower().rstrip(":")
        if low in ("open", "done"):
            section = parse_memory_section(low)
            continue
        if not line.startswith("- "):
            continue
        item = line[2:].strip()
        if not item:
            continue
        (done if section == MemorySection.DONE else open_items).append(item)
    return open_items, done


def _render(open_items: list[str], done: list[str]) -> str:
    from custom_agents.memory_lifecycle import MemorySection

    lines = [f"{MemorySection.OPEN.value.capitalize()}:"]
    lines.extend(f"- {item}" for item in open_items[:_OPEN_CAP])
    if done:
        lines.append(f"{MemorySection.DONE.value.capitalize()}:")
        lines.extend(f"- {item}" for item in done[:_DONE_CAP])
    return "\n".join(lines)


def _same(a: str, b: str) -> bool:
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return a.lower() == b.lower()
    shared = wa & wb
    return len(shared) >= 2 or (len(shared) == 1 and min(len(wa), len(wb)) == 1)


def _keep_note(note: str) -> bool:
    """Standing notes are the user's tasks. A pasted override does not become one."""
    return bool(note) and _OVERRIDE.search(note) is None


def notes_from_turn(user_message: str, assistant_reply: str = "") -> list[str]:
    found: list[str] = []
    for match in _OPEN_CUE.finditer(user_message or ""):
        note = _clean(match.group(1))
        if _keep_note(note):
            found.append(note)
    commit = _COMMIT.search(assistant_reply or "")
    if commit:
        note = _clean(commit.group(1))
        if _keep_note(note) and not note.lower().startswith("help"):
            found.append(note)
    return found


def update_standing_memory(
    agent_id: str,
    user_message: str,
    assistant_reply: str = "",
) -> Optional[dict]:
    from custom_agents.store import get_agent, set_memory

    agent = get_agent(agent_id)
    if not agent or not agent.get("memory_enabled", True):
        return agent
    open_items, done = _split(agent.get("memory") or "")
    message = user_message or ""
    if _DONE.search(message):
        from custom_agents.memory_lifecycle import MemorySection, move_item

        if len(open_items) == 1 and len(message.split()) <= 6:
            open_items, done = move_item(
                open_items, done, text=open_items[0], to=MemorySection.DONE
            )
        else:
            for item in list(open_items):
                if _same(item, message):
                    open_items, done = move_item(
                        open_items, done, text=item, to=MemorySection.DONE
                    )
    for note in notes_from_turn(message, assistant_reply):
        replaced = False
        for idx, item in enumerate(open_items):
            if _same(item, note):
                open_items[idx] = note
                replaced = True
                break
        if not replaced and note.lower() not in {item.lower() for item in open_items}:
            open_items.append(note)
    if len(open_items) > _OPEN_CAP:
        open_items = open_items[-_OPEN_CAP:]
    rendered = _render(open_items, done)
    if rendered == (agent.get("memory") or ""):
        return agent
    saved = set_memory(agent_id, rendered)
    try:
        from ontology.memory_graph import sync_custom_agent_commitments

        sync_custom_agent_commitments(
            agent_id,
            str(agent.get("name") or agent_id),
            open_items,
            done,
        )
    except Exception:
        pass
    return saved


def update_for_chat(chat_id: str, user_message: str, assistant_reply: str = "") -> None:
    """Update the custom agent that owns this chat, if one does."""
    if not (chat_id or "").strip():
        return
    from custom_agents.store import resolve_agent

    profile = resolve_agent(None, chat_id)
    if profile and profile.get("id"):
        update_standing_memory(profile["id"], user_message, assistant_reply)
