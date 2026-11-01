"""Filesystem working memory. Large outputs live here; the model gets a handle + summary."""
from __future__ import annotations

import json
import math
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from config import data_root

# A turn longer than this is replaced in the prompt by a chunk catalog.
INLINE_CHARS = 900
# Each stored piece the agent can open on its own.
CHUNK_CHARS = 800
# head = first N chars (legacy). semantic_words = top-K words by local n-gram similarity to the body.
PREVIEW_MODE_HEAD = "head"
PREVIEW_MODE_SEMANTIC = "semantic_words"
_PREVIEW_MODES = {PREVIEW_MODE_HEAD, PREVIEW_MODE_SEMANTIC}
_URI_RE = re.compile(r"artifact://([^/\s]+)/([A-Za-z0-9._-]{1,80})")
_CHUNK_LINE = re.compile(r"^(c\d{2})\s+(.*)$", re.MULTILINE)
_WORD_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_\-./]{0,47}")
_FILLER_WORD = re.compile(r"^(?:y+|x+|z+|0+)$", re.IGNORECASE)
# Opaque ids / rates stay out of catalog previews so agentic open still has work to do
# and A/B vs head stays fair (needles must not leak into the 40-word list).
_OPAQUE_TOKEN = re.compile(
    r"^(?:"
    r"[A-Z]{2,}[-_]?\d+[A-Z0-9_-]*"  # VERDICT-82, CODE_01
    r"|\d+\.\d+"  # 0.0825
    r"|[0-9a-f]{8,}"  # hex digests
    r")$",
    re.IGNORECASE,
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
        "than",
        "then",
        "also",
        "only",
        "not",
        "but",
        "if",
        "so",
        "do",
        "does",
        "did",
        "have",
        "has",
        "had",
        "will",
        "can",
        "may",
        "we",
        "you",
        "they",
        "their",
        "our",
        "your",
    }
)


def get_preview_mode(override: Optional[str] = None) -> str:
    """Resolve preview mode. Override > PROMETHEUS_CHUNK_PREVIEW > head."""
    raw = (override or os.environ.get("PROMETHEUS_CHUNK_PREVIEW") or PREVIEW_MODE_HEAD).strip().lower()
    if raw in ("semantic", "semantic_words", "words"):
        return PREVIEW_MODE_SEMANTIC
    if raw in _PREVIEW_MODES:
        return raw
    return PREVIEW_MODE_HEAD


def _char_ngrams(text: str, n: int = 3) -> dict[str, float]:
    body = re.sub(r"\s+", " ", (text or "").lower()).strip()
    if not body:
        return {}
    if len(body) < n:
        return {body: 1.0}
    counts: dict[str, float] = {}
    for i in range(len(body) - n + 1):
        gram = body[i : i + n]
        counts[gram] = counts.get(gram, 0.0) + 1.0
    return counts


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    keys = set(a) & set(b)
    if not keys:
        return 0.0
    dot = sum(a[k] * b[k] for k in keys)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / (na * nb)


def _skip_preview_token(word: str) -> bool:
    low = (word or "").lower()
    if not low or low in _STOP or len(low) < 2:
        return True
    if _FILLER_WORD.match(low) or (len(set(low)) <= 2 and len(low) >= 6):
        return True
    if _OPAQUE_TOKEN.match(word) or _OPAQUE_TOKEN.match(low):
        return True
    return False


def semantic_preview_words(text: str, *, max_words: int = 40) -> str:
    """Pick up to ``max_words`` tokens most similar (char-ngram cosine) to the full body.

    Local-only: no cloud embeddings. Words come from the text itself; stopwords,
    fillers, and opaque ids/rates are skipped so catalogs hint topic without
    leaking needle answers. Order is similarity desc, then first appearance.
    """
    body = text or ""
    words = _WORD_RE.findall(body)
    if not words:
        return ""
    limit = max(1, int(max_words))
    if len(words) <= limit:
        seen: list[str] = []
        for word in words:
            if _skip_preview_token(word):
                continue
            if word not in seen:
                seen.append(word)
            if len(seen) >= limit:
                break
        if seen:
            return " ".join(seen)
        fallback = [w for w in words if not _skip_preview_token(w)]
        return " ".join((fallback or words)[:limit])

    target = _char_ngrams(body)
    scored: list[tuple[float, int, str]] = []
    seen_low: set[str] = set()
    for index, word in enumerate(words):
        low = word.lower()
        if low in seen_low or _skip_preview_token(word):
            continue
        seen_low.add(low)
        score = _cosine(_char_ngrams(word), target)
        score += min(0.05, 0.01 * max(0, len(word) - 3))
        scored.append((score, index, word))
    scored.sort(key=lambda row: (-row[0], row[1]))
    picked = [word for _score, _index, word in scored[:limit]]
    if not picked:
        fallback = [w for w in words if not _skip_preview_token(w)]
        return " ".join(fallback[:limit] or words[:limit])
    return " ".join(picked)


