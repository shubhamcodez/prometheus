"""At-most-once external send executor (S2 / ADR-06).

Scheduled and external deliveries pass an ``idempotency_key`` (typically the
F26 occurrence key). The ledger records intent before the provider call.
Duplicate ticks and ambiguous timeouts do not blind-resend.

Deterministic fakes are the supported S2 Go path. Live Google is optional and
only used when a real ``execute`` callable is supplied and keys are present.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from runtime.effect_ledger import (
    begin_intent,
    lookup,
    mark_failed,
    mark_succeeded,
    mark_unknown,
    reconcile,
)

GOOGLE_WRITE_OPS = frozenset(
    {
        "event_create",
        "create_event",
        "calendar_event_create",
        "event_update",
        "update_event",
        "calendar_event_update",
        "event_delete",
        "delete_event",
        "calendar_event_delete",
        "gmail_send",
        "send_email",
        "send_message",
        "gmail_modify",
        "modify_message",
        "gmail_labels_modify",
    }
)


class AmbiguousTimeout(Exception):
    """Provider call timed out with no receipt — effect may or may not have landed."""


@dataclass
class FakeProvider:
    """In-memory provider that counts side effects for zero-dupe fixtures."""

    name: str
    sends: list[dict[str, Any]] = field(default_factory=list)
    fail_next: bool = False
    ambiguous_next: bool = False
    # Simulated remote store for reconcile probes (e.g. message ids).
    remote: dict[str, Any] = field(default_factory=dict)

    def send(self, operation: str, args: dict[str, Any]) -> dict[str, Any]:
        if self.ambiguous_next:
            self.ambiguous_next = False
            raise AmbiguousTimeout(f"{self.name}:ambiguous_timeout")
        if self.fail_next:
            self.fail_next = False
            return {"ok": False, "error": f"{self.name}:provider_error", "sent": False}
        receipt = f"{self.name}:{operation}:{len(self.sends) + 1}"
        row = {"operation": operation, "args": dict(args or {}), "receipt": receipt}
        self.sends.append(row)
        self.remote[receipt] = row
        # Stable lookup keys for reconcile fixtures.
        if operation in {"gmail_send", "send_email", "send_message"}:
            self.remote["last_gmail"] = receipt
        if operation in {"event_create", "create_event", "calendar_event_create"}:
            self.remote["last_event"] = receipt
        if operation in {"social_publish", "mcp_call"}:
            self.remote["last_publish"] = receipt
        return {"ok": True, "sent": True, "receipt": receipt, "provider": self.name}

    def has_effect(self, receipt_hint: str = "") -> bool:
        if receipt_hint and receipt_hint in self.remote:
            return True
        return bool(self.sends)


def channel_for_google_op(op: str) -> str:
    name = (op or "").strip().lower()
    if name in {"gmail_send", "send_email", "send_message", "gmail_modify", "modify_message", "gmail_labels_modify"}:
        return "gmail"
    if name.startswith("event_") or "calendar" in name or name in {
        "create_event",
        "update_event",
        "delete_event",
    }:
        return "calendar"
    return "google"


def is_google_write_op(op: str) -> bool:
    return (op or "").strip().lower() in GOOGLE_WRITE_OPS


def execute_external_send(
    *,
    channel: str,
    operation: str,
    args: Optional[dict[str, Any]] = None,
    idempotency_key: str,
    provider: Optional[Callable[[], Any]] = None,
    fake: Optional[FakeProvider] = None,
    meta: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Run one external write under the ledger. Never blind-retries ``unknown``."""
    key = (idempotency_key or "").strip()
    payload = dict(args or {})
    decision = begin_intent(
        idempotency_key=key,
        channel=channel,
        operation=operation,
        args=payload,
        meta=meta,
    )
    if not decision.allowed:
        prior = decision.record or lookup(key) or {}
        return {
            "ok": False,
            "deduped": True,
            "blocked": True,
            "sent": False,
            "error": decision.reason or "duplicate_external_send",
            "effect_id": str(prior.get("id") or ""),
            "effect_status": str(prior.get("status") or ""),
            "receipt": str(prior.get("remote_receipt") or ""),
            "channel": channel,
            "operation": operation,
        }

    effect_id = str(decision.record.get("id") or "")
    try:
        if fake is not None:
            out = fake.send(operation, payload)
        elif callable(provider):
            out = provider()
        else:
            mark_failed(effect_id, error="no_provider")
            return {
                "ok": False,
                "sent": False,
                "error": "no_provider",
                "effect_id": effect_id,
                "effect_status": "failed",
                "channel": channel,
                "operation": operation,
            }
    except AmbiguousTimeout as exc:
        mark_unknown(effect_id, error=str(exc))
        return {
            "ok": False,
            "sent": False,
            "ambiguous": True,
            "error": str(exc),
            "effect_id": effect_id,
            "effect_status": "unknown",
            "channel": channel,
            "operation": operation,
        }
    except Exception as exc:
        # Network-ish failures without a receipt stay unknown (may have landed).
        mark_unknown(effect_id, error=str(exc))
        return {
            "ok": False,
            "sent": False,
            "ambiguous": True,
            "error": str(exc),
            "effect_id": effect_id,
            "effect_status": "unknown",
            "channel": channel,
            "operation": operation,
        }

    if not isinstance(out, dict):
        out = {"ok": True, "result": out}

    if out.get("ambiguous") or out.get("effect_status") == "unknown":
        mark_unknown(effect_id, error=str(out.get("error") or "ambiguous"))
        return {
            "ok": False,
            "sent": False,
            "ambiguous": True,
            "error": str(out.get("error") or "ambiguous"),
            "effect_id": effect_id,
            "effect_status": "unknown",
            "channel": channel,
            "operation": operation,
            "result": out,
        }

    if out.get("ok") is False:
        # Explicit provider denial before effect — safe to retry later.
        mark_failed(effect_id, error=str(out.get("error") or "provider_error"))
        return {
            "ok": False,
            "sent": False,
            "error": str(out.get("error") or "provider_error"),
            "effect_id": effect_id,
            "effect_status": "failed",
            "channel": channel,
            "operation": operation,
            "result": out,
        }

    receipt = str(out.get("receipt") or out.get("id") or out.get("message_id") or "")
    mark_succeeded(effect_id, receipt=receipt, meta={"provider_ok": True})
    return {
        "ok": True,
        "sent": True,
        "deduped": False,
        "effect_id": effect_id,
        "effect_status": "succeeded",
        "receipt": receipt,
        "channel": channel,
        "operation": operation,
        "result": out,
    }


