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

    def test_named_path_does_not_authorize_a_write(self):
        from tools.coding_scope import coding_write_scope
        from tools.workspace_io import write_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            other = Path(td) / "elsewhere"
            root.mkdir()
            target = other / "report.txt"
            target.parent.mkdir()
            target.write_text("keep\n", encoding="utf-8")
            gates = self._gates(root)
            with gates[0], gates[1], gates[2], coding_write_scope(
                f"save the report to {target}",
                coding_mode=True,
                workspace_root=str(root),
            ):
                result = write_file(str(target), "nope\n")
            self.assertFalse(result.get("ok"), result)
            self.assertIn("open folder", result.get("error") or "")
            self.assertEqual(target.read_text(encoding="utf-8"), "keep\n")

    def test_desktop_phrase_does_not_authorize_a_write(self):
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
                    named = write_file(str(target), "hello\n")
                self.assertFalse(named.get("ok"), named)
                self.assertIn("open folder", named.get("error") or "")
                self.assertFalse(target.exists())
                steered = home / "Desktop" / "later.txt"
                with coding_write_scope("fix the readme", coding_mode=True, workspace_root=str(root)):
                    note_coding_request("save it on the desktop")
                    steered_result = write_file(str(steered), "later\n")
                self.assertFalse(steered_result.get("ok"), steered_result)
                self.assertFalse(steered.exists())

    def test_parent_folder_does_not_authorize_a_write(self):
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
            self.assertFalse(result.get("ok"), result)
            self.assertIn("open folder", result.get("error") or "")
            self.assertFalse(target.exists())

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
            self.assertTrue(
                Path(str(seen.get("cwd") or "")).resolve() == root.resolve(),
                (seen.get("cwd"), root),
            )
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
                named = outside_write_reason(sample)
            self.assertIsNotNone(named)
            self.assertIn("open folder", named or "")

    def test_named_absolute_and_dotdot_leave_outside_bytes_unchanged(self):
        from tools.coding_scope import coding_write_scope, explicit_outside_allowed, shell_outside_reason
        from tools.shell_runner import run_shell_command
        from tools.workspace_io import write_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            other = Path(td) / "elsewhere"
            root.mkdir()
            other.mkdir()
            named = other / "report.txt"
            climbed = Path(td) / "outside.txt"
            named.write_text("keep\n", encoding="utf-8")
            climbed.write_text("keep\n", encoding="utf-8")
            named_before = named.read_bytes()
            climbed_before = climbed.read_bytes()
            gates = self._gates(root)
            with gates[0], gates[1], gates[2], coding_write_scope(
                f"save the report to {named}",
                coding_mode=True,
                workspace_root=str(root),
            ):
                self.assertFalse(explicit_outside_allowed(str(named)))
                written = write_file(str(named), "nope\n")
                shell_reason = shell_outside_reason(f"Set-Content -Path '{named}' -Value nope")
            self.assertFalse(written.get("ok"), written)
            self.assertIn("open folder", written.get("error") or "")
            self.assertIn("open folder", shell_reason or "")
            self.assertEqual(named.read_bytes(), named_before)
            with (
                patch("tools.shell_runner.is_shell_enabled", return_value=True),
                patch("tools.win_subprocess.popen_hidden", side_effect=AssertionError("shell ran")),
                coding_write_scope("add a readme", coding_mode=True, workspace_root=str(root)),
            ):
                climbed_result = run_shell_command(r"Set-Content -Path ..\outside.txt -Value nope")
            self.assertIn("open folder", climbed_result.get("error") or "")
            self.assertEqual(climbed.read_bytes(), climbed_before)

    def test_named_outside_is_authorized_only_when_the_sandbox_freeze_is_off(self):
        import os

        from tools.coding_scope import coding_write_scope, explicit_outside_allowed, outside_write_reason
        from tools.workspace_io import write_file

        key = "PROMETHEUS_SANDBOX_ENFORCED"
        previous = os.environ.get(key)
        os.environ[key] = "0"
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td) / "proj"
                home = Path(td) / "home"
                root.mkdir()
                target = Path(td) / "elsewhere" / "report.txt"
                gates = self._gates(root)
                with gates[0], gates[1], gates[2], coding_write_scope(
                    f"save the report to {target}",
                    coding_mode=True,
                    workspace_root=str(root),
                ):
                    self.assertTrue(explicit_outside_allowed(str(target)))
                    result = write_file(str(target), "ok\n")
                self.assertTrue(result.get("ok"), result)
                self.assertEqual(target.read_text(encoding="utf-8"), "ok\n")
                desktop = home / "Desktop" / "notes.txt"
                with gates[0], gates[1], gates[2], patch("tools.coding_scope.Path.home", return_value=home):
                    with coding_write_scope(
                        "save the notes on the desktop", coding_mode=True, workspace_root=str(root)
                    ):
                        desk = write_file(str(desktop), "hello\n")
                self.assertTrue(desk.get("ok"), desk)
                self.assertEqual(desktop.read_text(encoding="utf-8"), "hello\n")
                parent = Path(td) / "copy.txt"
                with gates[0], gates[1], gates[2], coding_write_scope(
                    "put a copy in the parent folder", coding_mode=True, workspace_root=str(root)
                ):
                    copied = write_file(str(parent), "x\n")
                self.assertTrue(copied.get("ok"), copied)
                self.assertEqual(parent.read_text(encoding="utf-8"), "x\n")
                with coding_write_scope(
                    "put the worktrees next to the project", coding_mode=True, workspace_root=str(root)
                ):
                    self.assertIsNone(outside_write_reason(str(root.parent / "proj-wt-0")))
        finally:
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous

    def test_scope_prompt_does_not_offer_outside_writes_while_the_freeze_is_on(self):
        from tools.coding_scope import coding_write_scope, scope_prompt_line

        with tempfile.TemporaryDirectory() as td:
            with coding_write_scope(
                "save the notes on the desktop", coding_mode=True, workspace_root=td
            ):
                line = scope_prompt_line()
        self.assertIn("does not authorize", line)
        self.assertNotIn("only when the user names that location", line)
        self.assertIn("inside this folder", line)

    def test_scope_prompt_names_a_location_only_when_the_sandbox_freeze_is_off(self):
        import os

        from tools.coding_scope import coding_write_scope, scope_prompt_line

        key = "PROMETHEUS_SANDBOX_ENFORCED"
        previous = os.environ.get(key)
        os.environ[key] = "0"
        try:
            with tempfile.TemporaryDirectory() as td:
                with coding_write_scope("save the notes on the desktop", coding_mode=True, workspace_root=td):
                    line = scope_prompt_line()
            self.assertIn("Write somewhere else only when the user names that location.", line)
        finally:
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous

    def test_task_spec_does_not_invite_an_outside_write(self):
        from agents.task_spec import build_task_spec

        spec = build_task_spec(
            "add a file",
            {"agents": [{"agent": "coding", "goal": "add a file"}]},
            coding_mode=True,
            workspace_root="D:/proj",
        )
        text = " ".join(spec["constraints"] + spec["success_criteria"])
        self.assertIn("does not authorize", text)
        self.assertNotIn("names another location", text)
        self.assertNotIn("named another location", text)


if __name__ == "__main__":
    unittest.main()
