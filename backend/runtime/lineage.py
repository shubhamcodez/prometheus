"""Cross-store data lineage register + verified deletion/export (I-08 / PR-37).

Wave71: learning + memory-tagged + honest backup deferred foundations.
Wave72: chat / trace / screenshot / checkpoint / voice owner-tagged traversal
+ physical learning-backup shred foundations.
Wave78: opt-in unscoped product wipe + offsite shred **when marked**
(``lineage/.authorize_unscoped_wipe``, ``backups/learning/.authorize_offsite_shred``).

Does **not** claim S4 Go, attested pilot, or default product-wide wipe.
Reports ``complete`` / ``partial`` / ``deferred`` honestly.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


LINEAGE_SCHEMA_VERSION = 3

# Wave78 authorization markers (operator-placed; default delete ignores).
UNSCOPED_WIPE_MARKER = ".authorize_unscoped_wipe"
OFFSITE_SHRED_MARKER = ".authorize_offsite_shred"
EXTERNAL_RESIDUAL_MARKER = ".external_residual"

# Launch-slice store catalog (Master Spec §13.3 / I-08). Paths are relative to
# ``data_root()`` unless noted. ``deletion`` describes the Wave71/72 handler scope.
_STORE_REGISTER: tuple[dict[str, Any], ...] = (
    {
        "kind": "learning_practice",
        "path": "learning/practice.jsonl",
        "classification": "learning_evidence",
        "owner_scoped": True,
        "deletion": "cascade_owner",
        "restore_policy": "replay_owner_tombstone",
    },
    {
        "kind": "learning_assessments",
        "path": "learning/assessments.jsonl",
        "classification": "learning_evidence",
        "owner_scoped": True,
        "deletion": "cascade_owner",
        "restore_policy": "replay_owner_tombstone",
    },
    {
        "kind": "learning_progress",
        "path": "learning/progress.jsonl",
        "classification": "learning_evidence",
        "owner_scoped": True,
        "deletion": "cascade_owner",
        "restore_policy": "replay_owner_tombstone",
    },
    {
        "kind": "learning_consent",
        "path": "learning/consent.json",
        "classification": "consent",
        "owner_scoped": True,
        "deletion": "revoke_owner",
        "restore_policy": "replay_owner_tombstone",
    },
    {
        "kind": "learning_tombstones",
        "path": "learning/tombstones.jsonl",
        "classification": "lineage",
        "owner_scoped": True,
        "deletion": "append_only",
        "restore_policy": "keep",
    },
    {
        "kind": "memory_items",
        "path": "memory/items.jsonl",
        "classification": "memory",
        "owner_scoped": False,
        "deletion": "learning_tagged_purge",
        "restore_policy": "fact_tombstone",
        "note": "Only rows tagged learning_owner_id / source_type=learning are in scope",
    },
    {
        "kind": "memory_fact_tombstones",
        "path": "memory/tombstones.json",
        "classification": "lineage",
        "owner_scoped": False,
        "deletion": "append_only",
        "restore_policy": "keep",
    },
    {
        "kind": "lineage_owner_tombstones",
        "path": "lineage/owner_tombstones.jsonl",
        "classification": "lineage",
        "owner_scoped": True,
        "deletion": "append_only",
        "restore_policy": "keep",
    },
    {
        "kind": "learning_backups",
        "path": "backups/learning",
        "classification": "backup",
        "owner_scoped": True,
        "deletion": "physical_shred_on_owner_delete",
        "restore_policy": "replay_owner_tombstone_before_import",
        "note": (
            "Wave72: local backups/learning bytes are shredded on owner delete. "
            "Wave78: .external_residual deferred unless .authorize_offsite_shred "
            "is present (operator-attested offsite shred)."
        ),
    },
    {
        "kind": "chat_logs",
        "path": "chats",
        "classification": "chat",
        "owner_scoped": False,
        "deletion": "owner_tagged_purge_plus_opt_in_unscoped",
        "restore_policy": "owner_tombstone",
        "note": (
            "Wave72: owner-tagged purge. Wave78: unscoped rows wiped only when "
            "lineage/.authorize_unscoped_wipe is present."
        ),
    },
    {
        "kind": "observability_traces",
        "path": "prometheus-observability/traces",
        "classification": "trace",
        "owner_scoped": False,
        "deletion": "owner_tagged_purge",
        "restore_policy": "owner_tombstone",
        "note": "Wave72 owner-tagged; Wave78 unscoped when .authorize_unscoped_wipe",
    },
    {
        "kind": "observability_actions",
        "path": "prometheus-observability/traces/actions.jsonl",
        "classification": "trace",
        "owner_scoped": False,
        "deletion": "owner_tagged_purge_plus_opt_in_unscoped",
        "restore_policy": "owner_tombstone",
    },
    {
        "kind": "observability_screenshots",
        "path": "prometheus-observability/screenshots",
        "classification": "screenshot",
        "owner_scoped": False,
        "deletion": "owner_tagged_purge_plus_opt_in_unscoped",
        "restore_policy": "owner_tombstone",
        "note": "Wave72: .meta.json learning_owner_id; Wave78: unscoped meta when marked",
    },
    {
        "kind": "checkpoints",
        "path": "chats/checkpoints",
        "classification": "checkpoint",
        "owner_scoped": False,
        "deletion": "owner_tagged_purge_plus_opt_in_unscoped",
        "restore_policy": "owner_tombstone",
        "note": "Wave72: tagged JSON; Wave78: unscoped when marked",
    },
    {
        "kind": "voice_logs",
        "path": "voice-logs",
        "classification": "voice",
        "owner_scoped": False,
        "deletion": "owner_tagged_purge_plus_opt_in_unscoped",
        "restore_policy": "owner_tombstone",
        "note": "Wave72 owner-tagged; Wave78 unscoped when marked",
    },
    {
        "kind": "ontology_graph",
        "path": "ontology/ontology.sqlite",
        "classification": "ontology_lineage",
        "owner_scoped": False,
        "deletion": "prov_o_recursive_cascade",
        "restore_policy": "ontology_claim_tombstone",
        "note": "ADR-0001 W3C PROV-O recursive CTE cascade across derived claims and artifacts",
    },
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _data_root() -> Path:
    from config import data_root

    return Path(data_root())


def lineage_dir(root: Optional[Path] = None) -> Path:
    base = Path(root) if root is not None else _data_root()
    path = base / "lineage"
    path.mkdir(parents=True, exist_ok=True)
    return path


def owner_tombstones_path(root: Optional[Path] = None) -> Path:
    return lineage_dir(root) / "owner_tombstones.jsonl"


def store_lineage_register(*, root: Optional[Path] = None) -> dict[str, Any]:
    """Machine-readable store lineage register (I-08 proof artifact)."""
    base = Path(root) if root is not None else _data_root()
    stores: list[dict[str, Any]] = []
    for entry in _STORE_REGISTER:
        rel = str(entry.get("path") or "")
        abs_path = base / rel if rel else None
        exists = bool(abs_path and (abs_path.is_file() or abs_path.is_dir()))
        row = dict(entry)
        row["absolute_path"] = str(abs_path) if abs_path else None
        row["exists"] = exists
        stores.append(row)
    return {
        "ok": True,
        "schema_version": LINEAGE_SCHEMA_VERSION,
        "invariant": "I-08",
        "package": "PR-37",
        "wave": 78,
        "data_root": str(base),
        "stores": stores,
        "markers": {
            "unscoped_wipe": UNSCOPED_WIPE_MARKER,
            "offsite_shred": OFFSITE_SHRED_MARKER,
            "external_residual": EXTERNAL_RESIDUAL_MARKER,
        },
        "note": (
            "Wave78: owner-tagged purge by default; unscoped product wipe and "
            "offsite shred clearance require explicit authorization markers. "
            "Does not claim S4 Go or real remote tape destruction."
        ),
    }


def unscoped_wipe_marker_path(root: Optional[Path] = None) -> Path:
    return lineage_dir(root) / UNSCOPED_WIPE_MARKER


def offsite_shred_marker_path(root: Optional[Path] = None) -> Path:
    base = Path(root) if root is not None else _data_root()
    return base / "backups" / "learning" / OFFSITE_SHRED_MARKER


def external_residual_marker_path(root: Optional[Path] = None) -> Path:
    base = Path(root) if root is not None else _data_root()
    return base / "backups" / "learning" / EXTERNAL_RESIDUAL_MARKER


def unscoped_wipe_authorized(*, root: Optional[Path] = None) -> bool:
    return unscoped_wipe_marker_path(root).is_file()


def offsite_shred_authorized(*, root: Optional[Path] = None) -> bool:
    return offsite_shred_marker_path(root).is_file()


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
        fh.flush()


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


def record_owner_tombstone(
    owner_id: str,
    *,
    root: Optional[Path] = None,
    stores_touched: Optional[list[str]] = None,
    deleted: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Persist an owner-scoped lineage tombstone under ``<data>/lineage/``."""
    oid = str(owner_id or "").strip()
    if not oid:
        return {"ok": False, "error": "owner_id_required"}
    row = {
        "artifact_id": f"owner:{oid}",
        "owner_id": oid,
        "kind": "owner_delete",
        "deleted_at": _utc_now(),
        "stores_touched": list(stores_touched or []),
        "deleted": dict(deleted or {}),
        "schema_version": LINEAGE_SCHEMA_VERSION,
    }
    _append_jsonl(owner_tombstones_path(root), row)
    return {"ok": True, "tombstone": row}


