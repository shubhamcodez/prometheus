"""Mid-conversation model / provider switch with sealed text+artifact handoff.

KV caches are model-specific. Cross-provider switches cannot reuse QNN / OpenAI /
xAI KV. GenieX and llama-server chat APIs do not export KV blobs; in-process
QNN ``past_key_values`` are session-local and cos_cache position-coupled.
Continuity is a *sealed* extractive handoff pack (stable sha256) forced through
re-prefill on the destination model, plus spilled artifacts. See
``agents/kv_continuity.py``.

A switch is refused while a run or child tool/edit is in flight for that chat.
"""
from __future__ import annotations

import time
from typing import Any, Optional

_ALLOWED = ("openai", "xai", "anthropic", "deepseek", "glm", "kimi", "local", "npu")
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
    if raw == "claude":
        return "anthropic"
    if raw in ("zai", "z.ai"):
        return "glm"
    if raw == "moonshot":
        return "kimi"
    return raw


def same_family_kv_reuse(
    previous: str,
    target: str,
    *,
    previous_local_model_id: str = "",
    target_local_model_id: str = "",
) -> tuple[bool, str]:
    """Raw KV reuse is not available on this stack — even same local/NPU family.

    Cross-provider (openai↔xai↔local) never shares KV. GenieX/llama-server expose
    no KV export. QNN ONNX past_key_values cannot leave the live HTP session.
    Same-family continuity is sealed handoff + forced re-prefill
    (``prefix_cache_mode=sealed_reprefill``), not tensor restore.
    """
    prev = normalize_provider(previous)
    dest = normalize_provider(target)
    if prev != dest:
        return False, (
            "KV is not portable across providers; sealed handoff is force-re-prefaced "
            "on the destination model."
        )
    if prev in {"openai", "xai", "anthropic", "deepseek", "glm", "kimi"}:
        return False, "Cloud providers do not expose a transferable KV cache to Prometheus."
    if prev == "local":
        a = (previous_local_model_id or "").strip()
        b = (target_local_model_id or "").strip()
        if a and b and a == b:
            return False, (
                "Same local/NPU model family, but GenieX/llama/QNN do not offer portable "
                "KV snapshot+restore; continuity is sealed handoff forced re-prefill "
                "(artifacts retained)."
            )
        return False, "Local model id changed; KV dimensions may differ — sealed re-prefill."
    return False, "KV reuse unavailable; sealed handoff forced re-prefill."


def switch_blocked_reason(chat_id: str = "", run_id: Optional[str] = None) -> Optional[str]:
    """Return a human reason when a mid-conversation switch must wait.

    Blocks while any run for the chat is ``running``, with a sharper message when
    a child tool/edit is live or ``live_status`` looks toolish. Callers must not
    switch models mid-tool — the next turn would race the in-flight mutation.
    """
    from agents import run_control
    from agents.lifecycles.model_switch import ModelSwitchGate, classify_model_switch_gate
    from agents.lifecycles.run import ChildRunStatus, parse_child_status

    active = run_control.list_active(chat_id or None)
    if run_id:
        active = [row for row in active if row.get("run_id") == run_id] or active
    for row in active:
        gate = classify_model_switch_gate(row)
        if gate == ModelSwitchGate.ALLOWED:
            continue
        children = [
            c
            for c in (row.get("children") or [])
            if parse_child_status((c or {}).get("status"), default=ChildRunStatus.COMPLETE)
            in {ChildRunStatus.RUNNING, ChildRunStatus.ACTIVE}
            or not str((c or {}).get("status") or "").strip()
        ]
        live = str(row.get("live_status") or "").strip().lower()
        toolish = live in _LIVE_TOOLISH or any(tag in live for tag in ("edit", "tool", "write", "patch"))
        if gate == ModelSwitchGate.BLOCKED_LIVE_CHILD or children or toolish:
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


