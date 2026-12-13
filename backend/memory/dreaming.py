"""Nightly pass over recent chats that rewrites MEMORY.md and consolidates facts.

Can be turned off while memory (facts + identity) stays on — the same split Devin
ships as “nightly dreaming.” The scheduler calls `maybe_run_dreaming`; `/dream`
and Settings can force a run. Guardrails live here: only MEMORY.md and the fact
store change, revisions are snapshotted, and a heuristic path runs with no model.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("prometheus.memory.dreaming")

_LOCK = threading.Lock()
_JOB_PHASE = "idle"

_MEMORY_MAX = 48_000
_FACT_ADD_MAX = 12
_FACT_REMOVE_MAX = 12
_CHAT_EXCERPT_CHARS = 2_400
_PROMPT_CHARS = 28_000
_STATE_NAME = "dreaming-state.json"
_REVISION_NAME = "dreaming-revisions.jsonl"

_JSON_FENCE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)
_SLOT_KEY = re.compile(r"(?i)\bmy (name|timezone|editor|stack|goal|project)\b")


def _state_path() -> Path:
    from config import data_root

    folder = Path(data_root()) / "memory"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / _STATE_NAME


def _revision_path() -> Path:
    from config import data_root

    folder = Path(data_root()) / "memory"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / _REVISION_NAME


def status() -> dict[str, Any]:
    """Last dream run plus the live settings."""
    from agents.lifecycles.dream import DreamJobPhase, parse_dream_job, parse_dream_mode
    from config import get_dreaming_settings

    settings = get_dreaming_settings()
    state = _load_state()
    job = parse_dream_job(_JOB_PHASE)
    raw_mode = str(state.get("mode") or "").strip()
    mode = parse_dream_mode(raw_mode).value if raw_mode else ""
    return {
        "enabled": bool(settings.get("enabled")),
        "cloud_consent": bool(settings.get("cloud_consent")),
        "hour_local": int(settings.get("hour_local") or 3),
        "lookback_hours": int(settings.get("lookback_hours") or 36),
        "max_chats": int(settings.get("max_chats") or 12),
        "last_run_at": state.get("last_run_at"),
        "last_ok": state.get("last_ok"),
        "summary": state.get("summary") or "",
        "mode": mode,
        "chats_scanned": int(state.get("chats_scanned") or 0),
        "facts_added": int(state.get("facts_added") or 0),
        "facts_removed": int(state.get("facts_removed") or 0),
        "memory_rewritten": bool(state.get("memory_rewritten")),
        "error": state.get("error") or "",
        "running": job == DreamJobPhase.RUNNING,
        "job": job.value,
    }


def _load_state() -> dict[str, Any]:
    path = _state_path()
    if not path.is_file():
        return {}
    try:
        if path.stat().st_size > 64_000:
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(payload: dict[str, Any]) -> None:
    path = _state_path()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    path.write_text(text, encoding="utf-8")


def _remember_memory_revision(before_memory: str, before_facts: list[dict[str, Any]]) -> None:
    path = _revision_path()
    ont_claims: list[dict[str, Any]] = []
    try:
        from ontology.store import get_ontology_store

        ont = get_ontology_store()
        if ont.path.is_file():
            ont_claims = ont.snapshot_claims()
    except Exception:
        ont_claims = []
    row = {
        "at": time.time(),
        "memory": before_memory,
        "facts": [
            {"id": item.get("id"), "text": item.get("text") or "", "key": item.get("key") or ""}
            for item in before_facts
        ],
        "ontology_claims": ont_claims,
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def revert_last_dream() -> dict[str, Any]:
    """Restore MEMORY.md and facts from the snapshot taken before the last dream."""
    path = _revision_path()
    if not path.is_file():
        return {"ok": False, "error": "no dream revision"}
    try:
        size = path.stat().st_size
    except OSError:
        return {"ok": False, "error": "no dream revision"}
    if size <= 0:
        return {"ok": False, "error": "no dream revision"}
    window = min(size, 256_000)
    try:
        with path.open("rb") as handle:
            handle.seek(max(0, size - window))
            data = handle.read()
    except OSError:
        return {"ok": False, "error": "could not read dream revision"}
    base = max(0, size - window)
    if base > 0:
        cut = data.find(b"\n")
        if cut < 0:
            return {"ok": False, "error": "no dream revision"}
        base += cut + 1
        data = data[cut + 1 :]
    stripped = data.rstrip(b"\n")
    if not stripped:
        return {"ok": False, "error": "no dream revision"}
    rel = stripped.rfind(b"\n")
    if rel >= 0:
        line = stripped[rel + 1 :]
        start = base + rel + 1
    else:
        line = stripped
        start = base
    try:
        item = json.loads(line.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {"ok": False, "error": "corrupt dream revision"}
    if not isinstance(item, dict):
        return {"ok": False, "error": "corrupt dream revision"}

    from memory.facts import list_facts
    from memory.identity import write_identity
    from memory import get_memory_store

    memory_text = str(item.get("memory") or "")
    snap = item.get("facts") or []
    if not isinstance(snap, list):
        snap = []
    from memory.store import is_fact_tombstoned

    current = list_facts(limit=200)
    store = get_memory_store()
    current_by_id = {str(row.get("id")): row for row in current}
    # Privacy deletions win over dream undo: never revive a tombstoned fact.
    wanted = {
        str(row.get("id")): row
        for row in snap
        if row.get("id")
        and not is_fact_tombstoned(
            chunk_id=str(row.get("id") or ""),
            text=str(row.get("text") or ""),
            key=str(row.get("key") or ""),
        )
    }
    for fid in list(current_by_id):
        if fid not in wanted:
            store.delete(fid)
    for fid, row in wanted.items():
        text = str(row.get("text") or "")
        key = str(row.get("key") or "")
        cur = current_by_id.get(fid)
        if cur is None:
            store.add_fact(text, key=key, source="dream_revert")
        elif str(cur.get("text") or "") != text:
            store.delete(fid)
            store.add_fact(text, key=key, source="dream_revert")
    write_identity(memory=memory_text)
    if "ontology_claims" in item and isinstance(item.get("ontology_claims"), list):
        try:
            from ontology.store import get_ontology_store

            ont = get_ontology_store()
            if ont.path.is_file() or item["ontology_claims"]:
                ont.restore_claims_snapshot(item["ontology_claims"])
        except Exception:
            pass
    try:
        with path.open("r+b") as handle:
            handle.truncate(start)
    except OSError:
        pass
    return {"ok": True, "restored_facts": len(wanted), "memory_restored": True}


def maybe_run_dreaming(now: datetime | None = None) -> dict[str, Any] | None:
    """Scheduler entry. Runs at most once after the configured local hour each day."""
    from config import get_dreaming_settings

    settings = get_dreaming_settings()
    if not settings.get("enabled"):
        return None
    current = now or datetime.now()
    hour = int(settings.get("hour_local") or 3)
    if current.hour < hour:
        return None
    state = _load_state()
    last = float(state.get("last_run_at") or 0)
    if last > 0:
        last_dt = datetime.fromtimestamp(last)
        if last_dt.date() == current.date():
            return None
    return run_dream(force=False, now=current)


def run_dream(*, force: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """Consolidate recent chats into MEMORY.md and the fact store."""
    global _JOB_PHASE
    from agents.lifecycles.dream import DreamJobPhase, parse_dream_job, set_dream_job
    from config import get_dreaming_settings

    settings = get_dreaming_settings()
    if not force and not settings.get("enabled"):
        return {"ok": False, "error": "Nightly dreaming is off. Memory stays on."}
    with _LOCK:
        if parse_dream_job(_JOB_PHASE) == DreamJobPhase.RUNNING:
            return {"ok": False, "error": "A dream pass is already running."}
        _JOB_PHASE = set_dream_job(_JOB_PHASE, DreamJobPhase.RUNNING).value
    try:
        result = _run_dream_inner(settings, now=now or datetime.now())
    finally:
        with _LOCK:
            _JOB_PHASE = set_dream_job(_JOB_PHASE, DreamJobPhase.IDLE).value
    return result


def _run_dream_inner(settings: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    lookback = max(6, min(168, int(settings.get("lookback_hours") or 36)))
    max_chats = max(1, min(24, int(settings.get("max_chats") or 12)))
    turns = max(4, min(40, int(settings.get("max_turns_per_chat") or 24)))

    sessions = collect_recent_sessions(
        lookback_hours=lookback,
        max_chats=max_chats,
        max_turns_per_chat=turns,
        now_ts=now.timestamp(),
    )
    from memory.facts import list_facts
    from memory.identity import read_identity

    identity = read_identity()
    memory_before = str(identity.get("memory") or "")
    facts_before = list_facts(limit=200)

    if not sessions:
        from agents.lifecycles.dream import DreamRunMode

        out = {
            "ok": True,
            "mode": DreamRunMode.NOOP.value,
            "summary": "No recent chats to dream over.",
            "chats_scanned": 0,
            "facts_added": 0,
            "facts_removed": 0,
            "memory_rewritten": False,
            "last_run_at": time.time(),
            "last_ok": True,
            "error": "",
        }
        _save_state(out)
        return out

    proposal = propose_dream(
        sessions=sessions,
        memory_md=memory_before,
        facts=facts_before,
        cloud_consent=bool(settings.get("cloud_consent")),
    )
    applied = apply_dream(
        proposal,
        memory_before=memory_before,
        facts_before=facts_before,
        session_ids=[str(s.get("id") or "") for s in sessions if s.get("id")],
    )
    out = {
        "ok": bool(applied.get("ok")),
        "mode": proposal.get("mode") or applied.get("mode") or "",
        "summary": str(applied.get("summary") or proposal.get("summary") or ""),
        "chats_scanned": len(sessions),
        "facts_added": int(applied.get("facts_added") or 0),
        "facts_removed": int(applied.get("facts_removed") or 0),
        "memory_rewritten": bool(applied.get("memory_rewritten")),
        "last_run_at": time.time(),
        "last_ok": bool(applied.get("ok")),
        "error": str(applied.get("error") or ""),
        "added": applied.get("added") or [],
        "removed": applied.get("removed") or [],
    }
    _save_state({k: v for k, v in out.items() if k not in {"added", "removed"}})
    return out


def collect_recent_sessions(
    *,
    lookback_hours: int = 36,
    max_chats: int = 12,
    max_turns_per_chat: int = 24,
    now_ts: float | None = None,
) -> list[dict[str, Any]]:
    """Recent chat titles plus clipped dialogue for the dream prompt."""
    from memory.chat_log import CHAT_EXT, list_chats, recent_stored_messages, chats_dir

    cutoff = float(now_ts if now_ts is not None else time.time()) - lookback_hours * 3600
    root = chats_dir()
    scored: list[tuple[float, dict[str, Any]]] = []
    for entry in list_chats():
        chat_id = str(entry.get("id") or "")
        if not chat_id:
            continue
        path = root / f"{chat_id}.{CHAT_EXT}"
        if not path.is_file():
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime < cutoff:
            continue
        messages = recent_stored_messages(chat_id, limit=max_turns_per_chat)
        lines: list[str] = []
        newest = mtime
        for msg in messages:
            role = str(msg.get("role") or "")
            if role not in {"user", "assistant"}:
                continue
            text = str(msg.get("content") or "").strip()
            if not text:
                continue
            ts = msg.get("ts")
            try:
                if ts is not None:
                    newest = max(newest, float(ts))
            except (TypeError, ValueError):
                pass
            if text.startswith("/"):
                continue
            clipped = text if len(text) <= 400 else text[:399] + "…"
            lines.append(f"{role}: {clipped}")
        if not lines:
            continue
        if newest < cutoff:
            continue
        excerpt = "\n".join(lines)
        if len(excerpt) > _CHAT_EXCERPT_CHARS:
            excerpt = excerpt[-_CHAT_EXCERPT_CHARS:]
        scored.append(
            (
                newest,
                {
                    "id": chat_id,
                    "title": str(entry.get("title") or "chat"),
                    "excerpt": excerpt,
                },
            )
        )
    scored.sort(key=lambda row: row[0], reverse=True)
    return [row[1] for row in scored[:max_chats]]


def propose_dream(
    *,
    sessions: list[dict[str, Any]],
    memory_md: str,
    facts: list[dict[str, Any]],
    cloud_consent: bool | None = None,
) -> dict[str, Any]:
    """Ask the configured model when cloud consent is on, else local heuristic only."""
    from agents.lifecycles.dream import classify_dream_mode
    from config import get_dreaming_settings

    allow_cloud = (
        bool(cloud_consent)
        if cloud_consent is not None
        else bool(get_dreaming_settings().get("cloud_consent"))
    )
    if allow_cloud:
        llm = _propose_with_llm(sessions=sessions, memory_md=memory_md, facts=facts)
        if llm is not None:
            llm["mode"] = classify_dream_mode(llm=True).value
            return llm
    return _propose_heuristic(sessions=sessions, memory_md=memory_md, facts=facts)


def _propose_with_llm(
    *,
    sessions: list[dict[str, Any]],
    memory_md: str,
    facts: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Cloud model path. Callers must gate on cloud_consent before invoking."""
    try:
        from config import get_llm_api_key, get_llm_provider
        from agents.models import get_llm_client

        provider = get_llm_provider()
        api_key = get_llm_api_key()
        client = get_llm_client(provider)
    except Exception as exc:
        logger.info("dream: no model client (%s)", exc)
        return None

    fact_lines = []
    for item in facts[:80]:
        fact_lines.append(f"- id={item.get('id')} key={item.get('key') or ''} :: {item.get('text')}")
    session_blocks = []
    for row in sessions:
        session_blocks.append(f"### {row.get('title')} ({row.get('id')})\n{row.get('excerpt')}")
    user = (
        "Consolidate durable personal memory from recent chats.\n"
        "Return ONLY JSON with keys: memory_md (string), add_facts (array of "
        '{text, key}), remove_fact_ids (array of existing ids), summary (one line).\n'
        "Rules: keep MEMORY.md under 400 lines; prefer Preferences / Decisions / "
        "Standing goals headings; do not invent fact ids; only remove facts that "
        "are superseded; key may be name|timezone|editor|stack|goal|project or empty; "
        "do not copy transient task chatter.\n\n"
        f"## Current MEMORY.md\n{memory_md or '(empty)'}\n\n"
        f"## Current facts\n" + ("\n".join(fact_lines) or "(none)") + "\n\n"
        "## Recent chats\n" + "\n\n".join(session_blocks)
    )
    if len(user) > _PROMPT_CHARS:
        user = user[: _PROMPT_CHARS - 1] + "…"
    system = (
        "You rewrite long-term personal memory for a local assistant. "
        "Be conservative. Prefer fewer, clearer facts."
    )
    try:
        raw = client.chat(api_key, user, system_content=system)
    except Exception as exc:
        logger.warning("dream LLM failed: %s", exc)
        return None
    parsed = _parse_proposal(raw, facts=facts)
    if not parsed:
        return None
    return parsed


