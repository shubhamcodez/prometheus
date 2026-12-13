"""Unit tests for Core Ontology Schema & SQLite WAL Store (Phase 0)."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ontology.schema import EntityKind, ProvRelation, TrustTier, WorkspaceEdge
from ontology.store import (
    OntologyStore,
    default_ontology_db_path,
    get_ontology_store,
    reset_ontology_for_tests,
)


class OntologyCoreStoreTests(unittest.TestCase):
    def tearDown(self) -> None:
        reset_ontology_for_tests()

    def test_empty_reads_do_not_create_db_file_or_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("config.data_root", return_value=root):
                store = get_ontology_store()
                self.assertEqual(store.list_entities(), [])
                self.assertEqual(store.list_claims(), [])
                self.assertEqual(store.downstream_closure("chat:c1"), [])
                self.assertFalse((root / "ontology").exists())

    def test_entity_alias_resolution_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "ontology" / "ontology.sqlite"
            store = OntologyStore(db)
            created = store.upsert_entity(
                EntityKind.PROJECT,
                "Atlas",
                aliases=("Project Atlas", "atlas-core"),
                attributes={"tier": "critical"},
            )
            self.assertEqual(created.entity_id, "project:atlas")
            self.assertIsNotNone(store.resolve_entity("Project Atlas"))
            self.assertEqual(store.resolve_entity("atlas-core").entity_id, "project:atlas")

            # Reload in fresh OntologyStore instance to prove WAL durability.
            reloaded = OntologyStore(db)
            resolved = reloaded.resolve_entity("PROJECT ATLAS", kind=EntityKind.PROJECT)
            self.assertIsNotNone(resolved)
            self.assertEqual(resolved.entity_id, "project:atlas")
            self.assertEqual(resolved.attributes.get("tier"), "critical")

    def test_partial_unique_index_enforces_single_active_functional_claim(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "ontology" / "ontology.sqlite"
            store = OntologyStore(db)
            store.upsert_entity(EntityKind.SERVICE, "auth-gateway")

            c1, sup1 = store.assert_claim(
                subject_id="service:auth-gateway",
                predicate="port",
                object_value="8080",
                is_functional=True,
                now=100.0,
            )
            self.assertIsNotNone(c1)
            self.assertEqual(sup1, [])

            c2, sup2 = store.assert_claim(
                subject_id="service:auth-gateway",
                predicate="port",
                object_value="9095",
                is_functional=True,
                now=200.0,
            )
            self.assertIsNotNone(c2)
            self.assertEqual(len(sup2), 1)
            self.assertEqual(sup2[0].claim_id, c1.claim_id)
            self.assertEqual(sup2[0].superseded_by, c2.claim_id)

            active = store.list_claims(subject_id="service:auth-gateway", predicate="port", active_only=True)
            self.assertEqual([c.object_value for c in active], ["9095"])

            # Bi-temporal time-travel query at t=150 returns 8080; at t=250 returns 9095.
            at_150 = store.list_claims(subject_id="service:auth-gateway", predicate="port", as_of=150.0)
            at_250 = store.list_claims(subject_id="service:auth-gateway", predicate="port", as_of=250.0)
            self.assertEqual([c.object_value for c in at_150], ["8080"])
            self.assertEqual([c.object_value for c in at_250], ["9095"])

            # Direct raw SQLite insert violating active functional uniqueness MUST fail via partial unique index.
            conn = sqlite3.connect(str(db))
            try:
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO ontology_claims("
                        "claim_id, subject_id, predicate, object_value, object_norm, "
                        "object_entity_id, scope, is_functional, polarity, conflict_group, "
                        "valid_from, valid_until, asserted_at, retracted_at, superseded_by, "
                        "trust_tier, confidence, source_uri, source_chunk_id"
                        ") VALUES ('dup', 'service:auth-gateway', 'port', '7777', '7777', '', 'global', 1, 1, '', 300.0, NULL, 300.0, NULL, NULL, 'user_explicit', 0.9, '', '')"
                    )
            finally:
                conn.close()

    def test_tombstone_blocks_reassertion_across_restart(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "ontology" / "ontology.sqlite"
            store = OntologyStore(db)
            store.upsert_entity(EntityKind.OWNER, "Self", entity_id="owner:self")
            c1, _ = store.assert_claim(
                subject_id="owner:self",
                predicate="prefers",
                object_value="earl grey tea",
                is_functional=False,
                trust_tier=TrustTier.USER_EXPLICIT,
            )
            self.assertTrue(store.retract_claim(c1.claim_id, tombstone=True))
            self.assertEqual(store.list_claims(subject_id="owner:self", active_only=True), [])

            restarted = OntologyStore(db)
            blocked, _ = restarted.assert_claim(
                subject_id="owner:self",
                predicate="prefers",
                object_value="Earl Grey Tea",
                is_functional=False,
            )
            self.assertIsNone(blocked)

    def test_recursive_provenance_cycle_guard_and_workspace_edges(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = default_ontology_db_path(Path(td))
            store = OntologyStore(db)
            store.record_provenance("dream:d1", ProvRelation.WAS_DERIVED_FROM, "chat:c1")
            store.record_provenance("fact:f1", ProvRelation.WAS_DERIVED_FROM, "dream:d1")
            # Deliberate cycle edge to verify termination.
            store.record_provenance("chat:c1", ProvRelation.WAS_DERIVED_FROM, "fact:f1")

            down = store.downstream_closure("chat:c1", max_depth=6)
            uris = [r["uri"] for r in down]
            self.assertIn("dream:d1", uris)
            self.assertIn("fact:f1", uris)

            up = store.upstream_closure("fact:f1", max_depth=6)
            self.assertIn("dream:d1", [r["uri"] for r in up])

            ws_edge = WorkspaceEdge(
                edge_id="e1",
                workspace_root=str(td),
                src_id="test:tests/test_a.py",
                relation="covers",
                dst_id="file:a.py",
                line=1,
            )
            self.assertEqual(store.replace_workspace_edges(str(td), [ws_edge]), 1)
            queried = store.query_workspace_edges(str(td), dst_id="file:a.py")
            self.assertEqual(len(queried), 1)
            self.assertEqual(queried[0].src_id, "test:tests/test_a.py")


if __name__ == "__main__":
    unittest.main()
