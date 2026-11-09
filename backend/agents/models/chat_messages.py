"""Assemble the chat-completions message list.

History from prompt assembly does not include the current user turn.
That turn is appended here, with office files read as text.
"""
from __future__ import annotations

from typing import Optional

from tools.attachment_text import format_user_content


def build_chat_messages(
    message: str,
    attachment_paths: Optional[list[str]] = None,
    history: Optional[list[dict]] = None,
    system_content: Optional[str] = None,
    *,
    provider: str = "",
    inference_plan: Optional[dict] = None,
) -> list[dict]:
    messages: list[dict] = []
    if system_content and system_content.strip():
        messages.append({"role": "system", "content": system_content.strip()})
    prior: list[dict] = []
    if history:
        for item in history:
            role = (item.get("role") or "user").strip().lower()
            if role not in ("user", "assistant", "system"):
                role = "user"
            content = (item.get("content") or "").strip()
            prior.append({"role": role, "content": content or " "})
    current = (message or "").strip()
    if prior and current and prior[-1]["role"] == "user" and prior[-1]["content"].strip() == current:
        prior = prior[:-1]
    messages.extend(prior)
    if current or attachment_paths or not prior:
        messages.append(
            {
                "role": "user",
                "content": format_user_content(
                    current,
                    attachment_paths,
                    system=system_content or "",
                    history=prior,
                    provider=provider,
                    inference_plan=inference_plan,
                ),
            }
        )
    return messages
