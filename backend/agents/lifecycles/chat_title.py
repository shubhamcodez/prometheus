"""Chat title: a placeholder until the first real user line names it."""
from __future__ import annotations

from enum import StrEnum

# `create_new_chat` writes this before any user line. Empty is the same phase.
PLACEHOLDER_TITLE = "New chat"


class ChatTitlePhase(StrEnum):
    PLACEHOLDER = "placeholder"
    NAMED = "named"


def classify_chat_title(title: object) -> ChatTitlePhase:
    text = str(title or "").strip()
    if text in ("", PLACEHOLDER_TITLE):
        return ChatTitlePhase.PLACEHOLDER
    return ChatTitlePhase.NAMED


def chat_title_is_placeholder(title: object) -> bool:
    return classify_chat_title(title) == ChatTitlePhase.PLACEHOLDER
