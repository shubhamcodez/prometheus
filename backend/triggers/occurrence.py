"""Occurrence-key idempotency for wake admission (F26 / PR-16)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Iterable, MutableMapping


@dataclass
class OccurrenceAdmit:
    admitted: bool
    key: str
    status: str  # admitted | duplicate | no_work
    reason: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "admitted": self.admitted,
            "key": self.key,
            "status": self.status,
            "reason": self.reason,
            "meta": dict(self.meta),
        }


def occurrence_key(
    trigger_id: str,
    *,
    owner: str = "",
    due_at: str = "",
    payload: str = "",
) -> str:
    """Stable idempotency key for one wake occurrence."""
    raw = "|".join(
        [
            str(trigger_id or "").strip(),
            str(owner or "").strip(),
            str(due_at or "").strip(),
            str(payload or "").strip(),
        ]
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"{str(trigger_id or 'wake').strip() or 'wake'}:{digest}"


def admit_occurrence(
    store: MutableMapping[str, Any] | None,
    key: str,
    *,
    has_work: bool = True,
    seen: Iterable[str] | None = None,
) -> OccurrenceAdmit:
    """Admit once. Empty work is ``no_work`` (not an ambiguous success)."""
    token = str(key or "").strip()
    if not token:
        return OccurrenceAdmit(False, "", "no_work", reason="missing_key")

    prior = set(str(item) for item in (seen or []) if str(item).strip())
    if store is not None:
        rows = store.setdefault("occurrence_keys", [])
        if not isinstance(rows, list):
            rows = []
            store["occurrence_keys"] = rows
        prior.update(str(item) for item in rows if str(item).strip())

    if token in prior:
        return OccurrenceAdmit(False, token, "duplicate", reason="already_admitted")

    if not has_work:
        if store is not None:
            rows = store.setdefault("occurrence_keys", [])
            if isinstance(rows, list):
                rows.append(token)
                store["occurrence_keys"] = rows[-500:]
        return OccurrenceAdmit(False, token, "no_work", reason="empty_prompt_or_open_items")

    if store is not None:
        rows = store.setdefault("occurrence_keys", [])
        if isinstance(rows, list):
            rows.append(token)
            store["occurrence_keys"] = rows[-500:]
    return OccurrenceAdmit(True, token, "admitted")