def _parse_proposal(raw: str, *, facts: list[dict[str, Any]]) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    candidate = text
    fence = _JSON_FENCE.search(text)
    if fence:
        candidate = fence.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            candidate = text[start : end + 1]
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    known = {str(item.get("id")) for item in facts if item.get("id")}
    memory_md = str(data.get("memory_md") or "").strip()
    if len(memory_md) > _MEMORY_MAX:
        memory_md = memory_md[: _MEMORY_MAX - 1] + "…"
    adds: list[dict[str, str]] = []
    for row in data.get("add_facts") or []:
        if not isinstance(row, dict):
            continue
        body = str(row.get("text") or "").strip()
        if len(body) < 8 or len(body) > 500:
            continue
        key = str(row.get("key") or "").strip().lower()
        if key and key not in {"name", "timezone", "editor", "stack", "goal", "project"}:
            key = ""
        adds.append({"text": body, "key": key})
        if len(adds) >= _FACT_ADD_MAX:
            break
    removes: list[str] = []
    for fid in data.get("remove_fact_ids") or []:
        sid = str(fid or "").strip()
        if sid and sid in known and sid not in removes:
            removes.append(sid)
        if len(removes) >= _FACT_REMOVE_MAX:
            break
    return {
        "memory_md": memory_md,
        "add_facts": adds,
        "remove_fact_ids": removes,
        "summary": str(data.get("summary") or "Dreamed over recent chats.")[:240],
    }


