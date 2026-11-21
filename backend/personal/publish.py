"""Scheduled social publishing with exact persisted grants (F07).

External posts never inherit global Agent / autonomy. Each occurrence needs its
own approved grant bound to account + audience + content hash. A consumed grant
cannot be reused on retry — that forces a fresh approval.

Interactive Personal-info posting (plugin / Bluesky / Mastodon / browser) lives
in ``personal.posting`` and is re-exported here so existing imports and test
patches on ``personal.publish`` keep working. That driver is user-initiated via
``/personal/posts``; ambient agent posts still require a grant.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from typing import Any, Callable, Optional

# Interactive driver (Personal page + test_personal_social). Patches target this
# module's ``_plugins``, so re-export the name rather than only the callables.
from personal.posting import (  # noqa: E402
    _plugins,
    annotate_channels,
    create_post,
    run_due,
    save_media,
)

__all__ = [
    "annotate_channels",
    "assert_publish_allowed",
    "content_hash",
    "create_grant",
    "create_post",
    "get_grant",
    "publish_with_grant",
    "run_due",
    "run_due_publishes",
    "save_media",
    "schedule_occurrence",
    "_plugins",
]

_LOCK = threading.Lock()
_FILE_MAX = 1_000_000


def _grants_path(*, create: bool = False):
    from config import data_root

    path = data_root() / "personal" / "social-publish-grants.json"
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _schedule_path(*, create: bool = False):
    from config import data_root

    path = data_root() / "personal" / "social-publish-schedule.json"
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def content_hash(text: str, *, attachments: Optional[list] = None) -> str:
    blob = json.dumps(
        {"text": text or "", "attachments": list(attachments or [])},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _load_json(path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        if path.stat().st_size > _FILE_MAX:
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return []
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict)]


def _save_json(path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def create_grant(
    *,
    account: str,
    audience: str,
    text: str,
    attachments: Optional[list] = None,
    occurrence_id: Optional[str] = None,
    expires_at: Optional[float] = None,
) -> dict[str, Any]:
    """Persist an exact-action grant. Does not run the post."""
    digest = content_hash(text, attachments=attachments)
    rec = {
        "id": str(uuid.uuid4()),
        "account": (account or "").strip(),
        "audience": (audience or "").strip(),
        "text": text or "",
        "attachments": list(attachments or []),
        "content_hash": digest,
        "occurrence_id": (occurrence_id or "").strip(),
        "status": "approved",
        "consumed": False,
        "created_at": time.time(),
        "expires_at": float(expires_at) if expires_at else None,
        "consumed_at": None,
    }
    with _LOCK:
        path = _grants_path(create=True)
        rows = _load_json(path)
        rows.append(rec)
        _save_json(path, rows[-200:])
    return dict(rec)


def get_grant(grant_id: str) -> Optional[dict[str, Any]]:
    want = (grant_id or "").strip()
    if not want:
        return None
    with _LOCK:
        for row in _load_json(_grants_path()):
            if str(row.get("id") or "") == want:
                return dict(row)
    return None


def assert_publish_allowed(
    *,
    grant_id: str,
    account: str,
    audience: str,
    text: str,
    attachments: Optional[list] = None,
) -> Optional[str]:
    """Return an error if this exact post is not authorized.

    Ignores global run mode and autonomy. Only a matching unused grant authorizes.
    """
    grant = get_grant(grant_id)
    if not grant:
        return "No persisted publish grant for this occurrence."
    if grant.get("consumed") or grant.get("status") == "consumed":
        return "Publish grant was already used. Approve this post again to retry."
    if grant.get("status") != "approved":
        return "Publish grant is not approved."
    expires = grant.get("expires_at")
    if expires is not None and float(expires) < time.time():
        return "Publish grant expired."
    digest = content_hash(text, attachments=attachments)
    if digest != str(grant.get("content_hash") or ""):
        return "Post content changed; the prior grant no longer applies."
    if (account or "").strip() != str(grant.get("account") or "").strip():
        return "Publish grant account mismatch."
    if (audience or "").strip() != str(grant.get("audience") or "").strip():
        return "Publish grant audience mismatch."
    return None


def publish_with_grant(
    *,
    grant_id: str,
    account: str,
    audience: str,
    text: str,
    attachments: Optional[list] = None,
    execute: Optional[Callable[[], Any]] = None,
) -> dict[str, Any]:
    """Consume the exact grant, then run the side effect. Retries need a new grant."""
    err = assert_publish_allowed(
        grant_id=grant_id,
        account=account,
        audience=audience,
        text=text,
        attachments=attachments,
    )
    if err:
        return {"ok": False, "blocked": True, "error": err, "grant_id": grant_id}

    with _LOCK:
        # Consume under lock before the effect so a retry cannot reuse the grant.
        path = _grants_path(create=True)
        rows = _load_json(path)
        match = None
        for row in rows:
            if str(row.get("id") or "") != grant_id:
                continue
            match = row
            break
        if not match or match.get("consumed") or match.get("status") != "approved":
            return {
                "ok": False,
                "blocked": True,
                "error": "Publish grant was already used. Approve this post again to retry.",
                "grant_id": grant_id,
            }
        digest = content_hash(text, attachments=attachments)
        if digest != str(match.get("content_hash") or ""):
            return {
                "ok": False,
                "blocked": True,
                "error": "Post content changed; the prior grant no longer applies.",
                "grant_id": grant_id,
            }
        match["consumed"] = True
        match["consumed_at"] = time.time()
        match["status"] = "consumed"
        _save_json(path, rows)

    result = None
    error = None
    if callable(execute):
        try:
            result = execute()
        except Exception as exc:
            error = str(exc)
    else:
        # Containment stub: grant was valid and consumed; no network publisher yet.
        result = {
            "posted": False,
            "account": account,
            "audience": audience,
            "content_hash": content_hash(text, attachments=attachments),
            "note": "Grant consumed; external publisher adapter not configured.",
        }
    return {
        "ok": error is None,
        "error": error,
        "grant_id": grant_id,
        "result": result,
        "consumed": True,
    }


def schedule_occurrence(
    *,
    account: str,
    audience: str,
    text: str,
    run_at: float,
    attachments: Optional[list] = None,
    grant_id: Optional[str] = None,
) -> dict[str, Any]:
    """Queue one social occurrence. Without grant_id it will not post when due."""
    occ = {
        "id": str(uuid.uuid4()),
        "account": (account or "").strip(),
        "audience": (audience or "").strip(),
        "text": text or "",
        "attachments": list(attachments or []),
        "content_hash": content_hash(text, attachments=attachments),
        "run_at": float(run_at),
        "grant_id": (grant_id or "").strip(),
        "status": "scheduled",
        "last_error": "",
    }
    with _LOCK:
        path = _schedule_path(create=True)
        rows = _load_json(path)
        rows.append(occ)
        _save_json(path, rows[-200:])
    return dict(occ)


def run_due_publishes(*, now: Optional[float] = None, limit: int = 4) -> int:
    """Fire due social occurrences. Missing/spent grants block; no run-mode inheritance."""
    from agents.execution_policy import unattended_scope

    stamp = float(now if now is not None else time.time())
    fired = 0
    with _LOCK:
        path = _schedule_path(create=True)
        rows = _load_json(path)
        due = [
            row
            for row in rows
            if str(row.get("status") or "") == "scheduled"
            and float(row.get("run_at") or 0) <= stamp
        ][: max(1, limit)]

    for row in due:
        with unattended_scope(True):
            out = publish_with_grant(
                grant_id=str(row.get("grant_id") or ""),
                account=str(row.get("account") or ""),
                audience=str(row.get("audience") or ""),
                text=str(row.get("text") or ""),
                attachments=list(row.get("attachments") or []),
            )
        with _LOCK:
            path = _schedule_path(create=True)
            rows = _load_json(path)
            for item in rows:
                if str(item.get("id") or "") != str(row.get("id") or ""):
                    continue
                if out.get("ok"):
                    item["status"] = "posted"
                    item["last_error"] = ""
                else:
                    # Fail closed: do not leave as scheduled for ambient retry.
                    item["status"] = "blocked"
                    item["last_error"] = str(out.get("error") or "blocked")
                break
            _save_json(path, rows)
        fired += 1
    return fired
