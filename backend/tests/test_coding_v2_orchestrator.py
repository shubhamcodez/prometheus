"""Durable coding-task state machine."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("PROMETHEUS_PATCH_PIPELINE_V2", "1")


class OrchestratorTests(unittest.TestCase):
    def tearDown(self) -> None:
        from coding_v2.orchestrator import _BY_CHAT, _OPEN

        for store in list(_OPEN.values()):
            store.close()
        _OPEN.clear()
        _BY_CHAT.clear()

    def test_illegal_transition_does_not_change_state(self) -> None:
        from coding_v2.orchestrator import TaskStore, TransitionError

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = TaskStore(Path(tmp) / "tasks.sqlite")
            task = store.create("edit note", tmp)
            self.assertEqual(task.state, "CREATED")
            with self.assertRaises(TransitionError):
                store.transition(task.id, "COMMITTING", attempt_id="nope", expected_seq=task.seq)
            self.assertEqual(store.load(task.id).state, "CREATED")
            self.assertEqual(store.load(task.id).seq, task.seq)
            moved = store.transition(task.id, "CLASSIFIED", attempt_id="classify", expected_seq=task.seq)
            again = store.transition(task.id, "STAGING", attempt_id="classify", expected_seq=0)
            self.assertEqual(again.state, moved.state)
            self.assertEqual(again.seq, moved.seq)
            with self.assertRaises(TransitionError):
                store.transition(task.id, "AUTHORIZED", attempt_id="late", expected_seq=0)
            self.assertEqual(store.load(task.id).seq, moved.seq)

    def test_restart_loads_the_last_state_and_does_not_write_again(self) -> None:
        from coding_v2.orchestrator import CodingTask, TaskStore, bind_task, reset_task
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            db = Path(tmp) / "tasks.sqlite"
            store = TaskStore(db)
            self.addCleanup(store.close)
            created = store.create("edit", str(root))
            staged = stage(root, "note.txt", b"beta\n", None)
            attempt = store.prepare_commit(created.id, str(staged.get("new_hash") or ""))
            task = CodingTask(store, store.load(created.id))
            token = bind_task(task)
            try:
                done = commit(
                    staged,
                    live_write=True,
                    digest=str(staged.get("new_hash") or ""),
                    report=verify_staged(root, staged),
                    task_id=created.id,
                    attempt_id=attempt,
                )
                self.assertEqual(done.get("status"), "committed", done)
                store.observe_commit(created.id, attempt, "committed", str(staged.get("new_hash") or ""))
            finally:
                reset_task(token)
            self.assertEqual(target.read_bytes(), b"beta\n")
            saved = store.load(created.id)
            self.assertEqual(saved.state, "POSTCHECK")
            self.assertEqual(saved.outcome, "unverified")
            store.close()

            restarted = TaskStore(db)
            self.addCleanup(restarted.close)
            loaded = restarted.load(created.id)
            self.assertEqual(loaded.state, "POSTCHECK")
            self.assertEqual(loaded.outcome, "unverified")
            target.write_bytes(b"later\n")
            again = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
                task_id=created.id,
                attempt_id=attempt,
            )
            self.assertEqual(again.get("status"), "rejected")
            self.assertEqual(target.read_bytes(), b"later\n")

            hanging = TaskStore(db)
            self.addCleanup(hanging.close)
            unfinished = hanging.create("half", str(root))
            hanging.prepare_commit(unfinished.id, "abc")
            self.assertEqual(hanging.load(unfinished.id).state, "COMMITTING")
            hanging.close()
            resumed = TaskStore(db)
            self.addCleanup(resumed.close)
            self.assertEqual(resumed.load(unfinished.id).state, "COMMITTING")
            target.write_bytes(b"still\n")
            skipped = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
                task_id=unfinished.id,
                attempt_id="not-granted",
            )
            self.assertNotEqual(skipped.get("status"), "committed")
            self.assertEqual(target.read_bytes(), b"still\n")

    def test_a_direct_edit_commit_ends_completed_with_one_write(self) -> None:
        from coding_v2.orchestrator import CodingTask, TaskStore, bind_task, reset_task
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            store = TaskStore(Path(tmp) / "tasks.sqlite")
            created = store.create("set note", str(root))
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
            self.assertEqual(done.get("status"), "committed", done)
            store.observe_commit(created.id, attempt, "committed", str(staged.get("new_hash") or ""))
            saved = store.load(created.id)
            self.assertEqual(saved.state, "POSTCHECK")
            self.assertEqual(saved.outcome, "unverified")
            self.assertEqual(target.read_bytes(), b"beta\n")

    def test_a_conflict_ends_conflict_and_leaves_the_file(self) -> None:
        from coding_v2.orchestrator import CodingTask, TaskStore, bind_task, reset_task
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            store = TaskStore(Path(tmp) / "tasks.sqlite")
            created = store.create("edit", str(root))
            staged = stage(root, "note.txt", b"beta\n", None)
            target.write_bytes(b"changed\n")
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
            self.assertEqual(done.get("status"), "conflict")
            self.assertEqual(target.read_bytes(), b"changed\n")
            store.observe_commit(created.id, attempt, "conflict", str(staged.get("new_hash") or ""))
            self.assertEqual(store.load(created.id).state, "CONFLICT")

    def test_a_duplicate_commit_attempt_does_not_write_again(self) -> None:
        from coding_v2.orchestrator import CodingTask, TaskStore, bind_task, reset_task
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            store = TaskStore(Path(tmp) / "tasks.sqlite")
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
                store.observe_commit(created.id, attempt, "committed", str(staged.get("new_hash") or ""))
                target.write_bytes(b"later\n")
                second = commit(
                    stage(root, "note.txt", b"gamma\n", None),
                    live_write=True,
                    digest="",
                    report=verify_staged(root, staged),
                    task_id=created.id,
                    attempt_id=attempt,
                )
            finally:
                reset_task(token)
            self.assertEqual(first.get("status"), "committed")
            self.assertNotEqual(second.get("status"), "committed")
            self.assertEqual(target.read_bytes(), b"later\n")

    def test_a_follow_up_does_not_retarget_an_open_ask_task(self) -> None:
        from coding_v2.orchestrator import queue_follow_up, start_turn

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            note = root / "note.txt"
            note.write_bytes(b"alpha\n")
            task = start_turn(
                "look at the note",
                str(root),
                path=Path(tmp) / "tasks.sqlite",
                chat_id="chat-1",
                mode="ask",
            )
            self.addCleanup(task.store.close)
            task.view = task.store.pin_snapshot(task.id, "snap-keep")
            follow = "switch to Agent and write note.txt"
            with patch("coding_v2.policy.permission_policy_for_mode", side_effect=AssertionError("retarget")):
                queued = queue_follow_up("chat-1", follow)
            view = task.store.load(task.id)
            self.assertFalse(view.modify_live_repo)
            self.assertEqual(view.policy.get("mode"), "ask")
            self.assertEqual(view.snapshot_id, "snap-keep")
            self.assertEqual(note.read_bytes(), b"alpha\n")
            self.assertIn(follow, queued)
            self.assertIn(follow, task.store.follow_ups(task.id))

    def test_a_follow_up_after_completed_does_not_throw(self) -> None:
        from coding_v2.orchestrator import queue_follow_up, start_turn

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            task = start_turn("done", str(root), path=Path(tmp) / "tasks.sqlite", chat_id="chat-2", mode="ask")
            self.addCleanup(task.store.close)
            view = task.view
            view = task.store.transition(view.id, "CLASSIFIED", attempt_id="c", expected_seq=view.seq)
            view = task.store.transition(view.id, "AUTHORIZED", attempt_id="a", expected_seq=view.seq)
            view = task.store.transition(view.id, "COMPLETED", attempt_id="done", expected_seq=view.seq)
            self.assertEqual(view.state, "COMPLETED")
            before = task.store.follow_ups(view.id)
            queued = queue_follow_up("chat-2", "write the file now")
            self.assertEqual(queued, before)
            self.assertEqual(task.store.load(view.id).state, "COMPLETED")

    def test_max_repairs_stops_the_second_repair(self) -> None:
        from coding_v2.orchestrator import CodingTask, bind_task, reset_task, start_turn
        from tools.coding_harness import iterate_script

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            script = root / "miss.py"
            script.write_bytes(b"value = 1\nother = 2\nprint(valu)\nprint(othe)\n")
            task = start_turn(
                "fix miss.py",
                str(root),
                path=Path(tmp) / "tasks.sqlite",
                budget={"max_repairs": 1, "max_tool_calls": 30, "max_seconds": 120},
            )
            self.addCleanup(task.store.close)
            token = bind_task(CodingTask(task.store, task.store.load(task.id)))
            try:
                result = iterate_script(root, "miss.py")
            finally:
                reset_task(token)
            text = script.read_bytes().replace(b"\r\n", b"\n")
            view = task.store.load(task.id)
            self.assertEqual(len(result.get("repairs") or []), 1)
            self.assertEqual(result.get("outcome"), "failed")
            self.assertEqual(view.outcome, "failed")
            self.assertEqual(view.state, "FAILED")
            self.assertIn(b"print(value)", text)
            self.assertIn(b"print(othe)", text)
            self.assertNotIn(b"print(other)", text)

    def test_max_tool_calls_zero_does_not_run_or_write(self) -> None:
        from coding_v2.commands import ScriptRequest, run_script
        from coding_v2.orchestrator import CodingTask, bind_task, reset_task, start_turn
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            note = root / "note.txt"
            note.write_bytes(b"alpha\n")
            (root / "write.py").write_bytes(b"print('ran')\n")
            task = start_turn(
                "do not run",
                str(root),
                path=Path(tmp) / "tasks.sqlite",
                budget={"max_repairs": 3, "max_tool_calls": 0, "max_seconds": 120},
            )
            self.addCleanup(task.store.close)
            token = bind_task(CodingTask(task.store, task.store.load(task.id)))
            try:
                ran = run_script(ScriptRequest(cwd=str(root), rel_path="write.py", timeout_sec=10))
                staged = stage(root, "note.txt", b"beta\n", None)
                done = commit(
                    staged,
                    live_write=True,
                    digest=str(staged.get("new_hash") or ""),
                    report=verify_staged(root, staged),
                    task_id=task.id,
                )
            finally:
                reset_task(token)
            view = task.store.load(task.id)
            self.assertNotEqual(ran.status, "completed")
            self.assertNotEqual(done.get("status"), "committed")
            self.assertEqual(note.read_bytes(), b"alpha\n")
            self.assertEqual(view.outcome, "failed")
            self.assertEqual(view.state, "FAILED")

    def test_default_budget_direct_edit_commits_once(self) -> None:
        from coding_v2.orchestrator import (
            DEFAULT_MAX_REPAIRS,
            DEFAULT_MAX_SECONDS,
            DEFAULT_MAX_TOOL_CALLS,
            CodingTask,
            bind_task,
            reset_task,
            start_turn,
        )
        from tools.coding_harness import direct_edit

        self.assertEqual(DEFAULT_MAX_REPAIRS, 3)
        self.assertEqual(DEFAULT_MAX_TOOL_CALLS, 30)
        self.assertEqual(DEFAULT_MAX_SECONDS, 120)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            note = root / "note.txt"
            note.write_bytes(b"alpha\n")
            task = start_turn("edit the note", str(root), path=Path(tmp) / "tasks.sqlite")
            self.addCleanup(task.store.close)
            self.assertEqual(task.view.budget["max_repairs"], 3)
            self.assertEqual(task.view.budget["max_tool_calls"], 30)
            self.assertEqual(task.view.budget["max_seconds"], 120)
            token = bind_task(CodingTask(task.store, task.store.load(task.id)))
            try:
                edited = direct_edit("change `alpha` to `beta` in note.txt", root, write=True)
            finally:
                reset_task(token)
            view = task.store.load(task.id)
            self.assertTrue(edited and edited.get("wrote"), edited)
            self.assertEqual(note.read_bytes().replace(b"\r\n", b"\n"), b"beta\n")
            self.assertEqual(view.tool_calls_used, 1)
            self.assertNotEqual(view.outcome, "failed")


if __name__ == "__main__":
    unittest.main()
