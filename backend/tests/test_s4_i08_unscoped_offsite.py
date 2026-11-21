"""S4 I-08 Wave78 — unscoped wipe + offsite shred when marked.

Oracles (8):
1. Register schema v3 / wave 78 lists markers
2. Default delete keeps unscoped rows (no marker)
3. .authorize_unscoped_wipe → unscoped chat/trace/voice purged; marker shredded
4. wipe_unscoped_product_stores refuse without marker
5. .external_residual alone → still partial + deferred
6. .external_residual + .authorize_offsite_shred → complete, markers gone, attested
7. Other-owner tagged screenshot kept under unscoped wipe
8. Wave72 restore reconcile still blocks after authorized offsite path

Does **not** claim S4 Go, attested pilot, or remote-tape proof.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class S4I08UnscopedOffsiteTests(unittest.TestCase):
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

    def test_register_schema_v3_markers(self) -> None:
        from runtime.lineage import store_lineage_register

        reg = store_lineage_register(root=self.root)
        self.assertTrue(reg["ok"])
        self.assertEqual(reg["wave"], 78)
        self.assertEqual(reg["schema_version"], 3)
        markers = reg.get("markers") or {}
        self.assertEqual(markers.get("unscoped_wipe"), ".authorize_unscoped_wipe")
        self.assertEqual(markers.get("offsite_shred"), ".authorize_offsite_shred")
        self.assertEqual(markers.get("external_residual"), ".external_residual")

    def test_default_delete_keeps_unscoped(self) -> None:
        from learning.progress import delete_learning_data
        from runtime.lineage import seed_owner_tagged_product_artifacts

        self._enroll_and_score("u_keep")
        paths = seed_owner_tagged_product_artifacts(root=self.root, owner_id="u_keep")
        report = delete_learning_data("u_keep")
        self.assertEqual(report.get("deleted", {}).get("product_unscoped", 0), 0)
        self.assertFalse((report.get("unscoped_wipe") or {}).get("authorized"))
        rows = [
            json.loads(line)
            for line in paths["chat"].read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].get("content"), "keep me")

    def test_authorize_unscoped_wipe_purges(self) -> None:
        from learning.progress import delete_learning_data
        from runtime.lineage import (
            seed_owner_tagged_product_artifacts,
            seed_unscoped_wipe_authorization,
            unscoped_wipe_marker_path,
        )

        self._enroll_and_score("u_wipe")
        paths = seed_owner_tagged_product_artifacts(root=self.root, owner_id="u_wipe")
        seed_unscoped_wipe_authorization(root=self.root)
        report = delete_learning_data("u_wipe")
        self.assertTrue((report.get("unscoped_wipe") or {}).get("authorized"))
        self.assertGreaterEqual(report.get("deleted", {}).get("product_unscoped", 0), 1)
        chat_rows = [
            json.loads(line)
            for line in paths["chat"].read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(chat_rows, [])
        voice_rows = [
            json.loads(line)
            for line in paths["voice"].read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(voice_rows, [])
        self.assertFalse(unscoped_wipe_marker_path(self.root).exists())

    def test_wipe_unscoped_refuses_without_marker(self) -> None:
        from runtime.lineage import wipe_unscoped_product_stores

        result = wipe_unscoped_product_stores(root=self.root, require_marker=True)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error"), "unscoped_wipe_marker_required")
        self.assertEqual(result.get("purged_total"), 0)

    def test_external_residual_still_deferred(self) -> None:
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
        self.assertFalse(report.get("deleted", {}).get("offsite_shred_attested"))
        self.assertTrue(marker.is_file())

    def test_offsite_shred_when_authorized(self) -> None:
        from learning.progress import delete_learning_data
        from runtime.lineage import (
            seed_learning_backup_copy,
            seed_offsite_shred_authorization,
        )

        self._enroll_and_score("u_off")
        seed_learning_backup_copy(root=self.root)
        external = self.root / "backups" / "learning" / ".external_residual"
        external.write_text("offsite tape\n", encoding="utf-8")
        seed_offsite_shred_authorization(root=self.root)
        report = delete_learning_data("u_off")
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["deferred"], [])
        self.assertTrue(report.get("deleted", {}).get("offsite_shred_attested"))
        self.assertTrue((report.get("backup_shred") or {}).get("offsite_shred_attested"))
        self.assertFalse(external.exists())
        self.assertFalse(
            (self.root / "backups" / "learning" / ".authorize_offsite_shred").exists()
        )

    def test_other_owner_screenshot_kept_under_unscoped(self) -> None:
        from learning.progress import delete_learning_data
        from runtime.lineage import (
            seed_owner_tagged_product_artifacts,
            seed_unscoped_wipe_authorization,
        )

        self._enroll_and_score("u_shot")
        paths = seed_owner_tagged_product_artifacts(root=self.root, owner_id="u_shot")
        # Truly unscoped screenshot (no owner tag).
        shot_dir = self.root / "prometheus-observability" / "screenshots"
        bare = shot_dir / "shot_bare.png"
        bare.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x02" * 8)
        (shot_dir / "shot_bare.meta.json").write_text(
            json.dumps({"kind": "screenshot"}, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        seed_unscoped_wipe_authorization(root=self.root)
        report = delete_learning_data("u_shot")
        self.assertTrue((report.get("unscoped_wipe") or {}).get("authorized"))
        other = shot_dir / "shot_other.png"
        self.assertTrue(other.is_file())
        self.assertFalse(bare.exists())
        self.assertFalse(paths["screenshot"].exists())

    def test_restore_reconcile_after_authorized_offsite(self) -> None:
        from learning.progress import delete_learning_data
        from learning.store import LearningStore
        from runtime.lineage import (
            reconcile_learning_restore,
            seed_learning_backup_copy,
            seed_offsite_shred_authorization,
        )

        self._enroll_and_score("u_restore")
        snap = self.root / "restore_snap" / "learning"
        snap.mkdir(parents=True)
        src = self.root / "learning"
        for name in ("practice.jsonl", "assessments.jsonl", "progress.jsonl", "consent.json"):
            p = src / name
            if p.is_file():
                (snap / name).write_bytes(p.read_bytes())

        seed_learning_backup_copy(root=self.root)
        (self.root / "backups" / "learning" / ".external_residual").write_text(
            "offsite\n", encoding="utf-8"
        )
        seed_offsite_shred_authorization(root=self.root)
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