def _artifact_previews(
    uris: list[str],
    *,
    query: str = "",
    limit: int = 4,
    max_chars: int = 240,
) -> list[dict[str, str]]:
    """Best-effort short previews so the next model sees spilled context without a tool call.

    When ``pack_mode=query_pack``, previews use the keep-rule packer against the
    recent-turn query so needles are less likely to be head-truncated.
    """
    out: list[dict[str, str]] = []
    try:
        from tools.artifact_store import parse_artifact_uri, read_artifact
    except Exception:
        return out
    pack_query = (query or "").strip()
    for uri in uris[:limit]:
        parsed = parse_artifact_uri(uri)
        if not parsed:
            continue
        name, run_id = parsed
        try:
            # Read enough that query_pack can score spans; preview stays short.
            loaded = read_artifact(name, run_id=run_id, max_chars=12_000)
        except Exception:
            continue
        if not loaded.get("ok"):
            continue
        body = str(loaded.get("content") or "").strip()
        try:
            from memory.query_pack import maybe_pack_loaded_context

            packed = maybe_pack_loaded_context(
                body, pack_query, max_chars=max_chars, threshold_chars=max_chars
            )
            body = str(packed.get("content") or body)
        except Exception:
            pass
        body = body.replace("\n", " ").strip()
        if len(body) > max_chars:
            body = body[: max_chars - 1] + "…"
        out.append({"uri": uri, "preview": body})
    return out