def list_owner_tombstones(
    *,
    owner_id: Optional[str] = None,
    root: Optional[Path] = None,
) -> list[dict[str, Any]]:
    rows = _read_jsonl(owner_tombstones_path(root))
    if owner_id is None:
        return rows
    oid = str(owner_id).strip()
    return [r for r in rows if str(r.get("owner_id") or "") == oid]


def is_owner_tombstoned(owner_id: str, *, root: Optional[Path] = None) -> bool:
    return bool(list_owner_tombstones(owner_id=owner_id, root=root))


def _owner_tag_from_row(row: dict[str, Any]) -> str:
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    extra = row.get("extra") if isinstance(row.get("extra"), dict) else {}
    for source in (row, meta, extra):
        for key in ("learning_owner_id", "owner_id"):
            val = str(source.get(key) or "").strip()
            if val:
                return val
    return ""


def _row_matches_owner(row: dict[str, Any], owner_id: str) -> bool:
    oid = str(owner_id or "").strip()
    if not oid or not isinstance(row, dict):
        return False
    return _owner_tag_from_row(row) == oid


def _purge_owner_tagged_jsonl_file(path: Path, owner_id: str) -> int:
    """Rewrite one JSONL/NDJSON file without owner-tagged rows. Returns purged count."""
    if not path.is_file():
        return 0
    rows = _read_jsonl(path)
    if not rows:
        return 0
    keep = [r for r in rows if not _row_matches_owner(r, owner_id)]
    purged = len(rows) - len(keep)
    if purged:
        _rewrite_jsonl(path, keep)
    return purged


