"""S4 I-08 / PR-37 cross-store lineage foundations (Wave71).

Oracles (8):
1. Store lineage register lists learning + memory + backup kinds
2. Verified deletion cascade reports complete + owner tombstone
3. Export includes scores, evidence metadata, consents
4. Learning-tagged memory row purged on owner delete
5. Backup copy is physically shredded → complete (Wave72; was deferred in Wave71)
6. Restore reconcile strips tombstoned owner from restored JSONL
7. UI surface export + lineage snapshot wire
8. Existing learning cascade still clears progress / enrollment

Does **not** claim S4 Go, attested pilot, or unscoped product-wide wipe.
Wave72 updated oracle 5: local backups/learning shred → complete.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class S4I08LineageFoundationsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._patcher = patch("config.data_root", return_value=self.root)
        self._patcher.start()

    def tearDown(self) -> None:
        self._patcher.stop()
        self._tmp.cleanup()

    def _enroll_and_score(self, owner: str = "u1") -> None:
        from learning.assess import AssessmentService
        from learning.consent import enroll
        from learning.practice import PracticeService

        enroll(owner_id=owner, scope_id="repo/a")
        PracticeService().create_item(
            owner_id=owner,
            scope_id="repo/a",
            skill_id="sql_joins",
            prompt="p",
            oracle="o",
            baseline_fails=True,
            reference_passes=True,
        )
        AssessmentService().score(
            owner_id=owner,
            scope_id="repo/a",
            skill_id="sql_joins",
            item_version="v1",
            oracle="o",
            passed=True,
            authorship="user",
            independence="verified_within_platform",
            held_out_family="assess:sql:v1",
        )

    def test_store_lineage_register(self) -> None:
        from runtime.lineage import store_lineage_register

        reg = store_lineage_register(root=self.root)
        self.assertTrue(reg["ok"])
        self.assertEqual(reg["invariant"], "I-08")
        kinds = {s["kind"] for s in reg["stores"]}
        self.assertIn("learning_practice", kinds)
        self.assertIn("learning_assessments", kinds)
        self.assertIn("memory_items", kinds)
        self.assertIn("learning_backups", kinds)
        self.assertIn("lineage_owner_tombstones", kinds)

    def test_verified_deletion_complete_and_tombstone(self) -> None:
        from learning.consent import is_enrolled
        from learning.progress import delete_learning_data, private_progress
        from runtime.lineage import is_owner_tombstoned, list_owner_tombstones

        self._enroll_and_score("u1")
        report = delete_learning_data("u1")
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["deferred"], [])
        self.assertGreaterEqual(report["deleted"]["assessments"], 1)
        self.assertGreaterEqual(report["consents_revoked"], 1)
        self.assertTrue(is_owner_tombstoned("u1", root=self.root))
        tombs = list_owner_tombstones(owner_id="u1", root=self.root)
        self.assertEqual(len(tombs), 1)
        self.assertIn("learning_practice", tombs[0]["stores_touched"])
        self.assertFalse(is_enrolled("u1", "repo/a"))
        self.assertEqual(private_progress("u1")["mastery_samples"], 0)

    def test_export_includes_evidence_and_consent(self) -> None:
        from runtime.lineage import export_owner_learning

        self._enroll_and_score("u_export")
        pack = export_owner_learning("u_export", root=self.root)
        self.assertTrue(pack["ok"])
        self.assertGreaterEqual(len(pack["assessments"]), 1)
        self.assertGreaterEqual(len(pack["practice"]), 1)
        self.assertGreaterEqual(len(pack["consents"]), 1)
        self.assertIn("scores", pack["includes"])
        self.assertIn("consent", pack["includes"])
        self.assertFalse(pack["claims_allowed"])
        assess = pack["assessments"][0]
        self.assertIn("grader_hash", assess or {"grader_hash": "x"})
        # Assessment rows carry rubric / independence provenance.
        self.assertTrue(
            "independence" in assess or "authorship" in assess or "grader_hash" in assess
        )

    def test_learning_tagged_memory_purged(self) -> None:
        from learning.progress import delete_learning_data
        from memory.schemas import Chunk
        from memory.store import MemoryStore

        self._enroll_and_score("u_mem")
        store = MemoryStore()
        store.load()
        store.add(
            Chunk(
                chunk_id="learn_row_1",
                content="derived learning note",
                source_type="learning",
                source_id="practice:1",
                metadata={"learning_owner_id": "u_mem", "owner_id": "u_mem"},
            ),
            [],
        )
        store.persist()
        report = delete_learning_data("u_mem")
        self.assertGreaterEqual(report["deleted"].get("memory_learning_tagged", 0), 1)
        again = MemoryStore()
        again.load()
        ids = {getattr(c, "chunk_id", "") for c in getattr(again, "_plain", [])}
        ids |= {getattr(c, "chunk_id", "") for c in getattr(again, "_chunks", [])}
        self.assertNotIn("learn_row_1", ids)

    def test_backup_shredded_complete(self) -> None:
        """Wave72: local backups/learning are shredded (no silent destroy claim)."""
        from learning.progress import delete_learning_data
        from runtime.lineage import seed_learning_backup_copy

        self._enroll_and_score("u_bak")
        dest = seed_learning_backup_copy(root=self.root)
        report = delete_learning_data("u_bak")
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["deferred"], [])
        self.assertGreaterEqual(report["deleted"].get("learning_backups_shredded", 0), 1)
        self.assertFalse(dest.exists())

    def test_restore_reconcile_blocks_resurrect(self) -> None:
        from learning.progress import delete_learning_data
        from learning.store import LearningStore
        from runtime.lineage import reconcile_learning_restore

        self._enroll_and_score("u_restore")
        # Snapshot learning files before delete (simulates a backup copy).
        snap = self.root / "restore_snap" / "learning"
        snap.mkdir(parents=True)
        src = self.root / "learning"
        for name in ("practice.jsonl", "assessments.jsonl", "progress.jsonl", "consent.json"):
            p = src / name
            if p.is_file():
                (snap / name).write_bytes(p.read_bytes())

        delete_learning_data("u_restore")
        # Pretend restore overwrote live learning from the snapshot.
        live = self.root / "learning"
        for name in ("practice.jsonl", "assessments.jsonl", "progress.jsonl", "consent.json"):
            sp = snap / name
            if sp.is_file():
                (live / name).write_bytes(sp.read_bytes())

        # Without reconcile, rows would be back.
        pre = LearningStore(root=live)
        self.assertGreaterEqual(len([r for r in pre.list_assessments() if r.get("owner_id") == "u_restore"]), 1)

        result = reconcile_learning_restore(
            learning_root=live,
            lineage_root=self.root,
        )
        self.assertEqual(result["status"], "reconciled")
        self.assertGreaterEqual(result["removed"]["assessments"], 1)
        post = LearningStore(root=live)
        self.assertEqual(
            len([r for r in post.list_assessments() if r.get("owner_id") == "u_restore"]),
            0,
        )
        # Consent must not be active after reconcile.
        consent_path = live / "consent.json"
        raw = json.loads(consent_path.read_text(encoding="utf-8"))
        for row in raw.get("consents") or []:
            if row.get("owner_id") == "u_restore":
                self.assertTrue(row.get("revoked_at"))

    def test_ui_surface_export_and_lineage(self) -> None:
        from learning.ui_surface import export_owner_learning_pack, lineage_register_snapshot

        self._enroll_and_score("u_ui")
        pack = export_owner_learning_pack(owner_id="u_ui")
        self.assertTrue(pack["ok"])
        self.assertEqual(pack["owner_id"], "u_ui")
        reg = lineage_register_snapshot()
        self.assertTrue(reg["ok"])
        self.assertEqual(reg["package"], "PR-37")

    def test_regression_learning_cascade_clears_card(self) -> None:
        from learning.consent import is_enrolled
        from learning.progress import delete_learning_data, private_progress

        self._enroll_and_score("u_reg")
        report = delete_learning_data("u_reg")
        self.assertIn(report["status"], ("complete", "partial"))
        self.assertFalse(is_enrolled("u_reg", "repo/a"))
        self.assertEqual(private_progress("u_reg")["mastery_samples"], 0)


if __name__ == "__main__":
    unittest.main()
