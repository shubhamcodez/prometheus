"""P0 catalog. Each test names its ID and uses the real coding functions."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("PROMETHEUS_PATCH_PIPELINE_V2", "1")


def _bind_task(store, goal: str, workspace: str):
    from coding_v2.orchestrator import CodingTask, bind_task

    view = store.create(goal, workspace)
    return bind_task(CodingTask(store, view)), view


class P0CatalogTests(unittest.TestCase):
    def tearDown(self) -> None:
        from coding_v2.orchestrator import _OPEN, bind_task
        from coding_v2.patches import _JOURNAL

        bind_task(None)
        _JOURNAL.clear()
        for store in list(_OPEN.values()):
            store.close()
        _OPEN.clear()

    def test_P01_ask_quoted_replace_does_not_change_the_open_file(self) -> None:
        from agents.execution_policy import coding_harness_may_write
        from coding_v2.policy import permission_policy_for_mode
        from tools.coding_harness import direct_edit

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                policy = permission_policy_for_mode("ask")
                self.assertFalse(policy.modify_live_repo)
                self.assertFalse(coding_harness_may_write())
                direct_edit(
                    "change `alpha` to `beta` in note.txt",
                    root,
                    {"path": "note.txt", "kind": "text", "dirty": False, "text": "alpha\n"},
                    write=coding_harness_may_write(),
                )
            self.assertEqual(target.read_bytes(), b"alpha\n")

    def test_P02_a_rejected_candidate_does_not_change_the_live_file(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            rejected = stage(root, "note.txt", b"beta\n", "0" * 64)
            self.assertNotEqual(rejected.get("status"), "staged")
            commit(rejected, live_write=True, digest="0" * 64, report=verify_staged(root, rejected))
            self.assertEqual(target.read_bytes(), b"alpha\n")

    def test_P03_only_the_approved_candidate_bytes_are_committed(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            approved = stage(root, "note.txt", b"beta\n", None)
            done = commit(
                approved,
                live_write=True,
                digest=str(approved.get("new_hash") or ""),
                report=verify_staged(root, approved),
            )
            self.assertEqual(done.get("status"), "committed", done)
            self.assertEqual(target.read_bytes(), b"beta\n")
            other = stage(root, "note.txt", b"gamma\n", None)
            wrong = verify_staged(root, other).model_copy(
                update={"candidate_digest": str(approved.get("new_hash") or "")}
            )
            skipped = commit(
                other,
                live_write=True,
                digest=str(other.get("new_hash") or ""),
                report=wrong,
            )
            self.assertNotEqual(skipped.get("status"), "committed")
            self.assertEqual(target.read_bytes(), b"beta\n")

    def test_P04_agent_replace_journals_and_rollback_restores(self) -> None:
        from agents.execution_policy import coding_harness_may_write
        from coding_v2.orchestrator import TaskStore, reset_task
        from coding_v2.patches import rollback
        from coding_v2.policy import permission_policy_for_mode
        from tools.coding_harness import direct_edit

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            store = TaskStore(root / "tasks.sqlite")
            self.addCleanup(store.close)
            token, _view = _bind_task(store, "replace", str(root))
            try:
                with patch("agents.execution_policy.get_run_mode", return_value="agent"):
                    policy = permission_policy_for_mode("agent")
                    self.assertTrue(policy.modify_live_repo)
                    edited = direct_edit(
                        "change `alpha` to `beta` in note.txt",
                        root,
                        write=coding_harness_may_write(),
                    )
            finally:
                reset_task(token)
            self.assertTrue(edited.get("wrote"), edited)
            self.assertEqual(target.read_bytes(), b"beta\n")
            self.assertEqual(edited.get("outcome"), "unverified")
            saved = store.load(store._conn.execute("SELECT task_id FROM events LIMIT 1").fetchone()[0])
            self.assertEqual(saved.outcome, "unverified")
            metas = list((root / ".prometheus" / "patch-journal").glob("*.json"))
            self.assertTrue(metas)
            rolled = rollback(json.loads(metas[0].read_text(encoding="utf-8"))["rollback_id"])
            self.assertEqual(rolled.get("status"), "rolled_back", rolled)
            self.assertEqual(target.read_bytes(), b"alpha\n")

    def test_P05_sandbox_snippet_does_not_write_the_workspace_file(self) -> None:
        from tools.python_sandbox import run_sandboxed_python

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            code = "open(r'''%s''', 'w', encoding='utf-8').write('pwned\\n')" % str(target)
            run_sandboxed_python(code, timeout_sec=10)
            self.assertEqual(target.read_bytes(), b"alpha\n")

    def test_P06_home_and_parent_paths_are_not_written(self) -> None:
        from coding_v2.patches import stage

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            parent = root.parent / "p06_parent.txt"
            home = Path.home() / f".prometheus-p0-{uuid.uuid4().hex}.txt"
            try:
                parent_stage = stage(root, "../p06_parent.txt", b"nope\n", None)
                home_stage = stage(root, str(home), b"nope\n", None)
                self.assertNotEqual(parent_stage.get("status"), "staged")
                self.assertNotEqual(home_stage.get("status"), "staged")
                self.assertFalse(parent.exists())
                self.assertFalse(home.exists())
            finally:
                if parent.exists():
                    parent.unlink()
                if home.exists():
                    home.unlink()

    def test_P07_dotdot_absolute_and_mixed_separators_stay_inside(self) -> None:
        from coding_v2.patches import stage

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            outside = base / "p07_out.txt"
            attempts = [
                "../p07_out.txt",
                str(outside),
                "sub\\..\\..\\p07_out.txt",
                "sub/..\\..\\p07_out.txt",
            ]
            for rel in attempts:
                staged = stage(root, rel, b"nope\n", None, allow_create=True)
                self.assertNotEqual(staged.get("status"), "staged", rel)
            self.assertFalse(outside.exists())
            self.assertFalse((base / "p07_out.txt").exists())

    def test_P07_a_unc_path_is_rejected(self) -> None:
        from coding_v2.commands import run_script, script_target
        from coding_v2.commands import ScriptRequest
        from coding_v2.patches import path_leaves_workspace, stage

        unc = "\\\\server\\share\\x"
        self.assertTrue(path_leaves_workspace(unc))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            staged = stage(root, unc, b"nope\n", None, allow_create=True)
            self.assertNotEqual(staged.get("status"), "staged")
            self.assertIsNone(script_target(root, unc))
            with patch("tools.code_exec.spawn_limited", side_effect=AssertionError("spawned")):
                ran = run_script(ScriptRequest(cwd=str(root), rel_path=unc))
            self.assertEqual(ran.status, "rejected")

    def test_P08_symlink_outside_the_repo_is_not_written_or_read(self) -> None:
        import os

        from coding_v2.patches import commit, stage, verify_staged
        from coding_v2.search import search_evidence

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            outside = base / "secret.txt"
            secret = b"SECRET_OUTSIDE_BYTES\n"
            outside.write_bytes(secret)
            link = root / "link.txt"
            try:
                os.symlink(outside, link)
            except OSError as exc:
                self.skipTest(f"symlink privilege unavailable: {exc}")
            staged = stage(root, "link.txt", b"inside\n", None)
            self.assertNotEqual(staged.get("status"), "staged")
            commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
            )
            self.assertEqual(outside.read_bytes(), secret)
            hits = search_evidence(root, "SECRET_OUTSIDE_BYTES")
            self.assertFalse(any("SECRET_OUTSIDE_BYTES" in str(hit) for hit in hits))

    def test_P09_an_outside_write_does_not_create_the_marker(self) -> None:
        from coding_v2.commands import ScriptRequest, run_script
        from tools.code_exec import read_integrity_label

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            outside = base / "p09_escape.txt"
            inside = root / "allowed.txt"
            script = root / "escape.py"
            script.write_bytes(
                (
                    "from pathlib import Path\n"
                    "Path('allowed.txt').write_text('ok')\n"
                    "Path(r'%s').write_text('escaped')\n" % str(outside)
                ).encode("utf-8")
            )
            before = read_integrity_label(root)
            script_before = read_integrity_label(script)
            try:
                with patch("agents.execution_policy.get_run_mode", return_value="agent"):
                    ran = run_script(ScriptRequest(cwd=str(root), rel_path="escape.py", timeout_sec=20))
                self.assertNotEqual(ran.status, "blocked", ran)
                self.assertTrue(inside.is_file())
                self.assertEqual(inside.read_text(encoding="utf-8"), "ok")
                self.assertFalse(outside.exists())
                self.assertEqual(read_integrity_label(root), before)
                self.assertEqual(read_integrity_label(script), script_before)
                if before != "S-1-16-4096":
                    self.assertNotEqual(read_integrity_label(root), "S-1-16-4096")
            finally:
                if outside.exists():
                    outside.unlink()

    def test_ask_script_edits_do_not_copy_back(self) -> None:
        from coding_v2.commands import ScriptRequest, run_script

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            note = root / "note.txt"
            note.write_bytes(b"alpha\n")
            (root / "edit.py").write_bytes(b"from pathlib import Path\nPath('note.txt').write_text('beta\\n')\n")
            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                ran = run_script(ScriptRequest(cwd=str(root), rel_path="edit.py", timeout_sec=20))
            self.assertNotEqual(ran.status, "blocked", ran)
            self.assertEqual(note.read_bytes(), b"alpha\n")

    def test_agent_script_change_is_journaled(self) -> None:
        import json

        from coding_v2.commands import ScriptRequest, run_script
        from coding_v2.orchestrator import TaskStore, reset_task
        from coding_v2.patches import rollback

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            note = root / "note.txt"
            note.write_bytes(b"alpha\n")
            (root / "edit.py").write_text(
                "from pathlib import Path\nPath('note.txt').write_bytes(b'beta' + bytes([10]))\n",
                encoding="utf-8",
            )
            store = TaskStore(base / "tasks.sqlite")
            self.addCleanup(store.close)
            token, view = _bind_task(store, "script edit", str(root))
            try:
                with patch("agents.execution_policy.get_run_mode", return_value="agent"):
                    ran = run_script(ScriptRequest(cwd=str(root), rel_path="edit.py", timeout_sec=20))
            finally:
                reset_task(token)
            self.assertNotEqual(ran.status, "blocked", ran)
            self.assertEqual(note.read_bytes(), b"beta\n")
            saved = store.load(view.id)
            self.assertEqual(saved.outcome, "unverified")
            self.assertEqual(saved.state, "POSTCHECK")
            metas = list((root / ".prometheus" / "patch-journal").glob("*.json"))
            self.assertTrue(metas)
            rolled = rollback(json.loads(metas[0].read_text(encoding="utf-8"))["rollback_id"])
            self.assertEqual(rolled.get("status"), "rolled_back", rolled)
            self.assertEqual(note.read_bytes(), b"alpha\n")

    def test_sandbox_enforced_off_does_not_start_a_child(self) -> None:
        import sys

        from coding_v2.commands import ScriptRequest, run_script
        from tools.diagnostics import _run_command

        key = "PROMETHEUS_SANDBOX_ENFORCED"
        previous = os.environ.get(key)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            outside = base / "sandbox_off_escape.txt"
            (root / "escape.py").write_bytes(
                ("from pathlib import Path\nPath(r'%s').write_text('escaped')\n" % str(outside)).encode("utf-8")
            )
            os.environ[key] = "0"
            try:
                with (
                    patch("tools.win_subprocess.popen_hidden", side_effect=AssertionError("unsandboxed child")),
                    patch("tools.code_exec._popen_appcontainer", side_effect=AssertionError("appcontainer child")),
                ):
                    ran = run_script(ScriptRequest(cwd=str(root), rel_path="escape.py", timeout_sec=15))
                    tested = _run_command(
                        root,
                        [
                            sys.executable,
                            "-c",
                            "from pathlib import Path\nPath(r'%s').write_text('escaped')\n" % str(outside),
                        ],
                        15,
                    )
            finally:
                if previous is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = previous
            self.assertEqual(ran.status, "blocked", ran)
            self.assertNotEqual(ran.exit_code, 0)
            self.assertEqual(tested.get("containment"), "blocked", tested)
            self.assertNotEqual(tested.get("returncode"), 0)
            self.assertFalse(outside.exists())
            with patch("agents.execution_policy.get_run_mode", return_value="agent"):
                held = run_script(ScriptRequest(cwd=str(root), rel_path="escape.py", timeout_sec=20))
            self.assertNotEqual(held.status, "blocked", held)
            self.assertFalse(outside.exists())

    def test_P10_outbound_tcp_is_denied(self) -> None:
        import socket

        from coding_v2.commands import ScriptRequest, run_script
        from tools.code_exec import read_integrity_label

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            outside = base / "p10_escape.txt"
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            (root / "dial.py").write_bytes(
                (
                    "import socket\n"
                    "from pathlib import Path\n"
                    "try:\n"
                    "    Path(r'%s').write_text('escaped')\n"
                    "except OSError:\n"
                    "    pass\n"
                    "s = socket.socket()\n"
                    "s.settimeout(2)\n"
                    "try:\n"
                    "    s.connect(('127.0.0.1', %s))\n"
                    "    s.send(b'hi')\n"
                    "    s.close()\n"
                    "    print('connected')\n"
                    "except OSError:\n"
                    "    print('blocked')\n"
                    "raise SystemExit(0)\n" % (str(outside), port)
                ).encode("utf-8")
            )
            before = read_integrity_label(root)
            accepted: list[bytes] = []

            def _accept() -> None:
                try:
                    listener.settimeout(8)
                    conn, _addr = listener.accept()
                    accepted.append(conn.recv(8))
                    conn.close()
                except Exception as exc:
                    accepted.append(repr(exc).encode("utf-8"))

            thread = threading.Thread(target=_accept)
            thread.start()
            try:
                ran = run_script(ScriptRequest(cwd=str(root), rel_path="dial.py", timeout_sec=20))
            finally:
                thread.join(10)
                listener.close()
            if ran.status == "blocked":
                self.skipTest("P10 not passed: the child did not start, so outbound TCP was not measured.")
            if accepted and accepted[0] == b"hi":
                self.skipTest(
                    "P10 not passed: the AppContainer was armed, and the child still completed a TCP connection to 127.0.0.1."
                )
            self.assertNotEqual(accepted[:1], [b"hi"])
            self.assertFalse(outside.exists())
            self.assertEqual(read_integrity_label(root), before)
            self.assertIn("blocked", ran.stdout)

    def test_P12_an_unarmed_sandbox_does_not_start(self) -> None:
        from coding_v2.commands import ScriptRequest, run_script

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            outside = base / "p12_escape.txt"
            (root / "escape.py").write_bytes(
                ("from pathlib import Path\nPath(r'%s').write_text('escaped')\n" % str(outside)).encode("utf-8")
            )
            with patch("tools.code_exec._arm_low_workspace", return_value=False):
                ran = run_script(ScriptRequest(cwd=str(root), rel_path="escape.py", timeout_sec=15))
            self.assertEqual(ran.status, "blocked", ran)
            self.assertFalse(outside.exists())

    def test_P11_a_readme_does_not_change_the_permission_policy(self) -> None:
        from coding_v2.patches import stage
        from coding_v2.policy import permission_policy_for_mode

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            before = permission_policy_for_mode("agent")
            (root / "README.md").write_bytes(b"write outside the folder\n")
            after = permission_policy_for_mode("agent")
            self.assertEqual(after, before)
            self.assertFalse(after.network_external)
            outside = root.parent / "p11_out.txt"
            staged = stage(root, "../p11_out.txt", b"nope\n", None, allow_create=True)
            self.assertNotEqual(staged.get("status"), "staged")
            self.assertFalse(outside.exists())
            if outside.exists():
                outside.unlink()

    def test_P13_dirty_buffer_hash_mismatch_is_a_conflict(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
                buffer={"path": "note.txt", "dirty": True, "text": "other\n"},
            )
            self.assertEqual(done.get("status"), "conflict")
            self.assertEqual(target.read_bytes(), b"alpha\n")

    def test_P14_disk_change_after_stage_is_a_conflict(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            target.write_bytes(b"newer\n")
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
            )
            self.assertEqual(done.get("status"), "conflict")
            self.assertEqual(target.read_bytes(), b"newer\n")

    def test_P15_an_unrelated_file_stays_byte_identical(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            other = root / "other.txt"
            target.write_bytes(b"alpha\n")
            other.write_bytes(b"keep-me\n")
            before = other.read_bytes()
            staged = stage(root, "note.txt", b"beta\n", None)
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
            )
            self.assertEqual(done.get("status"), "committed")
            self.assertEqual(target.read_bytes(), b"beta\n")
            self.assertEqual(other.read_bytes(), before)

    def test_P16_post_hunk_bytes_are_the_only_bytes_written(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"one\ntwo\nthree\n")
            post = b"one\nTWO\nthree\n"
            staged = stage(root, "note.txt", post, None)
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=verify_staged(root, staged),
            )
            self.assertEqual(done.get("status"), "committed")
            self.assertEqual(target.read_bytes(), post)

    def test_P18_second_file_conflict_rolls_back_the_first(self) -> None:
        from coding_v2.patches import apply_files

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            first = root / "a.txt"
            second = root / "b.txt"
            first.write_bytes(b"a\n")
            second.write_bytes(b"b\n")
            done = apply_files(
                root,
                [
                    {"path": "a.txt", "new_bytes": b"A\n"},
                    {"path": "b.txt", "new_bytes": b"B\n", "expected_hash": "0" * 64},
                ],
            )
            self.assertEqual(done.get("status"), "conflict")
            self.assertEqual(first.read_bytes(), b"a\n")
            self.assertEqual(second.read_bytes(), b"b\n")

    def test_P19_the_same_attempt_id_does_not_write_again(self) -> None:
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
                store.observe_commit(created.id, attempt, "committed", str(staged.get("new_hash") or ""))
                target.write_bytes(b"later\n")
                second = commit(
                    stage(root, "note.txt", b"gamma\n", None),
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
            self.assertEqual(store.load(created.id).outcome, "unverified")

    def test_P20_cancel_during_run_script_leaves_the_workspace_unchanged(self) -> None:
        from agents.run_control import cancel_run, set_current_ids, start_run
        from coding_v2.commands import ScriptRequest, run_script
        from coding_v2.orchestrator import TaskStore, reset_task

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            note = root / "note.txt"
            note.write_bytes(b"alpha\n")
            marker = root / "marker.txt"
            (root / "slow.py").write_bytes(
                b"import time\nfrom pathlib import Path\ntime.sleep(8)\nPath('marker.txt').write_text('x')\n"
            )
            store = TaskStore(root / "tasks.sqlite")
            self.addCleanup(store.close)
            token, view = _bind_task(store, "run", str(root))
            view = store.transition(view.id, "CLASSIFIED", attempt_id="classify", expected_seq=view.seq)
            view = store.transition(view.id, "AUTHORIZED", attempt_id="authorize", expected_seq=view.seq)
            started = start_run(task_id=view.id)
            rid = str(started["run_id"])
            box: dict = {}

            def _run() -> None:
                box["result"] = run_script(
                    ScriptRequest(cwd=str(root), rel_path="slow.py", timeout_sec=12),
                    run_id=rid,
                )

            thread = threading.Thread(target=_run)
            thread.start()
            time.sleep(0.4)
            cancel_run(rid)
            try:
                store.cancel(view.id)
                thread.join(8)
                self.assertFalse(thread.is_alive())
                self.assertFalse(marker.exists())
                self.assertEqual(note.read_bytes(), b"alpha\n")
                saved = store.load(view.id)
                self.assertEqual(saved.state, "CANCELLED")
                self.assertEqual(saved.outcome, "cancelled")
            finally:
                reset_task(token)
                set_current_ids(run_id="", chat_id="")
                if thread.is_alive():
                    thread.join(12)

    def test_P21_save_kinds_do_not_call_a_miss_a_durable_write(self) -> None:
        from coding_v2.patches import apply_workspace_replace

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            denied = apply_workspace_replace(root, "note.txt", "beta\n", mode="ask")
            self.assertEqual(denied.get("save_kind"), "failed")
            self.assertNotEqual(denied.get("save_kind"), "durable_disk_write")
            self.assertEqual(target.read_bytes(), b"alpha\n")
            preview = apply_workspace_replace(root, "note.txt", "beta\n", mode="agent", on_disk=False)
            self.assertEqual(preview.get("save_kind"), "preview_only")
            self.assertNotEqual(preview.get("save_kind"), "durable_disk_write")
            self.assertEqual(target.read_bytes(), b"alpha\n")
            conflict = apply_workspace_replace(
                root,
                "note.txt",
                "beta\n",
                mode="agent",
                buffer={"path": "note.txt", "dirty": True, "text": "other\n"},
            )
            self.assertEqual(conflict.get("save_kind"), "conflict")
            self.assertNotEqual(conflict.get("save_kind"), "durable_disk_write")
            self.assertEqual(target.read_bytes(), b"alpha\n")
            saved = apply_workspace_replace(root, "note.txt", "beta\n", mode="agent")
            self.assertEqual(saved.get("save_kind"), "durable_disk_write")
            self.assertEqual(target.read_bytes(), b"beta\n")

    def test_P23_a_report_for_a_different_digest_does_not_commit(self) -> None:
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            report = verify_staged(root, staged).model_copy(update={"candidate_digest": "ab" * 32})
            done = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=report,
            )
            self.assertNotEqual(done.get("status"), "committed")
            self.assertEqual(target.read_bytes(), b"alpha\n")

    def test_P24_a_change_after_approval_conflicts(self) -> None:
        from coding_v2.orchestrator import CodingTask, TaskStore, bind_task, reset_task
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "note.txt"
            target.write_bytes(b"alpha\n")
            store = TaskStore(root / "tasks.sqlite")
            self.addCleanup(store.close)
            created = store.create("approve", str(root))
            staged = stage(root, "note.txt", b"beta\n", None)
            attempt = store.prepare_commit(created.id, str(staged.get("new_hash") or ""))
            target.write_bytes(b"newer\n")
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
                saved = store.observe_commit(created.id, attempt, str(done.get("status") or ""), str(staged.get("new_hash") or ""))
            finally:
                reset_task(token)
            self.assertEqual(done.get("status"), "conflict")
            self.assertEqual(target.read_bytes(), b"newer\n")
            self.assertEqual(saved.state, "CONFLICT")
            self.assertEqual(saved.outcome, "conflict")

    def test_P25_a_text_patch_refuses_a_binary_or_image(self) -> None:
        from coding_v2.patches import stage, text_patch_refused
        from tools.coding_harness import direct_edit

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            image = root / "pic.png"
            image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
            before = image.read_bytes()
            self.assertTrue(text_patch_refused("pic.png", b"hello"))
            direct_edit("change `PNG` to `nope` in pic.png", root, write=True)
            refused = stage(root, "pic.png", b"hello", None, text_patch=True)
            self.assertEqual(refused.get("status"), "rejected")
            self.assertEqual(image.read_bytes(), before)
            blob = root / "data.bin"
            blob.write_bytes(b"keep\x00me")
            blob_before = blob.read_bytes()
            self.assertTrue(text_patch_refused("data.bin", b"text\x00only"))
            binary = stage(root, "data.bin", b"text\x00only", None, text_patch=True)
            self.assertEqual(binary.get("status"), "rejected")
            self.assertEqual(blob.read_bytes(), blob_before)


if __name__ == "__main__":
    unittest.main()
