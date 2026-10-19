"""Turn a free-text brief into a custom-agent profile (LLM when available, else heuristics)."""
from __future__ import annotations

import json
import re
from typing import Any

_PREFIXES = (
    "i need an agent that ",
    "i need an agent to ",
    "i need a bot that ",
    "i need a bot to ",
    "create an agent that ",
    "create an agent to ",
    "an agent that ",
    "an agent to ",
    "a bot that ",
    "a bot to ",
    "help me ",
    "i want ",
    "please ",
)


def heuristic_draft(brief: str) -> dict[str, Any]:
    text = (brief or "").strip()
    if not text:
        return {
            "name": "New Agent",
            "title": "",
            "description": "",
            "emoji": "✦",
            "approval_boundary": (
                "Never send external messages, spend money, delete data, or change production systems without approval."
            ),
        }
    first = text.split("\n")[0].strip()
    low = first.lower()
    for p in _PREFIXES:
        if low.startswith(p):
            first = first[len(p) :].strip()
            low = first.lower()
            break
    first = first[:1].upper() + first[1:] if first else "New Agent"
    name = first[:48].rstrip(" .,;:") or "New Agent"
    if len(name) > 40:
        cut = name.rsplit(" ", 1)[0]
        if 12 <= len(cut) <= 40:
            name = cut
    return {
        "name": name,
        "title": name[:80],
        "description": text[:4000],
        "emoji": "✦",
        "approval_boundary": (
            "Never send external messages, spend money, delete data, or change production systems without approval."
        ),
        "skill_name": "role-playbook",
        "skill_description": f"How to do this job: {name}. Use on every assigned task unless a more specific skill applies.",
        "skill_body": (
            f"# {name}\n\n## When to use\n\nFollow this playbook for work that matches the brief.\n\n"
            f"## Brief from the user\n\n{text[:2500]}\n\n"
            "## Steps\n\n"
            "1. Restate the outcome and the approval boundary.\n"
            "2. Use knowledge files and allowed tools. Do not invent source facts.\n"
            "3. Produce a reviewable result: facts, assumptions, actions taken, and anything waiting for approval.\n"
            "4. If a required source is missing, report the gap instead of using stale memory.\n"
        ),
    }


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    s = (raw or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```\s*$", "", s).strip()
    try:
        data = json.loads(s)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", s)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None


def draft_profile_from_brief(brief: str) -> dict[str, Any]:
    """Best-effort structured profile. Never raises — falls back to heuristics."""
    fallback = heuristic_draft(brief)
    text = (brief or "").strip()
    if not text:
        return fallback
    try:
        from config import get_llm_api_key, get_llm_provider
        from agents.models import get_llm_client

        provider = get_llm_provider()
        api_key = get_llm_api_key()
        client = get_llm_client(provider)
        raw = client.chat(
            api_key,
            text,
            None,
            history=None,
            system_content=(
                "You design a single custom AI agent from the user's brief. "
                "Reply with ONLY a JSON object, no markdown:\n"
                "{"
                '"name": "2-5 word teammate name",'
                '"title": "short job title",'
                '"emoji": "one emoji",'
                '"description": "operational job: ownership, working style, what to produce",'
                '"approval_boundary": "what must never happen without user approval",'
                '"skill_name": "role-playbook",'
                '"skill_description": "what the skill does and when to use it",'
                '"skill_body": "markdown playbook with When to use, Steps, What requires approval"'
                "}\n"
                "Give the agent one clear job, not a general helper. Keep name under 40 characters."
            ),
        )
        data = _parse_json_object(raw or "")
        if not data:
            return fallback
        out = dict(fallback)
        for key in (
            "name",
            "title",
            "emoji",
            "description",
            "approval_boundary",
            "skill_name",
            "skill_description",
            "skill_body",
        ):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                out[key] = val.strip()
        out["name"] = (out.get("name") or "New Agent")[:80]
        out["emoji"] = (out.get("emoji") or "✦")[:8]
        return out
    except Exception:
        return fallback
