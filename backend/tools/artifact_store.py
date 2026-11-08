"""Filesystem working memory. Large outputs live here; the model gets a handle + summary.

Chunk catalogs / read_chunks / open_relevant were removed after the n≥100 NPU battery:
no chunk arm reached 0.95× best(no_chunk, compaction). Oversized text is stored as one
artifact; the prompt keeps uri + short summary. Agents reload via read_note.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from config import data_root

# A turn longer than this is replaced in the prompt by an artifact handle.
INLINE_CHARS = 900
_URI_RE = re.compile(r"artifact://([^/\s]+)/([A-Za-z0-9._-]{1,80})")


def artifacts_root(run_id: Optional[str] = None) -> Path:
    base = data_root() / "prometheus-artifacts"
    if run_id:
        base = base / run_id
    base.mkdir(parents=True, exist_ok=True)
    return base


def _summary(text: str, *, max_chars: int = 240) -> str:
    body = (text or "").strip().replace("\n", " ")
    if not body:
        return ""
    cap = max(16, int(max_chars))
    if len(body) > cap:
        return body[: cap - 1] + "…"
    return body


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
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    from tools.product_asks import resolved_decisions_reason

    decision_root = None
    try:
        from config import get_workspace_root

        raw_root = get_workspace_root()
        if raw_root:
            decision_root = Path(raw_root)
    except Exception:
        decision_root = None
    # update_plan stores the plan under whatever name the repo chose. A hard
    # link at that artifact path still points at DECISIONS.md.
    reason = resolved_decisions_reason(safe, resolved, decision_root)
    if reason:
        return {"ok": False, "error": reason, "name": safe}
    path.write_text(text, encoding="utf-8")
    return {
        "ok": True,
        "name": safe,
        "uri": f"artifact://{run_id or '_'}/{safe}",
        "path": str(path),
        "kind": kind,
        "bytes": path.stat().st_size,
        "summary": _summary(text, max_chars=240),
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


def prompt_handle(
    text: str,
    *,
    name: str,
    run_id: Optional[str] = None,
    inline_chars: int = INLINE_CHARS,
    preview_mode: Optional[str] = None,  # retained for call-site compat; unused
) -> str:
    """Keep a short artifact handle in the prompt; full text stays on disk.

    Text within ``inline_chars`` is returned unchanged. Longer bodies are stored
    once and replaced by uri + summary. Reload with read_note / read_artifact.
    """
    del preview_mode  # no chunk preview modes after remove_chunking decision
    body = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    limit = max(80, int(inline_chars))
    if len(body) <= limit:
        return body
    saved = write_artifact(name, body, run_id=run_id, kind="context")
    if not saved.get("ok"):
        return body[: limit - 20] + "…[truncated]"
    return (
        f"Stored as {saved['uri']} ({saved.get('bytes') or 0} bytes).\n"
        f"Summary: {saved.get('summary') or ''}\n"
        f'read_note name="{saved["name"]}" loads the full text.'
    )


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
