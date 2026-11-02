"""Lossy soft-compression *proxy* for on-device context (no trained adapters).

True soft compression (AutoCompressor / xRAG continuous tokens) needs weights
this stack does not ship. This module implements the strongest portable
stand-in: sentence-level lossy shortening that drops low-signal filler while
preserving salient codes/rates. It is measured under the keep rule; fail →
do not adopt into production pack_mode.
"""
from __future__ import annotations

import re
from typing import Any

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_SALIENT = re.compile(
    r"(?:"
    r"[A-Z]{2,}[-_]?\d+[A-Z0-9_-]*"
    r"|\b\d+\.\d+\b"
    r"|\b\d{4,}\b"
    r")"
)
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-./]{1,47}")


def soft_compress_text(text: str, *, max_chars: int = 700) -> dict[str, Any]:
    """Compress ``text`` under ``max_chars`` without a second model call.

    Keeps sentences that hold salience tokens or denser word mass; truncates
    others to a short stub. Returns method metadata for battery logs.
    """
    raw = (text or "").strip()
    if not raw:
        return {"content": "", "method": "soft_compress_empty", "selected": 0, "total": 0}
    if len(raw) <= max_chars:
        return {
            "content": raw,
            "method": "soft_compress_passthrough",
            "selected": 1,
            "total": 1,
            "chars": len(raw),
        }

    parts = [p.strip() for p in _SENTENCE.split(raw) if p and p.strip()]
    if not parts:
        clipped = raw[: max(1, max_chars - 1)] + "…"
        return {
            "content": clipped,
            "method": "soft_compress_clip",
            "selected": 1,
            "total": 1,
            "chars": len(clipped),
        }

    scored: list[tuple[float, int, str]] = []
    for idx, sent in enumerate(parts):
        sal = 3.0 if _SALIENT.search(sent) else 0.0
        dens = min(2.0, len(_WORD.findall(sent)) / 12.0)
        # Prefer early+late sentences slightly (StreamingLLM-ish anchors).
        edge = 0.35 if idx < 2 or idx >= len(parts) - 2 else 0.0
        scored.append((sal + dens + edge, idx, sent))

    scored.sort(key=lambda row: (-row[0], row[1]))
    budget = max(64, int(max_chars))
    chosen: list[tuple[int, str]] = []
    used = 0
    for _score, idx, sent in scored:
        keep = sent
        if _SALIENT.search(sent):
            piece = keep
        else:
            # Lossy soft stub: keep a short head of low-signal sentences.
            piece = (keep[:48].rstrip() + "…") if len(keep) > 48 else keep
        add = len(piece) + (1 if chosen else 0)
        if used + add > budget and chosen:
            continue
        if used + add > budget and not chosen:
            piece = piece[: max(1, budget - 1)] + "…"
            add = len(piece)
        chosen.append((idx, piece))
        used += add
        if used >= budget:
            break

    chosen.sort(key=lambda row: row[0])
    content = "\n".join(piece for _i, piece in chosen)
    if len(content) > budget:
        content = content[: budget - 1] + "…"
    return {
        "content": content,
        "method": "soft_compress_lossy_sentences",
        "selected": len(chosen),
        "total": len(parts),
        "chars": len(content),
        "note": (
            "Proxy only — no AutoCompressor/xRAG adapters on this stack. "
            "Measured under keep rule; reject removes adoption."
        ),
    }
