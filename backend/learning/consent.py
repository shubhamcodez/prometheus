"""Opt-in learning consent (Master Spec §15.3 / §15.7). Off by default.

Opt-in SQLite dual-write via ``PROMETHEUS_LEARNING_CONSENT_SQLITE`` /
``learning_consent_sqlite`` (Wave80; default **off**) mirrors enroll/revoke
into MigrationStore ``legacy_learning_consents``. Opt-in JSON-off via
``PROMETHEUS_LEARNING_CONSENT_JSON_OFF`` / ``learning_consent_json_off``
(Wave81; default **off**; fail-closed without sqlite) skips ``consent.json``
and reloads from SQLite. Does **not** claim S4 Go, product-default-on, or
attest the usability pilot.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional


CaptureCategory = Literal[
    "task_issue",
    "navigation",
    "user_edits",
    "ai_patches",
    "test_results",
    "timing",
]
Processing = Literal["local_only", "explicit_cloud_provider"]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _learning_root() -> Path:
    from config import data_root

    root = data_root() / "learning"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _consent_path() -> Path:
    return _learning_root() / "consent.json"


def _learning_consent_sqlite_on() -> bool:
    try:
        from config import learning_consent_sqlite_enabled

        return bool(learning_consent_sqlite_enabled())
    except Exception:
        return False


def _learning_consent_json_off_active() -> bool:
    try:
        from config import learning_consent_json_off_enabled

        return bool(learning_consent_json_off_enabled())
    except Exception:
        return False


def _sync_consents_to_sqlite(rows: list[Any]) -> None:
    if not _learning_consent_sqlite_on():
        return
    clean = [row for row in rows if isinstance(row, dict)]
    try:
        from runtime.store_migration import sync_product_learning_consents

        sync_product_learning_consents(clean)
    except Exception:
        return


def _rows_from_sqlite() -> list[dict[str, Any]]:
    """Seed consent rows from legacy_learning_consents (Wave81 JSON-off)."""
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        rows = store.list_product_learning_consents(limit=500)
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        clean = {
            key: val
            for key, val in row.items()
            if not str(key).startswith("_")
        }
        out.append(clean)
    return out


@dataclass
class LearningConsent:
    consent_id: str
    owner_id: str
    scope_id: str
    accepted_at: str
    capture_categories: list[str] = field(default_factory=list)
    allowed_processing: str = "local_only"
    share_with_employer: bool = False
    retention_policy_id: str = "default"
    revoked_at: Optional[str] = None

    def active(self) -> bool:
        return self.revoked_at is None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class ConsentStore:
    """Consent register under ``<data>/learning/consent.json``.

    When ``learning_consent_sqlite`` is on, ``_save`` also syncs the full
    consent list into ``legacy_learning_consents`` (Wave80). When
    ``learning_consent_json_off`` is also armed (Wave81; fail-closed without
    sqlite), ``consent.json`` is skipped and reloads come from SQLite.
    """

    def __init__(self, path: Optional[Path] = None):
        self.path = path or _consent_path()

    def _load(self) -> dict[str, Any]:
        # Wave81: when JSON-off is armed, SQLite is product-authoritative.
        if _learning_consent_json_off_active():
            return {"consents": _rows_from_sqlite()}
        if not self.path.is_file():
            return {"consents": []}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"consents": []}
        if not isinstance(raw, dict):
            return {"consents": []}
        rows = raw.get("consents")
        if not isinstance(rows, list):
            rows = []
        return {"consents": rows}

    def _save(self, payload: dict[str, Any]) -> None:
        rows = payload.get("consents") if isinstance(payload, dict) else []
        if not isinstance(rows, list):
            rows = []
        # Wave81: JSON-off skips consent.json; SQLite remains the durable write.
        if _learning_consent_json_off_active():
            _sync_consents_to_sqlite(rows)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.path)
        _sync_consents_to_sqlite(rows)

    def list_consents(self, *, owner_id: Optional[str] = None, active_only: bool = True) -> list[LearningConsent]:
        out: list[LearningConsent] = []
        for row in self._load()["consents"]:
            if not isinstance(row, dict):
                continue
            try:
                c = LearningConsent(**{k: row[k] for k in LearningConsent.__dataclass_fields__ if k in row})
            except TypeError:
                continue
            if owner_id is not None and c.owner_id != owner_id:
                continue
            if active_only and not c.active():
                continue
            out.append(c)
        return out

    def get_active(self, owner_id: str, scope_id: str) -> Optional[LearningConsent]:
        for c in self.list_consents(owner_id=owner_id, active_only=True):
            if c.scope_id == scope_id:
                return c
        return None

    def enroll(
        self,
        *,
        owner_id: str,
        scope_id: str,
        capture_categories: Optional[list[str]] = None,
        allowed_processing: Processing = "local_only",
        share_with_employer: bool = False,
        retention_policy_id: str = "default",
    ) -> LearningConsent:
        payload = self._load()
        # Revoke any prior active consent for same owner/scope.
        for row in payload["consents"]:
            if (
                isinstance(row, dict)
                and row.get("owner_id") == owner_id
                and row.get("scope_id") == scope_id
                and not row.get("revoked_at")
            ):
                row["revoked_at"] = _utc_now()
        consent = LearningConsent(
            consent_id=uuid.uuid4().hex[:16],
            owner_id=owner_id,
            scope_id=scope_id,
            accepted_at=_utc_now(),
            capture_categories=list(capture_categories or ["user_edits", "test_results"]),
            allowed_processing=allowed_processing,
            share_with_employer=bool(share_with_employer),
            retention_policy_id=retention_policy_id,
        )
        payload["consents"].append(consent.as_dict())
        self._save(payload)
        return consent

    def revoke(self, *, owner_id: str, scope_id: str) -> bool:
        payload = self._load()
        found = False
        for row in payload["consents"]:
            if (
                isinstance(row, dict)
                and row.get("owner_id") == owner_id
                and row.get("scope_id") == scope_id
                and not row.get("revoked_at")
            ):
                row["revoked_at"] = _utc_now()
                found = True
        if found:
            self._save(payload)
        return found


def enroll(**kwargs: Any) -> LearningConsent:
    return ConsentStore().enroll(**kwargs)


def revoke(*, owner_id: str, scope_id: str) -> bool:
    return ConsentStore().revoke(owner_id=owner_id, scope_id=scope_id)


def is_enrolled(owner_id: str, scope_id: str) -> bool:
    return ConsentStore().get_active(owner_id, scope_id) is not None
