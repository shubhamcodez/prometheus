"""Mid-conversation model / provider switch with text+artifact handoff.

KV caches are model-specific. Cross-provider switches cannot reuse QNN / OpenAI /
xAI KV. Continuity is the durable chat transcript, spilled artifacts, and an
extractive handoff pack. A switch is refused while a run or child tool/edit is
in flight for that chat.

The handoff pack is persisted on agent-state and injected once into the next
turn's system block (re-prefill text, not KV reuse).
"""
from __future__ import annotations

import time
from typing import Any, Optional

_ALLOWED = ("openai", "xai", "local", "npu")
_HANDOFF_KEY = "model_switch_handoff"
_LIVE_TOOLISH = frozenset(
    {
        "tool",
        "editing",
        "swe",
        "coding",
        "shell",
        "browser",
        "desktop",
        "mcp",
        "google",
        "finance",
        "write",
        "patch",
    }
)


def normalize_provider(provider: str) -> str:
    raw = (provider or "").strip().lower()
    if raw.startswith("local:"):
        return "local"
    if raw == "npu":
        return "local"
    return raw


def same_family_kv_reuse(
    previous: str,
    target: str,
    *,
    previous_local_model_id: str = "",
    target_local_model_id: str = "",
) -> tuple[bool, str]:
    """KV reuse is only feasible for the exact same local/NPU model family.

    Cross-provider (openai↔xai↔local) and distinct local model ids always miss
    the cache. Same local id on NPU/GGUF may keep an in-process session, but we
    still re-prefill from the text handoff so a restarted runtime stays correct.
    """
    prev = normalize_provider(previous)
    dest = normalize_provider(target)
    if prev != dest:
        return False, "KV is not portable across providers; re-prefill from handoff text."
    if prev in {"openai", "xai"}:
        return False, "Cloud providers do not expose a transferable KV cache to Prometheus."
    if prev == "local":
        a = (previous_local_model_id or "").strip()
        b = (target_local_model_id or "").strip()
        if a and b and a == b:
            return False, (
                "Same local/NPU model family, but session KV is not snapshotted across "
                "switches yet; re-prefill from handoff text (artifacts retained)."
            )
        return False, "Local model id changed; KV dimensions may differ — re-prefill from handoff."
    return False, "KV reuse unavailable; re-prefill from handoff text."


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
        if children or live in _LIVE_TOOLISH or any(tag in live for tag in ("edit", "tool", "write")):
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


def _collect_uris(*texts: str) -> list[str]:
    seen: set[str] = set()
    uris: list[str] = []
    for text in texts:
        if "artifact://" not in (text or ""):
            continue
        for token in str(text).split():
            if not token.startswith("artifact://"):
                continue
            uri = token.rstrip(".,)")
            if uri not in seen:
                seen.add(uri)
                uris.append(uri)
    return uris


def _artifact_previews(uris: list[str], *, limit: int = 4, max_chars: int = 240) -> list[dict[str, str]]:
    """Best-effort short previews so the next model sees spilled context without a tool call."""
    out: list[dict[str, str]] = []
    try:
        from tools.artifact_store import parse_artifact_uri, read_artifact
    except Exception:
        return out
    for uri in uris[:limit]:
        parsed = parse_artifact_uri(uri)
        if not parsed:
            continue
        name, run_id = parsed
        try:
            loaded = read_artifact(name, run_id=run_id, max_chars=max_chars)
        except Exception:
            continue
        if not loaded.get("ok"):
            continue
        body = str(loaded.get("content") or "").strip().replace("\n", " ")
        if len(body) > max_chars:
            body = body[: max_chars - 1] + "…"
        out.append({"uri": uri, "preview": body})
    return out


def build_switch_handoff(chat_id: str, *, keep_recent: int = 8) -> dict[str, Any]:
    """Compact text handoff: extractive compact + recent turns + artifact URIs/previews."""
    from memory.chat_log import compact_sections, recent_chat_turns
    from memory.tokens import estimate_tokens

    sections = compact_sections(chat_id, keep_recent=keep_recent)
    recent_turns = recent_chat_turns(chat_id, limit=keep_recent) if chat_id else []
    older_lines = list(sections.get("older_lines") or [])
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
    uri_texts = [str(line) for line in older_lines]
    uri_texts.extend(str(r.get("content") or "") for r in recent_rows)
    uris = _collect_uris(*uri_texts)
    previews = _artifact_previews(uris)
    summary = "\n".join(str(line) for line in older_lines)
    pack = {
        "chat_id": chat_id,
        "kind": "model_switch_handoff",
        "summary": summary,
        "older_count": int(sections.get("older_count") or 0),
        "recent": recent_rows,
        "artifact_uris": uris,
        "artifact_previews": previews,
        "kv_reuse": False,
        "kv_note": (
            "KV cache is not portable across providers or model families. "
            "The new model re-prefills from this handoff text and may open "
            "artifact:// notes via read_note."
        ),
        "created_at": time.time(),
    }
    blob = summary + "\n" + "\n".join(str(r.get("content") or "") for r in recent_rows)
    pack["approx_tokens"] = estimate_tokens(blob)
    return pack