def _propose_heuristic(
    *,
    sessions: list[dict[str, Any]],
    memory_md: str,
    facts: list[dict[str, Any]],
) -> dict[str, Any]:
    from memory.writeback import _looks_durable, fact_key_for

    existing_text = {(item.get("text") or "").strip().lower() for item in facts}
    adds: list[dict[str, str]] = []
    preference_lines: list[str] = []
    for session in sessions:
        for line in str(session.get("excerpt") or "").splitlines():
            if not line.startswith("user:"):
                continue
            body = line[5:].strip()
            if not _looks_durable(body):
                continue
            key = fact_key_for(body)
            lowered = body.lower()
            if lowered in existing_text:
                continue
            if any(a["text"].lower() == lowered for a in adds):
                continue
            adds.append({"text": body[:500], "key": key})
            preference_lines.append(f"- {body[:200]}")
            if len(adds) >= min(6, _FACT_ADD_MAX):
                break
        if len(adds) >= min(6, _FACT_ADD_MAX):
            break

    rewritten = memory_md
    if preference_lines:
        rewritten = _merge_preferences(memory_md, preference_lines)
    from agents.lifecycles.dream import classify_dream_mode

    return {
        "mode": classify_dream_mode(heuristic=True).value,
        "memory_md": rewritten if rewritten != memory_md else "",
        "add_facts": adds,
        "remove_fact_ids": [],
        "summary": (
            f"Heuristic dream: {len(adds)} durable fact(s) from recent chats."
            if adds or rewritten != memory_md
            else "Heuristic dream found nothing new."
        ),
    }


