"""Ghost (inline) code completion: one short model call, insertion text only."""
from __future__ import annotations

import re
from typing import Any, Optional

MAX_COMPLETION_TOKENS = 200
SOFT_TIMEOUT_SEC = 12.0
_MAX_PREFIX_CHARS = 6000
_MAX_SUFFIX_CHARS = 2000

_SYSTEM = (
    "You complete code at the cursor marked <CURSOR>. "
    "Return ONLY the text to insert at the cursor: no markdown fences, no explanation, "
    "no repeat of existing code. Keep it short (a few lines at most). "
    "If nothing sensible follows, return an empty string."
)

_FENCE_RE = re.compile(r"^```[\w+-]*\n?|\n?```\s*$")


def _path_error(path: Optional[str]) -> Optional[str]:
    """Refuse parent-dir escapes and absolute paths (string check)."""
    raw = (path or "").strip()
    if not raw:
        return None
    norm = raw.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        return "Path must be relative to the linked project."
    if ".." in [seg for seg in norm.split("/") if seg]:
        return "Path escapes the project."
    return None


def _clean(text: str) -> str:
    out = (text or "").replace("\r\n", "\n")
    if out.lstrip().startswith("```"):
        out = _FENCE_RE.sub("", out.strip())
    return out.rstrip() if out.strip() else ""


def complete_inline(
    path: Optional[str],
    prefix: str,
    suffix: str,
    language: Optional[str] = None,
) -> dict[str, Any]:
    """Return ``{ok, completion?, error?}`` for the text between ``prefix`` and ``suffix``."""
    err = _path_error(path)
    if err:
        return {"ok": False, "error": err}
    prefix = prefix or ""
    suffix = suffix or ""
    if not prefix.strip():
        return {"ok": True, "completion": ""}
    prefix = prefix[-_MAX_PREFIX_CHARS:]
    suffix = suffix[:_MAX_SUFFIX_CHARS]

    try:
        from agents.models import chat_completion_limit_kwargs, get_llm_client, should_omit_temperature
        from config import get_llm_api_key, get_llm_provider

        provider = get_llm_provider()
        api_key = get_llm_api_key()
        mod = get_llm_client(provider)
        client = mod._client(api_key)
        model = getattr(mod, "CHAT_MODEL", "gpt-4o")
        lang = (language or "").strip()
        header = f"File: {(path or '').strip() or 'untitled'}" + (f" ({lang})" if lang else "")
        user = f"{header}\n\n{prefix}<CURSOR>{suffix}"
        create_kw: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": user},
            ],
            **chat_completion_limit_kwargs(provider, model, MAX_COMPLETION_TOKENS),
        }
        if not should_omit_temperature(provider, model):
            create_kw["temperature"] = 0.2
        if provider == "local":
            # A taken local slot returns no ghost text. The chat keeps the slot.
            create_kw["wait_for_slot"] = False
        else:
            create_kw["timeout"] = SOFT_TIMEOUT_SEC
        resp = client.chat.completions.create(**create_kw)
        text = (resp.choices[0].message.content or "")
    except Exception as e:  # noqa: BLE001 - surface as a soft failure
        return {"ok": False, "error": str(e) or e.__class__.__name__}
    return {"ok": True, "completion": _clean(text)}
