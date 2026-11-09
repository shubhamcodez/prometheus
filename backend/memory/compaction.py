"""History compaction under a token budget (MemGPT flush / ACM compact).

Extractive, deterministic, no extra LLM. Older turns become a bounded summary;
the recent tail stays verbatim and is itself trimmed if it exceeds the budget.
"""
from __future__ import annotations

from .thread_context import is_agent_trace, summarize_agent_trace
from .tokens import clip_tail_to_tokens, estimate_tokens, clip_to_tokens

_SUMMARY_PREFIX = "Earlier conversation ("
_CHECKPOINT_PREFIX = "Long-term chat summary ("
_BRIEF_MARK = "TASK STATE (canonical brief"


def _is_prior_summary(message: dict) -> bool:
    role = (message.get("role") or "").strip()
    text = message.get("content") or ""
    return role == "system" and (text.startswith(_SUMMARY_PREFIX) or text.startswith(_CHECKPOINT_PREFIX))


def _is_task_brief(message: dict) -> bool:
    role = (message.get("role") or "").strip()
    text = str(message.get("content") or "")
    return role == "system" and text.startswith(_BRIEF_MARK)


def _split_brief(messages: list[dict], explicit: str) -> tuple[list[dict], str]:
    """Lift a canonical brief out of history so a later compact cannot drop it."""
    brief = (explicit or "").strip()
    kept: list[dict] = []
    embedded = ""
    for message in messages or []:
        if _is_task_brief(message):
            if not embedded:
                embedded = str(message.get("content") or "").strip()
            continue
        kept.append(message)
    return kept, brief or embedded


def _attach_brief(packed: list[dict], brief: str) -> list[dict]:
    text = (brief or "").strip()
    if not text:
        return packed
    msg = {"role": "system", "content": text}
    if packed and str(packed[0].get("content") or "").startswith(_CHECKPOINT_PREFIX):
        return [packed[0], msg, *packed[1:]]
    return [msg, *packed]


def _finish_compact(packed: list[dict], stats: dict, brief: str) -> tuple[list[dict], dict]:
    text = (brief or "").strip()
    if not text:
        return packed, stats
    out = dict(stats)
    out["task_brief"] = True
    out["task_brief_tokens"] = estimate_tokens(text)
    return _attach_brief(packed, text), out


def dialogue_prefix_summary(messages: list[dict], *, keep_recent: int = 12, max_lines: int = 40) -> tuple[int, str]:
    """Extractive summary of the dialogue prefix. Returns (covered user/assistant count, text)."""
    dialogue = [m for m in messages or [] if (m.get("role") or "") in ("user", "assistant")]
    if len(dialogue) <= keep_recent + 8:
        return 0, ""
    older = dialogue[:-keep_recent]
    lines = []
    for message in older[:max_lines]:
        role = message.get("role") or "user"
        text = (message.get("content") or "").replace("\n", " ").strip()
        if not text:
            continue
        lines.append(f"- {role}: {text[:180]}")
    extra = len(older) - max_lines
    if extra > 0:
        lines.append(f"- … {extra} older lines omitted")
    if not lines:
        return 0, ""
    return len(older), "\n".join(lines)


def _drop_covered(messages: list[dict], local_cover: int) -> list[dict]:
    """Drop the first `local_cover` user/assistant turns, and tool rows that sit in that prefix."""
    if local_cover <= 0:
        return list(messages or [])
    kept = []
    seen = 0
    for message in messages or []:
        role = message.get("role") or ""
        if role in ("user", "assistant"):
            if seen < local_cover:
                seen += 1
                continue
            seen += 1
            kept.append(message)
        elif seen < local_cover:
            continue
        else:
            kept.append(message)
    return kept


