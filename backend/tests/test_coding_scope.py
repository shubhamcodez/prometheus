"""Coding mode keeps file changes inside the open folder."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class CodingScopeTests(unittest.TestCase):
    def setUp(self):
        from tools.workspace_io import _clear_ws_caches

        _clear_ws_caches()

    def tearDown(self):
        from tools.workspace_io import _clear_ws_caches

        _clear_ws_caches()

    def _gates(self, root: Path):
        return (
            patch("tools.workspace_io.get_workspace_root", return_value=str(root)),
            patch("agents.execution_policy.deny_if_blocked", return_value=None),
            patch("agents.run_control.record_checkpoint", return_value=None),
        )

    def test_relative_write_stays_in_the_folder(self):
        from tools.coding_scope import coding_write_scope
        from tools.workspace_io import write_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            root.mkdir()
            gates = self._gates(root)
            with gates[0], gates[1], gates[2], coding_write_scope(
                "add hello.py", coding_mode=True, workspace_root=str(root)
            ):
                result = write_file("pkg/hello.py", "print(1)\n")
            self.assertTrue(result.get("ok"), result)
            self.assertEqual((root / "pkg" / "hello.py").read_text(encoding="utf-8"), "print(1)\n")

    def test_outside_write_is_refused(self):
        from tools.coding_scope import coding_write_scope
        from tools.workspace_io import write_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            other = Path(td) / "other"
            root.mkdir()
            other.mkdir()
            target = other / "note.txt"
            gates = self._gates(root)
            with gates[0], gates[1], gates[2], coding_write_scope(
                "add a readme", coding_mode=True, workspace_root=str(root)
            ):
                result = write_file(str(target), "nope\n")
            self.assertFalse(result.get("ok"), result)
            self.assertIn("open folder", result.get("error") or "")
            self.assertFalse(target.exists())

    def test_named_path_is_allowed(self):
        from tools.coding_scope import coding_write_scope
        from tools.workspace_io import write_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            other = Path(td) / "elsewhere"
            root.mkdir()
            target = other / "report.txt"
            gates = self._gates(root)
            with gates[0], gates[1], gates[2], coding_write_scope(
                f"save the report to {target}",
                coding_mode=True,
                workspace_root=str(root),
            ):
                result = write_file(str(target), "ok\n")
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(target.read_text(encoding="utf-8"), "ok\n")

    def test_desktop_phrase_is_allowed(self):
        from tools.coding_scope import coding_write_scope, note_coding_request
        from tools.workspace_io import write_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            home = Path(td) / "home"
            root.mkdir()
            target = home / "Desktop" / "notes.txt"
            gates = self._gates(root)
            with gates[0], gates[1], gates[2], patch("tools.coding_scope.Path.home", return_value=home):
                with coding_write_scope("fix the readme", coding_mode=True, workspace_root=str(root)):
                    refused = write_file(str(target), "nope\n")
                self.assertFalse(refused.get("ok"), refused)
                self.assertFalse(target.exists())
                with coding_write_scope("save the notes on the desktop", coding_mode=True, workspace_root=str(root)):
                    allowed = write_file(str(target), "hello\n")
                self.assertTrue(allowed.get("ok"), allowed)
                self.assertEqual(target.read_text(encoding="utf-8"), "hello\n")
                steered = home / "Desktop" / "later.txt"
                with coding_write_scope("fix the readme", coding_mode=True, workspace_root=str(root)):
                    note_coding_request("save it on the desktop")
                    steered_result = write_file(str(steered), "later\n")
                self.assertTrue(steered_result.get("ok"), steered_result)
                self.assertEqual(steered.read_text(encoding="utf-8"), "later\n")

    def test_parent_folder_is_allowed_when_named(self):
        from tools.coding_scope import coding_write_scope, outside_write_reason
        from tools.workspace_io import write_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            root.mkdir()
            target = Path(td) / "copy.txt"
            gates = self._gates(root)
            with gates[0], gates[1], gates[2]:
                with coding_write_scope("add a readme", coding_mode=True, workspace_root=str(root)):
                    self.assertIsNotNone(outside_write_reason(str(target)))
                with coding_write_scope(
                    "put a copy in the parent folder", coding_mode=True, workspace_root=str(root)
                ):
                    result = write_file(str(target), "x\n")
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(target.read_text(encoding="utf-8"), "x\n")

    def test_system_directory_is_refused_even_when_named(self):
        from tools.coding_scope import coding_write_scope, outside_write_reason

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            root.mkdir()
            with coding_write_scope(
                r"save it to C:\Windows\System32\x.txt",
                coding_mode=True,
                workspace_root=str(root),
            ):
                reason = outside_write_reason(r"C:\Windows\System32\x.txt")
            self.assertIn("system", (reason or "").lower())

    def test_without_coding_mode_the_folder_rule_stays_off(self):
        from tools.workspace_io import write_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            other = Path(td) / "other"
            root.mkdir()
            other.mkdir()
            target = other / "a.txt"
            gates = self._gates(root)
            with gates[0], gates[1], gates[2]:
                result = write_file(str(target), "x\n")
            self.assertFalse(result.get("ok"), result)
            self.assertNotIn("open folder", (result.get("error") or "").lower())
            self.assertFalse(target.exists())

    def test_shell_uses_the_folder_and_refuses_an_outside_write(self):
        from tools.coding_scope import coding_write_scope
        from tools.shell_runner import run_shell_command

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            other = Path(td) / "other"
            root.mkdir()
            other.mkdir()
            seen = {}

            def fake_popen(*_args, **kwargs):
                seen["cwd"] = kwargs.get("cwd")
                raise FileNotFoundError("no shell")

            with (
                patch("tools.shell_runner.is_shell_enabled", return_value=True),
                patch("tools.win_subprocess.popen_hidden", side_effect=fake_popen),
                coding_write_scope("add a readme", coding_mode=True, workspace_root=str(root)),
            ):
                relative = run_shell_command("Set-Content -Path notes.txt -Value hi")
                outside = run_shell_command(f"Set-Content -Path {other / 'note.txt'} -Value hi")
            self.assertEqual(seen.get("cwd"), str(root))
            self.assertIn("shell not found", relative.get("error") or "")
            self.assertIn("open folder", outside.get("error") or "")
            self.assertFalse((other / "note.txt").exists())

    def test_shell_env_path_is_judged_like_the_expanded_path(self):
        import os

        from tools.coding_scope import coding_write_scope, shell_outside_reason

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            root.mkdir()
            temp = os.environ.get("TEMP") or os.environ.get("TMP") or ""
            self.assertTrue(temp)
            literal = "Set-Content -Path " + temp + "\\audit-note.txt -Value hi"
            with coding_write_scope("add a readme", coding_mode=True, workspace_root=str(root)):
                inside = shell_outside_reason("Set-Content -Path notes.txt -Value hi")
                expanded = shell_outside_reason(literal)
                env = shell_outside_reason("Set-Content -Path $env:TEMP\\audit-note.txt -Value hi")
                percent = shell_outside_reason("Set-Content -Path %TEMP%\\audit-note.txt -Value hi")
            self.assertIsNone(inside)
            self.assertIsNotNone(expanded)
            self.assertIsNotNone(env)
            self.assertIsNotNone(percent)

    def test_shell_dotdot_write_is_refused(self):
        from tools.coding_scope import coding_write_scope
        from tools.shell_runner import run_shell_command

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            root.mkdir()
            with (
                patch("tools.shell_runner.is_shell_enabled", return_value=True),
                patch("tools.win_subprocess.popen_hidden", side_effect=AssertionError("shell ran")),
                coding_write_scope("add a readme", coding_mode=True, workspace_root=str(root)),
            ):
                result = run_shell_command(r"Set-Content -Path ..\outside.txt -Value hi")
            self.assertIn("open folder", result.get("error") or "")

    def test_shell_io_file_write_outside_the_folder_is_refused(self):
        from tools.coding_scope import coding_write_scope
        from tools.shell_runner import run_shell_command

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            other = Path(td) / "other"
            root.mkdir()
            other.mkdir()
            target = other / "note.txt"
            with (
                patch("tools.shell_runner.is_shell_enabled", return_value=True),
                patch("tools.win_subprocess.popen_hidden", side_effect=AssertionError("shell ran")),
                coding_write_scope("add a readme", coding_mode=True, workspace_root=str(root)),
            ):
                result = run_shell_command(f"[IO.File]::WriteAllText('{target}', 'hi')")
            self.assertIn("open folder", result.get("error") or "")
            self.assertFalse(target.exists())

    def test_worktrees_beside_the_folder_need_an_explicit_place(self):
        from agents.swe_tools import dispatch
        from tools.coding_scope import coding_write_scope, outside_write_reason
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            root.mkdir()
            ws = OverlayWorkspace(root)
            sample = str(root.parent / "proj-wt-0")
            with coding_write_scope("fix the bug", coding_mode=True, workspace_root=str(root)):
                refused = dispatch(ws, "fan_worktrees", {"count": 1}, run_id="r", plan=[])
            self.assertFalse(refused.get("ok"), refused)
            self.assertIn("open folder", refused.get("error") or "")
            with coding_write_scope(
                "put the worktrees next to the project", coding_mode=True, workspace_root=str(root)
            ):
                self.assertIsNone(outside_write_reason(sample))

    def test_task_spec_keeps_the_exception(self):
        from agents.task_spec import build_task_spec

        spec = build_task_spec(
            "add a file",
            {"agents": [{"agent": "coding", "goal": "add a file"}]},
            coding_mode=True,
            workspace_root="D:/proj",
        )
        text = " ".join(spec["constraints"])
        self.assertIn("unless the user names another location", text)


if __name__ == "__main__":
    unittest.main()
