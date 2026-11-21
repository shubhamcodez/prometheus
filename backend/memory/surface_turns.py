"""Server-owned commits for local chat surfaces (F09).

Help / compact / handoff / recap / slash / introduce / search-memory / side /
undo-restore used to client-append via ``/chat/append``. These helpers generate
the assistant body (when needed) and commit the user+assistant pair under
run-scoped idempotency keys so a disconnect cannot drop the turn.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from memory.chat_log import commit_turn_pair

# Keep in sync with frontend/src/chatHelpManual.js (local manual; not model-bound).
CHAT_HELP_MANUAL_MARKDOWN = """
# Chat manual

Talk in the box. An empty box shows a waveform: click it to start a spoken conversation. Use headphones so the microphone does not hear the reply. The microphone button only types what you say. It does not send.

New chats open in **Ask**, which answers without changing files. **More**, in the toolbar at the bottom of the box, shows other ways to work. **Settings** is where you add a key, download a model, encrypt chats, and connect Google.

Say `remember …` to store a fact for later.

## Everyday

| What you can type | What happens |
| --- | --- |
| `/help` | Show this guide. |
| `/introduce` | A short questionnaire about how you like to be helped. |
| `/rename` | Rename this chat. Leave the name off and Prometheus titles it from your first message. |
| `/copy` | Copy the last reply. |
| `/export` | Download this chat. |
| `/recap` | A short summary of where this chat left off. |
| `/stop` | Stop the current reply. |
| `/schedule` | Run a message later. You can also write a time in the message, such as “in 30 minutes”. |
| `/doctor` | Check whether a key or a model is ready. It never prints secrets. |

## When something is running

**Stop** ends it. **Steer** sends one new instruction. A limit in Settings ends a run that gets too long. Quiet hours hold scheduled routines until the window ends.

## Voice

The waveform needs an xAI key in Settings. Text you type while voice is on is sent into that conversation. Click the live waveform to hang up.

## A project folder

Turn on coding mode in Settings, then open a folder. Prometheus can propose edits, and you choose what to keep. Type `@` to mention a file. The terminal appears only in that mode.

## More commands

