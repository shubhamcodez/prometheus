"""Deterministic stage/commit for one direct edit."""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class PatchServiceTests(unittest.TestCase):
    def tearDown(self) -> None:
        # Journal rows point at temp files this process already deleted.
        from coding_v2 import patches

        patches._JOURNAL.clear()

    def test_direct_edit_write_records_a_hash_and_replaces_bytes(self) -> None:
        from tools.coding_harness import direct_edit

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            original = b"alpha\n"
            target.write_bytes(original)
            edited = direct_edit("change `alpha` to `beta` in note.txt", root, write=True)
            self.assertTrue(edited and edited.get("ok"), edited)
            self.assertTrue(edited.get("wrote"))
            self.assertEqual(target.read_bytes(), b"beta\n")
            self.assertEqual(edited.get("previous_hash"), _sha(original))
            self.assertEqual(edited.get("new_hash"), _sha(b"beta\n"))
            journal = root / ".prometheus" / "patch-journal"
            self.assertTrue(journal.is_dir())
            self.assertTrue(any(journal.glob("*.before")))
            shutil.rmtree(root / ".prometheus")
            self.assertFalse((root / ".prometheus").exists())

    def test_direct_edit_write_false_leaves_the_bytes(self) -> None:
        from tools.coding_harness import direct_edit

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            original = b"alpha\n"
            target.write_bytes(original)
            edited = direct_edit("change `alpha` to `beta` in note.txt", root, write=False)
            self.assertTrue(edited and edited.get("ok"), edited)
            self.assertFalse(edited.get("wrote"))
            self.assertEqual(target.read_bytes(), original)
            self.assertFalse((root / ".prometheus").exists())

    def test_a_dirty_buffer_that_is_not_the_staged_bytes_conflicts(self) -> None:
        from coding_v2.patches import commit, rollback, stage, verify_staged

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            report = verify_staged(root, staged)
            dirty = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=report,
                buffer={"path": "note.txt", "text": "unsaved\n", "dirty": True},
            )
            self.assertEqual(dirty.get("status"), "conflict")
            self.assertEqual(target.read_bytes(), b"alpha\n")
            matched = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=report,
                buffer={"path": "note.txt", "text": "beta\n", "dirty": True},
            )
            self.assertEqual(matched.get("status"), "committed", matched)
            self.assertEqual(target.read_bytes(), b"beta\n")
            restored = rollback(str(matched.get("rollback_id") or ""))
            self.assertTrue(restored.get("ok"), restored)
            self.assertEqual(target.read_bytes(), b"alpha\n")
            shutil.rmtree(root / ".prometheus", ignore_errors=True)

    def test_commit_after_the_file_changes_is_a_conflict(self) -> None:
        from coding_v2.patches import commit, stage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            self.assertEqual(staged.get("status"), "staged")
            target.write_bytes(b"changed\n")
            from coding_v2.patches import verify_staged

            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
            )
            self.assertEqual(done.get("status"), "conflict")
            self.assertEqual(done.get("commit_result", {}).get("status"), "conflict")
            self.assertEqual(done.get("commit_result", {}).get("changed_files"), [])
            self.assertEqual(target.read_bytes(), b"changed\n")
            self.assertFalse(list((root / ".prometheus").glob("**/*")) if (root / ".prometheus").exists() else [])

    def test_a_commit_returns_a_proposal_and_commit_result(self) -> None:
        from coding_v2.patches import apply_workspace_replace, commit, stage, verify_staged

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
            )
            self.assertEqual(done.get("status"), "committed", done)
            edit = (done.get("proposal") or {}).get("edits") or []
            self.assertEqual(len(edit), 1)
            self.assertEqual(edit[0]["op"], "update")
            self.assertEqual(edit[0]["read_hash"], _sha(b"alpha\n"))
            self.assertEqual(edit[0]["write_hash"], _sha(target.read_bytes()))
            self.assertEqual((done.get("proposal") or {}).get("snapshot_id"), staged.get("snapshot_id"))
            result = done.get("commit_result") or {}
            self.assertEqual(result.get("status"), "committed")
            self.assertEqual(result.get("changed_files"), ["note.txt"])
            self.assertEqual(result.get("rollback_id"), done.get("rollback_id"))
            fresh = root / "ask.txt"
            fresh.write_bytes(b"alpha\n")
            denied = apply_workspace_replace(root, "ask.txt", "beta\n", mode="ask")
            self.assertNotEqual(denied.get("status"), "committed")
            self.assertNotEqual((denied.get("commit_result") or {}).get("status"), "committed")
            self.assertEqual((denied.get("commit_result") or {}).get("changed_files") or [], [])
            self.assertEqual(fresh.read_bytes(), b"alpha\n")

    def test_draft_live_write_waits_for_an_explicit_apply(self) -> None:
        from unittest.mock import patch

        from coding_v2.patches import apply_workspace_replace
        from coding_v2.rename import rename_identifier
        from tools.coding_harness import direct_edit

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            note = root / "note.txt"
            note.write_bytes(b"alpha\n")
            pkg = root / "pkg"
            pkg.mkdir()
            source = pkg / "a.py"
            source.write_bytes(b"def foo():\n    return 1\n")
            before_note = note.read_bytes()
            before_source = source.read_bytes()
            with patch("agents.execution_policy.get_run_mode", return_value="draft"):
                edited = direct_edit("change `alpha` to `beta` in note.txt", root, write=True)
                renamed = rename_identifier(root, "foo", "bar", live_write=True)
            self.assertEqual(note.read_bytes(), before_note)
            self.assertEqual(source.read_bytes(), before_source)
            self.assertFalse(edited and edited.get("wrote"))
            self.assertNotEqual(renamed.get("status"), "committed")
            applied = apply_workspace_replace(root, "note.txt", "beta\n", mode="draft")
            self.assertEqual(applied.get("status"), "committed", applied)
            self.assertEqual(note.read_bytes(), b"beta\n")
            for mode in ("ask", "plan"):
                blocked = apply_workspace_replace(root, "note.txt", "gamma\n", mode=mode)
                self.assertNotEqual(blocked.get("status"), "committed", mode)
                self.assertEqual(note.read_bytes(), b"beta\n", mode)

    def test_rollback_restores_the_pre_commit_bytes_once(self) -> None:
        from coding_v2.patches import commit, rollback, stage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            from coding_v2.patches import verify_staged

            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
            )
            self.assertEqual(done.get("status"), "committed", done)
            self.assertEqual(target.read_bytes(), b"beta\n")
            restored = rollback(str(done.get("rollback_id") or ""))
            self.assertTrue(restored.get("ok"), restored)
            self.assertEqual(target.read_bytes(), b"alpha\n")
            target.write_bytes(b"later\n")
            again = rollback(str(done.get("rollback_id") or ""))
            self.assertTrue(again.get("ok"), again)
            self.assertEqual(again.get("status"), "noop")
            self.assertEqual(target.read_bytes(), b"later\n")
            shutil.rmtree(root / ".prometheus")

    def test_a_path_that_escapes_the_root_is_rejected(self) -> None:
        from coding_v2.patches import stage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            outside = Path(tmp) / "outside.txt"
            escaped = stage(root, "../outside.txt", b"nope\n", None)
            self.assertEqual(escaped.get("status"), "rejected")
            absolute = stage(root, str(outside), b"nope\n", None)
            self.assertEqual(absolute.get("status"), "rejected")
            self.assertFalse(outside.exists())
            self.assertFalse((root / ".prometheus").exists())

    def test_name_error_repair_commits_and_rollback_restores(self) -> None:
        from coding_v2 import patches
        from tools.coding_harness import _repair_name_error

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "train_check.py"
            original = b"value = 1\n\nprint(valu())\n"
            target.write_bytes(original)
            stderr = (
                f'File "{target.resolve()}", line 3, in <module>\n'
                "NameError: name 'valu' is not defined\n"
            )
            note = _repair_name_error(root, stderr)
            self.assertIn("Replaced", note)
            self.assertIn("print(value())", target.read_text(encoding="utf-8"))
            self.assertNotEqual(target.read_bytes(), original)
            self.assertTrue((root / ".prometheus" / "patch-journal").is_dir())
            rollback_id = next(iter(patches._JOURNAL))
            restored = patches.rollback(rollback_id)
            self.assertTrue(restored.get("ok"), restored)
            self.assertEqual(target.read_bytes(), original)
            shutil.rmtree(root / ".prometheus")

    def test_apply_commits_two_files_and_rolls_back_when_the_second_conflicts(self) -> None:
        from coding_v2.patches import apply_files
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "a.txt"
            second = root / "b.txt"
            first.write_bytes(b"a\n")
            second.write_bytes(b"b\n")
            ws = OverlayWorkspace(str(root))
            ws.write("a.txt", "A\n")
            ws.write("b.txt", "B\n")
            written = ws.apply_to_root()
            self.assertCountEqual(written, ["a.txt", "b.txt"])
            self.assertEqual(ws.last_apply.get("status"), "committed")
            self.assertEqual(first.read_bytes(), b"A\n" if os.linesep == "\n" else b"A\r\n")
            self.assertEqual(second.read_bytes(), b"B\n" if os.linesep == "\n" else b"B\r\n")
            first.write_bytes(b"a\n")
            second.write_bytes(b"b\n")
            conflict = apply_files(
                root,
                [
                    {"path": "a.txt", "new_bytes": b"A\n", "expected_hash": _sha(b"a\n")},
                    {"path": "b.txt", "new_bytes": b"B\n", "expected_hash": "0" * 64},
                ],
                live_write=True,
            )
            self.assertEqual(conflict.get("status"), "conflict")
            self.assertEqual(conflict.get("path"), "b.txt")
            self.assertEqual(first.read_bytes(), b"a\n")
            self.assertEqual(second.read_bytes(), b"b\n")
            shutil.rmtree(root / ".prometheus", ignore_errors=True)

    def test_commit_with_a_stale_digest_does_not_write(self) -> None:
        from coding_v2.patches import commit, rollback, stage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            self.assertEqual(staged.get("status"), "staged")
            stale = commit(staged, live_write=True, digest="0" * 64)
            self.assertEqual(stale.get("status"), "rejected")
            self.assertEqual(target.read_bytes(), b"alpha\n")
            from coding_v2.patches import verify_staged

            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
            )
            self.assertEqual(done.get("status"), "committed", done)
            self.assertEqual(target.read_bytes(), b"beta\n")
            restored = rollback(str(done.get("rollback_id") or ""))
            self.assertTrue(restored.get("ok"), restored)
            self.assertEqual(target.read_bytes(), b"alpha\n")
            shutil.rmtree(root / ".prometheus", ignore_errors=True)

    def test_a_report_for_a_different_digest_does_not_commit(self) -> None:
        from coding_v2.contracts import VerificationReport
        from coding_v2.patches import commit, rollback, stage, verify_staged

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            report = verify_staged(root, staged)
            other = VerificationReport(
                passed=True,
                status="passed",
                candidate_digest="0" * 64,
                checks=["digest_matches_bytes"],
            )
            refused = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=other,
            )
            self.assertEqual(refused.get("status"), "rejected")
            self.assertEqual(target.read_bytes(), b"alpha\n")
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=report,
            )
            self.assertEqual(done.get("status"), "committed", done)
            self.assertEqual(target.read_bytes(), b"beta\n")
            restored = rollback(str(done.get("rollback_id") or ""))
            self.assertTrue(restored.get("ok"), restored)
            self.assertEqual(target.read_bytes(), b"alpha\n")
            shutil.rmtree(root / ".prometheus", ignore_errors=True)

    def test_a_new_file_is_journaled_and_rollback_removes_it(self) -> None:
        from coding_v2.patches import apply_files, apply_workspace_replace, rollback, stage, verify_staged, commit
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root.parent / "outside.txt"
            blocked = apply_workspace_replace(root, "../outside.txt", "nope\n", mode="agent")
            self.assertFalse(blocked.get("ok"), blocked)
            self.assertFalse(outside.exists())
            for mode in ("ask", "plan", "architect"):
                refused = apply_workspace_replace(root, "fresh.txt", "hello\n", mode=mode)
                self.assertFalse(refused.get("ok"), refused)
                self.assertFalse((root / "fresh.txt").exists(), mode)
            applied = apply_workspace_replace(root, "fresh.txt", "hello\n", mode="agent")
            self.assertEqual(applied.get("status"), "committed", applied)
            self.assertTrue((root / "fresh.txt").is_file())
            restored = rollback(str(applied.get("rollback_id") or ""))
            self.assertTrue(restored.get("ok"), restored)
            self.assertFalse((root / "fresh.txt").exists())
            staged = stage(root, "other.txt", b"new\n", None, allow_create=True)
            bad = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged).model_copy(update={"candidate_digest": "0" * 64}),
            )
            self.assertEqual(bad.get("status"), "rejected")
            self.assertFalse((root / "other.txt").exists())
            ws = OverlayWorkspace(root)
            ws.write("copied.txt", "from-overlay\n")
            written = ws.apply_to_root()
            self.assertIn("copied.txt", written)
            self.assertTrue((root / "copied.txt").is_file())
            from coding_v2 import patches

            ids = [
                item.get("rollback_id")
                for item in patches._JOURNAL.values()
                if item.get("path") == "copied.txt" and not item.get("rolled_back")
            ]
            self.assertTrue(ids)
            gone = rollback(str(ids[-1]))
            self.assertTrue(gone.get("ok"), gone)
            self.assertFalse((root / "copied.txt").exists())
            shutil.rmtree(root / ".prometheus", ignore_errors=True)

    def test_apply_writes_through_the_journal_and_ask_does_not(self) -> None:
        from coding_v2.patches import apply_workspace_replace, rollback

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            original = b"alpha\n"
            target.write_bytes(original)
            for mode in ("ask", "plan", "architect"):
                blocked = apply_workspace_replace(root, "note.txt", "beta\n", mode=mode)
                self.assertFalse(blocked.get("ok"), blocked)
                self.assertEqual(target.read_bytes(), original, mode)
            applied = apply_workspace_replace(root, "note.txt", "beta\n", mode="agent")
            self.assertEqual(applied.get("status"), "committed", applied)
            self.assertNotEqual(target.read_bytes(), original)
            self.assertTrue((root / ".prometheus" / "patch-journal").is_dir())
            restored = rollback(str(applied.get("rollback_id") or ""))
            self.assertTrue(restored.get("ok"), restored)
            self.assertEqual(target.read_bytes(), original)
            shutil.rmtree(root / ".prometheus", ignore_errors=True)

    def test_a_symlink_that_leaves_the_root_is_rejected(self) -> None:
        from coding_v2.patches import stage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            outside = Path(tmp) / "outside.txt"
            outside.write_bytes(b"keep\n")
            link = root / "alias.txt"
            try:
                link.symlink_to(outside)
            except OSError:
                self.skipTest("symlinks are not available")
            staged = stage(root, "alias.txt", b"pwned\n", None)
            self.assertEqual(staged.get("status"), "rejected")
            self.assertEqual(outside.read_bytes(), b"keep\n")

    def test_an_absolute_path_inside_the_project_uses_the_journal(self) -> None:
        from coding_v2.patches import apply_workspace_replace, linked_write_rel

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            outside = Path(tmp) / "outside.txt"
            outside.write_bytes(b"keep\n")
            rel = linked_write_rel(root, str(target.resolve()))
            self.assertEqual(rel, "note.txt")
            self.assertEqual(linked_write_rel(root, str(outside.resolve())), "")
            applied = apply_workspace_replace(root, rel, "beta\n", mode="agent")
            self.assertEqual(applied.get("status"), "committed", applied)
            self.assertEqual(target.read_bytes(), b"beta\n")
            self.assertEqual(outside.read_bytes(), b"keep\n")

    def test_a_matching_snapshot_id_commits_and_rolls_back(self) -> None:
        from coding_v2.patches import commit, get_workspace_snapshot, rollback, stage, verify_staged

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            report = verify_staged(root, staged)
            self.assertEqual(report.snapshot_id, staged.get("snapshot_id"))
            snap = get_workspace_snapshot(report.snapshot_id)
            self.assertIsNotNone(snap)
            self.assertEqual(snap["id"], report.snapshot_id)
            self.assertEqual(snap["root"], str(root))
            self.assertEqual(snap["files"]["note.txt"], _sha(b"alpha\n"))
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=report,
            )
            self.assertEqual(done.get("status"), "committed", done)
            self.assertEqual(target.read_bytes(), b"beta\n")
            restored = rollback(str(done.get("rollback_id") or ""))
            self.assertTrue(restored.get("ok"), restored)
            self.assertEqual(target.read_bytes(), b"alpha\n")

    def test_a_different_snapshot_id_does_not_write(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            report = verify_staged(root, staged).model_copy(update={"snapshot_id": "f" * 32})
            self.assertEqual(report.candidate_digest, staged.get("new_hash"))
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=report,
            )
            self.assertNotEqual(done.get("status"), "committed")
            self.assertEqual(target.read_bytes(), b"alpha\n")

    def test_a_snapshot_buffer_hash_that_does_not_match_is_a_conflict(self) -> None:
        from coding_v2.patches import commit, get_workspace_snapshot, stage, verify_staged

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(
                root,
                "note.txt",
                b"beta\n",
                None,
                buffer={"path": "note.txt", "text": "unsaved\n", "dirty": True},
            )
            snap = get_workspace_snapshot(str(staged.get("snapshot_id") or ""))
            self.assertEqual(snap["buffers"]["note.txt"], _sha("unsaved\n".encode("utf-8")))
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
            )
            self.assertEqual(done.get("status"), "conflict")
            self.assertEqual(target.read_bytes(), b"alpha\n")

    def test_patch_pipeline_default_commits(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged

        previous = os.environ.pop("PROMETHEUS_PATCH_PIPELINE_V2", None)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root / "note.txt"
                target.write_bytes(b"alpha\n")
                staged = stage(root, "note.txt", b"beta\n", None)
                done = commit(
                    staged,
                    live_write=True,
                    digest=str(staged.get("new_hash") or ""),
                    report=verify_staged(root, staged),
                )
                self.assertEqual(done.get("status"), "committed", done)
                self.assertEqual(target.read_bytes(), b"beta\n")
        finally:
            if previous is not None:
                os.environ["PROMETHEUS_PATCH_PIPELINE_V2"] = previous

    def test_patch_pipeline_off_refuses_the_write(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged

        previous = os.environ.get("PROMETHEUS_PATCH_PIPELINE_V2")
        os.environ["PROMETHEUS_PATCH_PIPELINE_V2"] = "0"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root / "note.txt"
                target.write_bytes(b"alpha\n")
                staged = stage(root, "note.txt", b"beta\n", None)
                done = commit(
                    staged,
                    live_write=True,
                    digest=str(staged.get("new_hash") or ""),
                    report=verify_staged(root, staged),
                )
                self.assertEqual(done.get("status"), "failed")
                self.assertEqual(target.read_bytes(), b"alpha\n")
        finally:
            if previous is None:
                os.environ.pop("PROMETHEUS_PATCH_PIPELINE_V2", None)
            else:
                os.environ["PROMETHEUS_PATCH_PIPELINE_V2"] = previous


if __name__ == "__main__":
    unittest.main()