def _pack_long_turn(content: str, query: str, *, max_chars: int = 900) -> str:
    """Keep needles in long recent turns via query_pack (or a hard clip)."""
    body = str(content or "")
    if len(body) <= max_chars:
        return body
    try:
        from memory.query_pack import pack_for_query

        packed = pack_for_query(body, query or body[:200], max_chars=max_chars)
        out = str(packed.get("content") or body)
        if out.strip():
            return out
    except Exception:
        pass
    return body[: max_chars // 2] + "\n…\n" + body[-(max_chars // 2) :]


def build_switch_handoff(chat_id: str, *, keep_recent: int = 8) -> dict[str, Any]:
    """Compact text handoff: extractive compact + recent turns + artifact URIs/previews.

    Long recent turns are query-packed so sealed re-prefill still carries salient
    codes/rates the destination model needs (raw KV is not transferred).
    """
    from memory.chat_log import compact_sections, recent_chat_turns
    from memory.tokens import estimate_tokens

    sections = compact_sections(chat_id, keep_recent=keep_recent)
    # Prefer full recent turns (compact_sections may clip bodies); pack below.
    recent_turns = recent_chat_turns(chat_id, limit=keep_recent) if chat_id else []
    older_lines = list(sections.get("older_lines") or [])
    recent_rows = [
        {"role": t.get("role") or "user", "content": t.get("content") or ""}
        for t in (recent_turns or [])
        if isinstance(t, dict)
    ]
    if not recent_rows:
        for item in sections.get("recent") or []:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                recent_rows.append({"role": item[0], "content": item[1]})
            elif isinstance(item, dict):
                recent_rows.append(
                    {"role": item.get("role") or "user", "content": item.get("content") or ""}
                )
    # Prefer the latest user turn as the packing query for long bodies + artifacts.
    preview_query = ""
    for row in reversed(recent_rows):
        if str(row.get("role") or "") == "user":
            preview_query = str(row.get("content") or "")
            break
    packed_recent = []
    for row in recent_rows:
        packed_recent.append(
            {
                "role": row.get("role") or "user",
                "content": _pack_long_turn(str(row.get("content") or ""), preview_query),
            }
        )
    recent_rows = packed_recent
    uri_texts = [str(line) for line in older_lines]
    uri_texts.extend(str(r.get("content") or "") for r in recent_rows)
    uris = _collect_uris(*uri_texts)
    previews = _artifact_previews(uris, query=preview_query)
    summary = "\n".join(str(line) for line in older_lines)
    if len(summary) > 1800:
        summary = _pack_long_turn(summary, preview_query, max_chars=1800)
    pack = {
        "chat_id": chat_id,
        "kind": "model_switch_handoff",
        "summary": summary,
        "older_count": int(sections.get("older_count") or 0),
        "recent": recent_rows,
        "artifact_uris": uris,
        "artifact_previews": previews,
        "kv_reuse": False,
        "prefix_cache_mode": "sealed_reprefill",
        "kv_note": (
            "KV cache is not portable across providers or model families. "
            "The new model force-re-prefills this sealed handoff text and may open "
            "artifact:// notes via read_note."
        ),
        "created_at": time.time(),
    }
    blob = summary + "\n" + "\n".join(str(r.get("content") or "") for r in recent_rows)
    pack["approx_tokens"] = estimate_tokens(blob)
    try:
        from memory.task_brief import brief_chars_for_provider, is_empty_brief, render_task_brief

        rendered = render_task_brief(chat_id, max_chars=brief_chars_for_provider("local"))
        if rendered and not is_empty_brief(rendered):
            pack["task_brief"] = rendered
    except Exception:
        pass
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


def _clip_handoff_text_keeping_decisions(text: str, limit: int) -> str:
    """Head-clip ``text`` to ``limit`` characters, keeping dropped Decision lines.

    The head clip is ``text[: limit - 1] + "…"``. A previous-summary line and
    a recent line whose stripped text starts with ``Decision:`` and that this
    clip would drop stay, in order, inside the same ``limit``. A turn whose
    content is only that line is rendered as ``- {role}: `` plus the decision
    text, so the text after the role prefix is that line. The head before the
    first dropped line is shortened so those lines fit. An earlier Decision
    line is not dropped to make room for a later one. When a Decision line
    does not fit in the remaining room, it keeps its ``Decision:`` opening
    and its tail; the middle is omitted. ``limit`` is the room for this text.
    The task-brief remainder passes ``rest_room``, not the full block cap.
    The cap is not raised. This clip does not read a sealed body.
    """
    if len(text) <= limit:
        return text
    cut = limit - 1
    found: list[tuple[str, int]] = []
    in_summary = False
    in_recent = False
    offset = 0
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        stripped = bare.strip()
        if stripped.startswith("Previous summary ("):
            in_summary = True
            in_recent = False
        elif stripped == "Recent turns:":
            in_recent = True
            in_summary = False
        elif (in_summary or in_recent) and (
            stripped.startswith("Artifact URIs") or stripped.startswith("Preview ")
        ):
            in_summary = False
            in_recent = False
        elif (in_summary or in_recent) and stripped:
            payload = ""
            local = -1
            if stripped.startswith("Decision:"):
                payload = stripped
                local = len(bare) - len(bare.lstrip())
            elif stripped.startswith("- "):
                mark = stripped.find(": ")
                if mark != -1:
                    content = stripped[mark + 2 :]
                    if content.startswith("Decision:"):
                        payload = content
                        local = bare.find(content)
            if payload and local >= 0:
                found.append((payload, offset + local))
        offset += len(line)
    dropped = [
        (dtext, start)
        for dtext, start in found
        if not (
            start >= 0
            and start + len(dtext) <= cut
            and text.startswith(dtext, start)
        )
    ]
    if not dropped:
        return text[:cut] + "…"
    parts: list[str] = []
    used = 0
    for dtext, _start in dropped:
        sep = "\n" if parts else ""
        if used + len(sep) + len(dtext) <= limit:
            parts.append(sep + dtext)
            used += len(sep) + len(dtext)
            continue
        room = limit - used - len(sep)
        if room > 1:
            ellipsis = "…"
            opening_floor = len("Decision:") if dtext.startswith("Decision:") else 1
            if room >= opening_floor + len(ellipsis) + 1:
                body = room - len(ellipsis)
                opening_len = min(max(opening_floor, body // 2), body - 1)
                tail_len = body - opening_len
                packed = dtext[:opening_len] + ellipsis + dtext[-tail_len:]
            else:
                packed = dtext[: room - 1] + ellipsis
            parts.append(sep + packed)
        elif room == 1:
            parts.append(sep + "…")
        break
    kept = "".join(parts)
    marker = "…\n"
    head_room = limit - len(kept) - len(marker)
    prefix = text[: max(dropped[0][1], 0)].rstrip("\n")
    if head_room > 0 and prefix and len(kept) < limit:
        return prefix[:head_room] + marker + kept
    return kept


def format_handoff_system_block(handoff: dict[str, Any], *, max_chars: int = 3500) -> str:
    """Render a one-shot system block the new model re-prefills from."""
    if not isinstance(handoff, dict):
        return ""
    # Prefer the sealed body when present so re-prefill matches seal_sha256.
    sealed_body = str(handoff.get("seal_text") or "").strip()
    if sealed_body and handoff.get("sealed"):
        if len(sealed_body) > max_chars:
            return sealed_body[: max_chars - 1] + "…"
        return sealed_body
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
                # The role prefix is outside this cap. Every Decision line the
                # head clip would drop stays, in order, inside the same 500
                # characters. The head is shortened so those lines fit. Filler
                # between them is omitted. An earlier Decision line is not
                # dropped to make room for a later one. When the Decision lines
                # themselves exceed 500 characters, the earliest whole lines
                # stay. The next line keeps its Decision: opening and its tail
                # inside the remaining characters; the middle of that line is
                # omitted.
                limit = 500
                cut = limit - 1
                found: list[tuple[str, int]] = []
                offset = 0
                for line in content.splitlines(keepends=True):
                    bare = line.rstrip("\r\n")
                    stripped = bare.strip()
                    if stripped.startswith("Decision:"):
                        start = offset + (len(bare) - len(bare.lstrip()))
                        found.append((stripped, start))
                    offset += len(line)
                dropped = [
                    (text, start)
                    for text, start in found
                    if not (
                        start >= 0
                        and start + len(text) <= cut
                        and content.startswith(text, start)
                    )
                ]
                if not dropped:
                    content = content[:cut] + "…"
                else:
                    parts: list[str] = []
                    used = 0
                    for text, _start in dropped:
                        sep = "\n" if parts else ""
                        if used + len(sep) + len(text) <= limit:
                            parts.append(sep + text)
                            used += len(sep) + len(text)
                            continue
                        room = limit - used - len(sep)
                        if room > 1:
                            ellipsis = "…"
                            opening_floor = (
                                len("Decision:") if text.startswith("Decision:") else 1
                            )
                            if room >= opening_floor + len(ellipsis) + 1:
                                body = room - len(ellipsis)
                                opening_len = min(max(opening_floor, body // 2), body - 1)
                                tail_len = body - opening_len
                                packed = text[:opening_len] + ellipsis + text[-tail_len:]
                            else:
                                packed = text[: room - 1] + ellipsis
                            parts.append(sep + packed)
                        elif room == 1:
                            parts.append(sep + "…")
                        break
                    kept = "".join(parts)
                    marker = "…\n"
                    head_room = limit - len(kept) - len(marker)
                    prefix = content[: max(dropped[0][1], 0)].rstrip("\n")
                    if head_room > 0 and prefix and len(kept) < limit:
                        content = prefix[:head_room] + marker + kept
                    else:
                        content = kept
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
    brief = str(handoff.get("task_brief") or "").strip()
    if brief and "(empty —" not in brief:
        from memory.task_brief import fit_task_brief

        fitted = brief if len(brief) <= max_chars else fit_task_brief(brief, max_chars)
        rest_room = max_chars - len(fitted) - 2
        if rest_room <= 0:
            return fitted
        rest = text
        if len(rest) > rest_room:
            # Same Decision rule as the no-brief clip below. The room is
            # rest_room, not max_chars. The brief stays first and is not
            # shortened here. Clip rest only; do not call this function again.
            rest = _clip_handoff_text_keeping_decisions(rest, rest_room)
        return f"{fitted}\n\n{rest}".strip()
    if len(text) <= max_chars:
        return text
    # Head clip is text[:max_chars - 1] + "…". A previous-summary line and a
    # recent line whose stripped text starts with "Decision:" and that this
    # clip would drop stay, in order, inside the same max_chars. A turn whose
    # content is only that line is rendered as "- {role}: " plus the decision
    # text, so the text after the role prefix is that line. The summary head
    # is shortened so those lines fit. An earlier Decision line is not dropped
    # to make room for a later one. When a Decision line does not fit in the
    # remaining room, it keeps its Decision: opening and its tail; the middle
    # is omitted. The cap is not raised. This clip does not read a sealed body.
    limit = max_chars
    cut = limit - 1
    found: list[tuple[str, int]] = []
    in_summary = False
    in_recent = False
    offset = 0
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        stripped = bare.strip()
        if stripped.startswith("Previous summary ("):
            in_summary = True
            in_recent = False
        elif stripped == "Recent turns:":
            in_recent = True
            in_summary = False
        elif (in_summary or in_recent) and (
            stripped.startswith("Artifact URIs") or stripped.startswith("Preview ")
        ):
            in_summary = False
            in_recent = False
        elif (in_summary or in_recent) and stripped:
            payload = ""
            local = -1
            if stripped.startswith("Decision:"):
                payload = stripped
                local = len(bare) - len(bare.lstrip())
            elif stripped.startswith("- "):
                mark = stripped.find(": ")
                if mark != -1:
                    content = stripped[mark + 2 :]
                    if content.startswith("Decision:"):
                        payload = content
                        local = bare.find(content)
            if payload and local >= 0:
                found.append((payload, offset + local))
        offset += len(line)
    dropped = [
        (dtext, start)
        for dtext, start in found
        if not (
            start >= 0
            and start + len(dtext) <= cut
            and text.startswith(dtext, start)
        )
    ]
    if not dropped:
        return text[:cut] + "…"
    parts: list[str] = []
    used = 0
    for dtext, _start in dropped:
        sep = "\n" if parts else ""
        if used + len(sep) + len(dtext) <= limit:
            parts.append(sep + dtext)
            used += len(sep) + len(dtext)
            continue
        room = limit - used - len(sep)
        if room > 1:
            ellipsis = "…"
            opening_floor = len("Decision:") if dtext.startswith("Decision:") else 1
            if room >= opening_floor + len(ellipsis) + 1:
                body = room - len(ellipsis)
                opening_len = min(max(opening_floor, body // 2), body - 1)
                tail_len = body - opening_len
                packed = dtext[:opening_len] + ellipsis + dtext[-tail_len:]
            else:
                packed = dtext[: room - 1] + ellipsis
            parts.append(sep + packed)
        elif room == 1:
            parts.append(sep + "…")
        break
    kept = "".join(parts)
    marker = "…\n"
    head_room = limit - len(kept) - len(marker)
    prefix = text[: max(dropped[0][1], 0)].rstrip("\n")
    if head_room > 0 and prefix and len(kept) < limit:
        return prefix[:head_room] + marker + kept
    return kept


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
    # Persist the chosen provider. npu is a runtime routing alias for local.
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
    handoff["prefix_cache_mode"] = "sealed_reprefill"
    try:
        from agents.kv_continuity import seal_handoff_pack

        handoff = seal_handoff_pack(handoff)
        handoff["kv_reuse"] = bool(kv_ok)
        handoff["kv_note"] = kv_note
    except Exception:
        handoff["sealed"] = False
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
        "prefix_cache_mode": handoff.get("prefix_cache_mode") or "sealed_reprefill",
        "seal_sha256": handoff.get("seal_sha256") or "",
        "handoff_persisted": bool(chat_id),
    }
