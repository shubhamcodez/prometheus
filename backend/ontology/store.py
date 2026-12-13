"""Thread-safe SQLite WAL store for the Unified Ontology Layer (ADR-0001).

Stores canonical entities, aliases, bi-temporal claims (with SQLite partial
unique enforcement on active functional slots), W3C PROV-O provenance edges
(with ``WITH RECURSIVE`` closure queries), and structural workspace edges under
``<data_root()>/ontology/ontology.sqlite``.

Windows / test-isolation safety:
- Read operations on a non-existent DB return empty results immediately in O(1)
  without creating directories or files on disk.
- Connections close cleanly at transaction boundaries so ``TemporaryDirectory``
  cleanup on Windows never hits ``WinError 32``, while hot reads are served
  from a file-stamp-validated in-memory cache in microseconds.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence

from ontology.schema import (
    EntityKind,
    EntityNode,
    FactClaim,
    ProvRelation,
    ProvenanceEdge,
    TrustTier,
    WorkspaceEdge,
)

ONTOLOGY_SCHEMA_VERSION = 1
_SLUG_RE = re.compile(r"[^a-z0-9_./:-]+")
_WS_RE = re.compile(r"\s+")

_STORE_LOCK = threading.Lock()
_STORES: dict[str, "OntologyStore"] = {}


def normalize_slug(text: str) -> str:
    raw = _WS_RE.sub("_", (text or "").strip().lower())
    cleaned = _SLUG_RE.sub("_", raw).strip("_")
    return cleaned[:96] or "unnamed"


def normalize_value(text: str) -> str:
    return _WS_RE.sub(" ", (text or "").strip().lower())


def canonical_entity_id(kind: EntityKind | str, canonical_name: str) -> str:
    k = kind.value if isinstance(kind, EntityKind) else str(kind or "artifact").strip().lower()
    slug = normalize_slug(canonical_name)
    return f"{k}:{slug}"


def claim_fingerprint(subject_id: str, predicate: str, object_value: str, polarity: int = 1) -> str:
    blob = f"{subject_id.strip().lower()}|{predicate.strip().lower()}|{normalize_value(object_value)}|{int(polarity)}"
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:24]


def default_ontology_db_path(root: Optional[Path | str] = None) -> Path:
    if root is not None:
        base = Path(root)
    else:
        from config import data_root

        base = Path(data_root())
    return base / "ontology" / "ontology.sqlite"


def get_ontology_store(path: Optional[Path | str] = None) -> "OntologyStore":
    resolved = Path(path) if path is not None else default_ontology_db_path()
    key = os.path.normcase(str(resolved))
    with _STORE_LOCK:
        existing = _STORES.get(key)
        if existing is not None:
            return existing
        store = OntologyStore(resolved)
        _STORES[key] = store
        return store


def reset_ontology_for_tests() -> None:
    with _STORE_LOCK:
        stores = list(_STORES.values())
        _STORES.clear()
    for store in stores:
        store.invalidate_cache()


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ontology_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ontology_entities (
    entity_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    normalized_slug TEXT NOT NULL,
    attributes_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ontology_entities_kind_slug
ON ontology_entities(kind, normalized_slug);

CREATE TABLE IF NOT EXISTS ontology_aliases (
    alias_norm TEXT NOT NULL,
    alias_display TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    PRIMARY KEY (alias_norm, entity_id),
    FOREIGN KEY (entity_id) REFERENCES ontology_entities(entity_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_ontology_aliases_norm
ON ontology_aliases(alias_norm);

CREATE TABLE IF NOT EXISTS ontology_claims (
    claim_id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL,
    predicate TEXT NOT NULL,
    object_value TEXT NOT NULL,
    object_norm TEXT NOT NULL,
    object_entity_id TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT 'global',
    is_functional INTEGER NOT NULL DEFAULT 0,
    polarity INTEGER NOT NULL DEFAULT 1,
    conflict_group TEXT NOT NULL DEFAULT '',
    valid_from REAL NOT NULL,
    valid_until REAL,
    asserted_at REAL NOT NULL,
    retracted_at REAL,
    superseded_by TEXT,
    trust_tier TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.8,
    source_uri TEXT NOT NULL DEFAULT '',
    source_chunk_id TEXT NOT NULL DEFAULT ''
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_ontology_functional_active
ON ontology_claims(subject_id, predicate)
WHERE is_functional = 1 AND valid_until IS NULL AND retracted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_ontology_claims_subject
ON ontology_claims(subject_id, valid_until, retracted_at);

CREATE INDEX IF NOT EXISTS idx_ontology_claims_obj_entity
ON ontology_claims(object_entity_id, valid_until, retracted_at);

CREATE INDEX IF NOT EXISTS idx_ontology_claims_chunk
ON ontology_claims(source_chunk_id);

CREATE INDEX IF NOT EXISTS idx_ontology_claims_source_uri
ON ontology_claims(source_uri);

CREATE TABLE IF NOT EXISTS ontology_claim_tombstones (
    fingerprint TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL DEFAULT '',
    subject_id TEXT NOT NULL DEFAULT '',
    predicate TEXT NOT NULL DEFAULT '',
    object_norm TEXT NOT NULL DEFAULT '',
    deleted_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS ontology_provenance (
    edge_id TEXT PRIMARY KEY,
    child_uri TEXT NOT NULL,
    relation TEXT NOT NULL,
    parent_uri TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    owner_id TEXT NOT NULL DEFAULT '',
    consent_scope_id TEXT NOT NULL DEFAULT '',
    recorded_at REAL NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE(child_uri, relation, parent_uri)
);

CREATE INDEX IF NOT EXISTS idx_ontology_prov_parent
ON ontology_provenance(parent_uri);

CREATE INDEX IF NOT EXISTS idx_ontology_prov_child
ON ontology_provenance(child_uri);

CREATE INDEX IF NOT EXISTS idx_ontology_prov_owner
ON ontology_provenance(owner_id);

CREATE INDEX IF NOT EXISTS idx_ontology_prov_run
ON ontology_provenance(run_id);

CREATE INDEX IF NOT EXISTS idx_ontology_prov_scope
ON ontology_provenance(consent_scope_id);

CREATE TABLE IF NOT EXISTS ontology_workspace_edges (
    edge_id TEXT PRIMARY KEY,
    workspace_root TEXT NOT NULL,
    src_id TEXT NOT NULL,
    relation TEXT NOT NULL,
    dst_id TEXT NOT NULL,
    line INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_ontology_ws_src
ON ontology_workspace_edges(workspace_root, src_id);

CREATE INDEX IF NOT EXISTS idx_ontology_ws_dst
ON ontology_workspace_edges(workspace_root, dst_id);

CREATE INDEX IF NOT EXISTS idx_ontology_ws_rel
ON ontology_workspace_edges(workspace_root, relation);
"""