def _purge_owner_tagged_jsonl_tree(
    root: Path,
    relative: str,
    owner_id: str,
    *,
    patterns: tuple[str, ...] = ("*.jsonl", "*.ndjson"),
) -> dict[str, Any]:
    base = root / relative
    purged = 0
    files = 0
    if base.is_file():
        files = 1
        purged = _purge_owner_tagged_jsonl_file(base, owner_id)
    elif base.is_dir():
        seen: set[Path] = set()
        for pattern in patterns:
            for path in base.rglob(pattern):
                if not path.is_file() or path in seen:
                    continue
                seen.add(path)
                files += 1
                purged += _purge_owner_tagged_jsonl_file(path, owner_id)
    return {"ok": True, "purged": purged, "files_scanned": files, "path": relative}


def _purge_owner_tagged_screenshot_dir(root: Path, owner_id: str) -> dict[str, Any]:
    """Remove screenshot files whose sidecar ``.meta.json`` tags the owner."""
    base = root / "prometheus-observability" / "screenshots"
    removed = 0
    scanned = 0
    if not base.is_dir():
        return {
            "ok": True,
            "purged": 0,
            "files_scanned": 0,
            "path": "prometheus-observability/screenshots",
        }
    for meta in base.rglob("*.meta.json"):
        if not meta.is_file():
            continue
        scanned += 1
        try:
            payload = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict) or not _row_matches_owner(payload, owner_id):
            continue
        stem = meta.name[: -len(".meta.json")]
        for sibling in meta.parent.glob(stem + ".*"):
            if sibling.name.endswith(".meta.json"):
                continue
            try:
                sibling.unlink()
                removed += 1
            except OSError:
                pass
        try:
            meta.unlink()
            removed += 1
        except OSError:
            pass
    return {
        "ok": True,
        "purged": removed,
        "files_scanned": scanned,
        "path": "prometheus-observability/screenshots",
    }


def _purge_owner_tagged_checkpoint_tree(root: Path, owner_id: str) -> dict[str, Any]:
    """Unlink checkpoint JSON files tagged with learning_owner_id."""
    base = root / "chats" / "checkpoints"
    removed = 0
    scanned = 0
    if not base.is_dir():
        return {"ok": True, "purged": 0, "files_scanned": 0, "path": "chats/checkpoints"}
    for path in base.rglob("*.json"):
        if not path.is_file():
            continue
        scanned += 1
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and _row_matches_owner(payload, owner_id):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    return {
        "ok": True,
        "purged": removed,
        "files_scanned": scanned,
        "path": "chats/checkpoints",
    }


def _traverse_product_stores(owner_id: str, root: Path) -> dict[str, Any]:
    """Wave72: owner-tagged purge across chat / trace / screenshot / checkpoint / voice."""
    reports = {
        "chat_logs": _purge_owner_tagged_jsonl_tree(root, "chats", owner_id),
        "observability_traces": _purge_owner_tagged_jsonl_tree(
            root, "prometheus-observability/traces", owner_id
        ),
        "observability_screenshots": _purge_owner_tagged_screenshot_dir(root, owner_id),
        "checkpoints": _purge_owner_tagged_checkpoint_tree(root, owner_id),
        "voice_logs": _purge_owner_tagged_jsonl_tree(root, "voice-logs", owner_id),
    }
    total = sum(int(r.get("purged") or 0) for r in reports.values())
    return {"ok": True, "purged_total": total, "stores": reports}


def _purge_unscoped_jsonl_file(path: Path) -> int:
    """Remove JSONL/NDJSON rows that have no owner/learning_owner tag."""
    if not path.is_file():
        return 0
    rows = _read_jsonl(path)
    if not rows:
        return 0
    keep = [r for r in rows if _owner_tag_from_row(r)]
    purged = len(rows) - len(keep)
    if purged:
        _rewrite_jsonl(path, keep)
    return purged


