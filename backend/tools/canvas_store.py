"""Durable shareable canvases beside chat.

A canvas is a local artifact (HTML, Markdown, Mermaid, SVG, or plain text) stored
under ``data_root()/prometheus-canvases``. Agents and the UI can write; a share
token yields a read-only local page without inventing a cloud host.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from pathlib import Path
from typing import Any, Optional

from config import data_root

_KINDS = frozenset({"html", "markdown", "md", "mermaid", "svg", "text", "json"})
_ID_RE = re.compile(r"^[a-f0-9]{8,16}$")
_TOKEN_RE = re.compile(r"^[a-f0-9]{24,48}$")
_TITLE_MAX = 120
_BODY_MAX = 1_500_000


def canvases_root() -> Path:
    root = data_root() / "prometheus-canvases"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _path_for(canvas_id: str) -> Path:
    return canvases_root() / f"{canvas_id}.json"


def _token_index_path() -> Path:
    return canvases_root() / "share-index.json"


def _safe_kind(kind: str) -> str:
    raw = (kind or "html").strip().lower()
    if raw == "md":
        raw = "markdown"
    if raw not in _KINDS:
        return "html"
    return raw


def _safe_title(title: str) -> str:
    text = " ".join((title or "").split())
    if not text:
        return "Canvas"
    return text[:_TITLE_MAX]


def _load(canvas_id: str) -> Optional[dict[str, Any]]:
    if not _ID_RE.fullmatch(canvas_id or ""):
        return None
    path = _path_for(canvas_id)
    if not path.is_file():
        return None
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size > _BODY_MAX + 64_000:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("id") != canvas_id:
        return None
    return data


def _save(rec: dict[str, Any]) -> dict[str, Any]:
    cid = str(rec.get("id") or "")
    path = _path_for(cid)
    payload = json.dumps(rec, ensure_ascii=False, indent=2)
    path.write_text(payload, encoding="utf-8")
    return rec


def _load_token_index() -> dict[str, str]:
    path = _token_index_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if _TOKEN_RE.fullmatch(str(k) or "")}


def _save_token_index(index: dict[str, str]) -> None:
    path = _token_index_path()
    path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")


def create_canvas(
    *,
    title: str = "Canvas",
    kind: str = "html",
    body: str = "",
    chat_id: str = "",
    source: str = "user",
) -> dict[str, Any]:
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    if len(text) > _BODY_MAX:
        return {"ok": False, "error": f"Canvas body exceeds {_BODY_MAX} characters."}
    cid = secrets.token_hex(6)
    now = time.time()
    rec = {
        "id": cid,
        "title": _safe_title(title),
        "kind": _safe_kind(kind),
        "body": text,
        "chat_id": (chat_id or "").strip()[:80],
        "source": (source or "user").strip()[:40] or "user",
        "share_token": "",
        "created_at": now,
        "updated_at": now,
    }
    _save(rec)
    return {"ok": True, "canvas": public_view(rec)}


def update_canvas(
    canvas_id: str,
    *,
    title: Optional[str] = None,
    kind: Optional[str] = None,
    body: Optional[str] = None,
) -> dict[str, Any]:
    rec = _load(canvas_id)
    if rec is None:
        return {"ok": False, "error": "Canvas not found."}
    if title is not None:
        rec["title"] = _safe_title(title)
    if kind is not None:
        rec["kind"] = _safe_kind(kind)
    if body is not None:
        text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        if len(text) > _BODY_MAX:
            return {"ok": False, "error": f"Canvas body exceeds {_BODY_MAX} characters."}
        rec["body"] = text
    rec["updated_at"] = time.time()
    _save(rec)
    return {"ok": True, "canvas": public_view(rec)}


def get_canvas(canvas_id: str) -> dict[str, Any]:
    rec = _load(canvas_id)
    if rec is None:
        return {"ok": False, "error": "Canvas not found."}
    return {"ok": True, "canvas": public_view(rec, include_body=True)}


def list_canvases(*, chat_id: str = "", limit: int = 40) -> dict[str, Any]:
    cap = max(1, min(100, int(limit or 40)))
    want = (chat_id or "").strip()
    rows: list[dict[str, Any]] = []
    for path in canvases_root().glob("*.json"):
        if path.name == "share-index.json":
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or not data.get("id"):
            continue
        if want and str(data.get("chat_id") or "") != want:
            continue
        rows.append(public_view(data, include_body=False))
    rows.sort(key=lambda row: float(row.get("updated_at") or 0), reverse=True)
    return {"ok": True, "canvases": rows[:cap]}


def delete_canvas(canvas_id: str) -> dict[str, Any]:
    rec = _load(canvas_id)
    if rec is None:
        return {"ok": False, "error": "Canvas not found."}
    token = str(rec.get("share_token") or "")
    try:
        _path_for(canvas_id).unlink()
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    if token:
        index = _load_token_index()
        if index.pop(token, None) is not None:
            _save_token_index(index)
    return {"ok": True, "id": canvas_id}


def mint_share_token(canvas_id: str) -> dict[str, Any]:
    rec = _load(canvas_id)
    if rec is None:
        return {"ok": False, "error": "Canvas not found."}
    old = str(rec.get("share_token") or "")
    token = secrets.token_hex(16)
    rec["share_token"] = token
    rec["updated_at"] = time.time()
    _save(rec)
    index = _load_token_index()
    if old:
        index.pop(old, None)
    index[token] = canvas_id
    _save_token_index(index)
    return {
        "ok": True,
        "id": canvas_id,
        "token": token,
        "path": f"/canvas/share/{token}",
        "canvas": public_view(rec, include_body=False),
    }


def revoke_share_token(canvas_id: str) -> dict[str, Any]:
    rec = _load(canvas_id)
    if rec is None:
        return {"ok": False, "error": "Canvas not found."}
    token = str(rec.get("share_token") or "")
    rec["share_token"] = ""
    rec["updated_at"] = time.time()
    _save(rec)
    if token:
        index = _load_token_index()
        if index.pop(token, None) is not None:
            _save_token_index(index)
    return {"ok": True, "id": canvas_id}


def get_by_share_token(token: str) -> dict[str, Any]:
    raw = (token or "").strip()
    if not _TOKEN_RE.fullmatch(raw):
        return {"ok": False, "error": "Unknown share link."}
    index = _load_token_index()
    cid = index.get(raw)
    if not cid:
        # Fall back: scan (index may be missing after a move).
        for path in canvases_root().glob("*.json"):
            if path.name == "share-index.json":
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and str(data.get("share_token") or "") == raw:
                cid = str(data.get("id") or "")
                break
    if not cid:
        return {"ok": False, "error": "Unknown share link."}
    rec = _load(cid)
    if rec is None or str(rec.get("share_token") or "") != raw:
        return {"ok": False, "error": "Unknown share link."}
    return {"ok": True, "canvas": public_view(rec, include_body=True)}


def public_view(rec: dict[str, Any], *, include_body: bool = True) -> dict[str, Any]:
    out = {
        "id": rec.get("id"),
        "title": rec.get("title") or "Canvas",
        "kind": rec.get("kind") or "html",
        "chat_id": rec.get("chat_id") or "",
        "source": rec.get("source") or "user",
        "shared": bool(rec.get("share_token")),
        "created_at": rec.get("created_at") or 0,
        "updated_at": rec.get("updated_at") or 0,
        "bytes": len(str(rec.get("body") or "").encode("utf-8")),
    }
    if include_body:
        out["body"] = rec.get("body") or ""
    if rec.get("share_token"):
        out["share_path"] = f"/canvas/share/{rec['share_token']}"
    return out


def export_html(rec: dict[str, Any]) -> str:
    """Self-contained HTML for download or the share page."""
    title = _html_escape(str(rec.get("title") or "Canvas"))
    kind = _safe_kind(str(rec.get("kind") or "html"))
    body = str(rec.get("body") or "")
    if kind == "html":
        if re.search(r"<html[\s>]", body, re.I) or body.lstrip().lower().startswith("<!doctype"):
            return body
        return (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<title>{title}</title></head><body>{body}</body></html>"
        )
    if kind == "svg" or body.lstrip().startswith("<svg"):
        return (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<title>{title}</title>"
            "<style>html,body{margin:0;background:#fff}</style></head><body>"
            f"{body}</body></html>"
        )
    if kind == "mermaid":
        # Share page keeps source; the app LivePreview renders mermaid locally.
        return (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<title>{title}</title>"
            "<style>body{font:14px/1.45 system-ui;margin:24px;white-space:pre-wrap}</style>"
            "</head><body><h1>"
            f"{title}</h1><pre class=\"mermaid\">{_html_escape(body)}</pre>"
            "<p><em>Mermaid source — open in Prometheus for a rendered preview.</em></p>"
            "</body></html>"
        )
    if kind in {"markdown", "md"}:
        return (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<title>{title}</title>"
            "<style>body{font:15px/1.5 system-ui;margin:24px;max-width:52rem}"
            "pre{background:#f4f4f5;padding:12px;overflow:auto}</style></head><body>"
            f"<h1>{title}</h1><pre>{_html_escape(body)}</pre></body></html>"
        )
    return (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        f"<title>{title}</title>"
        "<style>body{font:14px/1.45 ui-monospace,monospace;margin:24px;white-space:pre-wrap}</style>"
        f"</head><body><h1>{title}</h1><pre>{_html_escape(body)}</pre></body></html>"
    )


def share_page_html(token: str) -> tuple[int, str, str]:
    """Return ``(status, media_type, body)`` for the public share route."""
    got = get_by_share_token(token)
    if not got.get("ok"):
        html = (
            "<!doctype html><html><head><meta charset=\"utf-8\"><title>Canvas</title></head>"
            "<body style=\"font:15px system-ui;margin:2rem\">"
            "<p>That share link is missing or was revoked.</p></body></html>"
        )
        return 404, "text/html; charset=utf-8", html
    canvas = got["canvas"]
    return 200, "text/html; charset=utf-8", export_html(canvas)


def write_canvas_from_agent(
    *,
    title: str,
    body: str,
    kind: str = "html",
    chat_id: str = "",
    canvas_id: str = "",
) -> dict[str, Any]:
    """Create or update a canvas from a coding/SWE tool call."""
    if canvas_id:
        out = update_canvas(canvas_id, title=title or None, kind=kind, body=body)
        if out.get("ok"):
            out["uri"] = f"canvas://{canvas_id}"
        return out
    created = create_canvas(title=title or "Agent canvas", kind=kind, body=body, chat_id=chat_id, source="agent")
    if created.get("ok"):
        cid = created["canvas"]["id"]
        created["uri"] = f"canvas://{cid}"
        created["id"] = cid
    return created


def _html_escape(text: str) -> str:
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