@dataclass
class _GraphCache:
    stamp: tuple[int, int, int] = (0, 0, 0)
    entities: dict[str, EntityNode] = field(default_factory=dict)
    alias_to_ids: dict[str, list[str]] = field(default_factory=dict)
    active_claims: dict[str, FactClaim] = field(default_factory=dict)
    by_subject: dict[str, list[FactClaim]] = field(default_factory=dict)
    by_object_entity: dict[str, list[FactClaim]] = field(default_factory=dict)
    tombstones: set[str] = field(default_factory=set)


class OntologyStore:
    """SQLite WAL-backed bi-temporal entity, claim, provenance, and workspace store."""

    def __init__(self, path: Optional[Path | str] = None) -> None:
        self.path = Path(path) if path is not None else default_ontology_db_path()
        self._lock = threading.RLock()
        self._schema_ready_stamp: Optional[int] = None
        self._gen = 0
        self._cache: Optional[_GraphCache] = None

    def invalidate_cache(self) -> None:
        with self._lock:
            self._cache = None
            self._schema_ready_stamp = None
            self._gen += 1

    @property
    def generation(self) -> int:
        return self._gen

    def _disk_stamp(self) -> tuple[int, int, int]:
        try:
            st = self.path.stat()
        except OSError:
            return (0, 0, 0)
        wal_mtime = 0
        wal = self.path.with_name(self.path.name + "-wal")
        try:
            if wal.exists():
                wal_mtime = int(wal.stat().st_mtime_ns)
        except OSError:
            wal_mtime = 0
        return (int(st.st_mtime_ns), int(st.st_size), wal_mtime)

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[Optional[sqlite3.Connection]]:
        if not write and not self.path.is_file():
            yield None
            return
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA busy_timeout = 10000;")
            try:
                cur_inode = int(self.path.stat().st_ctime_ns) or 1
            except OSError:
                cur_inode = 1
            if write and self._schema_ready_stamp != cur_inode:
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA synchronous = NORMAL;")
                conn.executescript(_SCHEMA_SQL)
                conn.execute(
                    "INSERT OR REPLACE INTO ontology_meta(key, value) VALUES (?, ?)",
                    ("schema_version", str(ONTOLOGY_SCHEMA_VERSION)),
                )
                try:
                    self._schema_ready_stamp = int(self.path.stat().st_ctime_ns) or cur_inode
                except OSError:
                    self._schema_ready_stamp = cur_inode
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _parse_kind(raw: str | EntityKind) -> EntityKind:
        if isinstance(raw, EntityKind):
            return raw
        val = str(raw or "").strip().lower()
        try:
            return EntityKind(val)
        except ValueError:
            return EntityKind.ARTIFACT

    @staticmethod
    def _parse_trust(raw: str | TrustTier) -> TrustTier:
        if isinstance(raw, TrustTier):
            return raw
        val = str(raw or "").strip().lower()
        try:
            return TrustTier(val)
        except ValueError:
            return TrustTier.UNTRUSTED_RETRIEVED

    @staticmethod
    def _row_to_claim(row: sqlite3.Row) -> FactClaim:
        return FactClaim(
            claim_id=str(row["claim_id"]),
            subject_id=str(row["subject_id"]),
            predicate=str(row["predicate"]),
            object_value=str(row["object_value"]),
            object_entity_id=str(row["object_entity_id"] or ""),
            scope=str(row["scope"] or "global"),
            is_functional=bool(row["is_functional"]),
            polarity=int(row["polarity"]),
            conflict_group=str(row["conflict_group"] or ""),
            valid_from=float(row["valid_from"]),
            valid_until=float(row["valid_until"]) if row["valid_until"] is not None else None,
            asserted_at=float(row["asserted_at"]),
            retracted_at=float(row["retracted_at"]) if row["retracted_at"] is not None else None,
            superseded_by=str(row["superseded_by"]) if row["superseded_by"] is not None else None,
            trust_tier=OntologyStore._parse_trust(str(row["trust_tier"])),
            confidence=float(row["confidence"]),
            source_uri=str(row["source_uri"] or ""),
            source_chunk_id=str(row["source_chunk_id"] or ""),
        )

    def _populate_cache_from_conn(self, conn: sqlite3.Connection, cache: _GraphCache) -> None:
        alias_rows = conn.execute(
            "SELECT entity_id, alias_norm, alias_display FROM ontology_aliases"
        ).fetchall()
        aliases_for_entity: dict[str, list[str]] = {}
        for arow in alias_rows:
            eid = str(arow["entity_id"])
            anorm = str(arow["alias_norm"])
            adisp = str(arow["alias_display"])
            aliases_for_entity.setdefault(eid, []).append(adisp)
            bucket = cache.alias_to_ids.setdefault(anorm, [])
            if eid not in bucket:
                bucket.append(eid)

        ent_rows = conn.execute("SELECT * FROM ontology_entities").fetchall()
        for erow in ent_rows:
            eid = str(erow["entity_id"])
            try:
                attrs = json.loads(erow["attributes_json"] or "{}")
                if not isinstance(attrs, dict):
                    attrs = {}
            except json.JSONDecodeError:
                attrs = {}
            node = EntityNode(
                entity_id=eid,
                kind=self._parse_kind(str(erow["kind"])),
                canonical_name=str(erow["canonical_name"]),
                aliases=tuple(sorted(set(aliases_for_entity.get(eid, [])))),
                attributes=attrs,
                created_at=float(erow["created_at"]),
                updated_at=float(erow["updated_at"]),
            )
            cache.entities[eid] = node
            canon_norm = normalize_value(node.canonical_name)
            bucket = cache.alias_to_ids.setdefault(canon_norm, [])
            if eid not in bucket:
                bucket.insert(0, eid)

        claim_rows = conn.execute(
            "SELECT * FROM ontology_claims "
            "WHERE valid_until IS NULL AND retracted_at IS NULL "
            "ORDER BY asserted_at ASC"
        ).fetchall()
        for crow in claim_rows:
            claim = self._row_to_claim(crow)
            cache.active_claims[claim.claim_id] = claim
            cache.by_subject.setdefault(claim.subject_id, []).append(claim)
            if claim.object_entity_id:
                cache.by_object_entity.setdefault(claim.object_entity_id, []).append(claim)

        tomb_rows = conn.execute(
            "SELECT fingerprint FROM ontology_claim_tombstones"
        ).fetchall()
        cache.tombstones = {str(r["fingerprint"]) for r in tomb_rows}

    def _ensure_cache(self) -> _GraphCache:
        with self._lock:
            stamp = self._disk_stamp()
            if stamp == (0, 0, 0):
                empty = _GraphCache(stamp=(0, 0, 0))
                self._cache = empty
                return empty
            if self._cache is not None and self._cache.stamp == stamp:
                return self._cache

            cache = _GraphCache(stamp=stamp)
            with self._connect(write=False) as conn:
                if conn is None:
                    self._cache = cache
                    return cache
                try:
                    self._populate_cache_from_conn(conn, cache)
                except sqlite3.OperationalError:
                    pass
            self._cache = cache
            return cache

    def _refresh_after_write(self, conn: Optional[sqlite3.Connection] = None) -> None:
        self._gen += 1
        if conn is not None:
            try:
                fresh = _GraphCache(stamp=(0, 0, 0))
                self._populate_cache_from_conn(conn, fresh)
                self._cache = fresh
                return
            except sqlite3.OperationalError:
                pass
        self._cache = None

    def _finalize_cache_stamp(self) -> None:
        if self._cache is not None and self._cache.stamp == (0, 0, 0):
            self._cache.stamp = self._disk_stamp()

    # ------------------------------------------------------------------
    # Entities & Alias Resolution
    # ------------------------------------------------------------------

    def upsert_entity(
        self,
        kind: EntityKind | str,
        canonical_name: str,
        *,
        entity_id: str = "",
        aliases: Sequence[str] = (),
        attributes: Optional[dict[str, Any]] = None,
        now: Optional[float] = None,
    ) -> EntityNode:
        parsed_kind = self._parse_kind(kind)
        name = _WS_RE.sub(" ", (canonical_name or "").strip())[:160] or "unnamed"
        eid = (entity_id or "").strip() or canonical_entity_id(parsed_kind, name)
        slug = normalize_slug(name)
        ts = float(now if now is not None else time.time())
        attrs_in = dict(attributes or {})

        all_aliases: list[str] = [name]
        for alias in aliases or ():
            clean_alias = _WS_RE.sub(" ", str(alias or "").strip())[:160]
            if clean_alias and clean_alias not in all_aliases:
                all_aliases.append(clean_alias)

        with self._lock:
            with self._connect(write=True) as conn:
                assert conn is not None
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    existing = conn.execute(
                        "SELECT canonical_name, attributes_json, created_at FROM ontology_entities WHERE entity_id = ?",
                        (eid,),
                    ).fetchone()
                    if existing is not None:
                        created_at = float(existing["created_at"])
                        try:
                            prev_attrs = json.loads(existing["attributes_json"] or "{}")
                        except json.JSONDecodeError:
                            prev_attrs = {}
                        merged_attrs = {**(prev_attrs if isinstance(prev_attrs, dict) else {}), **attrs_in}
                        # Keep longer/cased canonical display name unless caller passed explicit attributes/name.
                        keep_name = str(existing["canonical_name"]) or name
                        if name != name.lower() and keep_name == keep_name.lower():
                            keep_name = name
                        conn.execute(
                            "UPDATE ontology_entities SET canonical_name = ?, normalized_slug = ?, attributes_json = ?, updated_at = ? WHERE entity_id = ?",
                            (
                                keep_name,
                                normalize_slug(keep_name),
                                json.dumps(merged_attrs, ensure_ascii=False, sort_keys=True),
                                ts,
                                eid,
                            ),
                        )
                        final_name = keep_name
                    else:
                        created_at = ts
                        merged_attrs = attrs_in
                        final_name = name
                        conn.execute(
                            "INSERT INTO ontology_entities(entity_id, kind, canonical_name, normalized_slug, attributes_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (
                                eid,
                                parsed_kind.value,
                                final_name,
                                slug,
                                json.dumps(merged_attrs, ensure_ascii=False, sort_keys=True),
                                created_at,
                                ts,
                            ),
                        )

                    for disp in all_aliases:
                        anorm = normalize_value(disp)
                        if not anorm:
                            continue
                        conn.execute(
                            "INSERT OR REPLACE INTO ontology_aliases(alias_norm, alias_display, entity_id, kind) VALUES (?, ?, ?, ?)",
                            (anorm, disp, eid, parsed_kind.value),
                        )
                    conn.execute("COMMIT;")
                    self._refresh_after_write(conn)
                except Exception:
                    conn.execute("ROLLBACK;")
                    raise
            self._finalize_cache_stamp()
            return self.get_entity(eid) or EntityNode(
                entity_id=eid,
                kind=parsed_kind,
                canonical_name=name,
                aliases=tuple(all_aliases),
                attributes=attrs_in,
                created_at=ts,
                updated_at=ts,
            )

    def get_entity(self, entity_id: str) -> Optional[EntityNode]:
        cache = self._ensure_cache()
        return cache.entities.get((entity_id or "").strip())

    def resolve_entity(
        self,
        name_or_alias: str,
        *,
        kind: Optional[EntityKind | str] = None,
    ) -> Optional[EntityNode]:
        raw = (name_or_alias or "").strip()
        if not raw:
            return None
        cache = self._ensure_cache()
        if raw in cache.entities:
            ent = cache.entities[raw]
            if kind is None or ent.kind == self._parse_kind(kind):
                return ent
        wanted_kind = self._parse_kind(kind) if kind is not None else None
        norm = normalize_value(raw)
        candidates = cache.alias_to_ids.get(norm, [])
        for eid in candidates:
            ent = cache.entities.get(eid)
            if ent is not None and (wanted_kind is None or ent.kind == wanted_kind):
                return ent
        slug = normalize_slug(raw)
        for ent in cache.entities.values():
            if wanted_kind is not None and ent.kind != wanted_kind:
                continue
            if normalize_slug(ent.canonical_name) == slug:
                return ent
        return None

    def list_entities(
        self,
        *,
        kind: Optional[EntityKind | str] = None,
        limit: int = 500,
    ) -> list[EntityNode]:
        cache = self._ensure_cache()
        wanted = self._parse_kind(kind) if kind is not None else None
        rows = [
            ent
            for ent in cache.entities.values()
            if wanted is None or ent.kind == wanted
        ]
        rows.sort(key=lambda e: (e.kind.value, e.canonical_name.lower(), e.entity_id))
        return rows[: max(1, int(limit))]

    # ------------------------------------------------------------------
    # Bi-Temporal Claims & Functional Supersession
    # ------------------------------------------------------------------

    def is_claim_tombstoned(
        self,
        subject_id: str,
        predicate: str,
        object_value: str,
        polarity: int = 1,
    ) -> bool:
        fp = claim_fingerprint(subject_id, predicate, object_value, polarity)
        cache = self._ensure_cache()
        return fp in cache.tombstones

    def assert_claim(
        self,
        *,
        subject_id: str,
        predicate: str,
        object_value: str,
        object_entity_id: str = "",
        scope: str = "global",
        is_functional: bool = False,
        polarity: int = 1,
        conflict_group: str = "",
        trust_tier: TrustTier | str = TrustTier.USER_EXPLICIT,
        confidence: float = 0.8,
        source_uri: str = "",
        source_chunk_id: str = "",
        valid_from: Optional[float] = None,
        now: Optional[float] = None,
    ) -> tuple[Optional[FactClaim], list[FactClaim]]:
        """Assert a bi-temporal claim and return ``(stored_claim, superseded_claims)``.

        - Functional claims enforce at most one active value per ``(subject_id, predicate)``
          (backed by SQLite partial unique index ``idx_ontology_functional_active``).
        - Scoped non-functional claims (e.g. ``prefers`` / ``avoids``) supersede only
          opposite-polarity claims on the same target or mutually exclusive ``conflict_group``
          peers, leaving orthogonal preferences intact.
        """
        subj = (subject_id or "").strip()
        pred = (predicate or "").strip().lower()
        val = _WS_RE.sub(" ", (object_value or "").strip())[:500]
        if not subj or not pred or not val:
            return None, []

        pol = -1 if int(polarity) < 0 else 1
        tier = self._parse_trust(trust_tier)
        conf = max(0.05, min(1.0, float(confidence)))
        ts = float(now if now is not None else time.time())
        v_from = float(valid_from if valid_from is not None else ts)
        obj_norm = normalize_value(val)
        fp = claim_fingerprint(subj, pred, val, pol)

        with self._lock:
            cache = self._ensure_cache()
            if fp in cache.tombstones:
                return None, []

            superseded: list[FactClaim] = []
            with self._connect(write=True) as conn:
                assert conn is not None
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    tomb = conn.execute(
                        "SELECT 1 FROM ontology_claim_tombstones WHERE fingerprint = ?",
                        (fp,),
                    ).fetchone()
                    if tomb is not None:
                        conn.execute("ROLLBACK;")
                        return None, []

                    if is_functional:
                        active_rows = conn.execute(
                            "SELECT * FROM ontology_claims "
                            "WHERE subject_id = ? AND predicate = ? "
                            "AND valid_until IS NULL AND retracted_at IS NULL",
                            (subj, pred),
                        ).fetchall()
                    else:
                        active_rows = conn.execute(
                            "SELECT * FROM ontology_claims "
                            "WHERE subject_id = ? AND scope = ? "
                            "AND valid_until IS NULL AND retracted_at IS NULL",
                            (subj, scope or "global"),
                        ).fetchall()

                    # Check for exact idempotent active match first.
                    for row in active_rows:
                        existing = self._row_to_claim(row)
                        if (
                            existing.predicate == pred
                            and normalize_value(existing.object_value) == obj_norm
                            and existing.polarity == pol
                            and existing.scope == (scope or "global")
                        ):
                            new_chunk = source_chunk_id or existing.source_chunk_id
                            new_uri = source_uri or existing.source_uri
                            new_conf = max(existing.confidence, conf)
                            conn.execute(
                                "UPDATE ontology_claims SET asserted_at = ?, confidence = ?, "
                                "source_chunk_id = ?, source_uri = ?, trust_tier = ? "
                                "WHERE claim_id = ?",
                                (
                                    ts,
                                    new_conf,
                                    new_chunk,
                                    new_uri,
                                    tier.value,
                                    existing.claim_id,
                                ),
                            )
                            conn.execute("COMMIT;")
                            self._refresh_after_write(conn)
                            updated = FactClaim(
                                **{
                                    **existing.__dict__,
                                    "asserted_at": ts,
                                    "confidence": new_conf,
                                    "source_chunk_id": new_chunk,
                                    "source_uri": new_uri,
                                    "trust_tier": tier,
                                }
                            )
                            self._finalize_cache_stamp()
                            return updated, []

                    new_id = f"clm_{uuid.uuid4().hex[:16]}"
                    for row in active_rows:
                        existing = self._row_to_claim(row)
                        should_supersede = False
                        if is_functional and existing.predicate == pred:
                            should_supersede = True
                        elif not is_functional:
                            same_pred_family = {existing.predicate, pred} <= {"prefers", "avoids"} or (
                                existing.predicate == pred
                            )
                            if same_pred_family:
                                if normalize_value(existing.object_value) == obj_norm and (
                                    existing.polarity != pol or existing.predicate != pred
                                ):
                                    should_supersede = True
                                elif (
                                    conflict_group
                                    and existing.conflict_group == conflict_group
                                    and normalize_value(existing.object_value) != obj_norm
                                ):
                                    should_supersede = True
                        if should_supersede:
                            conn.execute(
                                "UPDATE ontology_claims SET valid_until = ?, superseded_by = ? "
                                "WHERE claim_id = ?",
                                (ts, new_id, existing.claim_id),
                            )
                            superseded.append(
                                FactClaim(
                                    **{
                                        **existing.__dict__,
                                        "valid_until": ts,
                                        "superseded_by": new_id,
                                    }
                                )
                            )

                    stored = FactClaim(
                        claim_id=new_id,
                        subject_id=subj,
                        predicate=pred,
                        object_value=val,
                        object_entity_id=(object_entity_id or "").strip(),
                        scope=(scope or "global").strip(),
                        is_functional=bool(is_functional),
                        polarity=pol,
                        conflict_group=(conflict_group or "").strip(),
                        valid_from=v_from,
                        valid_until=None,
                        asserted_at=ts,
                        retracted_at=None,
                        superseded_by=None,
                        trust_tier=tier,
                        confidence=conf,
                        source_uri=(source_uri or "").strip(),
                        source_chunk_id=(source_chunk_id or "").strip(),
                    )
                    conn.execute(
                        "INSERT INTO ontology_claims("
                        "claim_id, subject_id, predicate, object_value, object_norm, "
                        "object_entity_id, scope, is_functional, polarity, conflict_group, "
                        "valid_from, valid_until, asserted_at, retracted_at, superseded_by, "
                        "trust_tier, confidence, source_uri, source_chunk_id"
                        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            stored.claim_id,
                            stored.subject_id,
                            stored.predicate,
                            stored.object_value,
                            obj_norm,
                            stored.object_entity_id,
                            stored.scope,
                            1 if stored.is_functional else 0,
                            stored.polarity,
                            stored.conflict_group,
                            stored.valid_from,
                            None,
                            stored.asserted_at,
                            None,
                            None,
                            stored.trust_tier.value,
                            stored.confidence,
                            stored.source_uri,
                            stored.source_chunk_id,
                        ),
                    )
                    conn.execute("COMMIT;")
                    self._refresh_after_write(conn)
                except Exception:
                    conn.execute("ROLLBACK;")
                    raise
            self._finalize_cache_stamp()
            return stored, superseded

    def retract_claim(
        self,
        claim_id: str,
        *,
        tombstone: bool = False,
        now: Optional[float] = None,
    ) -> bool:
        cid = (claim_id or "").strip()
        if not cid or not self.path.is_file():
            return False
        ts = float(now if now is not None else time.time())
        with self._lock:
            with self._connect(write=True) as conn:
                assert conn is not None
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    row = conn.execute(
                        "SELECT * FROM ontology_claims WHERE claim_id = ?",
                        (cid,),
                    ).fetchone()
                    if row is None:
                        conn.execute("ROLLBACK;")
                        return False
                    claim = self._row_to_claim(row)
                    conn.execute(
                        "UPDATE ontology_claims SET retracted_at = COALESCE(retracted_at, ?), "
                        "valid_until = COALESCE(valid_until, ?) WHERE claim_id = ?",
                        (ts, ts, cid),
                    )
                    if tombstone:
                        fp = claim_fingerprint(
                            claim.subject_id,
                            claim.predicate,
                            claim.object_value,
                            claim.polarity,
                        )
                        conn.execute(
                            "INSERT OR REPLACE INTO ontology_claim_tombstones("
                            "fingerprint, claim_id, subject_id, predicate, object_norm, deleted_at"
                            ") VALUES (?, ?, ?, ?, ?, ?)",
                            (
                                fp,
                                claim.claim_id,
                                claim.subject_id,
                                claim.predicate,
                                normalize_value(claim.object_value),
                                ts,
                            ),
                        )
                    conn.execute("COMMIT;")
                    self._refresh_after_write(conn)
                except Exception:
                    conn.execute("ROLLBACK;")
                    raise
            self._finalize_cache_stamp()
            return True

    def retract_claims_for_chunk(
        self,
        chunk_id: str,
        *,
        tombstone: bool = False,
        now: Optional[float] = None,
    ) -> list[FactClaim]:
        cid = (chunk_id or "").strip()
        if not cid or not self.path.is_file():
            return []
        ts = float(now if now is not None else time.time())
        retracted: list[FactClaim] = []
        with self._lock:
            with self._connect(write=True) as conn:
                assert conn is not None
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    rows = conn.execute(
                        "SELECT * FROM ontology_claims WHERE source_chunk_id = ? AND retracted_at IS NULL",
                        (cid,),
                    ).fetchall()
                    for row in rows:
                        claim = self._row_to_claim(row)
                        conn.execute(
                            "UPDATE ontology_claims SET retracted_at = ?, valid_until = COALESCE(valid_until, ?) WHERE claim_id = ?",
                            (ts, ts, claim.claim_id),
                        )
                        if tombstone:
                            fp = claim_fingerprint(
                                claim.subject_id,
                                claim.predicate,
                                claim.object_value,
                                claim.polarity,
                            )
                            conn.execute(
                                "INSERT OR REPLACE INTO ontology_claim_tombstones("
                                "fingerprint, claim_id, subject_id, predicate, object_norm, deleted_at"
                                ") VALUES (?, ?, ?, ?, ?, ?)",
                                (
                                    fp,
                                    claim.claim_id,
                                    claim.subject_id,
                                    claim.predicate,
                                    normalize_value(claim.object_value),
                                    ts,
                                ),
                            )
                        retracted.append(
                            FactClaim(**{**claim.__dict__, "retracted_at": ts, "valid_until": claim.valid_until or ts})
                        )
                    conn.execute("COMMIT;")
                    if retracted:
                        self._refresh_after_write(conn)
                except Exception:
                    conn.execute("ROLLBACK;")
                    raise
            if retracted:
                self._finalize_cache_stamp()
        return retracted

    def retract_claims_for_source_uri(
        self,
        source_uri: str,
        *,
        tombstone: bool = False,
        now: Optional[float] = None,
    ) -> list[FactClaim]:
        uri = (source_uri or "").strip()
        if not uri or not self.path.is_file():
            return []
        ts = float(now if now is not None else time.time())
        retracted: list[FactClaim] = []
        with self._lock:
            with self._connect(write=True) as conn:
                assert conn is not None
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    rows = conn.execute(
                        "SELECT * FROM ontology_claims WHERE source_uri = ? AND retracted_at IS NULL",
                        (uri,),
                    ).fetchall()
                    for row in rows:
                        claim = self._row_to_claim(row)
                        conn.execute(
                            "UPDATE ontology_claims SET retracted_at = ?, valid_until = COALESCE(valid_until, ?) WHERE claim_id = ?",
                            (ts, ts, claim.claim_id),
                        )
                        if tombstone:
                            fp = claim_fingerprint(
                                claim.subject_id,
                                claim.predicate,
                                claim.object_value,
                                claim.polarity,
                            )
                            conn.execute(
                                "INSERT OR REPLACE INTO ontology_claim_tombstones("
                                "fingerprint, claim_id, subject_id, predicate, object_norm, deleted_at"
                                ") VALUES (?, ?, ?, ?, ?, ?)",
                                (
                                    fp,
                                    claim.claim_id,
                                    claim.subject_id,
                                    claim.predicate,
                                    normalize_value(claim.object_value),
                                    ts,
                                ),
                            )
                        retracted.append(
                            FactClaim(**{**claim.__dict__, "retracted_at": ts, "valid_until": claim.valid_until or ts})
                        )
                    conn.execute("COMMIT;")
                    if retracted:
                        self._refresh_after_write(conn)
                except Exception:
                    conn.execute("ROLLBACK;")
                    raise
            if retracted:
                self._finalize_cache_stamp()
        return retracted

    def list_claims(
        self,
        *,
        subject_id: str = "",
        predicate: str = "",
        active_only: bool = True,
        as_of: Optional[float] = None,
        include_retracted: bool = False,
        limit: int = 500,
    ) -> list[FactClaim]:
        cap = max(1, int(limit))
        subj = (subject_id or "").strip()
        pred = (predicate or "").strip().lower()

        if active_only and as_of is None and not include_retracted:
            cache = self._ensure_cache()
            if subj:
                pool = list(cache.by_subject.get(subj, ()))
            else:
                pool = list(cache.active_claims.values())
            if pred:
                pool = [c for c in pool if c.predicate == pred]
            return pool[:cap]

        with self._lock:
            with self._connect(write=False) as conn:
                if conn is None:
                    return []
                clauses: list[str] = []
                params: list[Any] = []
                if subj:
                    clauses.append("subject_id = ?")
                    params.append(subj)
                if pred:
                    clauses.append("predicate = ?")
                    params.append(pred)
                if not include_retracted:
                    clauses.append("retracted_at IS NULL")
                if as_of is not None:
                    clauses.append("valid_from <= ? AND (valid_until IS NULL OR valid_until > ?)")
                    params.extend([float(as_of), float(as_of)])
                elif active_only:
                    clauses.append("valid_until IS NULL")
                where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
                sql = f"SELECT * FROM ontology_claims{where_sql} ORDER BY asserted_at ASC LIMIT ?"
                params.append(cap)
                try:
                    rows = conn.execute(sql, tuple(params)).fetchall()
                except sqlite3.OperationalError:
                    return []
                return [self._row_to_claim(r) for r in rows]

    def snapshot_claims(self) -> list[dict[str, Any]]:
        """Serialize active claims for reversible consolidation snapshots (e.g. dreaming)."""
        return [c.as_dict() for c in self.list_claims(active_only=True, limit=2000)]

    def restore_claims_snapshot(self, snapshot: Sequence[dict[str, Any]]) -> dict[str, int]:
        """Restore active claims to a prior snapshot while preserving privacy tombstones."""
        wanted = [row for row in (snapshot or ()) if isinstance(row, dict) and row.get("subject_id") and row.get("predicate")]
        ts = time.time()
        restored = 0
        retracted = 0
        with self._lock:
            cache = self._ensure_cache()
            tombstones = set(cache.tombstones)
            wanted_fps: set[str] = set()
            for row in wanted:
                fp = claim_fingerprint(
                    str(row.get("subject_id") or ""),
                    str(row.get("predicate") or ""),
                    str(row.get("object_value") or ""),
                    int(row.get("polarity") if row.get("polarity") is not None else 1),
                )
                if fp not in tombstones:
                    wanted_fps.add(fp)

            current_active = self.list_claims(active_only=True, limit=5000)
            for cur in current_active:
                cur_fp = claim_fingerprint(cur.subject_id, cur.predicate, cur.object_value, cur.polarity)
                if cur_fp not in wanted_fps:
                    if self.retract_claim(cur.claim_id, tombstone=False, now=ts):
                        retracted += 1

            for row in wanted:
                fp = claim_fingerprint(
                    str(row.get("subject_id") or ""),
                    str(row.get("predicate") or ""),
                    str(row.get("object_value") or ""),
                    int(row.get("polarity") if row.get("polarity") is not None else 1),
                )
                if fp in tombstones:
                    continue
                created, _sup = self.assert_claim(
                    subject_id=str(row.get("subject_id") or ""),
                    predicate=str(row.get("predicate") or ""),
                    object_value=str(row.get("object_value") or ""),
                    object_entity_id=str(row.get("object_entity_id") or ""),
                    scope=str(row.get("scope") or "global"),
                    is_functional=bool(row.get("is_functional")),
                    polarity=int(row.get("polarity") if row.get("polarity") is not None else 1),
                    conflict_group=str(row.get("conflict_group") or ""),
                    trust_tier=str(row.get("trust_tier") or TrustTier.USER_EXPLICIT.value),
                    confidence=float(row.get("confidence") or 0.8),
                    source_uri=str(row.get("source_uri") or ""),
                    source_chunk_id=str(row.get("source_chunk_id") or ""),
                    now=ts,
                )
                if created is not None:
                    restored += 1
        return {"restored": restored, "retracted": retracted}

    # ------------------------------------------------------------------
    # Multi-Hop Entity Subgraph Traversal (Hot Path, In-Memory Cache)
    # ------------------------------------------------------------------

    def neighbors(
        self,
        entity_ids: Sequence[str],
        *,
        max_hops: int = 2,
        max_claims: int = 8,
        damp_owner_hub: bool = False,
    ) -> list[tuple[int, FactClaim, Optional[EntityNode], Optional[EntityNode]]]:
        """Deterministic BFS across active entity-claim edges in O(deg^hops).

        When ``damp_owner_hub=True`` and ``owner:self`` was not an explicit seed,
        traversal does not pivot through ``owner:self`` as an intermediate hub so
        unrelated global preferences/projects cannot drown specific 2-hop bridges.
        """
        cache = self._ensure_cache()
        if not cache.active_claims or not entity_ids:
            return []
        hops = max(1, min(3, int(max_hops)))
        cap = max(1, int(max_claims))

        seed_set = {eid for eid in entity_ids if eid}
        frontier = [eid for eid in entity_ids if eid in cache.entities or eid in cache.by_subject or eid in cache.by_object_entity]
        visited_entities: set[str] = set(frontier)
        visited_claims: set[str] = set()
        results: list[tuple[int, FactClaim, Optional[EntityNode], Optional[EntityNode]]] = []

        for depth in range(1, hops + 1):
            if not frontier or len(results) >= cap:
                break
            next_frontier: list[str] = []
            # Pass 1: outgoing edges from frontier first (specific forward dependencies)
            # Pass 2: incoming edges into frontier
            for direction in ("out", "in"):
                for eid in frontier:
                    edge_list = (
                        cache.by_subject.get(eid, ())
                        if direction == "out"
                        else cache.by_object_entity.get(eid, ())
                    )
                    for claim in edge_list:
                        if claim.claim_id in visited_claims:
                            continue
                        if (
                            damp_owner_hub
                            and "owner:self" not in seed_set
                            and claim.subject_id == "owner:self"
                            and direction == "in"
                        ):
                            # Skip owner:self -> seed back-edges when query named a specific entity, not 'I/my'.
                            continue
                        visited_claims.add(claim.claim_id)
                        subj_node = cache.entities.get(claim.subject_id)
                        obj_node = cache.entities.get(claim.object_entity_id) if claim.object_entity_id else None
                        results.append((depth, claim, subj_node, obj_node))
                        for other_id in (claim.object_entity_id, claim.subject_id):
                            if not other_id or other_id in visited_entities:
                                continue
                            if damp_owner_hub and other_id == "owner:self" and "owner:self" not in seed_set:
                                continue
                            visited_entities.add(other_id)
                            next_frontier.append(other_id)
                        if len(results) >= cap:
                            break
                    if len(results) >= cap:
                        break
                if len(results) >= cap:
                    break
            frontier = next_frontier
        return results

    # ------------------------------------------------------------------
    # W3C PROV-O Lineage & Recursive CTE Closure
    # ------------------------------------------------------------------

    def record_provenance(
        self,
        child_uri: str,
        relation: ProvRelation | str,
        parent_uri: str,
        *,
        run_id: str = "",
        owner_id: str = "",
        consent_scope_id: str = "",
        metadata: Optional[dict[str, Any]] = None,
        now: Optional[float] = None,
    ) -> Optional[ProvenanceEdge]:
        child = (child_uri or "").strip()
        parent = (parent_uri or "").strip()
        if not child or not parent or child == parent:
            return None
        rel = relation.value if isinstance(relation, ProvRelation) else str(relation or ProvRelation.WAS_DERIVED_FROM.value).strip()
        ts = float(now if now is not None else time.time())
        meta = dict(metadata or {})
        edge_id = "prov_" + hashlib.sha1(f"{child}|{rel}|{parent}".encode("utf-8")).hexdigest()[:20]

        with self._lock:
            with self._connect(write=True) as conn:
                assert conn is not None
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute(
                        "INSERT OR REPLACE INTO ontology_provenance("
                        "edge_id, child_uri, relation, parent_uri, run_id, owner_id, "
                        "consent_scope_id, recorded_at, metadata_json"
                        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            edge_id,
                            child,
                            rel,
                            parent,
                            (run_id or "").strip(),
                            (owner_id or "").strip(),
                            (consent_scope_id or "").strip(),
                            ts,
                            json.dumps(meta, ensure_ascii=False, sort_keys=True),
                        ),
                    )
                    conn.execute("COMMIT;")
                except Exception:
                    conn.execute("ROLLBACK;")
                    raise
            self._gen += 1
        return ProvenanceEdge(
            edge_id=edge_id,
            child_uri=child,
            relation=ProvRelation(rel) if rel in ProvRelation._value2member_map_ else ProvRelation.WAS_DERIVED_FROM,
            parent_uri=parent,
            run_id=(run_id or "").strip(),
            owner_id=(owner_id or "").strip(),
            consent_scope_id=(consent_scope_id or "").strip(),
            recorded_at=ts,
            metadata=meta,
        )

    def downstream_closure(
        self,
        parent_uri: str,
        *,
        max_depth: int = 8,
    ) -> list[dict[str, Any]]:
        """Return all transitive downstream ``child_uri`` artifacts via SQLite ``WITH RECURSIVE``."""
        root_uri = (parent_uri or "").strip()
        if not root_uri or not self.path.is_file():
            return []
        cap_depth = max(1, min(16, int(max_depth)))
        sql = """
        WITH RECURSIVE closure(uri, relation, parent_uri, owner_id, depth, visited) AS (
            SELECT
                p.child_uri,
                p.relation,
                p.parent_uri,
                p.owner_id,
                1 AS depth,
                '|' || ? || '|' || p.child_uri || '|' AS visited
            FROM ontology_provenance p
            WHERE p.parent_uri = ?
            UNION ALL
            SELECT
                p.child_uri,
                p.relation,
                p.parent_uri,
                p.owner_id,
                c.depth + 1,
                c.visited || p.child_uri || '|'
            FROM ontology_provenance p
            JOIN closure c ON p.parent_uri = c.uri
            WHERE c.depth < ?
              AND INSTR(c.visited, '|' || p.child_uri || '|') = 0
        )
        SELECT uri, relation, parent_uri, owner_id, MIN(depth) AS min_depth
        FROM closure
        GROUP BY uri
        ORDER BY min_depth ASC, uri ASC;
        """
        with self._lock:
            with self._connect(write=False) as conn:
                if conn is None:
                    return []
                try:
                    rows = conn.execute(sql, (root_uri, root_uri, cap_depth)).fetchall()
                except sqlite3.OperationalError:
                    return []
                return [
                    {
                        "uri": str(r["uri"]),
                        "relation": str(r["relation"]),
                        "parent_uri": str(r["parent_uri"]),
                        "owner_id": str(r["owner_id"] or ""),
                        "depth": int(r["min_depth"]),
                    }
                    for r in rows
                ]

    def upstream_closure(
        self,
        child_uri: str,
        *,
        max_depth: int = 8,
    ) -> list[dict[str, Any]]:
        """Return all transitive upstream ``parent_uri`` sources via SQLite ``WITH RECURSIVE``."""
        leaf_uri = (child_uri or "").strip()
        if not leaf_uri or not self.path.is_file():
            return []
        cap_depth = max(1, min(16, int(max_depth)))
        sql = """
        WITH RECURSIVE closure(uri, relation, child_uri, owner_id, depth, visited) AS (
            SELECT
                p.parent_uri,
                p.relation,
                p.child_uri,
                p.owner_id,
                1 AS depth,
                '|' || ? || '|' || p.parent_uri || '|' AS visited
            FROM ontology_provenance p
            WHERE p.child_uri = ?
            UNION ALL
            SELECT
                p.parent_uri,
                p.relation,
                p.child_uri,
                p.owner_id,
                c.depth + 1,
                c.visited || p.parent_uri || '|'
            FROM ontology_provenance p
            JOIN closure c ON p.child_uri = c.uri
            WHERE c.depth < ?
              AND INSTR(c.visited, '|' || p.parent_uri || '|') = 0
        )
        SELECT uri, relation, child_uri, owner_id, MIN(depth) AS min_depth
        FROM closure
        GROUP BY uri
        ORDER BY min_depth ASC, uri ASC;
        """
        with self._lock:
            with self._connect(write=False) as conn:
                if conn is None:
                    return []
                try:
                    rows = conn.execute(sql, (leaf_uri, leaf_uri, cap_depth)).fetchall()
                except sqlite3.OperationalError:
                    return []
                return [
                    {
                        "uri": str(r["uri"]),
                        "relation": str(r["relation"]),
                        "child_uri": str(r["child_uri"]),
                        "owner_id": str(r["owner_id"] or ""),
                        "depth": int(r["min_depth"]),
                    }
                    for r in rows
                ]

    def list_provenance_for_owner(self, owner_id: str) -> list[ProvenanceEdge]:
        oid = (owner_id or "").strip()
        if not oid or not self.path.is_file():
            return []
        with self._lock:
            with self._connect(write=False) as conn:
                if conn is None:
                    return []
                try:
                    rows = conn.execute(
                        "SELECT * FROM ontology_provenance WHERE owner_id = ? OR parent_uri = ? ORDER BY recorded_at ASC",
                        (oid, f"owner:{oid}"),
                    ).fetchall()
                except sqlite3.OperationalError:
                    return []
                out: list[ProvenanceEdge] = []
                for r in rows:
                    try:
                        meta = json.loads(r["metadata_json"] or "{}")
                    except json.JSONDecodeError:
                        meta = {}
                    rel_str = str(r["relation"])
                    out.append(
                        ProvenanceEdge(
                            edge_id=str(r["edge_id"]),
                            child_uri=str(r["child_uri"]),
                            relation=(
                                ProvRelation(rel_str)
                                if rel_str in ProvRelation._value2member_map_
                                else ProvRelation.WAS_DERIVED_FROM
                            ),
                            parent_uri=str(r["parent_uri"]),
                            run_id=str(r["run_id"] or ""),
                            owner_id=str(r["owner_id"] or ""),
                            consent_scope_id=str(r["consent_scope_id"] or ""),
                            recorded_at=float(r["recorded_at"]),
                            metadata=meta if isinstance(meta, dict) else {},
                        )
                    )
                return out

    def delete_provenance_for_owner(self, owner_id: str) -> int:
        oid = (owner_id or "").strip()
        if not oid or not self.path.is_file():
            return 0
        with self._lock:
            with self._connect(write=True) as conn:
                assert conn is not None
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    cur = conn.execute(
                        "DELETE FROM ontology_provenance WHERE owner_id = ? OR parent_uri = ? OR child_uri LIKE ?",
                        (oid, f"owner:{oid}", f"learning:%:{oid}:%"),
                    )
                    removed = int(cur.rowcount or 0)
                    conn.execute("COMMIT;")
                except Exception:
                    conn.execute("ROLLBACK;")
                    raise
            if removed:
                self._gen += 1
            return removed

    # ------------------------------------------------------------------
    # Structural Workspace Edges
    # ------------------------------------------------------------------

    def replace_workspace_edges(
        self,
        workspace_root: str,
        edges: Sequence[WorkspaceEdge],
    ) -> int:
        ws = os.path.normcase(str(Path(workspace_root).resolve())) if workspace_root else ""
        if not ws:
            return 0
        with self._lock:
            with self._connect(write=True) as conn:
                assert conn is not None
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute(
                        "DELETE FROM ontology_workspace_edges WHERE workspace_root = ?",
                        (ws,),
                    )
                    for e in edges:
                        conn.execute(
                            "INSERT OR REPLACE INTO ontology_workspace_edges("
                            "edge_id, workspace_root, src_id, relation, dst_id, line, updated_at, metadata_json"
                            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                e.edge_id,
                                ws,
                                e.src_id,
                                e.relation,
                                e.dst_id,
                                int(e.line or 0),
                                float(e.updated_at or time.time()),
                                json.dumps(e.metadata or {}, ensure_ascii=False, sort_keys=True),
                            ),
                        )
                    conn.execute("COMMIT;")
                except Exception:
                    conn.execute("ROLLBACK;")
                    raise
            self._gen += 1
            return len(edges)

    def query_workspace_edges(
        self,
        workspace_root: str,
        *,
        src_id: str = "",
        dst_id: str = "",
        relation: str = "",
        limit: int = 1000,
    ) -> list[WorkspaceEdge]:
        if not workspace_root or not self.path.is_file():
            return []
        ws = os.path.normcase(str(Path(workspace_root).resolve()))
        clauses = ["workspace_root = ?"]
        params: list[Any] = [ws]
        if src_id:
            clauses.append("src_id = ?")
            params.append(src_id)
        if dst_id:
            clauses.append("dst_id = ?")
            params.append(dst_id)
        if relation:
            clauses.append("relation = ?")
            params.append(relation)
        params.append(max(1, int(limit)))
        sql = f"SELECT * FROM ontology_workspace_edges WHERE {' AND '.join(clauses)} ORDER BY src_id, line LIMIT ?"
        with self._lock:
            with self._connect(write=False) as conn:
                if conn is None:
                    return []
                try:
                    rows = conn.execute(sql, tuple(params)).fetchall()
                except sqlite3.OperationalError:
                    return []
                out: list[WorkspaceEdge] = []
                for r in rows:
                    try:
                        meta = json.loads(r["metadata_json"] or "{}")
                    except json.JSONDecodeError:
                        meta = {}
                    out.append(
                        WorkspaceEdge(
                            edge_id=str(r["edge_id"]),
                            workspace_root=str(r["workspace_root"]),
                            src_id=str(r["src_id"]),
                            relation=str(r["relation"]),
                            dst_id=str(r["dst_id"]),
                            line=int(r["line"] or 0),
                            updated_at=float(r["updated_at"] or 0.0),
                            metadata=meta if isinstance(meta, dict) else {},
                        )
                    )
                return out

    # ------------------------------------------------------------------
    # Graph Payload for API & MemoryMap.jsx
    # ------------------------------------------------------------------

    def graph_payload(
        self,
        *,
        include_superseded: bool = True,
        unprojected_facts: Optional[Sequence[dict[str, Any]]] = None,
        limit: int = 400,
    ) -> dict[str, Any]:
        entities = [e.as_dict() for e in self.list_entities(limit=limit)]
        claims_raw = self.list_claims(
            active_only=not include_superseded,
            include_retracted=False,
            limit=limit * 2,
        )
        claims = [c.as_dict() for c in claims_raw]
        edges: list[dict[str, Any]] = []
        for c in claims_raw:
            if c.object_entity_id:
                edges.append(
                    {
                        "id": c.claim_id,
                        "source": c.subject_id,
                        "target": c.object_entity_id,
                        "predicate": c.predicate,
                        "active": c.is_active,
                        "polarity": c.polarity,
                        "trust_tier": c.trust_tier.value,
                    }
                )
        return {
            "schema_version": ONTOLOGY_SCHEMA_VERSION,
            "entities": entities,
            "claims": claims,
            "edges": edges,
            "active_claim_count": sum(1 for c in claims_raw if c.is_active),
            "superseded_claim_count": sum(1 for c in claims_raw if not c.is_active),
            "entity_count": len(entities),
            "unprojected_facts": list(unprojected_facts or []),
        }