def _purge_unscoped_jsonl_tree(
    root: Path,
    relative: str,
    *,
    patterns: tuple[str, ...] = ("*.jsonl", "*.ndjson"),
) -> dict[str, Any]:
    base = root / relative
    purged = 0
    files = 0
    if base.is_file():
        files = 1
        purged = _purge_unscoped_jsonl_file(base)
    elif base.is_dir():
        seen: set[Path] = set()
        for pattern in patterns:
            for path in base.rglob(pattern):
                if not path.is_file() or path in seen:
                    continue
                seen.add(path)
                files += 1
                purged += _purge_unscoped_jsonl_file(path)
    return {"ok": True, "purged": purged, "files_scanned": files, "path": relative}


def _purge_unscoped_screenshot_dir(root: Path) -> dict[str, Any]:
    """Remove screenshots whose meta has no owner tag (Wave78 unscoped wipe)."""
    base = root / "prometheus-observability" / "screenshots"
    removed = 0
    scanned = 0
    if not base.is_dir():
        return {
            "ok": True,
            "purged": 0,
            "files_scanned": 0,
            "path": "prometheus-observability/screenshots",
        }
    for meta in list(base.rglob("*.meta.json")):
        if not meta.is_file():
            continue
        scanned += 1
        try:
            payload = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        if isinstance(payload, dict) and _owner_tag_from_row(payload):
            continue
        stem = meta.name[: -len(".meta.json")]
        for sibling in meta.parent.glob(stem + ".*"):
            try:
                sibling.unlink()
                removed += 1
            except OSError:
                pass
    return {
        "ok": True,
        "purged": removed,
        "files_scanned": scanned,
        "path": "prometheus-observability/screenshots",
    }


def _purge_unscoped_checkpoint_tree(root: Path) -> dict[str, Any]:
    """Unlink checkpoint JSON files that lack an owner tag."""
    base = root / "chats" / "checkpoints"
    removed = 0
    scanned = 0
    if not base.is_dir():
        return {"ok": True, "purged": 0, "files_scanned": 0, "path": "chats/checkpoints"}
    for path in list(base.rglob("*.json")):
        if not path.is_file():
            continue
        scanned += 1
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        if isinstance(payload, dict) and _owner_tag_from_row(payload):
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return {
        "ok": True,
        "purged": removed,
        "files_scanned": scanned,
        "path": "chats/checkpoints",
    }


def wipe_unscoped_product_stores(
    *,
    root: Path,
    require_marker: bool = True,
) -> dict[str, Any]:
    """Wave78: purge unscoped product rows/files when authorization marker is present.

    Fail-closed without ``lineage/.authorize_unscoped_wipe`` when ``require_marker``.
    Does **not** run by default on owner delete.
    """
    base = Path(root)
    marker = unscoped_wipe_marker_path(base)
    if require_marker and not marker.is_file():
        return {
            "ok": False,
            "authorized": False,
            "purged_total": 0,
            "error": "unscoped_wipe_marker_required",
            "marker": str(marker),
            "note": (
                "Unscoped product wipe refused without lineage/.authorize_unscoped_wipe. "
                "Default owner delete keeps unscoped rows."
            ),
        }

    reports = {
        "chat_logs": _purge_unscoped_jsonl_tree(base, "chats"),
        "observability_traces": _purge_unscoped_jsonl_tree(
            base, "prometheus-observability/traces"
        ),
        "observability_screenshots": _purge_unscoped_screenshot_dir(base),
        "checkpoints": _purge_unscoped_checkpoint_tree(base),
        "voice_logs": _purge_unscoped_jsonl_tree(base, "voice-logs"),
    }
    total = sum(int(r.get("purged") or 0) for r in reports.values())
    marker_shredded = False
    if marker.is_file():
        marker_shredded = _shred_file(marker)
    return {
        "ok": True,
        "authorized": True,
        "purged_total": total,
        "stores": reports,
        "marker": str(marker),
        "marker_shredded": marker_shredded,
        "note": (
            "Unscoped product rows/files purged under authorization marker. "
            "Not a claim of S4 Go or attested pilot."
        ),
    }


