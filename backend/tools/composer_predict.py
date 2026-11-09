"""Suggest the user's next chat message after an assistant reply.

Tab accepts the suggestion as an editable draft and does not send it — the same
gesture Codex ships as composer predictions. Guardrails: empty when the
composer already has text, soft-fail on model errors, and never invent a
permission confirm.
"""
from __future__ import annotations

import re
from typing import Any

MAX_COMPLETION_TOKENS = 80
_MAX_TURNS = 12
_MAX_CHARS = 6_000
_MAX_SUGGESTION = 280

_SYSTEM = (
    "You suggest the user's next message in a desktop assistant chat. "
    "Return ONLY that message text: one short line or two at most, no quotes, "
    "no markdown fences, no explanation. It must be something the user might "
    "type next — a follow-up question, a refinement, or a clear next step. "
    "Do not invent a permission grant (Allow, Confirm, Yes do it). "
    "If nothing useful follows, return an empty string."
)

_FENCE_RE = re.compile(r"^```[\w+-]*\n?|\n?```\s*$")
_BAD = re.compile(
    r"(?i)^\s*(yes[,.]?\s*)?(allow|confirm|approve|proceed|do it|go ahead)\b"
)


def _clean(text: str) -> str:
    out = (text or "").replace("\r\n", "\n").strip()
    if out.startswith("```"):
        out = _FENCE_RE.sub("", out).strip()
    if out.startswith('"') and out.endswith('"') and len(out) > 1:
        out = out[1:-1].strip()
    if out.startswith("'") and out.endswith("'") and len(out) > 1:
        out = out[1:-1].strip()
    out = " ".join(out.split())
    if len(out) > _MAX_SUGGESTION:
        out = out[: _MAX_SUGGESTION - 1].rstrip() + "…"
    if _BAD.match(out):
        return ""
    return out


def predict_next_message(
    chat_id: str,
    *,
    composer_text: str = "",
) -> dict[str, Any]:
    """Return ``{ok, suggestion?, error?}`` for the open chat."""
    from config import get_composer_predictions

    if not get_composer_predictions().get("enabled", True):
        return {"ok": True, "suggestion": "", "disabled": True}
    if (composer_text or "").strip():
        return {"ok": True, "suggestion": ""}
    cid = (chat_id or "").strip()
    if not cid:
        return {"ok": False, "error": "chat_id required"}

    try:
        from memory.chat_log import recent_dialogue_turns

        turns = recent_dialogue_turns(cid, limit=_MAX_TURNS)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if not turns:
        return {"ok": True, "suggestion": ""}
    if str(turns[-1].get("role") or "") != "assistant":
        return {"ok": True, "suggestion": ""}

    lines: list[str] = []
    for turn in turns:
        role = str(turn.get("role") or "")
        content = str(turn.get("content") or "").strip()
        if role not in {"user", "assistant"} or not content:
            continue
        if content.startswith("/"):
            continue
        clipped = content if len(content) <= 500 else content[:499] + "…"
        lines.append(f"{role}: {clipped}")
    transcript = "\n".join(lines)
    if not transcript.strip():
        return {"ok": True, "suggestion": ""}
    if len(transcript) > _MAX_CHARS:
        transcript = transcript[-_MAX_CHARS:]

    try:
        from agents.models import chat_completion_limit_kwargs, get_llm_client, should_omit_temperature
        from config import get_llm_api_key, get_llm_provider

        provider = get_llm_provider()
        api_key = get_llm_api_key()
        mod = get_llm_client(provider)
        client = mod._client(api_key)
        model = getattr(mod, "CHAT_MODEL", "gpt-4o")
        create_kw: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": _SYSTEM},
                {
                    "role": "user",
                    "content": (
                        "Recent dialogue:\n"
                        f"{transcript}\n\n"
                        "Suggest the user's next message:"
                    ),
                },
            ],
            **chat_completion_limit_kwargs(provider, model, MAX_COMPLETION_TOKENS),
        }
        if not should_omit_temperature(provider, model):
            create_kw["temperature"] = 0.4
        if provider == "local":
            # A taken local slot returns no suggestion. The chat keeps the slot.
            create_kw["wait_for_slot"] = False
        resp = client.chat.completions.create(**create_kw)
        raw = ""
        try:
            raw = resp.choices[0].message.content or ""
        except Exception:
            raw = ""
        return {"ok": True, "suggestion": _clean(raw)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200], "suggestion": ""}
