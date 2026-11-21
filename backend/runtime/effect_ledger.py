"""Intent / effect ledger for external writes (ADR-06, S2 / PR-17).

Records an authoritative local commit before a non-idempotent provider call.
Statuses:

- ``intent`` — reserved; side effect not confirmed
- ``succeeded`` — provider receipt recorded; never auto-resend
- ``failed`` — confirmed failure before effect; retry may begin a new intent
- ``unknown`` — ambiguous timeout; blind retry is refused until reconcile
- ``reconciled_absent`` — provider shows no prior effect; one retry may proceed
- ``duplicate_blocked`` — second admit under the same idempotency key

Promise: at-most-one authoritative local commit and no automatic duplicate
non-idempotent effect. Live Google reconcile remains optional (see S2 residual).

Default product path: JSONL under ``<data>/effects/ledger.jsonl``.
Opt-in SQLite WAL dual-write via ``PROMETHEUS_EFFECT_LEDGER_SQLITE`` /
settings ``effect_ledger_sqlite`` (default **off**). Opt-in JSONL-off via
``PROMETHEUS_EFFECT_LEDGER_JSONL_OFF`` / ``effect_ledger_jsonl_off``
(default **off**; fail-closed without sqlite). Does **not** claim S2 Go /
full PR-17 product-on / delete existing JSONL.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Optional

_LOCK = threading.Lock()
_ROWS: list[dict[str, Any]] = []
_PATH: Optional[Path] = None
_FILE_MAX = 2_000_000
_SQLITE_PRIMARY = Path("__effect_ledger_sqlite_primary__")


def _sqlite_enabled() -> bool:
    try:
        from config import effect_ledger_sqlite_enabled

        return bool(effect_ledger_sqlite_enabled())
    except Exception:
        return False


def _jsonl_off_active() -> bool:
    try:
        from config import effect_ledger_jsonl_off_enabled

        return bool(effect_ledger_jsonl_off_enabled())
    except Exception:
        return False


def _mirror_to_sqlite(row: dict[str, Any]) -> None:
    """Best-effort SQLite mirror when ``effect_ledger_sqlite`` is on.

    Failures are swallowed on the dual-write path so a store outage cannot
    break JSONL. Under JSONL-off the mirror is the durable product write.
    """
    if not _sqlite_enabled():
        return
    if not isinstance(row, dict) or not str(row.get("id") or "").strip():
        return
    try:
        from runtime.effect_ledger_store import upsert_effect

        upsert_effect(row)
    except Exception:
        return


class EffectStatus(StrEnum):
    INTENT = "intent"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"
    RECONCILED_ABSENT = "reconciled_absent"
    DUPLICATE_BLOCKED = "duplicate_blocked"


_TERMINAL_BLOCK_RETRY = frozenset(
    {
        EffectStatus.INTENT.value,
        EffectStatus.SUCCEEDED.value,
        EffectStatus.UNKNOWN.value,
        EffectStatus.DUPLICATE_BLOCKED.value,
    }
)


@dataclass
class LedgerDecision:
    allowed: bool
    record: dict[str, Any]
    reason: str = ""
    deduped: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "deduped": self.deduped,
            "record": dict(self.record),
        }


@dataclass
class EffectRecord:
    id: str
    idempotency_key: str
    channel: str
    operation: str
    args_digest: str
    status: str
    remote_receipt: str = ""
    error: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "idempotency_key": self.idempotency_key,
            "channel": self.channel,
            "operation": self.operation,
            "args_digest": self.args_digest,
            "status": self.status,
            "remote_receipt": self.remote_receipt,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "meta": dict(self.meta),
        }


def args_digest(args: Any) -> str:
    blob = json.dumps(args if args is not None else {}, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


def clear_for_tests() -> None:
    global _PATH
    with _LOCK:
        _ROWS.clear()
        _PATH = None
    try:
        from runtime.effect_ledger_store import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


def _ledger_path(*, create: bool = False) -> Path:
    from config import data_root

    path = data_root() / "effects" / "ledger.jsonl"
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _load_from_sqlite_locked() -> None:
    """Seed ``_ROWS`` from SQLite when JSONL-off cutover is active (Wave53)."""
    try:
        from runtime.effect_ledger_store import open_effect_store

        store = open_effect_store(reuse=True)
        for row in store.list_for_seed(limit=2000):
            if isinstance(row, dict) and row.get("idempotency_key"):
                _ROWS.append(dict(row))
    except Exception:
        return


def _ensure_loaded_locked() -> None:
    global _PATH
    if _jsonl_off_active():
        if _PATH == _SQLITE_PRIMARY:
            return
        _ROWS.clear()
        _PATH = _SQLITE_PRIMARY
        _load_from_sqlite_locked()
        return
    path = _ledger_path(create=False)
    if _PATH is not None and _PATH == path:
        return
    _ROWS.clear()
    _PATH = path
    if not path.is_file():
        return
    try:
        if path.stat().st_size > _FILE_MAX:
            return
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("idempotency_key"):
            _ROWS.append(row)


def _persist_locked() -> None:
    path = _ledger_path(create=True)
    tmp = path.with_suffix(".tmp")
    body = "\n".join(json.dumps(row, ensure_ascii=False, sort_keys=True) for row in _ROWS[-2000:])
    if body:
        body += "\n"
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(path)


def _persist_row_locked(row: dict[str, Any]) -> None:
    """Persist the changed row: JSONL unless JSONL-off; always mirror when sqlite on."""
    if not _jsonl_off_active():
        _persist_locked()
    _mirror_to_sqlite(row)


def lookup(idempotency_key: str) -> Optional[dict[str, Any]]:
    key = (idempotency_key or "").strip()
    if not key:
        return None
    if _sqlite_enabled():
        try:
            from runtime.effect_ledger_store import get_effect

            hit = get_effect(idempotency_key=key)
            if hit is not None:
                return dict(hit)
        except Exception:
            pass
    with _LOCK:
        _ensure_loaded_locked()
        for row in reversed(_ROWS):
            if str(row.get("idempotency_key") or "") == key:
                return dict(row)
    return None


def list_effects(*, channel: str = "", limit: int = 100) -> list[dict[str, Any]]:
    chan = (channel or "").strip().lower()
    lim = max(1, min(int(limit or 100), 500))
    if _sqlite_enabled():
        try:
            from runtime.effect_ledger_store import list_effects as list_durable

            return list_durable(channel=chan, limit=lim)
        except Exception:
            pass
    with _LOCK:
        _ensure_loaded_locked()
        rows = list(_ROWS)
    out: list[dict[str, Any]] = []
    for row in reversed(rows):
        if chan and str(row.get("channel") or "").lower() != chan:
            continue
        out.append(dict(row))
        if len(out) >= lim:
            break
    return out


def begin_intent(
    *,
    idempotency_key: str,
    channel: str,
    operation: str,
    args: Any = None,
    meta: Optional[dict[str, Any]] = None,
) -> LedgerDecision:
    """Reserve an occurrence. Duplicate keys that already committed/blocked refuse a new send."""
    key = (idempotency_key or "").strip()
    if not key:
        return LedgerDecision(
            False,
            {},
            reason="missing_idempotency_key",
        )
    digest = args_digest(args)
    now = time.time()
    with _LOCK:
        _ensure_loaded_locked()
        prior = None
        for row in reversed(_ROWS):
            if str(row.get("idempotency_key") or "") == key:
                prior = row
                break
        if prior is not None:
            status = str(prior.get("status") or "")
            if status == EffectStatus.RECONCILED_ABSENT.value:
                # Explicit reconcile cleared the unknown; allow one fresh intent.
                pass
            elif status == EffectStatus.FAILED.value:
                pass
            elif status in _TERMINAL_BLOCK_RETRY:
                blocked = dict(prior)
                if status != EffectStatus.DUPLICATE_BLOCKED.value:
                    # Mirror a blocked admit without mutating the successful row.
                    mirror = {
                        "id": uuid.uuid4().hex[:16],
                        "idempotency_key": key,
                        "channel": str(channel or prior.get("channel") or ""),
                        "operation": str(operation or prior.get("operation") or ""),
                        "args_digest": digest,
                        "status": EffectStatus.DUPLICATE_BLOCKED.value,
                        "remote_receipt": str(prior.get("remote_receipt") or ""),
                        "error": f"duplicate_of:{prior.get('id')}",
                        "created_at": now,
                        "updated_at": now,
                        "meta": {"prior_status": status, **(meta or {})},
                    }
                    _ROWS.append(mirror)
                    _persist_row_locked(mirror)
                    blocked = mirror
                return LedgerDecision(
                    False,
                    blocked,
                    reason=f"already_{status}" if status != EffectStatus.DUPLICATE_BLOCKED.value else "already_admitted",
                    deduped=True,
                )

        rec = EffectRecord(
            id=uuid.uuid4().hex[:16],
            idempotency_key=key,
            channel=str(channel or "").strip().lower() or "external",
            operation=str(operation or "").strip().lower() or "write",
            args_digest=digest,
            status=EffectStatus.INTENT.value,
            created_at=now,
            updated_at=now,
            meta=dict(meta or {}),
        ).as_dict()
        _ROWS.append(rec)
        _persist_row_locked(rec)
        return LedgerDecision(True, dict(rec), reason="intent_recorded")


def _update(effect_id: str, **fields: Any) -> Optional[dict[str, Any]]:
    want = (effect_id or "").strip()
    if not want:
        return None
    now = time.time()
    with _LOCK:
        _ensure_loaded_locked()
        for row in reversed(_ROWS):
            if str(row.get("id") or "") != want:
                continue
            row.update(fields)
            row["updated_at"] = now
            _persist_row_locked(row)
            return dict(row)
    return None


def mark_succeeded(effect_id: str, *, receipt: str = "", meta: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    extra = {}
    if meta:
        existing = lookup_by_id(effect_id) or {}
        merged = dict(existing.get("meta") or {})
        merged.update(meta)
        extra["meta"] = merged
    return _update(effect_id, status=EffectStatus.SUCCEEDED.value, remote_receipt=str(receipt or ""), error="", **extra)


def mark_failed(effect_id: str, *, error: str = "") -> Optional[dict[str, Any]]:
    return _update(effect_id, status=EffectStatus.FAILED.value, error=str(error or "")[:500])


def mark_unknown(effect_id: str, *, error: str = "ambiguous_timeout") -> Optional[dict[str, Any]]:
    return _update(effect_id, status=EffectStatus.UNKNOWN.value, error=str(error or "ambiguous_timeout")[:500])


def reconcile(
    effect_id: str,
    *,
    provider_has_effect: bool,
    receipt: str = "",
) -> Optional[dict[str, Any]]:
    """Resolve ``unknown`` after inspecting the provider. Never invents a send."""
    row = lookup_by_id(effect_id)
    if not row:
        return None
    if str(row.get("status") or "") not in {
        EffectStatus.UNKNOWN.value,
        EffectStatus.INTENT.value,
    }:
        return dict(row)
    if provider_has_effect:
        return mark_succeeded(effect_id, receipt=receipt or str(row.get("remote_receipt") or "reconciled"))
    return _update(
        effect_id,
        status=EffectStatus.RECONCILED_ABSENT.value,
        error="reconciled_no_provider_effect",
        remote_receipt="",
    )


def lookup_by_id(effect_id: str) -> Optional[dict[str, Any]]:
    want = (effect_id or "").strip()
    if not want:
        return None
    if _sqlite_enabled():
        try:
            from runtime.effect_ledger_store import get_effect

            hit = get_effect(effect_id=want)
            if hit is not None:
                return dict(hit)
        except Exception:
            pass
    with _LOCK:
        _ensure_loaded_locked()
        for row in reversed(_ROWS):
            if str(row.get("id") or "") == want:
                return dict(row)
    return None


def dual_read_effect(
    *,
    idempotency_key: str = "",
    effect_id: str = "",
) -> Optional[dict[str, Any]]:
    """Prefer SQLite when flag on, else JSONL. Used by migration/inventory oracles."""
    if effect_id:
        return lookup_by_id(effect_id)
    return lookup(idempotency_key)


def blocks_blind_retry(idempotency_key: str) -> bool:
    row = lookup(idempotency_key)
    if not row:
        return False
    return str(row.get("status") or "") in _TERMINAL_BLOCK_RETRY