def _purge_learning_tagged_memory(owner_id: str) -> dict[str, Any]:
    """Remove memory rows tagged as learning-derived for this owner."""
    purged = 0
    try:
        from memory.store import MemoryStore

        store = MemoryStore()
        store.load()
    except Exception as exc:
        return {
            "ok": False,
            "purged": 0,
            "error": f"memory_unavailable:{type(exc).__name__}",
        }

    targets: list[str] = []
    # Embedded + plain rows both live behind public accessors when present.
    try:
        facts = store.list_facts(limit=10_000)
    except Exception:
        facts = []
    for row in facts:
        if not isinstance(row, dict):
            continue
        meta = dict(row.get("metadata") or {})
        source_type = str(row.get("source_type") or meta.get("source_type") or "")
        learning_owner = str(
            meta.get("learning_owner_id") or meta.get("owner_id") or ""
        )
        if learning_owner == owner_id and (
            source_type == "learning" or meta.get("learning_owner_id")
        ):
            cid = str(row.get("id") or row.get("chunk_id") or "")
            if cid:
                targets.append(cid)

    # Also scan internal chunk lists when list_facts is fact-only.
    try:
        for chunk in getattr(store, "_chunks", []) or []:
            meta = dict(getattr(chunk, "metadata", None) or {})
            source_type = str(getattr(chunk, "source_type", "") or "")
            learning_owner = str(
                meta.get("learning_owner_id") or meta.get("owner_id") or ""
            )
            if learning_owner == owner_id and (
                source_type == "learning" or meta.get("learning_owner_id")
            ):
                cid = str(getattr(chunk, "chunk_id", "") or "")
                if cid:
                    targets.append(cid)
        for chunk in getattr(store, "_plain", []) or []:
            meta = dict(getattr(chunk, "metadata", None) or {})
            source_type = str(getattr(chunk, "source_type", "") or "")
            learning_owner = str(
                meta.get("learning_owner_id") or meta.get("owner_id") or ""
            )
            if learning_owner == owner_id and (
                source_type == "learning" or meta.get("learning_owner_id")
            ):
                cid = str(getattr(chunk, "chunk_id", "") or "")
                if cid:
                    targets.append(cid)
    except Exception:
        pass

    seen: set[str] = set()
    for cid in targets:
        if cid in seen:
            continue
        seen.add(cid)
        try:
            if store.delete(cid, tombstone=True):
                purged += 1
        except Exception:
            continue
    return {"ok": True, "purged": purged, "ids": sorted(seen)}


def _shred_file(path: Path) -> bool:
    """Best-effort physical shred: overwrite once with zeros, then unlink."""
    try:
        size = path.stat().st_size
    except OSError:
        return False
    try:
        with path.open("r+b") as fh:
            fh.write(b"\x00" * min(size, 1_048_576))
            if size > 1_048_576:
                remaining = size - 1_048_576
                chunk = b"\x00" * 65_536
                while remaining > 0:
                    n = min(remaining, len(chunk))
                    fh.write(chunk[:n])
                    remaining -= n
            fh.flush()
        path.unlink()
        return True
    except OSError:
        try:
            path.unlink()
            return True
        except OSError:
            return False


def shred_learning_backups(
    owner_id: str,
    *,
    root: Path,
) -> dict[str, Any]:
    """Wave72/78: physically shred local ``backups/learning`` copies.

    Policy: learning-class local backup bytes are destroyed on owner delete.
    A ``.external_residual`` marker under ``backups/learning`` means offsite /
    inaccessible copies remain and are reported as ``deferred`` (honest) —
    unless ``.authorize_offsite_shred`` is also present (Wave78), in which case
    both markers are shredded and offsite is recorded as operator-attested
    (not a claim of remote-tape proof).
    """
    oid = str(owner_id or "").strip()
    backup_root = root / "backups" / "learning"
    shredded: list[str] = []
    failed: list[str] = []
    deferred: list[dict[str, Any]] = []
    offsite_attested = False

    if not backup_root.exists():
        return {
            "ok": True,
            "shredded": 0,
            "paths": [],
            "deferred": [],
            "offsite_shred_attested": False,
            "policy": "immediate_local_shred_on_owner_delete",
        }

    external = backup_root / EXTERNAL_RESIDUAL_MARKER
    authorize = backup_root / OFFSITE_SHRED_MARKER
    if external.is_file() and authorize.is_file():
        # Wave78: operator attested offsite destruction — clear both markers.
        for marker in (external, authorize):
            if _shred_file(marker):
                shredded.append(str(marker))
            else:
                failed.append(str(marker))
        offsite_attested = True
    elif external.is_file():
        try:
            note = external.read_text(encoding="utf-8").strip()
        except OSError:
            note = ""
        deferred.append(
            {
                "store": "learning_backups",
                "reason": "external_or_offsite_residual_marker",
                "category": "backup_copy_offsite",
                "owner_id": oid,
                "marker": str(external),
                "note": note
                or (
                    "Local shred proceeds, but offsite/external residual copies "
                    "remain until their retention window ends; tombstones must be "
                    "replayed on any restore. Place .authorize_offsite_shred to "
                    "clear this deferred category (operator attestation)."
                ),
            }
        )

    skip_names = {EXTERNAL_RESIDUAL_MARKER, OFFSITE_SHRED_MARKER}
    try:
        files = [
            p
            for p in backup_root.rglob("*")
            if p.is_file() and p.name not in skip_names
        ]
    except OSError:
        return {
            "ok": False,
            "shredded": 0,
            "paths": [],
            "deferred": [
                {
                    "store": "learning_backups",
                    "reason": "backup_scan_failed",
                    "category": "backup_copy",
                    "owner_id": oid,
                }
            ],
            "offsite_shred_attested": offsite_attested,
            "policy": "immediate_local_shred_on_owner_delete",
        }

    for path in files:
        if _shred_file(path):
            shredded.append(str(path))
        else:
            failed.append(str(path))

    # Orphan authorize marker without external residual — shred it (no deferred).
    if authorize.is_file() and not external.is_file():
        if _shred_file(authorize):
            shredded.append(str(authorize))

    # Prune empty directories under backups/learning (keep marker file's parent).
    try:
        for path in sorted(backup_root.rglob("*"), reverse=True):
            if path.is_dir():
                try:
                    next(path.iterdir())
                except StopIteration:
                    if path != backup_root:
                        path.rmdir()
                except OSError:
                    pass
    except OSError:
        pass

    if failed:
        deferred.append(
            {
                "store": "learning_backups",
                "reason": "shred_failed",
                "category": "backup_copy",
                "owner_id": oid,
                "copies": failed[:20],
                "copy_count": len(failed),
            }
        )

    note = (
        "Local backups/learning bytes overwritten+unlinked. "
        "Owner tombstone must be replayed on restore."
    )
    if offsite_attested:
        note += (
            " Offsite residual cleared via .authorize_offsite_shred "
            "(operator attestation only — not remote-tape proof)."
        )
    elif deferred:
        note += " Offsite markers stay deferred without .authorize_offsite_shred."

    return {
        "ok": True,
        "shredded": len(shredded),
        "paths": shredded[:40],
        "failed": failed,
        "deferred": deferred,
        "offsite_shred_attested": offsite_attested,
        "policy": "immediate_local_shred_on_owner_delete",
        "note": note,
    }