def _merge_preferences(memory_md: str, bullets: list[str]) -> str:
    text = (memory_md or "").strip()
    block = "\n".join(bullets)
    if not text:
        return "# MEMORY\n\n## Preferences\n\n" + block + "\n"
    if "## Preferences" in text:
        parts = text.split("## Preferences", 1)
        head, rest = parts[0], parts[1]
        # Insert new bullets after the Preferences heading / existing body until next ##
        if "\n## " in rest:
            body, tail = rest.split("\n## ", 1)
            body = body.rstrip() + "\n" + block + "\n"
            return head + "## Preferences" + body + "\n## " + tail
        return head + "## Preferences" + rest.rstrip() + "\n" + block + "\n"
    return text.rstrip() + "\n\n## Preferences\n\n" + block + "\n"


def apply_dream(
    proposal: dict[str, Any],
    *,
    memory_before: str,
    facts_before: list[dict[str, Any]],
    session_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Apply a proposal with one revision snapshot."""
    adds = list(proposal.get("add_facts") or [])[:_FACT_ADD_MAX]
    removes = list(proposal.get("remove_fact_ids") or [])[:_FACT_REMOVE_MAX]
    memory_md = str(proposal.get("memory_md") or "").strip()
    if memory_md and len(memory_md) > _MEMORY_MAX:
        memory_md = memory_md[: _MEMORY_MAX - 1] + "…"

    changed = bool(adds or removes or (memory_md and memory_md != memory_before.strip()))
    if not changed:
        return {
            "ok": True,
            "mode": proposal.get("mode") or "",
            "summary": proposal.get("summary") or "Nothing to change.",
            "facts_added": 0,
            "facts_removed": 0,
            "memory_rewritten": False,
            "added": [],
            "removed": [],
        }

    _remember_memory_revision(memory_before, facts_before)

    from memory import get_memory_store
    from memory.identity import write_identity

    store = get_memory_store()
    known = {str(item.get("id")) for item in facts_before if item.get("id")}
    removed_texts: list[str] = []
    for fid in removes:
        if fid not in known:
            continue
        before_text = next((str(item.get("text") or "") for item in facts_before if str(item.get("id")) == fid), "")
        if store.delete(fid):
            removed_texts.append(before_text or fid)
            try:
                from ontology.store import get_ontology_store

                ont = get_ontology_store()
                if ont.path.is_file():
                    ont.retract_claims_for_chunk(fid, tombstone=False)
            except Exception:
                pass

    added_texts: list[str] = []
    added_ids: list[str] = []
    for row in adds:
        text = str(row.get("text") or "").strip()
        key = str(row.get("key") or "").strip()
        if not text:
            continue
        if not key:
            from memory.writeback import fact_key_for

            key = fact_key_for(text)
        created = store.add_fact(text, key=key, source="dream", confidence=0.7)
        if created:
            added_texts.append(text)
            if isinstance(created, dict) and created.get("id"):
                added_ids.append(str(created["id"]))
                try:
                    from ontology.memory_graph import sync_fact_to_ontology

                    # Sync explicitly even when FakeStore is used in tests.
                    sync_fact_to_ontology(
                        text=text,
                        key=key,
                        chunk_id=str(created["id"]),
                        source="dream",
                        confidence=0.7,
                        memory_store=store if hasattr(store, "_chunks") else None,
                    )
                except Exception:
                    pass

    memory_rewritten = False
    if memory_md and memory_md != memory_before.strip():
        write_identity(memory=memory_md)
        memory_rewritten = True

    if session_ids or added_ids:
        try:
            from ontology.provenance import record_dream_provenance

            record_dream_provenance(
                str(int(time.time() * 1000)),
                session_ids=session_ids or [],
                added_fact_ids=added_ids,
                memory_rewritten=memory_rewritten,
            )
        except Exception:
            pass

    summary = str(proposal.get("summary") or "").strip()
    if not summary:
        summary = (
            f"Dream updated memory ({len(added_texts)} fact add(s), "
            f"{len(removed_texts)} remove(s)"
            + (", MEMORY.md rewritten" if memory_rewritten else "")
            + ")."
        )
    return {
        "ok": True,
        "mode": proposal.get("mode") or "",
        "summary": summary,
        "facts_added": len(added_texts),
        "facts_removed": len(removed_texts),
        "memory_rewritten": memory_rewritten,
        "added": added_texts,
        "removed": removed_texts,
        "error": "",
    }