| Command | What it does |
| --- | --- |
| `/compact` | Shorten the visible earlier part of this chat. |
| `/dream` | Nightly memory pass — `/dream now`, `on`, `off`, or `revert`. |
| `/ci watch owner/repo` | Wake this chat when GitHub Actions fails (`/ci list`, `/ci stop`). |
| `/search-memory …` | Look through older chats. |
| `/undo` | Put files back from the latest saved checkpoint. |
| `/rewind` | Drop the last reply, or keep the first few messages. |
| `/plan` | Switch to Plan, which does not change files, mail, or the screen. |
| `/model` | Show or switch between OpenAI, xAI, and a model on this computer. |
| `/notify` | Ask to be notified when a run finishes. |
| `/loop` | Repeat a short check while Prometheus is open. `/loop stop` ends it. |
| `/tasks` | Show work that is still open. |
""".strip()


def _public_meta(meta: Optional[dict]) -> Optional[dict]:
    if not isinstance(meta, dict):
        return None
    msg = meta.get("message") if isinstance(meta.get("message"), dict) else {}
    return {
        "id": meta.get("id") or msg.get("id"),
        "seq": meta.get("seq") if meta.get("seq") is not None else msg.get("seq"),
        "role": msg.get("role"),
        "deduped": bool(meta.get("deduped")),
    }


def _surface_run_id(surface: str, chat_id: str, user_content: str, explicit: str = "") -> str:
    """Prefer an explicit run_id for disconnect retry; otherwise a fresh id per call.

    Do not hash only ``user_content`` — ``/compact`` and friends repeat the same
    user line, and a content hash would incorrectly dedupe later invocations.
    """
    rid = (explicit or "").strip()
    if rid:
        return rid[:200]
    # chat_id/user_content kept in signature for call-site clarity / future pins.
    _ = (chat_id, user_content)
    return f"surface:{(surface or 'surface').strip() or 'surface'}:{uuid.uuid4().hex[:16]}"


def attach_surface_commit(payload: dict, pair: Optional[dict]) -> dict:
    """Attach server_committed + public message ids (same shape as send/stream)."""
    out = dict(payload or {})
    if not isinstance(pair, dict) or not pair.get("server_committed"):
        return out
    out["server_committed"] = True
    if pair.get("chat_id"):
        out["chat_id"] = pair["chat_id"]
    if pair.get("run_id"):
        out["run_id"] = pair["run_id"]
    user = _public_meta(pair.get("user"))
    assistant = _public_meta(pair.get("assistant"))
    if user:
        out["user_message"] = user
    if assistant:
        out["assistant_message"] = assistant
    return out


def commit_surface_pair(
    chat_id: Optional[str],
    *,
    user_content: str,
    assistant_content: str,
    surface: str,
    run_id: str = "",
) -> dict[str, Any]:
    """Durable user+assistant pair for a local surface turn."""
    rid = _surface_run_id(surface, chat_id or "", user_content, run_id)
    return commit_turn_pair(
        chat_id,
        user_content=user_content,
        assistant_content=assistant_content,
        run_id=rid,
    )


def run_help_turn(chat_id: Optional[str], *, run_id: str = "") -> dict[str, Any]:
    body = CHAT_HELP_MANUAL_MARKDOWN
    pair = commit_surface_pair(
        chat_id,
        user_content="/help",
        assistant_content=body,
        surface="help",
        run_id=run_id,
    )
    return attach_surface_commit({"ok": True, "markdown": body, "surface": "help"}, pair)


def run_compact_turn(chat_id: str, *, run_id: str = "") -> dict[str, Any]:
    from memory.chat_search import extractive_compact

    summary = extractive_compact(chat_id)
    pair = commit_surface_pair(
        chat_id,
        user_content="/compact",
        assistant_content=summary or "No summary.",
        surface="compact",
        run_id=run_id,
    )
    return attach_surface_commit(
        {"ok": True, "summary": summary, "markdown": summary or "No summary.", "surface": "compact"},
        pair,
    )


def run_handoff_turn(chat_id: str, *, run_id: str = "") -> dict[str, Any]:
    from agents.agent_state import load_state, structured_view
    from memory.chat_search import handoff_markdown

    extra = structured_view(load_state(chat_id))
    markdown = handoff_markdown(chat_id, extra)
    display = f"{markdown}\n\n_Copied to clipboard when the browser allowed it._"
    pair = commit_surface_pair(
        chat_id,
        user_content="/handoff",
        assistant_content=markdown or "No handoff.",
        surface="handoff",
        run_id=run_id,
    )
    return attach_surface_commit(
        {
            "ok": True,
            "markdown": markdown,
            "display_markdown": display,
            "surface": "handoff",
        },
        pair,
    )


def run_recap_turn(chat_id: str, *, run_id: str = "") -> dict[str, Any]:
    from agents.agent_state import load_state, structured_view
    from memory.chat_search import recap_markdown

    extra = structured_view(load_state(chat_id))
    markdown = recap_markdown(chat_id, extra)
    pair = commit_surface_pair(
        chat_id,
        user_content="/recap",
        assistant_content=markdown or "No recap.",
        surface="recap",
        run_id=run_id,
    )
    return attach_surface_commit(
        {"ok": True, "markdown": markdown, "surface": "recap"},
        pair,
    )


def run_slash_turn(
    command: str,
    args: str = "",
    *,
    chat_id: str = "",
    run_id: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    """Run a catalog slash command and optionally commit the visible turn."""
    from tools.slash_runtime import run_slash

    cmd = (command or "").strip()
    rest = args or ""
    result = run_slash(cmd, rest, chat_id=chat_id or "")
    if not commit:
        return result
    # Prompt handoffs start a normal send; do not double-commit a slash shell turn.
    if result.get("kind") == "prompt" and result.get("prompt"):
        return result
    user_line = f"/{cmd}" + (f" {rest}" if (rest or "").strip() else "")
    assistant_body = result.get("markdown") or result.get("error") or "Done."
    pair = commit_surface_pair(
        chat_id or None,
        user_content=user_line,
        assistant_content=str(assistant_body),
        surface=f"slash:{cmd.lower()}",
        run_id=run_id,
    )
    return attach_surface_commit(result, pair)


def commit_provided_surface_turn(
    chat_id: Optional[str],
    *,
    user_content: str,
    assistant_content: str,
    surface: str = "surface",
    run_id: str = "",
) -> dict[str, Any]:
    """Commit a client-authored local turn (introduce wizard steps, etc.)."""
    surface_key = (surface or "surface").strip() or "surface"
    # Unique per call when run_id omitted so successive introduce answers do not dedupe.
    rid = (run_id or "").strip() or f"surface:{surface_key}:{uuid.uuid4().hex[:16]}"
    pair = commit_surface_pair(
        chat_id,
        user_content=user_content,
        assistant_content=assistant_content,
        surface=surface_key,
        run_id=rid,
    )
    return attach_surface_commit(
        {
            "ok": True,
            "surface": surface_key,
            "markdown": assistant_content,
        },
        pair,
    )


def format_search_memory_markdown(hits: list[dict[str, Any]] | None) -> str:
    rows = hits or []
    if not rows:
        return "No matching chats."
    lines = ["# Memory search", ""]
    for h in rows:
        if not isinstance(h, dict):
            continue
        title = h.get("title") or h.get("id") or "chat"
        snippet = h.get("snippet") or ""
        lines.append(f"- **{title}** — {snippet}")
    return "\n".join(lines)


def run_search_memory_turn(
    chat_id: Optional[str],
    query: str,
    *,
    run_id: str = "",
    limit: int = 30,
) -> dict[str, Any]:
    """Search older chats and server-commit the visible `/search-memory` turn.

    Reconnect with the same ``run_id`` stamps an ``IdempotentReplay`` receipt
    (S1 crash/reconnect oracle). Read-only — does not call ``admit_write_kind``.
    """
    from agents.admission_receipts import attach_search_replay_receipt
    from memory.chat_search import search_chats

    q = (query or "").strip()
    user_line = f"/search-memory {q}".rstrip() if q else "/search-memory"
    hits = search_chats(q, limit=limit) if q else []
    body = format_search_memory_markdown(hits if isinstance(hits, list) else [])
    pair = commit_surface_pair(
        chat_id,
        user_content=user_line,
        assistant_content=body,
        surface="search-memory",
        run_id=run_id,
    )
    out = attach_surface_commit(
        {
            "ok": True,
            "hits": hits if isinstance(hits, list) else [],
            "markdown": body,
            "surface": "search-memory",
            "query": q,
        },
        pair,
    )
    return attach_search_replay_receipt(out, surface="search-memory")


def format_side_note_markdown(reply: str) -> str:
    text = (reply or "").strip() or "(no reply)"
    return f"**Side note** (main task unchanged)\n\n{text}"


def run_side_turn(
    chat_id: Optional[str],
    *,
    user_line: str,
    reply: str,
    surface: str = "side",
    run_id: str = "",
) -> dict[str, Any]:
    """Commit a `/btw` or `/side` pair after the model reply is known."""
    cmd = (surface or "side").strip().lower() or "side"
    if cmd not in ("btw", "side"):
        cmd = "side"
    raw_user = (user_line or "").strip() or f"/{cmd}"
    body = format_side_note_markdown(reply)
    pair = commit_surface_pair(
        chat_id,
        user_content=raw_user,
        assistant_content=body,
        surface=cmd,
        run_id=run_id,
    )
    return attach_surface_commit(
        {
            "ok": True,
            "reply": reply,
            "markdown": body,
            "surface": cmd,
        },
        pair,
    )


def format_undo_restore_markdown(
    *,
    ok: bool,
    checkpoint_id: str,
    kind: str = "",
    error: str = "",
) -> str:
    cid = (checkpoint_id or "").strip() or "?"
    if ok:
        kind_bit = f" ({kind})" if (kind or "").strip() else ""
        return f"Restored checkpoint `{cid}`{kind_bit}."
    err = (error or "").strip() or "Could not restore checkpoint."
    return err


def run_undo_restore_turn(
    chat_id: Optional[str],
    *,
    checkpoint_id: str,
    user_content: str = "/undo",
    run_id: str = "",
    restore_fn=None,
) -> dict[str, Any]:
    """Restore a workspace checkpoint and server-commit the `/undo` chat turn."""
    from agents.run_control import restore_checkpoint as _restore_checkpoint

    restore = restore_fn or _restore_checkpoint
    cid = (checkpoint_id or "").strip()
    result = restore(cid) if cid else {"ok": False, "error": "missing checkpoint id"}
    if not isinstance(result, dict):
        result = {"ok": False, "error": "restore failed"}
    ok = bool(result.get("ok"))
    body = format_undo_restore_markdown(
        ok=ok,
        checkpoint_id=str(result.get("id") or cid),
        kind=str(result.get("kind") or ""),
        error=str(result.get("error") or ""),
    )
    user_line = (user_content or "").strip() or "/undo"
    pair = commit_surface_pair(
        chat_id,
        user_content=user_line,
        assistant_content=body,
        surface="undo-restore",
        run_id=run_id,
    )
    payload = {
        "ok": ok,
        "markdown": body,
        "surface": "undo-restore",
        "checkpoint_id": str(result.get("id") or cid),
        "kind": result.get("kind"),
        "restored": result.get("restored"),
        "error": result.get("error"),
    }
    return attach_surface_commit(payload, pair)
