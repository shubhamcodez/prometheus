"""Mid-conversation model / provider switch with text+artifact handoff.

KV caches are model-specific. Cross-provider switches cannot reuse QNN / OpenAI /
xAI KV. Continuity is the durable chat transcript, spilled artifacts, and an
extractive handoff pack. A switch is refused while a run or child tool/edit is
in flight for that chat.
"""
from __future__ import annotations

from typing import Any, Optional

_ALLOWED = ("openai", "xai", "local", "npu")


def switch_blocked_reason(chat_id: str = "", run_id: Optional[str] = None) -> Optional[str]:
    """Return a human reason when a mid-conversation switch must wait."""
    from agents import run_control

    active = run_control.list_active(chat_id or None)
    if run_id:
        active = [row for row in active if row.get("run_id") == run_id] or active
    for row in active:
        status = str(row.get("status") or "")
        if status != "running":
            continue
        children = row.get("children") or []
        live = str(row.get("live_status") or "").strip().lower()
        if children or live in {"tool", "editing", "swe", "coding", "shell", "browser", "desktop"}:
            return (
                "A tool or edit is in flight for this chat. "
                "Finish or stop the run before switching models."
            )
        # Any live run still blocks: supervisor/graph may mutate state mid-turn.
        return (
            "A run is still active for this chat. "
            "Wait for it to finish (or stop it) before switching models."
        )
    return None


def build_switch_handoff(chat_id: str, *, keep_recent: int = 8) -> dict[str, Any]:
    """Compact text handoff: extractive compact + recent turns + artifact URIs."""
    from memory.chat_log import compact_sections, recent_chat_turns
    from memory.tokens import estimate_tokens

    sections = compact_sections(chat_id, keep_recent=keep_recent)
    recent_turns = recent_chat_turns(chat_id, limit=keep_recent) if chat_id else []
    artifact_uris: list[str] = []
    for turn in recent_turns or []:
        text = str((turn or {}).get("content") or "")
        if "artifact://" in text:
            for token in text.split():
                if token.startswith("artifact://"):
                    artifact_uris.append(token.rstrip(".,)"))
    older_lines = list(sections.get("older_lines") or [])
    for line in older_lines:
        if "artifact://" in str(line):
            for token in str(line).split():
                if token.startswith("artifact://"):
                    artifact_uris.append(token.rstrip(".,)"))
    seen: set[str] = set()
    uris: list[str] = []
    for uri in artifact_uris:
        if uri not in seen:
            seen.add(uri)
            uris.append(uri)

    summary = "\n".join(str(line) for line in older_lines)
    recent_rows = []
    for item in sections.get("recent") or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            recent_rows.append({"role": item[0], "content": item[1]})
        elif isinstance(item, dict):
            recent_rows.append(
                {"role": item.get("role") or "user", "content": item.get("content") or ""}
            )
    if not recent_rows:
        recent_rows = [
            {"role": t.get("role") or "user", "content": t.get("content") or ""}
            for t in (recent_turns or [])
            if isinstance(t, dict)
        ]
    pack = {
        "chat_id": chat_id,
        "kind": "model_switch_handoff",
        "summary": summary,
        "older_count": int(sections.get("older_count") or 0),
        "recent": recent_rows,
        "artifact_uris": uris,
        "kv_reuse": False,
        "kv_note": (
            "KV cache is not portable across providers or model families. "
            "The new model re-prefills from this handoff text and may open "
            "artifact:// chunks via read_chunks / open_relevant."
        ),
    }
    blob = summary + "\n" + "\n".join(str(r.get("content") or "") for r in recent_rows)
    pack["approx_tokens"] = estimate_tokens(blob)
    return pack


def switch_provider(
    provider: str,
    *,
    chat_id: str = "",
    run_id: Optional[str] = None,
    local_model_id: Optional[str] = None,
    force: bool = False,
) -> dict[str, Any]:
    """Switch the process LLM provider after an optional in-flight check.

    Continuity for the open chat is a handoff pack (not KV). ``npu`` is accepted
    as an alias that selects the local NPU runtime path via provider=local +
    the installed QNN/GenieX model when available; callers may also pass
    provider=npu for routing helpers that already understand it.
    """
    from config import get_llm_provider, set_llm_provider, set_local_model_id

    target = (provider or "").strip().lower()
    if target.startswith("local:"):
        local_model_id = target.split(":", 1)[1] or local_model_id
        target = "local"
    if target not in _ALLOWED:
        return {
            "ok": False,
            "error": f"provider must be one of {', '.join(_ALLOWED)}",
            "provider": get_llm_provider(),
        }

    if not force:
        blocked = switch_blocked_reason(chat_id, run_id=run_id)
        if blocked:
            return {
                "ok": False,
                "blocked": True,
                "error": blocked,
                "provider": get_llm_provider(),
            }

    previous = get_llm_provider()
    # Persist openai/xai/local in config. npu is a runtime routing alias.
    persist = "local" if target == "npu" else target
    try:
        set_llm_provider(persist)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "provider": previous}

    if persist == "local" and (local_model_id or "").strip():
        set_local_model_id(local_model_id.strip())

    handoff = build_switch_handoff(chat_id) if chat_id else {
        "kind": "model_switch_handoff",
        "summary": "",
        "recent": [],
        "artifact_uris": [],
        "kv_reuse": False,
        "kv_note": (
            "No chat_id supplied. Transcript continuity is the caller's responsibility. "
            "KV is not reused across providers."
        ),
    }
    return {
        "ok": True,
        "previous_provider": previous,
        "provider": persist,
        "routing_provider": target,
        "chat_id": chat_id or "",
        "handoff": handoff,
        "kv_reuse": False,
    }
