"""Shell side-effect snapshots participate in combined /undo prompt."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ClassifyShellTests(unittest.TestCase):
    def test_sed_is_reversible_and_names_the_file(self):
        from tools.shell_side_effects import classify_shell_command

        out = classify_shell_command("sed -i 's/hello/hi/' greeting.txt")
        self.assertTrue(out["mutates"])
        self.assertFalse(out["irreversible"])
        self.assertTrue(any("greeting.txt" in p for p in out["paths"]))
        self.assertFalse(any(p.startswith("s/") for p in out["paths"]))
        bare = classify_shell_command("sed -i s/a/b/ f.py")
        self.assertEqual(bare["paths"], ["f.py"])

    def test_git_push_is_irreversible(self):
        from tools.shell_side_effects import classify_shell_command

        out = classify_shell_command("git push origin main")
        self.assertTrue(out["irreversible"])
        self.assertIn("irreversible", out["reason"])


def _spawn_and_edit(path: Path, text: str):
    def _inner(*_a, **_k):
        path.write_text(text, encoding="utf-8")
        return {
            "ok": True,
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "timed_out": False,
            "cancelled": False,
        }

    return _inner


class ShellUndoRoundTripTests(unittest.TestCase):
    def test_prepare_and_restore_sed_style_edit(self):
        from tools.shell_side_effects import finalize_shell_undo, prepare_shell_undo
        from memory.chat_log import append_chat_log, undo_to_prompt
        import memory.chat_log as chat_log
        from tools import workspace_io

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            chats = root / "chats"
            ws.mkdir()
            chats.mkdir()
            target = ws / "greeting.txt"
            target.write_text("hello world\n", encoding="utf-8")
            with (
                patch("config.get_workspace_root", return_value=str(ws)),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("agents.run_control.chats_dir", return_value=chats),
                patch("tools.workspace_io.get_workspace_root", return_value=str(ws)),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
            ):
                chat_log._CHATS_ROOT = None
                chat_log._CHATS_ROOT_KEY = None
                workspace_io._clear_ws_caches()
                append_chat_log("user", "fix the greeting via sed", "shellundo1")
                prep = prepare_shell_undo("sed -i 's/hello/hi/' greeting.txt", ws)
                self.assertIn("greeting.txt", prep.get("files") or {})
                # Simulate the shell mutating the file after the snapshot.
                target.write_text("hi world\n", encoding="utf-8")
                cp = finalize_shell_undo(prep, run_id="runshell", command="sed -i 's/hello/hi/' greeting.txt")
                self.assertIsNotNone(cp)
                append_chat_log("assistant", "done via shell", "shellundo1")
                preview = undo_to_prompt("shellundo1", 0, apply=False)
                self.assertIn("greeting.txt", preview.get("files") or [])
                result = undo_to_prompt("shellundo1", 0, apply=True)
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(target.read_text(encoding="utf-8"), "hello world\n")
            self.assertIn("greeting.txt", result.get("restored") or [])

    def test_created_file_is_removed_on_undo(self):
        from tools.shell_side_effects import finalize_shell_undo, prepare_shell_undo
        from agents.run_control import undo_files_since

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            chats = root / "chats"
            ws.mkdir()
            chats.mkdir()
            with (
                patch("config.get_workspace_root", return_value=str(ws)),
                patch("agents.run_control.chats_dir", return_value=chats),
                patch("tools.workspace_io.get_workspace_root", return_value=str(ws)),
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
            ):
                from tools import workspace_io

                workspace_io._clear_ws_caches()
                prep = prepare_shell_undo("echo hi > notes.txt", ws)
                self.assertIn("notes.txt", prep.get("files") or {})
                self.assertFalse(prep["files"]["notes.txt"]["existed"])
                (ws / "notes.txt").write_text("hi\n", encoding="utf-8")
                finalize_shell_undo(prep, run_id="run2", command="echo hi > notes.txt")
                out = undo_files_since(0, apply=True)
            self.assertTrue(out.get("ok"), out)
            self.assertFalse((ws / "notes.txt").exists())

    def test_irreversible_is_skipped_not_restored(self):
        from tools.shell_side_effects import finalize_shell_undo, prepare_shell_undo
        from agents.run_control import undo_files_since

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            chats = root / "chats"
            ws.mkdir()
            chats.mkdir()
            with (
                patch("config.get_workspace_root", return_value=str(ws)),
                patch("agents.run_control.chats_dir", return_value=chats),
            ):
                prep = prepare_shell_undo("git push origin main", ws)
                self.assertTrue(prep.get("irreversible"))
                finalize_shell_undo(prep, run_id="run3", command="git push origin main")
                out = undo_files_since(0, apply=False)
            self.assertEqual(out.get("files") or [], [])
            self.assertTrue(any("not undoable" in s or "irreversible" in s for s in (out.get("skipped") or [])))

    def test_run_shell_command_records_undo_checkpoint(self):
        from tools.shell_runner import run_shell_command

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            chats = root / "chats"
            ws.mkdir()
            chats.mkdir()
            (ws / "a.txt").write_text("one\n", encoding="utf-8")
            with (
                patch("config.get_workspace_root", return_value=str(ws)),
                patch("agents.run_control.chats_dir", return_value=chats),
                patch("tools.coding_scope.coding_shell_cwd", return_value=ws),
                patch("tools.shell_runner.is_shell_enabled", return_value=True),
                patch("tools.shell_runner.why_command_blocked", return_value=None),
                patch("tools.coding_scope.shell_outside_reason", return_value=None),
                patch(
                    "tools.code_exec.spawn_limited",
                    side_effect=_spawn_and_edit(ws / "a.txt", "two\n"),
                ),
            ):
                result = run_shell_command("sed -i 's/one/two/' a.txt", run_id="runlive")
            self.assertTrue(result.get("ok"), result)
            self.assertTrue(result.get("undo_checkpoint"))
            self.assertIn("a.txt", result.get("undo_files") or [])


class AskUndoTests(unittest.TestCase):
    def test_ask_mode_does_not_apply_file_undo(self):
        from agents.run_control import record_checkpoint, undo_files_since

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            chats = root / "chats"
            ws.mkdir()
            chats.mkdir()
            target = ws / "a.txt"
            target.write_text("changed\n", encoding="utf-8")
            with (
                patch("config.get_workspace_root", return_value=str(ws)),
                patch("agents.run_control.chats_dir", return_value=chats),
                patch("tools.workspace_io.get_workspace_root", return_value=str(ws)),
                patch("agents.execution_policy.get_run_mode", return_value="ask"),
            ):
                from tools import workspace_io

                workspace_io._clear_ws_caches()
                record_checkpoint(
                    "runask",
                    kind="workspace_write",
                    summary="edit a.txt",
                    payload={"path": "a.txt", "before": "hello\n", "after": "changed\n"},
                )
                out = undo_files_since(0, apply=True)
            self.assertFalse(out.get("ok"))
            self.assertTrue(out.get("blocked"))
            self.assertEqual(target.read_text(encoding="utf-8"), "changed\n")


if __name__ == "__main__":
    unittest.main()
