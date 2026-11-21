"""PR-03 / F03 / F04: shell deny-unknown classifier and read-only host-exec containment."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ShellPermissionClassifierTests(unittest.TestCase):
    def test_known_reads_stay_read(self):
        from agents.hitl import classify_shell_command

        for cmd in (
            "ls -la",
            "git status",
            "git -C repo status",
            "Get-Date",
            "whoami",
            "git stash list",
        ):
            self.assertEqual(classify_shell_command(cmd), "read", cmd)

    def test_known_writes_are_write(self):
        from agents.hitl import classify_shell_command

        for cmd in (
            "mkdir out",
            "git commit -m msg",
            "pip install requests",
            "python setup.py install",
            "sed -i s/a/b/ f.py",
            "echo hi > notes.txt",
        ):
            self.assertEqual(classify_shell_command(cmd), "write", cmd)

    def test_destructive_and_publish_are_high_impact(self):
        from agents.hitl import classify_shell_command

        for cmd in (
            "rm -rf temp",
            "Remove-Item -Recurse foo",
            "git push origin main",
            "shutdown /s",
        ):
            self.assertEqual(classify_shell_command(cmd), "high_impact", cmd)

    def test_unknown_command_is_not_read(self):
        """TC-0248 / V4-PM-06: deny-unknown — never auto-classify as read."""
        from agents.hitl import classify_shell_command

        for cmd in (
            "my-custom-mutator --wipe",
            "fancytool apply --in-place",
            "totally-unknown",
            "git mystery-subcommand",
        ):
            risk = classify_shell_command(cmd)
            self.assertNotEqual(risk, "read", cmd)
            self.assertEqual(risk, "high_impact", cmd)

    def test_substring_bait_does_not_false_read_mutating_tokens(self):
        """Former substring classifier could miss mutators that lack rm/del hints."""
        from agents.hitl import classify_shell_command

        # touch / chmod / tee were not on the old hint list → falsely "read"
        self.assertEqual(classify_shell_command("touch newfile.txt"), "write")
        self.assertEqual(classify_shell_command("chmod 777 secret"), "high_impact")
        self.assertEqual(classify_shell_command("tee out.log"), "write")

    def test_low_risk_auto_requires_approval_for_unknown(self):
        from agents.hitl import maybe_gate_shell

        def boom():
            raise AssertionError("unknown command must not auto-run")

        with (
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.hitl.get_autonomy_level", return_value="low_risk_auto"),
            patch("config.in_quiet_hours", return_value=False),
            tempfile.TemporaryDirectory() as td,
            patch("agents.hitl._pending_path", return_value=Path(td) / "pending.json"),
            patch("agents.hitl._LOADED", True),
            patch("agents.hitl._PENDING", {}),
        ):
            out = maybe_gate_shell("obscure-mutator --apply", execute=boom)
        self.assertTrue(out.get("pending_approval"), out)
        self.assertFalse(out.get("ok"))


class HostExecModeGateTests(unittest.TestCase):
    """Mode × entry-point negative probes (F04 / I-01 / I-03)."""

    def test_ask_plan_architect_draft_block_host_exec_kind(self):
        from agents.execution_policy import assert_allowed

        for mode in ("ask", "plan", "architect", "draft"):
            with patch("agents.execution_policy.get_run_mode", return_value=mode):
                self.assertIsNotNone(assert_allowed("host_exec"), mode)

    def test_agent_allows_host_exec(self):
        from agents.execution_policy import assert_allowed

        with patch("agents.execution_policy.get_run_mode", return_value="agent"):
            self.assertIsNone(assert_allowed("host_exec"))

    def test_feature_flag_reopens_readonly_host_exec(self):
        from agents.execution_policy import assert_allowed

        env = {**os.environ, "PROMETHEUS_ALLOW_READONLY_HOST_EXEC": "1"}
        with (
            patch.dict(os.environ, env, clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
        ):
            self.assertIsNone(assert_allowed("host_exec"))

    def test_workspace_run_blocked_in_readonly_modes(self):
        from tools.workspace_run import run_tree_file

        def boom(*_a, **_k):
            raise AssertionError("spawn must not run in read-only mode")

        with tempfile.TemporaryDirectory() as td:
            Path(td, "x.py").write_text("print(1)\n", encoding="utf-8")
            for mode in ("ask", "plan", "architect", "draft"):
                with (
                    patch("agents.execution_policy.get_run_mode", return_value=mode),
                    patch("tools.code_exec.spawn_limited", side_effect=boom),
                ):
                    out = run_tree_file(Path(td), "x.py", timeout_sec=5)
                self.assertFalse(out.get("ok"), mode)
                self.assertIn("mode", (out.get("error") or "").lower(), mode)

    def test_workspace_run_allowed_in_agent(self):
        from tools.workspace_run import run_tree_file

        with tempfile.TemporaryDirectory() as td:
            Path(td, "x.py").write_text("print('ok')\n", encoding="utf-8")
            with (
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
                patch(
                    "tools.code_exec.spawn_limited",
                    return_value={"ok": True, "returncode": 0, "stdout": "ok\n", "stderr": ""},
                ),
            ):
                out = run_tree_file(Path(td), "x.py", timeout_sec=5)
            self.assertTrue(out.get("ok"), out)

    def test_run_tests_blocked_in_architect(self):
        from tools.diagnostics import run_python_tests
        from tools.overlay_workspace import OverlayWorkspace

        def boom(*_a, **_k):
            raise AssertionError("pytest must not start in architect")

        with tempfile.TemporaryDirectory() as td:
            Path(td, "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
            with (
                patch("agents.execution_policy.get_run_mode", return_value="architect"),
                patch("tools.win_subprocess.popen_hidden", side_effect=boom),
                patch("tools.diagnostics._worker_request", side_effect=boom),
            ):
                out = run_python_tests(OverlayWorkspace(td))
            self.assertTrue(out.get("blocked") or out.get("skipped"), out)
            self.assertFalse(out.get("passed"))
            self.assertIn("Architect", out.get("error") or "")

    def test_ide_run_api_blocked_in_ask(self):
        import asyncio

        from main import WorkspaceRunRequest, api_workspace_run

        def boom(*_a, **_k):
            raise AssertionError("IDE Run must not start under Ask")

        async def invoke():
            return await api_workspace_run(WorkspaceRunRequest(rel_path="hi.py", timeout_sec=5))

        with (
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
            patch("tools.workspace_run.run_workspace_file", side_effect=boom),
            patch("agents.run_control.start_run", side_effect=boom),
        ):
            out = asyncio.run(invoke())
        self.assertFalse(out.get("ok"))
        self.assertTrue(out.get("blocked"))
        self.assertIn("Ask", out.get("error") or "")

    def test_swe_run_file_blocked_in_ask(self):
        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace

        def boom(*_a, **_k):
            raise AssertionError("run_file must not spawn under Ask")

        with tempfile.TemporaryDirectory() as td:
            Path(td, "tool.py").write_text("print(1)\n", encoding="utf-8")
            with (
                patch("agents.execution_policy.get_run_mode", return_value="ask"),
                patch("tools.code_exec.spawn_limited", side_effect=boom),
            ):
                out = dispatch(
                    OverlayWorkspace(td),
                    "run_file",
                    {"path": "tool.py"},
                    run_id="r",
                    plan=[],
                    allow_writes=False,
                )
            self.assertFalse(out.get("ok"), out)
            self.assertIn("Ask", out.get("error") or "")

    def test_pty_session_still_blocked_in_ask(self):
        from tools.shell_runner import start_shell_session

        def boom(*_a, **_k):
            raise AssertionError("PTY must not open under Ask")

        with (
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
            patch("tools.shell_runner.is_shell_enabled", return_value=True),
            patch("tools.pty_host.open_pty_host", side_effect=boom),
        ):
            out = start_shell_session()
        self.assertFalse(out.get("ok"))
        self.assertTrue(out.get("blocked"))


if __name__ == "__main__":
    unittest.main()
