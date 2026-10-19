"""Observability writes to prometheus-observability; agent steps persist."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ObservabilityPathTests(unittest.TestCase):
    def test_canonical_dir_is_prometheus(self):
        from observability.config import obs_dir

        self.assertTrue(str(obs_dir()).replace("\\", "/").endswith("prometheus-observability"))

    def test_logs_actions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("observability.config._root", return_value=root):
                from observability.config import ensure_dirs, obs_dir
                from observability.actions import list_actions, log_agent_action

                ensure_dirs()
                log_agent_action(
                    step=2,
                    action="click",
                    description="Play Online",
                    thought="start a game",
                    result="Clicked at (1, 2)",
                    done=False,
                    agent="desktop",
                )
                acts = list_actions(limit=10)
                self.assertTrue(acts)
                self.assertEqual(acts[-1]["action"], "click")
                self.assertEqual(acts[-1]["description"], "Play Online")
                action_file = obs_dir() / "traces" / "actions.jsonl"
                self.assertTrue(action_file.exists())


if __name__ == "__main__":
    unittest.main()
