"""Capture explicit remember notes from a user message."""
from __future__ import annotations

import re

_REMEMBER = re.compile(r"^\s*remember(?:\s+that)?\s+(.+)$", re.IGNORECASE | re.DOTALL)


def remember_note_from_message(message: str) -> str:
    match = _REMEMBER.match(message or "")
    if not match:
        return ""
    return match.group(1).strip()


def store_remembered_note(note: str) -> None:
    """Store an explicit remember line in the same fact slot write-back uses."""
    text = (note or "").strip()
    if not text:
        return
    from memory.facts import add_fact
    from memory.writeback import fact_key_for

    add_fact(text, key=fact_key_for(text), source="remember", confidence=0.9)
