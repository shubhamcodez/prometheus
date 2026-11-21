"""S4 I-08 / PR-37 lineage deepen — chat/trace/screenshot + backup shred (Wave72).

Oracles (8):
1. Register lists chat / traces / screenshots / checkpoints / voice
2. Owner-tagged chat JSONL row purged; unscoped row kept
3. Owner-tagged trace + voice rows purged
4. Owner-tagged screenshot (+ meta) removed; other owner kept
5. Owner-tagged checkpoint JSON unlinked
6. Local learning backup physically shredded → complete (no deferred)
7. .external_residual marker → partial + deferred offsite honesty
8. Wave71 restore reconcile still blocks resurrect after shred path

Does **not** claim S4 Go, attested pilot, or unscoped product-wide wipe.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class S4I08LineageDeepenTests(unittest.TestCase):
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

    def test_register_includes_product_stores(self) -> None:
        from runtime.lineage import store_lineage_register

        reg = store_lineage_register(root=self.root)
        self.assertTrue(reg["ok"])
        self.assertIn(reg["wave"], (72, 78))
        self.assertGreaterEqual(int(reg["schema_version"]), 2)
        kinds = {s["kind"] for s in reg["stores"]}
        for kind in (
            "chat_logs",
            "observability_traces",
            "observability_screenshots",
            "checkpoints",
            "voice_logs",
            "learning_backups",
        ):
            self.assertIn(kind, kinds)
        backup = next(s for s in reg["stores"] if s["kind"] == "learning_backups")
        self.assertEqual(backup["deletion"], "physical_shred_on_owner_delete")

    def test_owner_tagged_chat_purged_unscoped_kept(self) -> None:
        from learning.progress import delete_learning_data
        from runtime.lineage import seed_owner_tagged_product_artifacts

        self._enroll_and_score("u_chat")
        paths = seed_owner_tagged_product_artifacts(root=self.root, owner_id="u_chat")
        report = delete_learning_data("u_chat")
        self.assertGreaterEqual(report["deleted"].get("chat_logs_purged", 0), 1)
        rows = [
            json.loads(line)
            for line in paths["chat"].read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].get("content"), "keep me")
        self.assertNotIn("learning_owner_id", rows[0])

    def test_owner_tagged_trace_and_voice_purged(self) -> None:
        from learning.progress import delete_learning_data
        from runtime.lineage import seed_owner_tagged_product_artifacts

        self._enroll_and_score("u_tv")
        paths = seed_owner_tagged_product_artifacts(root=self.root, owner_id="u_tv")
        report = delete_learning_data("u_tv")
        self.assertGreaterEqual(report["deleted"].get("observability_traces_purged", 0), 1)
        self.assertGreaterEqual(report["deleted"].get("voice_logs_purged", 0), 1)
        traces = [
            json.loads(line)
            for line in paths["trace"].read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(traces), 1)
        self.assertEqual(traces[0].get("route"), "chat")
        voice = [
            json.loads(line)
            for line in paths["voice"].read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(voice), 1)
        self.assertEqual(voice[0].get("event"), "keep")

    def test_owner_tagged_screenshot_removed(self) -> None:
        from learning.progress import delete_learning_data
        from runtime.lineage import seed_owner_tagged_product_artifacts

        self._enroll_and_score("u_shot")
        paths = seed_owner_tagged_product_artifacts(root=self.root, owner_id="u_shot")
        report = delete_learning_data("u_shot")
        self.assertGreaterEqual(
            report["deleted"].get("observability_screenshots_purged", 0), 1
        )
        self.assertFalse(paths["screenshot"].exists())
        self.assertFalse(paths["screenshot_meta"].exists())
        other = self.root / "prometheus-observability" / "screenshots" / "shot_other.png"
        self.assertTrue(other.is_file())

    def test_owner_tagged_checkpoint_unlinked(self) -> None:
        from learning.progress import delete_learning_data
        from runtime.lineage import seed_owner_tagged_product_artifacts

        self._enroll_and_score("u_ck")
        paths = seed_owner_tagged_product_artifacts(root=self.root, owner_id="u_ck")
        report = delete_learning_data("u_ck")
        self.assertGreaterEqual(report["deleted"].get("checkpoints_purged", 0), 1)
        self.assertFalse(paths["checkpoint"].exists())

    def test_local_backup_shred_complete(self) -> None:
        from learning.progress import delete_learning_data
        from runtime.lineage import seed_learning_backup_copy

        self._enroll_and_score("u_bak")
        dest = seed_learning_backup_copy(root=self.root)
        self.assertTrue(dest.exists())
        report = delete_learning_data("u_bak")
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["deferred"], [])
        self.assertGreaterEqual(report["deleted"].get("learning_backups_shredded", 0), 1)
        # Snapshot tree should be gone (shredded).
        self.assertFalse(dest.exists())
        bak = self.root / "backups" / "learning"
        leftover = [p for p in bak.rglob("*") if p.is_file()] if bak.exists() else []
        self.assertEqual(leftover, [])

    def test_external_residual_marker_partial(self) -> None:
        from learning.progress import delete_learning_data
        from runtime.lineage import seed_learning_backup_copy

        self._enroll_and_score("u_ext")
        seed_learning_backup_copy(root=self.root)
        marker = self.root / "backups" / "learning" / ".external_residual"
        marker.write_text("offsite tape retention 30d\n", encoding="utf-8")
        report = delete_learning_data("u_ext")
        self.assertEqual(report["status"], "partial")
        self.assertTrue(report["deferred"])
        self.assertEqual(report["deferred"][0]["reason"], "external_or_offsite_residual_marker")
        self.assertTrue(marker.is_file())

    def test_restore_reconcile_still_blocks_after_shred(self) -> None:
        from learning.progress import delete_learning_data
        from learning.store import LearningStore
        from runtime.lineage import reconcile_learning_restore, seed_learning_backup_copy

        self._enroll_and_score("u_restore")
        snap = self.root / "restore_snap" / "learning"
        snap.mkdir(parents=True)
        src = self.root / "learning"
        for name in ("practice.jsonl", "assessments.jsonl", "progress.jsonl", "consent.json"):
            p = src / name
            if p.is_file():
                (snap / name).write_bytes(p.read_bytes())

        seed_learning_backup_copy(root=self.root)
        delete_learning_data("u_restore")

        live = self.root / "learning"
        for name in ("practice.jsonl", "assessments.jsonl", "progress.jsonl", "consent.json"):
            sp = snap / name
            if sp.is_file():
                (live / name).write_bytes(sp.read_bytes())

        result = reconcile_learning_restore(
            learning_root=live,
            lineage_root=self.root,
        )
        self.assertEqual(result["status"], "reconciled")
        post = LearningStore(root=live)
        self.assertEqual(
            len([r for r in post.list_assessments() if r.get("owner_id") == "u_restore"]),
            0,
        )


if __name__ == "__main__":
    unittest.main()
