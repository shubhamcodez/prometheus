"""Coding-agent script runs stay inside the workspace."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ScriptCommandTests(unittest.TestCase):
    def test_a_path_outside_the_workspace_is_rejected(self) -> None:
        from coding_v2.commands import ScriptRequest, run_script

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            outside = Path(tmp) / "outside.txt"
            escaped = run_script(ScriptRequest(cwd=str(root), rel_path="../outside.py", timeout_sec=5))
            absolute = run_script(ScriptRequest(cwd=str(root), rel_path=str(outside), timeout_sec=5))
            self.assertEqual(escaped.status, "rejected")
            self.assertEqual(absolute.status, "rejected")
            self.assertIsNone(escaped.exit_code)
            self.assertFalse(outside.exists())
            self.assertFalse((root / ".prometheus").exists())

    def test_a_failed_sandbox_job_does_not_report_success(self) -> None:
        from tools.python_sandbox import run_sandboxed_python

        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "ran.txt"
            code = (
                "import time\n"
                "time.sleep(30)\n"
                f"open(r'{marker}', 'w', encoding='utf-8').write('ran')\n"
            )
            with patch("tools.code_exec._assign_job", return_value=False):
                result = run_sandboxed_python(code, timeout_sec=10)
            self.assertFalse(result.get("ok"), result)
            self.assertNotEqual(result.get("returncode"), 0)
            self.assertFalse(marker.exists())

    def test_a_failed_job_assignment_does_not_run_the_child(self) -> None:
        from coding_v2.commands import ScriptRequest, run_script

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "ran.txt"
            (root / "slow.py").write_text(
                "import time\n"
                "time.sleep(30)\n"
                f"open(r'{marker}', 'w', encoding='utf-8').write('ran')\n",
                encoding="utf-8",
            )
            with patch("tools.code_exec._assign_job", return_value=False):
                result = run_script(ScriptRequest(cwd=str(root), rel_path="slow.py", timeout_sec=10))
            self.assertIn(result.status, ("blocked", "failed"))
            self.assertNotEqual(result.exit_code, 0)
            self.assertFalse(result.status == "completed" and result.exit_code == 0)
            self.assertFalse(marker.exists())

    def test_a_missing_file_is_not_a_timeout(self) -> None:
        from coding_v2.commands import ScriptRequest, run_script

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run_script(ScriptRequest(cwd=str(root), rel_path="missing.py", timeout_sec=5))
            self.assertNotEqual(result.failure_category, "timeout")
            self.assertEqual(result.failure_category, "spawn_failure")
            self.assertFalse(result.exit_code == 0 and result.status == "completed")

    def test_a_script_inside_the_workspace_reports_its_exit_code(self) -> None:
        from coding_v2.commands import ScriptRequest, run_script

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ok.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
            result = run_script(ScriptRequest(cwd=str(root), rel_path="ok.py", timeout_sec=20))
            self.assertEqual(result.status, "completed", result)
            self.assertEqual(result.exit_code, 0)
            self.assertLessEqual(len(result.stdout), 8_000)
            self.assertLessEqual(len(result.stderr), 4_000)

    def test_swe_run_file_stays_inside_the_workspace(self) -> None:
        from agents.swe_tools import _run_project_file
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            outside = Path(tmp) / "outside.txt"
            outside.write_bytes(b"keep\n")
            (root / "ok.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
            ws = OverlayWorkspace(root)
            ran = _run_project_file(ws, {"path": "ok.py"})
            self.assertEqual(ran.get("returncode"), 0, ran)
            self.assertTrue(ran.get("ok"), ran)
            escaped = _run_project_file(ws, {"path": "../outside.py"})
            self.assertFalse(escaped.get("ok"), escaped)
            self.assertEqual(outside.read_bytes(), b"keep\n")
            self.assertFalse((Path(tmp) / "outside.py").exists())
            link = root / "alias.py"
            try:
                link.symlink_to(outside)
            except OSError:
                return
            linked = _run_project_file(ws, {"path": "alias.py"})
            self.assertFalse(linked.get("ok"), linked)
            self.assertEqual(outside.read_bytes(), b"keep\n")

    def test_ask_runs_a_script_and_does_not_repair_it(self) -> None:
        from agents.coding_agent import run_coding_agent

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "train_check.py"
            original = b"value = 1\n\nprint(valu())\n"
            target.write_bytes(original)
            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                reply, _tool = run_coding_agent(
                    "fix train_check.py",
                    api_key="",
                    workspace_root=str(root),
                    coding_mode=True,
                )
            self.assertEqual(target.read_bytes(), original)
            self.assertIn("NameError", reply)
            self.assertNotIn("Replaced", reply)


if __name__ == "__main__":
    unittest.main()
