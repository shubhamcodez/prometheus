"""Baseline check: pre-existing failures are not new regressions."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("PROMETHEUS_PATCH_PIPELINE_V2", "1")


class BaselineVerifyTests(unittest.TestCase):
    def tearDown(self) -> None:
        from coding_v2.orchestrator import _OPEN, bind_task

        bind_task(None)
        for store in list(_OPEN.values()):
            store.close()
        _OPEN.clear()

    def test_a_failure_that_already_existed_is_not_a_new_regression(self) -> None:
        from coding_v2.patches import stage
        from coding_v2.verify import outcome_for_report, verify_candidate

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "check.py").write_bytes(b"print('FAIL: test_old')\nraise SystemExit(1)\n")
            (root / "note.txt").write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            report = verify_candidate(root, staged, ["python", "check.py"])
            self.assertEqual(report.status, "passed", report.notes)
            self.assertIn("baseline", report.checks)
            self.assertIn("preexisting", report.checks)
            self.assertTrue(any("pre-existing: test_old" in note for note in report.notes))
            self.assertFalse(any(note.startswith("new:") for note in report.notes))
            self.assertEqual(outcome_for_report(report), "verified")
            self.assertEqual(report.candidate_digest, staged["new_hash"])
            self.assertEqual((root / "note.txt").read_bytes(), b"alpha\n")

    def test_a_new_failure_rejects_the_candidate_and_leaves_the_file(self) -> None:
        from coding_v2.patches import commit, stage
        from coding_v2.verify import verify_candidate

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "app.py").write_bytes(b"VALUE = 1\n")
            (root / "check.py").write_bytes(
                b"from pathlib import Path\n"
                b"text = Path('app.py').read_text(encoding='utf-8')\n"
                b"if 'VALUE = 1' not in text:\n"
                b"    print('FAIL: test_value')\n"
                b"    raise SystemExit(1)\n"
                b"print('ok')\n"
            )
            staged = stage(root, "app.py", b"VALUE = 2\n", None)
            report = verify_candidate(root, staged, ["python", "check.py"])
            self.assertEqual(report.status, "failed", report.notes)
            self.assertIn("new_regression", report.checks)
            self.assertEqual(report.candidate_digest, staged["new_hash"])
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=report,
            )
            self.assertNotEqual(done.get("status"), "committed")
            self.assertEqual((root / "app.py").read_bytes(), b"VALUE = 1\n")

    def test_no_runnable_command_is_not_verified(self) -> None:
        from coding_v2.commands import ScriptResult
        from coding_v2.orchestrator import CodingTask, TaskStore, bind_task, reset_task
        from coding_v2.patches import stage
        from coding_v2.verify import outcome_for_report, verify_candidate

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "note.txt").write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            store = TaskStore(root / "tasks.sqlite")
            self.addCleanup(store.close)
            created = store.create("edit", str(root))
            created = store.transition(created.id, "CLASSIFIED", attempt_id="classify", expected_seq=created.seq)
            created = store.transition(created.id, "AUTHORIZED", attempt_id="authorize", expected_seq=created.seq)
            token = bind_task(CodingTask(store, created))
            try:
                missing = verify_candidate(root, staged, None)
                self.assertIn(missing.status, {"inconclusive", "blocked"})
                self.assertNotEqual(outcome_for_report(missing), "verified")
                self.assertEqual(store.load(created.id).outcome, "unverified")
                self.assertNotEqual(store.load(created.id).state, "COMPLETED")

                def blocked(request, **kwargs):
                    return ScriptResult(
                        status="blocked",
                        cwd=request.cwd,
                        rel_path=request.rel_path,
                        argv=list(request.argv),
                    )

                with patch("coding_v2.commands.run_script", blocked):
                    stopped = verify_candidate(root, staged, ["python", "check.py"])
                self.assertEqual(stopped.status, "blocked")
                self.assertNotEqual(outcome_for_report(stopped), "verified")
                self.assertEqual(store.load(created.id).outcome, "blocked")
            finally:
                reset_task(token)
            self.assertEqual((root / "note.txt").read_bytes(), b"alpha\n")

    def test_a_mismatched_digest_does_not_authorize_commit(self) -> None:
        from coding_v2.contracts import VerificationReport
        from coding_v2.patches import commit, stage
        from coding_v2.verify import verify_candidate

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "check.py").write_bytes(b"print('ok')\n")
            (root / "note.txt").write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            report = verify_candidate(root, staged, ["python", "check.py"])
            self.assertEqual(report.status, "passed", report.notes)
            self.assertEqual(report.candidate_digest, staged["new_hash"])
            bad = report.model_copy(update={"candidate_digest": "0" * 64})
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=bad,
            )
            forged = VerificationReport(passed=True, status="passed", candidate_digest="ab" * 32, checks=["baseline"])
            other = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=forged,
            )
            self.assertNotEqual(done.get("status"), "committed")
            self.assertNotEqual(other.get("status"), "committed")
            self.assertEqual((root / "note.txt").read_bytes(), b"alpha\n")

    def test_verification_v2_off_skips_the_baseline(self) -> None:
        from coding_v2.contracts import VerificationReport
        from coding_v2.patches import apply_workspace_replace, stage
        from coding_v2.verify import live_verification_report, outcome_for_report, verify_candidate

        previous = os.environ.get("PROMETHEUS_VERIFICATION_V2")
        os.environ["PROMETHEUS_VERIFICATION_V2"] = "0"
        try:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                root = Path(tmp)
                (root / "check.py").write_bytes(b"print('ok')\n")
                (root / "note.txt").write_bytes(b"alpha\n")
                (root / "tests").mkdir()
                (root / "tests" / "test_sample.py").write_bytes(b"def test_one():\n    assert True\n")
                staged = stage(root, "note.txt", b"beta\n", None)

                def boom(*_args, **_kwargs):
                    raise AssertionError("baseline command ran")

                with patch("coding_v2.commands.run_script", boom):
                    skipped = verify_candidate(root, staged, ["python", "check.py"])
                    report = live_verification_report(root, staged, ["python", "check.py"])
                self.assertNotIn("baseline", skipped.checks)
                self.assertNotEqual(outcome_for_report(skipped), "verified")
                self.assertEqual(report.status, "passed", report.notes)
                self.assertIn("path_inside_workspace", report.checks)
                self.assertIn("digest_matches_bytes", report.checks)
                self.assertNotEqual(outcome_for_report(report), "verified")
                forged = VerificationReport(
                    passed=True,
                    status="passed",
                    candidate_digest=str(staged.get("new_hash") or ""),
                    checks=["baseline"],
                )
                self.assertNotEqual(outcome_for_report(forged), "verified")
                removed = stage(root, "tests/test_sample.py", b"def test_one():\n    pass\n", None)
                with patch("coding_v2.commands.run_script", boom):
                    dropped = live_verification_report(root, removed, ["python", "check.py"])
                self.assertEqual(dropped.status, "failed")
                self.assertIn("assertion_removed", dropped.checks)
                denied = apply_workspace_replace(root, "note.txt", "beta\n", mode="ask")
                self.assertNotEqual(denied.get("status"), "committed")
                self.assertEqual((root / "note.txt").read_bytes(), b"alpha\n")
        finally:
            if previous is None:
                os.environ.pop("PROMETHEUS_VERIFICATION_V2", None)
            else:
                os.environ["PROMETHEUS_VERIFICATION_V2"] = previous


if __name__ == "__main__":
    unittest.main()