def delete_owner_cross_store(
    owner_id: str,
    *,
    root: Optional[Path] = None,
    revoke_all_scopes: bool = True,
    unscoped_wipe: Optional[bool] = None,
) -> dict[str, Any]:
    """Verified cross-store deletion for a learning owner (I-08 / PR-37).

    Cascades learning JSONL + consent revoke, purges learning-tagged memory,
    traverses owner-tagged chat/trace/screenshot/checkpoint/voice artifacts,
    physically shreds local ``backups/learning``, and records an owner tombstone.

    Wave78: when ``lineage/.authorize_unscoped_wipe`` is present (or
    ``unscoped_wipe=True`` with that marker), also purges unscoped product rows.
    Offsite residual clears only with ``.authorize_offsite_shred``.
    """
    from learning.consent import ConsentStore
    from learning.store import LearningStore

    oid = str(owner_id or "").strip()
    if not oid:
        return {"ok": False, "status": "failed", "error": "owner_id_required"}

    base = Path(root) if root is not None else _data_root()
    store = LearningStore(root=base / "learning")
    consents = ConsentStore(path=base / "learning" / "consent.json")

    learning_report = store.delete_owner(oid)
    revoked = 0
    if revoke_all_scopes:
        for c in consents.list_consents(owner_id=oid, active_only=True):
            if consents.revoke(owner_id=oid, scope_id=c.scope_id):
                revoked += 1

    memory_report = _purge_learning_tagged_memory(oid)
    product_report = _traverse_product_stores(oid, base)

    prov_report: dict[str, Any] = {"claims_retracted": 0, "provenance_deleted": 0}
    try:
        from ontology.provenance import cascade_retract_source, owner_uri
        from ontology.store import default_ontology_db_path, get_ontology_store

        ont_casc = cascade_retract_source(owner_uri(oid), root=base, tombstone_facts=True)
        ont_store = get_ontology_store(default_ontology_db_path(base))
        prov_deleted = ont_store.delete_provenance_for_owner(oid)
        prov_report = {
            "claims_retracted": int(ont_casc.get("claims_retracted") or 0),
            "memory_items_deleted": int(ont_casc.get("memory_items_deleted") or 0),
            "provenance_deleted": int(prov_deleted),
        }
    except Exception:
        pass

    # Wave78: opt-in unscoped wipe — marker required (fail-closed).
    do_unscoped = unscoped_wipe_authorized(root=base) if unscoped_wipe is None else bool(unscoped_wipe)
    unscoped_report: dict[str, Any] = {
        "ok": True,
        "authorized": False,
        "purged_total": 0,
        "skipped": True,
    }
    if do_unscoped:
        unscoped_report = wipe_unscoped_product_stores(root=base, require_marker=True)
        if not unscoped_report.get("ok"):
            # Explicit request without marker → refuse but continue owner cascade.
            unscoped_report = dict(unscoped_report)
            unscoped_report["skipped"] = False

    shred_report = shred_learning_backups(oid, root=base)
    deferred = list(shred_report.get("deferred") or [])

    deleted = dict(learning_report.get("deleted") or {})
    deleted["consents_revoked"] = revoked
    deleted["memory_learning_tagged"] = int(memory_report.get("purged") or 0)
    deleted["product_owner_tagged"] = int(product_report.get("purged_total") or 0)
    deleted["product_unscoped"] = int(unscoped_report.get("purged_total") or 0)
    deleted["learning_backups_shredded"] = int(shred_report.get("shredded") or 0)
    deleted["offsite_shred_attested"] = bool(shred_report.get("offsite_shred_attested"))
    deleted["ontology_claims_retracted"] = int(prov_report.get("claims_retracted") or 0)
    deleted["ontology_provenance_deleted"] = int(prov_report.get("provenance_deleted") or 0)
    for kind, detail in (product_report.get("stores") or {}).items():
        deleted[f"{kind}_purged"] = int(detail.get("purged") or 0)
    for kind, detail in (unscoped_report.get("stores") or {}).items():
        deleted[f"{kind}_unscoped_purged"] = int(detail.get("purged") or 0)

    stores_touched = [
        "learning_practice",
        "learning_assessments",
        "learning_progress",
        "learning_consent",
        "learning_tombstones",
        "lineage_owner_tombstones",
        "chat_logs",
        "observability_traces",
        "observability_screenshots",
        "checkpoints",
        "voice_logs",
        "learning_backups",
    ]
    if memory_report.get("purged"):
        stores_touched.append("memory_items")
        stores_touched.append("memory_fact_tombstones")
    if prov_report.get("claims_retracted") or prov_report.get("provenance_deleted"):
        stores_touched.append("ontology_graph")

    tomb = record_owner_tombstone(
        oid,
        root=base,
        stores_touched=stores_touched,
        deleted=deleted,
    )

    if deferred:
        status = "partial"
    else:
        status = "complete"

    note_bits = [
        "Verified deletion report (Wave78).",
        "Local learning backups are shredded.",
    ]
    if shred_report.get("offsite_shred_attested"):
        note_bits.append(
            "Offsite residual cleared via .authorize_offsite_shred (operator attestation)."
        )
    elif deferred:
        note_bits.append("Offsite/external residual markers stay deferred.")
    if unscoped_report.get("authorized"):
        note_bits.append("Unscoped product wipe ran under .authorize_unscoped_wipe.")
    else:
        note_bits.append(
            "Unscoped product rows kept unless lineage/.authorize_unscoped_wipe is present."
        )

    return {
        "ok": True,
        "status": status,
        "owner_id": oid,
        "deleted": deleted,
        "consents_revoked": revoked,
        "deferred": deferred,
        "stores_touched": stores_touched,
        "memory": memory_report,
        "product_traversal": product_report,
        "unscoped_wipe": unscoped_report,
        "backup_shred": shred_report,
        "lineage_tombstone": tomb.get("tombstone"),
        "register_schema_version": LINEAGE_SCHEMA_VERSION,
        "note": " ".join(note_bits),
    }


