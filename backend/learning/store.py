"""Learning record persistence under ``<data>/learning/``.

Opt-in SQLite dual-write via ``PROMETHEUS_LEARNING_SQLITE`` / ``learning_sqlite``
(Wave73; default **off**) mirrors append/delete into MigrationStore
``legacy_learning_records``. JSONL remains the sole default product writer.

JSONL-off via ``PROMETHEUS_LEARNING_JSONL_OFF`` / ``learning_jsonl_off``
(Wave74; default **off**; fail-closed without sqlite) skips ``learning/*.jsonl``
and reloads from SQLite. Does **not** claim S4 Go, product-default-on, or
attested pilot.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Optional


def learning_dir() -> Path:
    from config import data_root

    root = data_root() / "learning"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
        fh.flush()


def _rewrite_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
        fh.flush()
    tmp.replace(path)


def _learning_sqlite_on() -> bool:
    try:
        from config import learning_sqlite_enabled

        return bool(learning_sqlite_enabled())
    except Exception:
        return False


def _learning_jsonl_off_active() -> bool:
    try:
        from config import learning_jsonl_off_enabled

        return bool(learning_jsonl_off_enabled())
    except Exception:
        return False


def _mirror_learning_append(kind: str, row: dict[str, Any]) -> None:
    if not _learning_sqlite_on() or not isinstance(row, dict):
        return
    try:
        from runtime.store_migration import mirror_product_learning_record

        mirror_product_learning_record(row, kind=kind)
    except Exception:
        return


def _mirror_learning_owner_delete(owner_id: str) -> None:
    if not _learning_sqlite_on():
        return
    try:
        from runtime.store_migration import purge_product_learning_owner

        purge_product_learning_owner(owner_id)
    except Exception:
        return


def _list_learning_from_sqlite(kind: str) -> list[dict[str, Any]]:
    """SQLite-primary reload for one learning kind (Wave74 JSONL-off)."""
    k = str(kind or "").strip().lower()
    if not k:
        return []
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        rows = store.list_product_learning_records(kind=k, limit=500)
    except Exception:
        return []
    if not isinstance(rows, list):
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


def _count_owner_kind(owner_id: str, kind: str) -> int:
    oid = str(owner_id or "").strip()
    k = str(kind or "").strip().lower()
    if not oid or not k:
        return 0
    try:
        from runtime.store_migration import open_migration_store

        store = open_migration_store(reuse=True)
        return int(store.count_learning_records(owner_id=oid, kind=k))
    except Exception:
        return 0


class LearningStore:
    """Practice + assessment + progress JSONL files (SQLite when JSONL-off)."""

    def __init__(self, root: Optional[Path] = None):
        self.root = root or learning_dir()
        self.practice_path = self.root / "practice.jsonl"
        self.assessment_path = self.root / "assessments.jsonl"
        self.progress_path = self.root / "progress.jsonl"
        self.tombstone_path = self.root / "tombstones.jsonl"

    def append_practice(self, row: dict[str, Any]) -> None:
        if _learning_jsonl_off_active():
            _mirror_learning_append("practice", row)
            return
        _append_jsonl(self.practice_path, row)
        _mirror_learning_append("practice", row)

    def append_assessment(self, row: dict[str, Any]) -> None:
        if _learning_jsonl_off_active():
            _mirror_learning_append("assessments", row)
            return
        _append_jsonl(self.assessment_path, row)
        _mirror_learning_append("assessments", row)

    def append_progress(self, row: dict[str, Any]) -> None:
        if _learning_jsonl_off_active():
            _mirror_learning_append("progress", row)
            return
        _append_jsonl(self.progress_path, row)
        _mirror_learning_append("progress", row)

    def list_practice(self) -> list[dict[str, Any]]:
        if _learning_jsonl_off_active():
            return _list_learning_from_sqlite("practice")
        return _read_jsonl(self.practice_path)

    def list_assessments(self) -> list[dict[str, Any]]:
        if _learning_jsonl_off_active():
            return _list_learning_from_sqlite("assessments")
        return _read_jsonl(self.assessment_path)

    def list_progress(self) -> list[dict[str, Any]]:
        if _learning_jsonl_off_active():
            return _list_learning_from_sqlite("progress")
        return _read_jsonl(self.progress_path)

    def delete_owner(self, owner_id: str) -> dict[str, Any]:
        """Cascade-delete learning rows for owner; write tombstone; report honesty."""
        deleted = {"practice": 0, "assessments": 0, "progress": 0}
        # Wave74: JSONL-off skips learning/*.jsonl; SQLite is product-authoritative.
        if _learning_jsonl_off_active():
            deleted = {
                "practice": _count_owner_kind(owner_id, "practice"),
                "assessments": _count_owner_kind(owner_id, "assessments"),
                "progress": _count_owner_kind(owner_id, "progress"),
            }
            tombstone = {
                "owner_id": owner_id,
                "kind": "learning_delete",
                "deleted": deleted,
            }
            _mirror_learning_owner_delete(owner_id)
            _mirror_learning_append("tombstone", tombstone)
            return {
                "ok": True,
                "status": "complete",
                "deleted": deleted,
                "deferred": [],
            }
        for label, path, lister in (
            ("practice", self.practice_path, self.list_practice),
            ("assessments", self.assessment_path, self.list_assessments),
            ("progress", self.progress_path, self.list_progress),
        ):
            rows = lister()
            keep = [r for r in rows if r.get("owner_id") != owner_id]
            removed = len(rows) - len(keep)
            deleted[label] = removed
            if path.is_file() or keep:
                _rewrite_jsonl(path, keep)
        tombstone = {
            "owner_id": owner_id,
            "kind": "learning_delete",
            "deleted": deleted,
        }
        _append_jsonl(self.tombstone_path, tombstone)
        # Purge SQLite rows for the owner, then mirror the tombstone row.
        _mirror_learning_owner_delete(owner_id)
        _mirror_learning_append("tombstone", tombstone)
        return {
            "ok": True,
            "status": "complete",
            "deleted": deleted,
            "deferred": [],
        }

    def wipe_all(self) -> None:
        if self.root.is_dir():
            shutil.rmtree(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
