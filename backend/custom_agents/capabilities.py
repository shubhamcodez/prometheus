"""Admitted capabilities for custom-agent chats and peer delegation (F23).

Specialist tool grants (coding, finance, …) filter the supervisor plan.
Chat tool families (web search, weather, sandbox, workspace read, GitHub
issues) are a separate layer: a custom-agent chat must admit them explicitly
instead of treating the specialist list as the chat-tool allow-list.

Peer delegation uses the intersection of caller and peer specialist grants.
A prompt-only completion is labeled as such and is never presented as
tool-executed work.
"""
from __future__ import annotations

from typing import Iterable, Optional

# Names accepted by tools/runner.run_tools_for_turn.
CHAT_TOOL_FAMILIES: frozenset[str] = frozenset(
    {
        "python_sandbox",
        "web_search",
        "weather",
        "workspace_read",
        "github_issue",
    }
)

SPECIALIST_TOOLS: frozenset[str] = frozenset(
    {
        "coding",
        "finance",
        "desktop",
        "browser",
        "shell",
        "google",
        "mcp",
        "send",
        "delete",
    }
)

_CHAT_LABELS = {
    "python_sandbox": "sandbox",
    "web_search": "web search",
    "weather": "weather",
    "workspace_read": "workspace read",
    "github_issue": "GitHub issues",
}


def normalize_tools(tools: Optional[Iterable[str]]) -> list[str]:
    """Stable unique tool names, preserving first-seen order."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in tools or []:
        name = str(raw or "").strip().lower()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def specialist_grants(tools: Optional[Iterable[str]]) -> list[str]:
    """Specialist runtimes that may appear on a supervisor plan."""
    return [name for name in normalize_tools(tools) if name in SPECIALIST_TOOLS]


def admitted_chat_tools(profile_tools: Optional[Iterable[str]] = None) -> Optional[set[str]]:
    """Allow-list for ``run_tools_for_turn``.

    ``None`` means unrestricted (plain chat with no custom agent).
    When a custom-agent tool list is present (even empty), every chat tool
    family is explicitly admitted. Specialist names on the profile do not
    gate chat tools — that mismatch is F23.
    """
    if profile_tools is None:
        return None
    admitted = set(CHAT_TOOL_FAMILIES)
    for name in normalize_tools(profile_tools):
        if name in CHAT_TOOL_FAMILIES:
            admitted.add(name)
    return admitted


def intersect_capabilities(
    parent_tools: Optional[Iterable[str]],
    peer_tools: Optional[Iterable[str]],
) -> list[str]:
    """Child specialist grants = intersection of parent and peer (I-02)."""
    parent = set(specialist_grants(parent_tools))
    return [name for name in specialist_grants(peer_tools) if name in parent]


def has_specialist_grants(tools: Optional[Iterable[str]]) -> bool:
    return bool(specialist_grants(tools))


def describe_chat_tools() -> str:
    labels = [_CHAT_LABELS.get(name, name) for name in sorted(CHAT_TOOL_FAMILIES)]
    return ", ".join(labels)


def format_delegation_header(
    peer_name: str,
    grants: Optional[Iterable[str]] = None,
    *,
    mode: str,
) -> str:
    """Honest UX for peer results.

    ``mode`` is ``typed`` (child ran with admitted specialist grants) or
    ``prompt_only`` (no shared grants; completion is not tool-executed work).
    """
    name = (peer_name or "Peer").strip() or "Peer"
    granted = specialist_grants(grants)
    if mode == "typed":
        if granted:
            return f"{name} reports (tools: {', '.join(granted)}):\n\n"
        return f"{name} reports:\n\n"
    return (
        f"{name} replies (prompt-only; no shared tool grants — "
        "this is not tool-executed work):\n\n"
    )