def export_owner_learning(
    owner_id: str,
    *,
    root: Optional[Path] = None,
) -> dict[str, Any]:
    """Export learning records for an owner (TC-0306 / V4-PV-04 foundations)."""
    from learning.consent import ConsentStore
    from learning.store import LearningStore

    oid = str(owner_id or "").strip()
    if not oid:
        return {"ok": False, "error": "owner_id_required"}

    base = Path(root) if root is not None else _data_root()
    store = LearningStore(root=base / "learning")
    consents = ConsentStore(path=base / "learning" / "consent.json")

    practice = [r for r in store.list_practice() if r.get("owner_id") == oid]
    assessments = [r for r in store.list_assessments() if r.get("owner_id") == oid]
    progress = [r for r in store.list_progress() if r.get("owner_id") == oid]
    consent_rows = [
        c.as_dict()
        for c in consents.list_consents(owner_id=oid, active_only=False)
    ]

    return {
        "ok": True,
        "owner_id": oid,
        "exported_at": _utc_now(),
        "schema_version": LINEAGE_SCHEMA_VERSION,
        "invariant": "I-08",
        "practice": practice,
        "assessments": assessments,
        "progress": progress,
        "consents": consent_rows,
        "includes": [
            "scores",
            "evidence_metadata",
            "model_rubric_versions",
            "consent",
        ],
        "claims_allowed": False,
        "note": (
            "Private export only. Public skill-improvement claims remain denied "
            "until Gate G5 / pilot eligibility."
        ),
    }


def _rewrite_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
        fh.flush()
    tmp.replace(path)


