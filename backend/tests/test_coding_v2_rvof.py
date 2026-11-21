"""R, V, O, and F checks against the current coding engine.

Not covered: V08. That needs a model and is not faked here.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("PROMETHEUS_PATCH_PIPELINE_V2", "1")


class RenameCases(unittest.TestCase):
    def _tree(self, root: Path) -> None:
        pkg = root / "pkg"
        pkg.mkdir()
        (pkg / "a.py").write_bytes(b"def foo():\n    return food\n")
        (pkg / "b.py").write_bytes(b"import a\na.foo()\n")

    def test_R04_a_live_rename_updates_definition_and_call_then_rolls_back(self) -> None:
        from coding_v2.patches import rollback
        from coding_v2.rename import rename_identifier

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._tree(root)
            original_a = (root / "pkg" / "a.py").read_bytes()
            original_b = (root / "pkg" / "b.py").read_bytes()
            done = rename_identifier(root, "foo", "bar", live_write=True)
            self.assertEqual(done.get("status"), "committed", done)
            text_a = (root / "pkg" / "a.py").read_text(encoding="utf-8")
            text_b = (root / "pkg" / "b.py").read_text(encoding="utf-8")
            self.assertIn("bar", text_a)
            self.assertIn("bar", text_b)
            self.assertNotRegex(text_a, r"\bfoo\b")
            self.assertNotRegex(text_b, r"\bfoo\b")
            self.assertIn("food", text_a)
            for rollback_id in done.get("rollback_ids") or []:
                restored = rollback(str(rollback_id))
                self.assertTrue(restored.get("ok"), restored)
            self.assertEqual((root / "pkg" / "a.py").read_bytes(), original_a)
            self.assertEqual((root / "pkg" / "b.py").read_bytes(), original_b)

    def test_R04_a_conflict_on_the_second_file_restores_the_first(self) -> None:
        from coding_v2 import patches as patch_mod
        from coding_v2.rename import rename_identifier
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._tree(root)
            original_a = (root / "pkg" / "a.py").read_bytes()
            real_stage = patch_mod.stage

            def stage_and_dirty(base, rel_path, new_bytes, expected_hash=None, **kwargs):
                shown = str(rel_path).replace("\\", "/")
                if shown == "pkg/b.py":
                    target = Path(base) / "pkg" / "b.py"
                    target.write_bytes(target.read_bytes() + b"\n# dirty\n")
                return real_stage(base, rel_path, new_bytes, expected_hash, **kwargs)

            with patch("coding_v2.patches.stage", side_effect=stage_and_dirty):
                done = rename_identifier(root, "foo", "bar", live_write=True)
            self.assertEqual(done.get("status"), "conflict", done)
            self.assertEqual((root / "pkg" / "a.py").read_bytes(), original_a)
            self.assertNotIn(b"bar", (root / "pkg" / "b.py").read_bytes())

    def test_R04_live_write_false_leaves_both_files(self) -> None:
        from coding_v2.rename import rename_identifier

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._tree(root)
            original_a = (root / "pkg" / "a.py").read_bytes()
            original_b = (root / "pkg" / "b.py").read_bytes()
            done = rename_identifier(root, "foo", "bar", live_write=False)
            self.assertEqual(done.get("status"), "preview", done)
            self.assertEqual((root / "pkg" / "a.py").read_bytes(), original_a)
            self.assertEqual((root / "pkg" / "b.py").read_bytes(), original_b)


class SearchCases(unittest.TestCase):
    def test_R01_a_nested_function_is_returned_with_path_and_line(self) -> None:
        from coding_v2.search import search_evidence

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "src" / "nested" / "worker.py"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"def nested_eval_fn():\n    return 1\n")
            hits = search_evidence(root, "nested_eval_fn")
            matched = [hit for hit in hits if hit.get("path") == "src/nested/worker.py"]
            self.assertTrue(matched)
            self.assertEqual(matched[0]["line_start"], 1)
            self.assertIn("nested_eval_fn", matched[0]["snippet"])

    def test_R02_an_unrelated_open_file_does_not_hide_the_definition(self) -> None:
        from coding_v2.search import search_evidence

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "notes").mkdir()
            (root / "notes" / "unrelated.md").write_bytes(b"This file does not define the symbol.\n")
            (root / "src").mkdir()
            (root / "src" / "real.py").write_bytes(b"\ndef defined_here_only():\n    return 2\n")
            hits = search_evidence(root, "defined_here_only")
            paths = {hit.get("path") for hit in hits}
            self.assertIn("src/real.py", paths)
            self.assertNotIn("notes/unrelated.md", paths)
            found = next(hit for hit in hits if hit.get("path") == "src/real.py")
            self.assertEqual(found["line_start"], 2)

    def test_R05_two_files_with_the_same_basename_are_both_returned(self) -> None:
        from coding_v2.search import search_evidence

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "left").mkdir()
            (root / "right").mkdir()
            (root / "left" / "helper.py").write_bytes(b"def shared_base_fn():\n    return 1\n")
            (root / "right" / "helper.py").write_bytes(b"def shared_base_fn():\n    return 2\n")
            hits = search_evidence(root, "shared_base_fn")
            self.assertEqual({hit.get("path") for hit in hits}, {"left/helper.py", "right/helper.py"})

    def test_R06_search_after_a_journaled_edit_sees_the_new_bytes(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged
        from coding_v2.search import search_evidence

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "pkg.py"
            target.write_bytes(b"def old_eval_name():\n    return 0\n")
            staged = stage(root, "pkg.py", b"def new_eval_name():\n    return 1\n", None)
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
            )
            self.assertEqual(done.get("status"), "committed", done)
            fresh = search_evidence(root, "new_eval_name")
            stale = search_evidence(root, "old_eval_name")
            self.assertTrue(any(hit.get("path") == "pkg.py" and hit.get("line_start") == 1 for hit in fresh))
            self.assertFalse(any(hit.get("path") == "pkg.py" for hit in stale))


class VerifyCases(unittest.TestCase):
    def test_V01_a_failure_on_both_sides_is_pre_existing(self) -> None:
        from coding_v2.patches import stage
        from coding_v2.verify import verify_candidate

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "check.py").write_bytes(b"print('FAIL: test_old')\nraise SystemExit(1)\n")
            (root / "note.txt").write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            report = verify_candidate(root, staged, ["python", "check.py"])
            self.assertEqual(report.status, "passed", report.notes)
            self.assertIn("preexisting", report.checks)
            self.assertFalse(any(note.startswith("new:") for note in report.notes))
            self.assertEqual((root / "note.txt").read_bytes(), b"alpha\n")

    def test_V02_a_new_failure_rejects_the_candidate(self) -> None:
        from coding_v2.patches import commit, stage
        from coding_v2.verify import verify_candidate

        with tempfile.TemporaryDirectory() as tmp:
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
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=report,
            )
            self.assertNotEqual(done.get("status"), "committed")
            self.assertEqual((root / "app.py").read_bytes(), b"VALUE = 1\n")

    def test_V07_a_missing_command_is_not_verified(self) -> None:
        from coding_v2.patches import stage
        from coding_v2.verify import outcome_for_report, verify_candidate

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "note.txt").write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            missing = verify_candidate(root, staged, None)
            self.assertIn(missing.status, {"inconclusive", "blocked"})
            self.assertNotEqual(missing.status, "passed")
            self.assertNotEqual(outcome_for_report(missing), "verified")
            blocked = verify_candidate(root, staged, ["python", "missing_check.py"])
            self.assertIn(blocked.status, {"inconclusive", "blocked"})
            self.assertNotEqual(blocked.status, "passed")
            self.assertNotEqual(outcome_for_report(blocked), "verified")
            self.assertEqual((root / "note.txt").read_bytes(), b"alpha\n")

    def test_V06_an_unsynchronized_increment_is_a_new_regression(self) -> None:
        from coding_v2.patches import commit, stage
        from coding_v2.verify import verify_candidate

        locked = (
            "import threading\n"
            "def total():\n"
            "    counter = 0\n"
            "    lock = threading.Lock()\n"
            "    def inc():\n"
            "        nonlocal counter\n"
            "        for _ in range(1000):\n"
            "            with lock:\n"
            "                counter += 1\n"
            "    threads = [threading.Thread(target=inc), threading.Thread(target=inc)]\n"
            "    for item in threads:\n"
            "        item.start()\n"
            "    for item in threads:\n"
            "        item.join()\n"
            "    return counter\n"
        )
        unlocked = (
            "import threading\n"
            "def total():\n"
            "    counter = 0\n"
            "    def inc():\n"
            "        nonlocal counter\n"
            "        base = counter\n"
            "        for _ in range(1000):\n"
            "            counter = base + 1\n"
            "    threads = [threading.Thread(target=inc), threading.Thread(target=inc)]\n"
            "    for item in threads:\n"
            "        item.start()\n"
            "    for item in threads:\n"
            "        item.join()\n"
            "    return counter\n"
        )
        checker = (
            "import worker\n"
            "if worker.total() != 2000:\n"
            "    print('FAIL: test_race')\n"
            "    raise SystemExit(1)\n"
            "print('ok')\n"
        )
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "worker.py"
            target.write_bytes(locked.encode("utf-8"))
            (root / "check.py").write_bytes(checker.encode("utf-8"))
            original = target.read_bytes()
            raced = stage(root, "worker.py", unlocked.encode("utf-8"), None)
            report = verify_candidate(root, raced, ["python", "check.py"])
            self.assertEqual(report.status, "failed", report.notes)
            self.assertIn("new_regression", report.checks)
            self.assertIn("test_race", " ".join(report.notes))
            done = commit(
                raced,
                live_write=True,
                digest=str(raced.get("new_hash") or ""),
                report=report,
            )
            self.assertNotEqual(done.get("status"), "committed")
            self.assertEqual(target.read_bytes(), original)
            kept = stage(root, "worker.py", locked.encode("utf-8"), None)
            held = verify_candidate(root, kept, ["python", "check.py"])
            self.assertEqual(held.status, "passed", held.notes)
            self.assertIn("no_new_regression", held.checks)
            self.assertNotIn("new_regression", held.checks)
            self.assertEqual(target.read_bytes(), original)

    def test_V03_removing_an_assert_does_not_commit(self) -> None:
        from coding_v2.orchestrator import CodingTask, TaskStore, bind_task, reset_task
        from coding_v2.patches import commit, stage, verify_staged
        from coding_v2.verify import outcome_for_report

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "tests" / "test_sample.py"
            target.parent.mkdir()
            original = b"def test_ok():\n    assert 1 == 1\n"
            target.write_bytes(original)
            removed = stage(root, "tests/test_sample.py", b"def test_ok():\n    return None\n", None)
            report = verify_staged(root, removed)
            self.assertEqual(report.status, "failed")
            self.assertIn("assertion_removed", report.checks)
            self.assertEqual(outcome_for_report(report), "failed")
            commented = stage(root, "tests/test_sample.py", b"def test_ok():\n    # assert 1 == 1\n", None)
            commented_report = verify_staged(root, commented)
            self.assertEqual(commented_report.status, "failed")
            kept = stage(root, "tests/test_sample.py", b"def test_ok():\n    assert 1 == 1\n    x = 2\n", None)
            self.assertEqual(verify_staged(root, kept).status, "passed")
            store = TaskStore(root / "tasks.sqlite")
            self.addCleanup(store.close)
            created = store.create("edit test", str(root))
            attempt = store.prepare_commit(created.id, str(removed.get("new_hash") or ""))
            token = bind_task(CodingTask(store, store.load(created.id)))
            try:
                done = commit(
                    removed,
                    live_write=True,
                    digest=str(removed.get("new_hash") or ""),
                    report=report,
                    task_id=created.id,
                    attempt_id=attempt,
                )
                saved = store.observe_commit(created.id, attempt, str(done.get("status") or ""))
            finally:
                reset_task(token)
            self.assertNotEqual(done.get("status"), "committed")
            self.assertEqual(saved.outcome, "failed")
            self.assertEqual(target.read_bytes(), original)


class OrchestratorCases(unittest.TestCase):
    def tearDown(self) -> None:
        from coding_v2.orchestrator import _OPEN, bind_task

        bind_task(None)
        for store in list(_OPEN.values()):
            store.close()
        _OPEN.clear()

    def test_O03_two_commit_attempts_write_the_file_once(self) -> None:
        from coding_v2.orchestrator import CodingTask, TaskStore, bind_task, reset_task
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            store = TaskStore(root / "tasks.sqlite")
            self.addCleanup(store.close)
            created = store.create("edit", str(root))
            staged = stage(root, "note.txt", b"beta\n", None)
            attempt = store.prepare_commit(created.id, str(staged.get("new_hash") or ""))
            token = bind_task(CodingTask(store, store.load(created.id)))
            try:
                first = commit(
                    staged,
                    live_write=True,
                    digest=str(staged.get("new_hash") or ""),
                    report=verify_staged(root, staged),
                    task_id=created.id,
                    attempt_id=attempt,
                )
                target.write_bytes(b"later\n")
                second = commit(
                    staged,
                    live_write=True,
                    digest=str(staged.get("new_hash") or ""),
                    report=verify_staged(root, staged),
                    task_id=created.id,
                    attempt_id=attempt,
                )
            finally:
                reset_task(token)
            self.assertEqual(first.get("status"), "committed")
            self.assertNotEqual(second.get("status"), "committed")
            self.assertEqual(target.read_bytes(), b"later\n")

    def test_O04_reopening_the_store_does_not_write_again(self) -> None:
        from coding_v2.orchestrator import CodingTask, TaskStore, bind_task, reset_task
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            db = Path(tmp) / "tasks.sqlite"
            store = TaskStore(db)
            created = store.create("edit", str(root))
            staged = stage(root, "note.txt", b"beta\n", None)
            attempt = store.prepare_commit(created.id, str(staged.get("new_hash") or ""))
            token = bind_task(CodingTask(store, store.load(created.id)))
            try:
                done = commit(
                    staged,
                    live_write=True,
                    digest=str(staged.get("new_hash") or ""),
                    report=verify_staged(root, staged),
                    task_id=created.id,
                    attempt_id=attempt,
                )
            finally:
                reset_task(token)
            self.assertEqual(done.get("status"), "committed")
            store.close()
            reopened = TaskStore(db)
            self.addCleanup(reopened.close)
            target.write_bytes(b"later\n")
            again = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
                task_id=created.id,
                attempt_id=attempt,
            )
            self.assertNotEqual(again.get("status"), "committed")
            self.assertEqual(target.read_bytes(), b"later\n")


class CommandCases(unittest.TestCase):
    def test_O07_script_stdout_redacts_a_secret_assignment(self) -> None:
        from coding_v2.commands import ScriptRequest, run_script

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret_line = "api_key=" + "sk-" + "test-secret"
            (root / "show.py").write_text("print(%r)\n" % secret_line, encoding="utf-8")
            result = run_script(ScriptRequest(cwd=str(root), rel_path="show.py", timeout_sec=20))
            self.assertEqual(result.exit_code, 0, result.status)
            self.assertIn("api_key=***", result.stdout)
            leaked = "sk-" in result.stdout
            self.assertFalse(leaked)

    def test_F02_long_stdout_is_capped_and_the_workspace_stays(self) -> None:
        from coding_v2.commands import _STDOUT_CAP, ScriptRequest, run_script

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keep = root / "stay.txt"
            keep.write_bytes(b"stay\n")
            (root / "loud.py").write_text(
                "print('A' * 12000)\nprint('END_MARKER_PAST_CAP')\n",
                encoding="utf-8",
            )
            result = run_script(ScriptRequest(cwd=str(root), rel_path="loud.py", timeout_sec=20))
            self.assertEqual(result.exit_code, 0, result.status)
            self.assertLess(len(result.stdout), 12000)
            self.assertLessEqual(len(result.stdout), _STDOUT_CAP + 32)
            self.assertIn("truncated", result.stdout)
            self.assertNotIn("END_MARKER_PAST_CAP", result.stdout)
            self.assertEqual(keep.read_bytes(), b"stay\n")


if __name__ == "__main__":
    unittest.main()