def compact_history(
    messages: list[dict],
    *,
    token_budget: int = 6000,
    keep_recent: int = 12,
    checkpoint: dict | None = None,
    prefix_offset: int = 0,
    query: str = "",
    task_brief: str = "",
) -> tuple[list[dict], dict]:
    """
    Return (messages_for_model, stats).
    Prior compaction summaries are dropped so they are not treated as policy.
    A canonical task brief is kept whole: it is not summarized and not tail-clipped.
    If the recent tail alone exceeds the budget, oldest recent turns are dropped
    and remaining contents are tail-clipped.

    `checkpoint` is the durable summary of a prefix of the full chat (MemGPT
    recall storage stays verbatim on disk; this is only the prompt stand-in).
    `prefix_offset` is how many user/assistant turns were sliced off before
    `messages` (the caller passed a tail). Those turns are not in `messages`,
    so the checkpoint text is still prepended.

    When ``query`` is set, older-turn summary lines are ranked by query overlap
    and salience (codes/rates) instead of first-come truncation.
    """
    messages, brief = _split_brief(list(messages or []), task_brief)
    if brief:
        token_budget = max(40, int(token_budget) - estimate_tokens(brief) - 8)
    lead = None
    if isinstance(checkpoint, dict) and str(checkpoint.get("text") or "").strip():
        through = int(checkpoint.get("through_count") or 0)
        if through > 0:
            offset = max(0, int(prefix_offset or 0))
            local_cover = max(0, through - offset)
            messages = _drop_covered(messages, local_cover)
            lead_body = clip_to_tokens(str(checkpoint.get("text") or "").strip(), max(80, token_budget // 4))
            lead = {
                "role": "system",
                "content": f"{_CHECKPOINT_PREFIX}{through} earlier messages):\n{lead_body}",
            }
            token_budget = max(200, token_budget - estimate_tokens(lead["content"]) - 8)
    rows = []
    costs: list[int] = []
    for m in messages or []:
        if (m.get("role") or "") not in ("user", "assistant") or _is_prior_summary(m):
            continue
        body = str(m.get("content") or "")
        if (m.get("role") or "") == "assistant" and is_agent_trace(body):
            body = summarize_agent_trace(body)
        rows.append({**m, "content": body})
        costs.append(estimate_tokens(body))
    stats = {
        "original_messages": len(rows),
        "original_tokens": sum(costs),
        "compacted": False,
    }
    if lead is not None:
        stats["checkpoint"] = True
    if not rows or stats["original_tokens"] <= token_budget:
        packed = [lead] + rows if lead is not None else rows
        return _finish_compact(packed, stats, brief)

    recent = rows[-keep_recent:] if len(rows) > keep_recent else list(rows)
    recent_costs = costs[-keep_recent:] if len(costs) > keep_recent else list(costs)
    older = rows[:-keep_recent] if len(rows) > keep_recent else []

    def _recent_tokens(items_costs: list[int]) -> int:
        return sum(items_costs)

    while len(recent) > 2 and _recent_tokens(recent_costs) > token_budget:
        older.append(recent.pop(0))
        recent_costs.pop(0)

    clipped: list[dict] = []
    clipped_costs: list[int] = []
    remain = token_budget
    for m in reversed(recent):
        body = str(m.get("content") or "")
        cost = estimate_tokens(body)
        if cost > remain:
            budget = max(40, remain)
            if is_agent_trace(body) or body.startswith("Desktop task"):
                head = clip_to_tokens(body, max(40, budget // 3))
                tail = clip_tail_to_tokens(body, max(40, budget - estimate_tokens(head)))
                body = head if not tail or tail in head else f"{head}\n{tail}"
            else:
                body = clip_tail_to_tokens(body, budget)
            cost = estimate_tokens(body)
        if remain <= 0:
            break
        clipped.append({**m, "content": body})
        clipped_costs.append(cost)
        remain -= cost
    recent = list(reversed(clipped))
    recent_tokens = sum(clipped_costs)
    summary_budget = max(80, token_budget - recent_tokens - 40)

    header = f"{_SUMMARY_PREFIX}{len(older)} messages, compacted):"
    candidates: list[str] = []
    for m in older:
        role = m.get("role") or "user"
        text = (m.get("content") or "").replace("\n", " ").strip()
        if not text:
            continue
        candidates.append(f"- {role}: {text[:180]}")
    if (query or "").strip() and candidates:
        from memory.query_pack import salience_lines

        # Char budget ~ 4 chars/token heuristic for the summary body.
        kept = salience_lines(
            candidates,
            query=query,
            max_lines=min(40, len(candidates)),
            max_chars=max(200, summary_budget * 4),
        )
        omitted = max(0, len(candidates) - len(kept))
        lines = [header] + kept
    else:
        lines = [header]
        used = estimate_tokens(header)
        omitted = 0
        for line in candidates:
            cost = estimate_tokens(line)
            if used + cost > summary_budget:
                omitted += 1
                continue
            lines.append(line)
            used += cost
    if omitted:
        lines.append(f"- … {omitted} older lines omitted")
    summary = "\n".join(lines)
    packed = [{"role": "system", "content": summary}] + recent
    stats["compacted"] = True
    stats["kept_recent"] = len(recent)
    stats["compacted_tokens"] = estimate_tokens(summary) + recent_tokens
    if lead is not None:
        packed = [lead] + packed
        stats["checkpoint"] = True
    return _finish_compact(packed, stats, brief)