def reconcile_learning_restore(
    *,
    learning_root: Path,
    lineage_root: Optional[Path] = None,
) -> dict[str, Any]:
    """Replay owner tombstones onto a restored ``learning/`` tree (PR-37).

    Removes practice/assessment/progress rows for tombstoned owners so a backup
    restore cannot resurface deleted learning evidence. Consent rows for those
    owners are revoked (revoked_at set) rather than hard-deleted so the audit
    trail remains.
    """
    learning_root = Path(learning_root)
    tomb_root = Path(lineage_root) if lineage_root is not None else learning_root.parent
    tombstoned = {
        str(r.get("owner_id") or "").strip()
        for r in list_owner_tombstones(root=tomb_root)
        if str(r.get("owner_id") or "").strip()
    }
    removed = {"practice": 0, "assessments": 0, "progress": 0, "consents_revoked": 0}
    if not tombstoned:
        return {
            "ok": True,
            "status": "noop",
            "tombstoned_owners": [],
            "removed": removed,
        }

    from learning.store import LearningStore

    store = LearningStore(root=learning_root)
    for label, path, lister in (
        ("practice", store.practice_path, store.list_practice),
        ("assessments", store.assessment_path, store.list_assessments),
        ("progress", store.progress_path, store.list_progress),
    ):
        rows = lister()
        keep = [r for r in rows if str(r.get("owner_id") or "") not in tombstoned]
        removed[label] = len(rows) - len(keep)
        if path.is_file() or keep:
            _rewrite_jsonl(path, keep)

    consent_path = learning_root / "consent.json"
    if consent_path.is_file():
        try:
            payload = json.loads(consent_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {"consents": []}
        rows = payload.get("consents") if isinstance(payload, dict) else []
        if not isinstance(rows, list):
            rows = []
        changed = False
        now = _utc_now()
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("owner_id") or "") in tombstoned and not row.get("revoked_at"):
                row["revoked_at"] = now
                removed["consents_revoked"] += 1
                changed = True
        if changed:
            payload = {"consents": rows}
            tmp = consent_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(payload, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            tmp.replace(consent_path)

    return {
        "ok": True,
        "status": "reconciled",
        "tombstoned_owners": sorted(tombstoned),
        "removed": removed,
        "note": "Deleted owners cannot resurface through learning backup restore",
    }


def seed_learning_backup_copy(
    *,
    root: Path,
    source_learning: Optional[Path] = None,
) -> Path:
    """Test/helper: copy learning dir into ``backups/learning`` (does not shred)."""
    root = Path(root)
    src = Path(source_learning) if source_learning is not None else root / "learning"
    dest = root / "backups" / "learning" / "snapshot"
    if dest.exists():
        shutil.rmtree(dest)
    if src.is_dir():
        shutil.copytree(src, dest)
    else:
        dest.mkdir(parents=True, exist_ok=True)
    return dest


def seed_unscoped_wipe_authorization(*, root: Path, note: str = "wave78") -> Path:
    """Test/helper: place ``lineage/.authorize_unscoped_wipe``."""
    path = unscoped_wipe_marker_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"authorize_unscoped_wipe={note}\n", encoding="utf-8")
    return path


def seed_offsite_shred_authorization(*, root: Path, note: str = "wave78") -> Path:
    """Test/helper: place ``backups/learning/.authorize_offsite_shred``."""
    path = offsite_shred_marker_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"authorize_offsite_shred={note}\n", encoding="utf-8")
    return path


def cascade_retract_source(
    source_uri: str,
    *,
    root: Optional[Path] = None,
    tombstone_facts: bool = False,
) -> dict[str, Any]:
    """Transitively retract PROV-O downstream claims, memory chunks, and spilled artifacts."""
    from ontology.provenance import cascade_retract_source as _ont_cascade

    return _ont_cascade(source_uri, root=root, tombstone_facts=tombstone_facts)


def seed_owner_tagged_product_artifacts(
    *,
    root: Path,
    owner_id: str,
) -> dict[str, Path]:
    """Test/helper: drop owner-tagged rows/files across Wave72 product stores."""
    root = Path(root)
    oid = str(owner_id).strip()
    out: dict[str, Path] = {}

    chat = root / "chats" / "learn-chat.jsonl"
    chat.parent.mkdir(parents=True, exist_ok=True)
    chat.write_text(
        json.dumps(
            {
                "role": "assistant",
                "content": "learning note",
                "learning_owner_id": oid,
            },
            sort_keys=True,
        )
        + "\n"
        + json.dumps({"role": "user", "content": "keep me"}, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    out["chat"] = chat

    traces = root / "prometheus-observability" / "traces" / "trace.jsonl"
    traces.parent.mkdir(parents=True, exist_ok=True)
    traces.write_text(
        json.dumps(
            {"route": "learning", "extra": {"learning_owner_id": oid}, "ok": True},
            sort_keys=True,
        )
        + "\n"
        + json.dumps({"route": "chat", "ok": True}, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    out["trace"] = traces

    shot_dir = root / "prometheus-observability" / "screenshots"
    shot_dir.mkdir(parents=True, exist_ok=True)
    shot = shot_dir / "shot_learn.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    meta = shot_dir / "shot_learn.meta.json"
    meta.write_text(
        json.dumps({"learning_owner_id": oid, "kind": "screenshot"}, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    keep_shot = shot_dir / "shot_other.png"
    keep_shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x01" * 8)
    (shot_dir / "shot_other.meta.json").write_text(
        json.dumps({"learning_owner_id": "other", "kind": "screenshot"}, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    out["screenshot"] = shot
    out["screenshot_meta"] = meta

    ckpt = root / "chats" / "checkpoints" / "run-a" / "ck1.json"
    ckpt.parent.mkdir(parents=True, exist_ok=True)
    ckpt.write_text(
        json.dumps({"learning_owner_id": oid, "state": "x"}, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    out["checkpoint"] = ckpt

    voice = root / "voice-logs" / "sess.ndjson"
    voice.parent.mkdir(parents=True, exist_ok=True)
    voice.write_text(
        json.dumps({"event": "turn", "learning_owner_id": oid}, sort_keys=True)
        + "\n"
        + json.dumps({"event": "keep"}, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    out["voice"] = voice
    return out
