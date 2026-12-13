"""Phase 3a: W3C PROV-O Cross-Store Lineage & Cascade Retraction (ADR-0001).

Records ``wasDerivedFrom``, ``wasGeneratedBy``, ``wasAttributedTo``, and
``governedByConsent`` edges across chats, write-back facts, episodic chunks,
nightly dream consolidations, spilled prompt artifacts, and S4 learning records,
and executes transitive downstream discovery via SQLite ``WITH RECURSIVE``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Sequence

from ontology.schema import ProvRelation
from ontology.store import OntologyStore, default_ontology_db_path, get_ontology_store


def chat_uri(chat_id: str) -> str:
    return f"chat:{(chat_id or '').strip()}"


def fact_uri(fact_id: str) -> str:
    return f"fact:{(fact_id or '').strip()}"


def chunk_uri(chunk_id: str) -> str:
    return f"chunk:{(chunk_id or '').strip()}"


def dream_uri(dream_id: str) -> str:
    return f"dream:{(dream_id or '').strip()}"


def artifact_uri(name_or_handle: str) -> str:
    raw = (name_or_handle or "").strip()
    if raw.startswith("artifact://"):
        return raw
    return f"artifact://{raw}"


def learning_uri(kind: str, owner_id: str, record_id: str) -> str:
    return f"learning:{(kind or '').strip()}:{(owner_id or '').strip()}:{(record_id or '').strip()}"


def owner_uri(owner_id: str) -> str:
    return f"owner:{(owner_id or '').strip()}"


def consent_uri(scope_or_id: str) -> str:
    return f"consent:{(scope_or_id or '').strip()}"


def record_derivation(
    child_uri: str,
    parent_uri: str,
    *,
    relation: ProvRelation = ProvRelation.WAS_DERIVED_FROM,
    run_id: str = "",
    owner_id: str = "",
    consent_scope_id: str = "",
    metadata: Optional[dict[str, Any]] = None,
    ontology: Optional[OntologyStore] = None,
) -> None:
    store = ontology or get_ontology_store()
    store.record_provenance(
        child_uri,
        relation,
        parent_uri,
        run_id=run_id,
        owner_id=owner_id,
        consent_scope_id=consent_scope_id,
        metadata=metadata,
    )


def record_writeback_provenance(
    chat_id: str,
    *,
    fact_id: str = "",
    chunk_ids: Sequence[str] = (),
    run_id: str = "",
    ontology: Optional[OntologyStore] = None,
) -> int:
    cid = (chat_id or "").strip()
    if not cid:
        return 0
    store = ontology or get_ontology_store()
    parent = chat_uri(cid)
    recorded = 0
    if fact_id:
        if store.record_provenance(
            fact_uri(fact_id),
            ProvRelation.WAS_DERIVED_FROM,
            parent,
            run_id=run_id,
        ):
            recorded += 1
    for ch_id in chunk_ids or ():
        if ch_id and store.record_provenance(
            chunk_uri(ch_id),
            ProvRelation.WAS_DERIVED_FROM,
            parent,
            run_id=run_id,
        ):
            recorded += 1
    return recorded


def record_dream_provenance(
    dream_id: str,
    *,
    session_ids: Sequence[str],
    added_fact_ids: Sequence[str],
    memory_rewritten: bool = False,
    ontology: Optional[OntologyStore] = None,
) -> int:
    did = (dream_id or "").strip()
    if not did:
        return 0
    store = ontology or get_ontology_store()
    d_uri = dream_uri(did)
    recorded = 0
    for sid in session_ids or ():
        if sid and store.record_provenance(
            d_uri,
            ProvRelation.WAS_DERIVED_FROM,
            chat_uri(sid),
        ):
            recorded += 1
    for fid in added_fact_ids or ():
        if fid and store.record_provenance(
            fact_uri(fid),
            ProvRelation.WAS_DERIVED_FROM,
            d_uri,
        ):
            recorded += 1
    if memory_rewritten:
        if store.record_provenance(
            "identity:MEMORY.md",
            ProvRelation.WAS_DERIVED_FROM,
            d_uri,
        ):
            recorded += 1
    return recorded


def record_learning_provenance(
    *,
    kind: str,
    record_id: str,
    owner_id: str,
    scope_id: str = "",
    consent_id: str = "",
    parent_uri: str = "",
    run_id: str = "",
    root: Optional[Path] = None,
    ontology: Optional[OntologyStore] = None,
) -> int:
    oid = (owner_id or "").strip()
    rid = (record_id or "").strip()
    if not oid or not rid:
        return 0
    store = ontology or (
        get_ontology_store(default_ontology_db_path(root)) if root is not None else get_ontology_store()
    )
    child = learning_uri(kind, oid, rid)
    recorded = 0
    if store.record_provenance(
        child,
        ProvRelation.WAS_ATTRIBUTED_TO,
        owner_uri(oid),
        run_id=run_id,
        owner_id=oid,
        consent_scope_id=scope_id,
    ):
        recorded += 1
    c_ref = consent_id or scope_id
    if c_ref and store.record_provenance(
        child,
        ProvRelation.GOVERNED_BY_CONSENT,
        consent_uri(c_ref),
        run_id=run_id,
        owner_id=oid,
        consent_scope_id=scope_id,
    ):
        recorded += 1
    if parent_uri and store.record_provenance(
        child,
        ProvRelation.WAS_DERIVED_FROM,
        parent_uri,
        run_id=run_id,
        owner_id=oid,
        consent_scope_id=scope_id,
    ):
        recorded += 1
    return recorded


def record_spill_provenance(
    artifact_name: str,
    *,
    chat_id: str = "",
    run_id: str = "chat",
    ontology: Optional[OntologyStore] = None,
) -> bool:
    name = (artifact_name or "").strip()
    if not name:
        return False
    store = ontology or get_ontology_store()
    parent = chat_uri(chat_id) if (chat_id or "").strip() else f"run:{run_id}"
    edge = store.record_provenance(
        artifact_uri(name),
        ProvRelation.WAS_DERIVED_FROM,
        parent,
        run_id=run_id,
    )
    return edge is not None


def cascade_retract_source(
    source_uri: str,
    *,
    root: Optional[Path] = None,
    tombstone_facts: bool = False,
    ontology: Optional[OntologyStore] = None,
    memory_store: Any = None,
) -> dict[str, Any]:
    """Transitively discover and retract all downstream artifacts derived from ``source_uri``."""
    src = (source_uri or "").strip()
    if not src:
        return {
            "ok": False,
            "source_uri": "",
            "discovered": [],
            "claims_retracted": 0,
            "memory_items_deleted": 0,
            "spilled_artifacts_deleted": 0,
        }

    ont = ontology or (
        get_ontology_store(default_ontology_db_path(root)) if root is not None else get_ontology_store()
    )
    if not ont.path.is_file():
        return {
            "ok": True,
            "source_uri": src,
            "discovered": [],
            "claims_retracted": 0,
            "memory_items_deleted": 0,
            "spilled_artifacts_deleted": 0,
        }

    closure = ont.downstream_closure(src, max_depth=8)
    discovered_uris = [row["uri"] for row in closure]

    retracted_claims = list(ont.retract_claims_for_source_uri(src, tombstone=tombstone_facts))
    chunk_targets: list[str] = []
    artifact_names: list[str] = []

    if src.startswith("fact:"):
        chunk_targets.append(src[5:])
    elif src.startswith("chunk:"):
        chunk_targets.append(src[6:])

    for uri in discovered_uris:
        retracted_claims.extend(ont.retract_claims_for_source_uri(uri, tombstone=tombstone_facts))
        if uri.startswith("fact:"):
            fid = uri[5:]
            if fid:
                chunk_targets.append(fid)
                retracted_claims.extend(ont.retract_claims_for_chunk(fid, tombstone=tombstone_facts))
        elif uri.startswith("chunk:"):
            cid = uri[6:]
            if cid:
                chunk_targets.append(cid)
                retracted_claims.extend(ont.retract_claims_for_chunk(cid, tombstone=False))
        elif uri.startswith("artifact://"):
            name = uri[len("artifact://") :].strip("/")
            if name and ".." not in name and "/" not in name and "\\" not in name:
                artifact_names.append(name)

    mem_deleted = 0
    if chunk_targets:
        try:
            mstore = memory_store
            if mstore is None:
                from memory import get_memory_store

                mstore = get_memory_store()
            for cid in dict.fromkeys(chunk_targets):
                if mstore is not None and mstore.has(cid):
                    if mstore.delete(cid, tombstone=tombstone_facts and cid.startswith("fact_")):
                        mem_deleted += 1
        except Exception:
            pass

    artifacts_deleted = 0
    if artifact_names:
        from config import data_root

        base = Path(root) if root is not None else Path(data_root())
        art_root = base / "prometheus-artifacts"
        if art_root.is_dir():
            for aname in dict.fromkeys(artifact_names):
                for match in art_root.rglob(aname):
                    if match.is_file():
                        try:
                            match.unlink()
                            artifacts_deleted += 1
                        except OSError:
                            pass

    unique_claims = {c.claim_id for c in retracted_claims}
    return {
        "ok": True,
        "source_uri": src,
        "discovered": closure,
        "discovered_uris": discovered_uris,
        "claims_retracted": len(unique_claims),
        "memory_items_deleted": mem_deleted,
        "spilled_artifacts_deleted": artifacts_deleted,
    }
