"""Quiet progress strip labels and clipped SSE payloads."""
from __future__ import annotations

import unittest
from unittest.mock import patch


class ProgressStripTests(unittest.TestCase):
    def test_names_the_file_being_read(self):
        from agents.progress_strip import summarize_step

        out = summarize_step(
            step=3,
            action="read_file",
            description="Read backend/agents/router.py for the gate",
            result='{"ok": true, "path": "backend/agents/router.py"}',
        )
        self.assertIn("Reading", out["label"])
        self.assertIn("router.py", out["label"])
        self.assertIn("step 3", out["label"])
        self.assertEqual(out["live_status"], out["label"])

    def test_run_tests_stays_short(self):
        from agents.progress_strip import summarize_step

        out = summarize_step(
            action="run_tests",
            description="pytest -q",
            result="...." + ("x" * 5000),
        )
        self.assertEqual(out["label"], "Running tests")
        self.assertLessEqual(len(out["detail"]), 200)

    def test_clips_sse_result(self):
        from agents.progress_strip import clip_result_for_sse, progress_payload_for_sse

        huge = "line\n" * 2000
        clipped = clip_result_for_sse(huge, limit=120)
        self.assertIsNotNone(clipped)
        self.assertLessEqual(len(clipped), 120)
        body = progress_payload_for_sse(
            step=2,
            thought="looking",
            action="grep",
            description='search "deny_if_blocked" in agents/',
            result=huge,
            done=False,
        )
        self.assertEqual(body["type"], "agent_step")
        self.assertIn("label", body)
        self.assertLessEqual(len(body.get("result") or ""), 400)

    def test_agent_step_sse_sets_live_status(self):
        from main import _agent_step_for_sse

        with patch("agents.run_control.set_live_status") as set_status, patch(
            "agents.run_control.current_run_id", return_value="run-1"
        ):
            body = _agent_step_for_sse(
                {
                    "step": 1,
                    "thought": "",
                    "action": "apply_patch",
                    "description": "Patch frontend/src/App.jsx",
                    "result": "ok",
                    "done": False,
                }
            )
        self.assertIn("App.jsx", body["label"])
        set_status.assert_called()
        self.assertEqual(set_status.call_args[0][0], "run-1")


class QuietProgressSettingsTests(unittest.TestCase):
    def test_defaults_on(self):
        import tempfile
        from pathlib import Path
        from config import get_quiet_progress, set_quiet_progress

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = root / "prometheus-config.yaml"
            with (
                patch("config.data_root", return_value=root),
                patch("config.CONFIG_YAML", cfg),
                patch("config._CONFIG_CACHE", None),
                patch("config._CONFIG_CACHE_STAMP", None),
            ):
                self.assertTrue(get_quiet_progress()["enabled"])
                saved = set_quiet_progress(enabled=False)
                self.assertFalse(saved["enabled"])


if __name__ == "__main__":
    unittest.main()