def make_preview(
    text: str,
    *,
    mode: Optional[str] = None,
    max_chars: int = 240,
    max_words: int = 40,
) -> str:
    """Artifact / chunk preview for catalogs. Default remains a head truncate."""
    body = (text or "").strip().replace("\n", " ")
    if not body:
        return ""
    chosen = get_preview_mode(mode)
    if chosen == PREVIEW_MODE_SEMANTIC:
        words = semantic_preview_words(body, max_words=max_words)
        if words:
            return words
    cap = max(16, int(max_chars))
    if len(body) > cap:
        return body[: cap - 1] + "…"
    return body


def artifacts_root(run_id: Optional[str] = None) -> Path:
    base = data_root() / "prometheus-artifacts"
    if run_id:
        base = base / run_id
    base.mkdir(parents=True, exist_ok=True)
    return base


def write_artifact(
    name: str,
    content: str,
    *,
    run_id: Optional[str] = None,
    kind: str = "note",
) -> dict[str, Any]:
    safe = "".join(c if c.isalnum() or c in ("-", "_", ".") else "_" for c in (name or "note"))[:80]
    if not safe:
        safe = "note"
    path = artifacts_root(run_id) / safe
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    if len(text) > 2_000_000:
        return {"ok": False, "error": "artifact exceeds 2MB limit", "name": safe}
    path.write_text(text, encoding="utf-8")
    summary = make_preview(text, max_chars=240, max_words=40)
    return {
        "ok": True,
        "name": safe,
        "uri": f"artifact://{run_id or '_'}/{safe}",
        "path": str(path),
        "kind": kind,
        "bytes": path.stat().st_size,
        "summary": summary,
        "preview_mode": get_preview_mode(),
        "created_at": time.time(),
    }


def parse_artifact_uri(text: str) -> tuple[str, Optional[str]] | None:
    """Return ``(name, run_id)`` for the first ``artifact://`` id in ``text``."""
    match = _URI_RE.search(text or "")
    if not match:
        return None
    bucket, name = match.group(1), match.group(2).rstrip(".")
    run_id = None if bucket in ("", "_") else bucket
    return name, run_id


def _safe_name(name: str) -> str:
    safe = "".join(c if c.isalnum() or c in ("-", "_", ".") else "_" for c in (name or "note"))[:80]
    return safe or "note"