def retry_after_reconcile(
    *,
    effect_id: str,
    channel: str,
    operation: str,
    args: Optional[dict[str, Any]] = None,
    idempotency_key: str,
    provider_has_effect: bool,
    receipt: str = "",
    fake: Optional[FakeProvider] = None,
    provider: Optional[Callable[[], Any]] = None,
) -> dict[str, Any]:
    """Reconcile an ``unknown`` row, then send only when the provider has no effect."""
    row = reconcile(effect_id, provider_has_effect=provider_has_effect, receipt=receipt)
    if not row:
        return {"ok": False, "error": "unknown_effect", "sent": False}
    if provider_has_effect or str(row.get("status") or "") == "succeeded":
        return {
            "ok": False,
            "deduped": True,
            "blocked": True,
            "sent": False,
            "error": "reconciled_already_sent",
            "effect_id": effect_id,
            "effect_status": str(row.get("status") or ""),
            "receipt": str(row.get("remote_receipt") or receipt),
        }
    return execute_external_send(
        channel=channel,
        operation=operation,
        args=args,
        idempotency_key=idempotency_key,
        fake=fake,
        provider=provider,
        meta={"after_reconcile": effect_id},
    )


def wrap_google_execute(
    op: str,
    args: dict[str, Any],
    execute: Callable[[], Any],
    *,
    idempotency_key: str = "",
) -> dict[str, Any]:
    """Product hook: ledger-wrap Google writes when an occurrence key is present."""
    key = (idempotency_key or str((args or {}).get("idempotency_key") or "")).strip()
    if not key or not is_google_write_op(op):
        return execute()
    return execute_external_send(
        channel=channel_for_google_op(op),
        operation=op,
        args={k: v for k, v in (args or {}).items() if k != "idempotency_key"},
        idempotency_key=key,
        provider=execute,
    )


def scheduled_send_tick(
    *,
    occurrence_store: dict[str, Any],
    trigger_id: str,
    owner: str,
    due_at: str,
    channel: str,
    operation: str,
    args: Optional[dict[str, Any]] = None,
    fake: Optional[FakeProvider] = None,
    provider: Optional[Callable[[], Any]] = None,
    has_work: bool = True,
) -> dict[str, Any]:
    """One scheduler tick: F26 occurrence admit, then at-most-once external send."""
    from triggers.occurrence import admit_occurrence, occurrence_key

    key = occurrence_key(trigger_id, owner=owner, due_at=due_at, payload=operation)
    admitted = admit_occurrence(occurrence_store, key, has_work=has_work)
    if not admitted.admitted:
        return {
            "ok": False,
            "sent": False,
            "deduped": admitted.status == "duplicate",
            "error": admitted.reason or admitted.status,
            "occurrence_status": admitted.status,
            "idempotency_key": key,
        }
    out = execute_external_send(
        channel=channel,
        operation=operation,
        args=args,
        idempotency_key=key,
        fake=fake,
        provider=provider,
        meta={"trigger_id": trigger_id, "owner": owner, "due_at": due_at},
    )
    out["idempotency_key"] = key
    out["occurrence_status"] = admitted.status
    return out