def persist_switch_handoff(chat_id: str, handoff: dict[str, Any]) -> None:
    """Store the handoff on agent-state so the next turn can re-prefill from it."""
    if not (chat_id or "").strip() or not isinstance(handoff, dict):
        return
    from agents.agent_state import load_state, save_state

    st = load_state(chat_id)
    st["chat_id"] = chat_id
    st[_HANDOFF_KEY] = dict(handoff)
    save_state(st)


def consume_switch_handoff(chat_id: str) -> Optional[dict[str, Any]]:
    """Pop a pending model-switch handoff for ``chat_id`` (one-shot)."""
    if not (chat_id or "").strip():
        return None
    from agents.agent_state import load_state, save_state

    st = load_state(chat_id)
    pack = st.pop(_HANDOFF_KEY, None)
    if pack is None:
        return None
    save_state(st)
    return pack if isinstance(pack, dict) else None


def format_handoff_system_block(handoff: dict[str, Any], *, max_chars: int = 3500) -> str:
    """Render a one-shot system block the new model re-prefills from."""
    if not isinstance(handoff, dict):
        return ""
    lines = [
        "MODEL SWITCH HANDOFF (text continuity only; KV was not transferred).",
        f"Previous summary ({int(handoff.get('older_count') or 0)} older turns compacted):",
        str(handoff.get("summary") or "").strip() or "(none)",
    ]
    recent = handoff.get("recent") or []
    if recent:
        lines.append("Recent turns:")
        for row in recent[-8:]:
            if not isinstance(row, dict):
                continue
            role = str(row.get("role") or "user")
            content = str(row.get("content") or "").strip()
            if len(content) > 500:
                content = content[:499] + "…"
            lines.append(f"- {role}: {content}")
    uris = [str(u) for u in (handoff.get("artifact_uris") or []) if u]
    if uris:
        lines.append("Artifact URIs (load with read_note if needed):")
        lines.extend(f"- {u}" for u in uris[:12])
    for row in handoff.get("artifact_previews") or []:
        if not isinstance(row, dict):
            continue
        uri = str(row.get("uri") or "")
        preview = str(row.get("preview") or "").strip()
        if uri and preview:
            lines.append(f"Preview {uri}: {preview}")
    text = "\n".join(lines).strip()
    if len(text) > max_chars:
        return text[: max_chars - 1] + "…"
    return text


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

    from config import get_local_model_id

    previous = get_llm_provider()
    previous_mid = get_local_model_id() if previous == "local" else ""
    # Persist openai/xai/local in config. npu is a runtime routing alias.
    persist = "local" if target == "npu" else target
    try:
        set_llm_provider(persist)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "provider": previous}

    if persist == "local" and (local_model_id or "").strip():
        set_local_model_id(local_model_id.strip())

    target_mid = (local_model_id or "").strip() or (
        get_local_model_id() if persist == "local" else ""
    )
    kv_ok, kv_note = same_family_kv_reuse(
        previous,
        target,
        previous_local_model_id=previous_mid,
        target_local_model_id=target_mid,
    )

    handoff = build_switch_handoff(chat_id) if chat_id else {
        "kind": "model_switch_handoff",
        "summary": "",
        "recent": [],
        "artifact_uris": [],
        "artifact_previews": [],
        "kv_reuse": False,
        "kv_note": (
            "No chat_id supplied. Transcript continuity is the caller's responsibility. "
            "KV is not reused across providers."
        ),
        "created_at": time.time(),
    }
    handoff["kv_reuse"] = bool(kv_ok)
    handoff["kv_note"] = kv_note
    if chat_id:
        handoff["previous_provider"] = previous
        handoff["provider"] = persist
        handoff["routing_provider"] = target
        persist_switch_handoff(chat_id, handoff)
    return {
        "ok": True,
        "previous_provider": previous,
        "provider": persist,
        "routing_provider": target,
        "chat_id": chat_id or "",
        "handoff": handoff,
        "kv_reuse": bool(kv_ok),
        "kv_note": kv_note,
        "handoff_persisted": bool(chat_id),
    }
