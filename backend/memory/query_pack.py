"""Query-conditioned extractive context packing for small / on-device models.

Failed battery arms asked the NPU to pick chunk ids from catalogs. This module
does the opposite: deterministically score spans against the current question
(lexical overlap + salience), then pack the winners under a char budget while
preserving document order. No second model call. No chunk catalogs.
"""
from __future__ import annotations

import re
from typing import Any, Optional

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-./]{1,47}")
_SALIENT = re.compile(
    r"(?:"
    r"[A-Z]{2,}[-_]?\d+[A-Z0-9_-]*"  # CODE-1234, VERDICT-82
    r"|\b\d+\.\d+\b"  # 0.0825
    r"|\b\d{4,}\b"
    r")"
)
_STOP = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "is",
        "are",
        "was",
        "were",
        "be",
        "this",
        "that",
        "with",
        "as",
        "by",
        "from",
        "at",
        "it",
        "its",
        "into",
        "reply",
        "then",
        "what",
        "which",
        "when",
        "where",
        "who",
    }
)


def _tokens(text: str) -> set[str]:
    out: set[str] = set()
    for match in _WORD.finditer(text or ""):
        word = match.group(0).lower()
        if word in _STOP or len(word) < 3:
            continue
        out.add(word)
    return out


def split_spans(text: str, *, max_span_chars: int = 320) -> list[str]:
    """Split a body into paragraph-ish spans, then hard-wrap long ones."""
    raw = (text or "").replace("\r\n", "\n")
    parts = [p.strip() for p in re.split(r"\n\s*\n|(?<=\n)(?=[A-Z])", raw) if p and p.strip()]
    if not parts:
        parts = [raw.strip()] if raw.strip() else []
    spans: list[str] = []
    for part in parts:
        if len(part) <= max_span_chars:
            spans.append(part)
            continue
        # Prefer line boundaries inside long blocks (chunk-shaped docs).
        lines = part.split("\n")
        buf = ""
        for line in lines:
            candidate = f"{buf}\n{line}".strip() if buf else line
            if len(candidate) > max_span_chars and buf:
                spans.append(buf)
                buf = line
            else:
                buf = candidate
        if buf:
            if len(buf) <= max_span_chars:
                spans.append(buf)
            else:
                for i in range(0, len(buf), max_span_chars):
                    spans.append(buf[i : i + max_span_chars])
    return spans


def score_span(span: str, query_tokens: set[str]) -> float:
    """Higher is better. Lexical overlap + boost for opaque codes/rates."""
    body = span or ""
    if not body.strip():
        return -1.0
    tokens = _tokens(body)
    overlap = len(tokens & query_tokens)
    salient = len(_SALIENT.findall(body))
    # Prefer denser signal: overlap dominates, salience breaks ties.
    density = overlap / max(1, len(tokens))
    return float(overlap) * 2.0 + float(salient) * 1.5 + density


def pack_for_query(
    text: str,
    query: str,
    *,
    max_chars: int = 900,
    max_spans: int = 8,
    max_span_chars: int = 320,
) -> dict[str, Any]:
    """Return an extractive pack for ``query`` under ``max_chars``.

    Spans keep source order. Empty query falls back to head+tail of the body.
    """
    body = text if isinstance(text, str) else str(text or "")
    q = (query or "").strip()
    budget = max(120, int(max_chars))
    if len(body) <= budget:
        return {
            "ok": True,
            "method": "inline",
            "content": body,
            "selected": 1 if body else 0,
            "total_spans": 1 if body else 0,
            "chars": len(body),
        }

    spans = split_spans(body, max_span_chars=max_span_chars)
    if not spans:
        return {"ok": False, "method": "empty", "content": "", "selected": 0, "total_spans": 0, "chars": 0}

    if not q:
        head = body[: budget // 2]
        tail = body[-(budget - len(head)) :]
        packed = head if tail in head else f"{head}\n…\n{tail}"
        return {
            "ok": True,
            "method": "head_tail",
            "content": packed[:budget],
            "selected": 2,
            "total_spans": len(spans),
            "chars": min(len(packed), budget),
        }

    q_tokens = _tokens(q)
    # Always keep query cue words that appear in leads ("code", "rate", …).
    ranked = sorted(
        ((score_span(span, q_tokens), idx, span) for idx, span in enumerate(spans)),
        key=lambda row: (-row[0], row[1]),
    )
    pick_idx: list[int] = []
    used = 0
    for score, idx, span in ranked:
        if score < 0.5 and pick_idx:
            continue
        cost = len(span) + (1 if pick_idx else 0)
        if used + cost > budget and pick_idx:
            continue
        pick_idx.append(idx)
        used += cost
        if len(pick_idx) >= max_spans:
            break
    if not pick_idx:
        # Fail open to the highest-scoring single span or a head clip.
        if ranked:
            pick_idx = [ranked[0][1]]
        else:
            return {
                "ok": True,
                "method": "head",
                "content": body[:budget],
                "selected": 1,
                "total_spans": len(spans),
                "chars": min(len(body), budget),
            }

    pick_idx.sort()
    parts = [spans[i] for i in pick_idx]
    content = "\n".join(parts)
    if len(content) > budget:
        content = content[: budget - 1] + "…"
    return {
        "ok": True,
        "method": "query_pack",
        "content": content,
        "selected": len(pick_idx),
        "total_spans": len(spans),
        "chars": len(content),
        "indices": pick_idx,
    }


def salience_lines(
    lines: list[str],
    *,
    query: str = "",
    max_lines: int = 24,
    max_chars: int = 1200,
) -> list[str]:
    """Rank extractive summary lines; keep high-salience / query-overlapping ones."""
    q_tokens = _tokens(query)
    scored: list[tuple[float, int, str]] = []
    for idx, line in enumerate(lines or []):
        text = (line or "").strip()
        if not text:
            continue
        scored.append((score_span(text, q_tokens), idx, text))
    scored.sort(key=lambda row: (-row[0], row[1]))
    kept_idx = sorted(row[1] for row in scored[: max(1, int(max_lines))])
    out: list[str] = []
    used = 0
    by_idx = {idx: text for _score, idx, text in scored}
    for idx in kept_idx:
        text = by_idx[idx]
        cost = len(text) + 1
        if used + cost > max_chars and out:
            break
        out.append(text)
        used += cost
    return out


def maybe_pack_loaded_context(
    body: str,
    query: str,
    *,
    max_chars: int = 900,
    threshold_chars: int = 900,
) -> dict[str, Any]:
    """Apply production pack_mode to a loaded artifact body.

    Used by chat (`tools/runner`) and coding (`swe_tools.read_note`) so long
    notes enter the prompt via the phase-3 keep winner (`query_pack`).
    """
    text = body if isinstance(body, str) else str(body or "")
    try:
        from config import get_context_pack_mode

        mode = get_context_pack_mode()
    except Exception:
        mode = "off"
    if mode != "query_pack" or len(text) <= max(80, int(threshold_chars)):
        return {
            "ok": True,
            "method": "raw",
            "content": text,
            "packed": False,
            "chars": len(text),
        }
    packed = pack_for_query(text, query or "", max_chars=max_chars)
    return {
        "ok": bool(packed.get("ok")),
        "method": str(packed.get("method") or "query_pack"),
        "content": str(packed.get("content") or text),
        "packed": True,
        "chars": int(packed.get("chars") or len(str(packed.get("content") or ""))),
        "selected": packed.get("selected"),
        "total_spans": packed.get("total_spans"),
    }
