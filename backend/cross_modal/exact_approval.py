"""Exact-bound approvals for Google draft/send (XMO-14 / PR-17 adjacency).

Approvals bind to content-addressed operation args (and optional code/origin
revision). A stale grant cannot authorize a mutated draft or send target.
This is foundations + mock reconcile — not live Google OAuth E2E.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from runtime.effect_ledger import args_digest


class ExactApprovalDenied(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass
class ExactApproval:
    id: str
    channel: str
    operation: str
    args_digest: str
    revision: str = ""
    origin: str = ""
    created_at: float = 0.0
    expires_at: float = 0.0
    consumed: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "channel": self.channel,
            "operation": self.operation,
            "args_digest": self.args_digest,
            "revision": self.revision,
            "origin": self.origin,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "consumed": self.consumed,
            "meta": dict(self.meta),
        }


_DEFAULT_TTL = 30 * 60
_STORE: dict[str, ExactApproval] = {}


def clear_exact_approvals() -> None:
    _STORE.clear()


def _payload_digest(*, operation: str, args: Any, revision: str = "", origin: str = "") -> str:
    body = {
        "operation": (operation or "").strip().lower(),
        "args": args if args is not None else {},
        "revision": (revision or "").strip(),
        "origin": (origin or "").strip(),
    }
    return args_digest(body)


def mint_exact_approval(
    *,
    channel: str,
    operation: str,
    args: Any,
    revision: str = "",
    origin: str = "",
    ttl_sec: float = _DEFAULT_TTL,
    meta: Optional[dict[str, Any]] = None,
) -> ExactApproval:
    now = time.time()
    grant = ExactApproval(
        id=str(uuid.uuid4()),
        channel=(channel or "google").strip().lower() or "google",
        operation=(operation or "").strip().lower(),
        args_digest=_payload_digest(operation=operation, args=args, revision=revision, origin=origin),
        revision=(revision or "").strip(),
        origin=(origin or "").strip(),
        created_at=now,
        expires_at=now + max(1.0, float(ttl_sec or _DEFAULT_TTL)),
        meta=dict(meta or {}),
    )
    _STORE[grant.id] = grant
    return grant


def validate_exact_approval(
    grant: ExactApproval | dict[str, Any] | str,
    *,
    operation: str,
    args: Any,
    revision: str = "",
    origin: str = "",
    now: Optional[float] = None,
    consume: bool = False,
) -> ExactApproval:
    """Refuse when digest/revision/origin drift, expired, or already consumed."""
    clock = time.time() if now is None else float(now)
    if isinstance(grant, str):
        row = _STORE.get(grant.strip())
        if row is None:
            raise ExactApprovalDenied("unknown_approval", grant)
        grant_obj = row
    elif isinstance(grant, dict):
        grant_obj = ExactApproval(
            id=str(grant.get("id") or ""),
            channel=str(grant.get("channel") or "google"),
            operation=str(grant.get("operation") or ""),
            args_digest=str(grant.get("args_digest") or ""),
            revision=str(grant.get("revision") or ""),
            origin=str(grant.get("origin") or ""),
            created_at=float(grant.get("created_at") or 0),
            expires_at=float(grant.get("expires_at") or 0),
            consumed=bool(grant.get("consumed")),
            meta=dict(grant.get("meta") or {}),
        )
    else:
        grant_obj = grant

    if grant_obj.consumed:
        raise ExactApprovalDenied("already_consumed", grant_obj.id)
    if clock > float(grant_obj.expires_at):
        raise ExactApprovalDenied("expired", grant_obj.id)

    op = (operation or "").strip().lower()
    if op != grant_obj.operation:
        raise ExactApprovalDenied("operation_mismatch", f"{grant_obj.operation}!={op}")

    want = _payload_digest(operation=op, args=args, revision=revision, origin=origin)
    if want != grant_obj.args_digest:
        raise ExactApprovalDenied(
            "digest_mismatch",
            "Approval target changed (args, revision, or origin)",
        )
    if (revision or "").strip() and grant_obj.revision and (revision or "").strip() != grant_obj.revision:
        raise ExactApprovalDenied("revision_mismatch", revision)
    if (origin or "").strip() and grant_obj.origin and (origin or "").strip() != grant_obj.origin:
        raise ExactApprovalDenied("origin_mismatch", origin)

    if consume:
        grant_obj.consumed = True
        if grant_obj.id in _STORE:
            _STORE[grant_obj.id] = grant_obj
    return grant_obj


def google_draft_then_send(
    *,
    draft_args: dict[str, Any],
    send_args: dict[str, Any],
    execute_send,
    revision: str = "",
    approve_send: bool = True,
) -> dict[str, Any]:
    """Simulated draft → exact-approve → send with ledger-friendly idempotency.

    ``execute_send`` must be a zero-arg callable (typically FakeProvider wrapper).
    Without ``approve_send``, send is refused. Digests for draft and send differ
    when bodies differ — a draft approval never authorizes a mutated send.
    """
    from runtime.external_send import FakeProvider, execute_external_send

    draft_grant = mint_exact_approval(
        channel="gmail",
        operation="gmail_draft",
        args=draft_args,
        revision=revision,
    )
    # Draft is local staging only — no external send.
    draft_receipt = {
        "ok": True,
        "drafted": True,
        "approval_id": draft_grant.id,
        "args_digest": draft_grant.args_digest,
    }
    if not approve_send:
        return {
            "ok": False,
            "draft": draft_receipt,
            "sent": False,
            "error": "send_not_approved",
        }
    send_grant = mint_exact_approval(
        channel="gmail",
        operation="gmail_send",
        args=send_args,
        revision=revision,
    )
    try:
        validate_exact_approval(
            send_grant,
            operation="gmail_send",
            args=send_args,
            revision=revision,
            consume=True,
        )
    except ExactApprovalDenied as exc:
        return {
            "ok": False,
            "draft": draft_receipt,
            "sent": False,
            "error": exc.code,
            "detail": exc.detail,
        }

    # Prefer caller execute; otherwise a FakeProvider under a stable key.
    key = f"s3:exact:{send_grant.id}"
    if callable(execute_send) and not isinstance(execute_send, FakeProvider):
        out = execute_external_send(
            channel="gmail",
            operation="gmail_send",
            args=send_args,
            idempotency_key=key,
            provider=execute_send,
        )
    else:
        fake = execute_send if isinstance(execute_send, FakeProvider) else FakeProvider("gmail")
        out = execute_external_send(
            channel="gmail",
            operation="gmail_send",
            args=send_args,
            idempotency_key=key,
            fake=fake,
        )
    return {
        "ok": bool(out.get("ok")),
        "draft": draft_receipt,
        "sent": bool(out.get("sent") or out.get("ok")),
        "send": out,
        "approval_id": send_grant.id,
    }


def approval_binding_hash(args: Any) -> str:
    """Public helper matching hitl enqueue binding."""
    return hashlib.sha256(
        json.dumps(args if args is not None else {}, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:32]
