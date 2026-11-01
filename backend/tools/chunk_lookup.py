"""Pick the stored chunks that might answer the question, then load those.

A long note is a catalog of previews. The model names the ids it wants.
Those bodies, and only those, come back beside the current question.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Optional

_PICKS = re.compile(r"c\d{2}", re.IGNORECASE)
_MAX_PICKS = 4


def parse_picks(text: str, valid: set[str]) -> list[str]:
    """Ids from a JSON reply. A dump of the whole catalog is not a selection."""
    raw = text or ""
    start = raw.find("{")
    end = raw.rfind("}")
    ids: list[str] = []
    if start >= 0 and end > start:
        blob = raw[start : end + 1]
        try:
            parsed = json.loads(blob)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            values = parsed.get("chunks") or parsed.get("ids") or []
            if isinstance(values, list):
                ids = [str(item).lower() for item in values]
        if not ids:
            ids = [match.group(0).lower() for match in _PICKS.finditer(blob)]
    ids = [chunk_id for chunk_id in ids if chunk_id in valid]
    # Keep order, drop duplicates.
    seen: list[str] = []
    for chunk_id in ids:
        if chunk_id not in seen:
            seen.append(chunk_id)
    if len(seen) > 6:
        return []
    return seen[:_MAX_PICKS]


def overlap_picks(question: str, rows: list[dict[str, str]], *, limit: int = _MAX_PICKS) -> list[str]:
    """Preview words shared with the question, highest overlap first."""
    words = {w for w in re.split(r"[^a-z0-9]+", (question or "").lower()) if len(w) > 3}
    scored: list[tuple[int, str]] = []
    for row in rows:
        preview = str(row.get("preview") or "")
        tokens = {w for w in re.split(r"[^a-z0-9]+", preview.lower()) if len(w) > 3}
        score = len(words & tokens)
        if score:
            scored.append((score, str(row["id"])))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [chunk_id for _score, chunk_id in scored[:limit]]


def complete_for(provider: str, api_key: str, messages: list[dict[str, str]]) -> str:
    """One short completion on the same provider as the turn."""
    if (provider or "").strip().lower() == "npu" or not (api_key or "").strip():
        from agents.npu_runtime import generate

        return generate(messages, max_new_tokens=64)
    from agents.models import get_llm_client

    module = get_llm_client(provider)
    if not hasattr(module, "chat"):
        from agents.npu_runtime import generate

        return generate(messages, max_new_tokens=64)
    system = ""
    user = ""
    for message in messages:
        if message.get("role") == "system":
            system = message.get("content") or ""
        else:
            user = message.get("content") or user
    return module.chat(api_key, user, None, None, system or None)


def _model_ok(api_key: str) -> bool:
    key = (api_key or "").strip().lower()
    return bool(key) and not key.startswith("test") and key not in {"gold", "fake"}


def select_chunks(
    question: str,
    rows: list[dict[str, str]],
    *,
    provider: str = "",
    api_key: str = "",
    complete: Optional[Callable[[list[dict[str, str]]], str]] = None,
) -> tuple[list[str], str]:
    """Return ``(chunk ids, how)``. ``how`` is ``model`` or ``overlap``."""
    valid = {str(row["id"]) for row in rows}
    catalog = "\n".join(f"{row['id']} {row.get('preview') or ''}".rstrip() for row in rows)
    messages = [
        {
            "role": "system",
            "content": (
                "Reply with JSON only: {\"chunks\":[\"c01\",\"c15\"]}. "
                "Choose at most 4 chunk ids whose previews could help answer. "
                "Skip chunks that are only filler."
            ),
        },
        {"role": "user", "content": f"Question:\n{question}\n\nChunks:\n{catalog}"},
    ]
    raw = ""
    if complete is not None:
        raw = complete(messages) or ""
    elif _model_ok(api_key) or (provider or "").strip().lower() == "npu":
        try:
            raw = complete_for(provider, api_key, messages) or ""
        except Exception:
            raw = ""
    picked = parse_picks(raw, valid)
    if picked:
        return picked, "model"
    return overlap_picks(question, rows), "overlap"


def load_selected(
    parent: str,
    chunk_ids: list[str],
    *,
    run_id: Optional[str] = None,
) -> str:
    from tools.artifact_store import read_chunks

    loaded = read_chunks(parent, chunk_ids, run_id=run_id)
    if not loaded.get("ok"):
        return ""
    return str(loaded.get("content") or "")


def open_relevant(
    question: str,
    catalog_text: str,
    *,
    provider: str = "",
    api_key: str = "",
    complete: Optional[Callable[[list[dict[str, str]]], str]] = None,
) -> dict[str, Any]:
    """Select from a catalog already stored on disk and return those chunk bodies."""
    from tools.artifact_store import parse_catalog

    parent, run_id, rows = parse_catalog(catalog_text or "")
    if not parent or not rows:
        return {"ok": False, "chunks": [], "content": "", "how": ""}
    picked, how = select_chunks(
        question, rows, provider=provider, api_key=api_key, complete=complete
    )
    content = load_selected(parent, picked, run_id=run_id) if picked else ""
    return {
        "ok": bool(content),
        "name": parent,
        "run_id": run_id,
        "chunks": picked,
        "how": how,
        "content": content,
    }


def gather_long_turns(
    question: str,
    turns: list[dict],
    *,
    provider: str = "",
    api_key: str = "",
    complete: Optional[Callable[[list[dict[str, str]]], str]] = None,
) -> dict[str, Any]:
    """Chunk the newest long turn, pick the relevant pieces, and load them."""
    from tools.artifact_store import INLINE_CHARS, prompt_handle
    import hashlib

    chosen = None
    for turn in reversed(turns or []):
        content = str((turn or {}).get("content") or "")
        if len(content) > INLINE_CHARS:
            chosen = content
            break
    if not chosen:
        return {"ok": False, "chunks": [], "content": "", "how": ""}
    digest = hashlib.sha256(chosen.encode("utf-8", errors="replace")).hexdigest()[:12]
    catalog = prompt_handle(chosen, name=f"msg-{digest}.txt", run_id="chat")
    opened = open_relevant(question, catalog, provider=provider, api_key=api_key, complete=complete)
    opened["catalog"] = catalog
    return opened