def split_chunks(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """Split on a line boundary near ``size`` so each piece can be opened alone."""
    body = text or ""
    width = max(200, int(size))
    if len(body) <= width:
        return [body] if body else []
    parts: list[str] = []
    start = 0
    while start < len(body):
        end = min(len(body), start + width)
        if end < len(body):
            newline = body.rfind("\n", start + width // 2, end)
            if newline > start:
                end = newline + 1
        parts.append(body[start:end])
        start = end
    return parts


def _chunk_filename(parent: str, chunk_id: str) -> str:
    safe = _safe_name(parent)
    stem, suffix = (safe.rsplit(".", 1) + [""])[:2] if "." in safe else (safe, "")
    suffix = f".{suffix}" if suffix else ""
    return f"{stem}-{chunk_id}{suffix}"[:80]


def write_chunks(name: str, content: str, *, run_id: Optional[str] = None) -> dict[str, Any]:
    """Store one file per chunk plus an index. The parent file stays the full text."""
    saved = write_artifact(name, content, run_id=run_id, kind="context")
    if not saved.get("ok"):
        return saved
    parent = saved["name"]
    rows = []
    for index, part in enumerate(split_chunks(content), start=1):
        chunk_id = f"c{index:02d}"
        filename = _chunk_filename(parent, chunk_id)
        piece = write_artifact(filename, part, run_id=run_id, kind="chunk")
        if not piece.get("ok"):
            continue
        # Catalog lines stay short in head mode; semantic mode uses up to 40 words.
        preview = make_preview(part, max_chars=72, max_words=40)
        rows.append({"id": chunk_id, "name": filename, "preview": preview})
    index_name = f"{parent}.chunks.json"[:80]
    write_artifact(index_name, json.dumps({"parent": parent, "chunks": rows}), run_id=run_id, kind="index")
    saved["chunks"] = rows
    return saved


def chunk_index(name: str, *, run_id: Optional[str] = None) -> list[dict[str, str]]:
    parent = _safe_name(name)
    loaded = read_artifact(f"{parent}.chunks.json", run_id=run_id, max_chars=200_000)
    if not loaded.get("ok"):
        return []
    try:
        rows = json.loads(loaded["content"]).get("chunks") or []
    except json.JSONDecodeError:
        return []
    return [row for row in rows if isinstance(row, dict) and row.get("id")]


def format_catalog(saved: dict[str, Any]) -> str:
    rows = saved.get("chunks") or []
    lines = [
        f"Stored {len(rows)} chunks as {saved['uri']}",
        "Chunks:",
    ]
    for row in rows:
        lines.append(f"{row['id']} {row.get('preview') or ''}".rstrip())
    lines.append(
        f"read_chunks name=\"{saved['name']}\" chunks=[\"c01\"] loads the chunks that look relevant."
    )
    return "\n".join(lines)


def parse_catalog(text: str) -> tuple[Optional[str], Optional[str], list[dict[str, str]]]:
    """Return ``(parent_name, run_id, [{id, preview}])`` from a catalog left in a prompt."""
    found = parse_artifact_uri(text or "")
    rows = [{"id": match.group(1), "preview": match.group(2)} for match in _CHUNK_LINE.finditer(text or "")]
    if not found:
        return None, None, rows
    return found[0], found[1], rows


def read_chunks(
    name: str,
    chunk_ids: list[str],
    *,
    run_id: Optional[str] = None,
    max_chars: int = 8000,
) -> dict[str, Any]:
    """Load the named chunks and concatenate them in catalog order."""
    wanted = []
    for raw in chunk_ids or []:
        token = str(raw or "").strip().lower()
        match = re.search(r"c\d{2}", token)
        if match:
            wanted.append(match.group(0))
    index = chunk_index(name, run_id=run_id)
    by_id = {str(row["id"]): row for row in index}
    parts: list[str] = []
    opened: list[str] = []
    budget = max(1, int(max_chars))
    for chunk_id in wanted:
        row = by_id.get(chunk_id)
        if row is None or budget <= 0:
            continue
        loaded = read_artifact(str(row["name"]), run_id=run_id, max_chars=budget)
        if not loaded.get("ok"):
            continue
        parts.append(f"[{chunk_id}]\n{loaded['content']}")
        opened.append(chunk_id)
        budget -= len(loaded["content"])
    if not parts:
        return {"ok": False, "error": "no matching chunks", "name": _safe_name(name), "chunks": []}
    return {"ok": True, "name": _safe_name(name), "chunks": opened, "content": "\n\n".join(parts)}


def prompt_handle(
    text: str,
    *,
    name: str,
    run_id: Optional[str] = None,
    inline_chars: int = INLINE_CHARS,
    preview_mode: Optional[str] = None,
) -> str:
    """Keep a chunk catalog in the prompt. Each chunk stays addressable by id.

    Text within ``inline_chars`` is returned unchanged. A longer body is stored
    as ordered chunks. The prompt lists a short preview of each so a later step
    can open the ones that look relevant.

    ``preview_mode`` temporarily overrides ``PROMETHEUS_CHUNK_PREVIEW`` for this
    write (``head`` vs ``semantic_words``) so A/B runs stay fair.
    """
    body = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    limit = max(80, int(inline_chars))
    if len(body) <= limit:
        return body
    prev_env = os.environ.get("PROMETHEUS_CHUNK_PREVIEW")
    if preview_mode is not None:
        os.environ["PROMETHEUS_CHUNK_PREVIEW"] = get_preview_mode(preview_mode)
    try:
        saved = write_chunks(name, body, run_id=run_id)
    finally:
        if preview_mode is not None:
            if prev_env is None:
                os.environ.pop("PROMETHEUS_CHUNK_PREVIEW", None)
            else:
                os.environ["PROMETHEUS_CHUNK_PREVIEW"] = prev_env
    if not saved.get("ok"):
        return body[: limit - 20] + "…[truncated]"
    if not saved.get("chunks"):
        return body[: limit - 20] + "…[truncated]"
    return format_catalog(saved)


def read_artifact(name: str, *, run_id: Optional[str] = None, max_chars: int = 8000) -> dict[str, Any]:
    safe = "".join(c if c.isalnum() or c in ("-", "_", ".") else "_" for c in (name or ""))[:80]
    path = artifacts_root(run_id) / safe
    if not path.is_file():
        return {"ok": False, "error": f"artifact not found: {safe}"}
    cap = max(1, int(max_chars))
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        content = handle.read(cap)
        more = handle.read(1)
    return {
        "ok": True,
        "uri": f"artifact://{run_id or '_'}/{safe}",
        "content": content,
        "truncated": bool(more),
    }


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]
