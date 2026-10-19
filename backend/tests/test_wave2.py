"""Notebook text, AI comments, chat encryption, architect mode, and CLI agent launch."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class Wave2Tests(unittest.TestCase):
    def test_notebook_includes_output_and_ai_comments(self):
        from tools.product_wave2 import find_ai_comments, notebook_text

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            nb = root / "notes.ipynb"
            nb.write_text(
                json.dumps(
                    {
                        "cells": [
                            {
                                "cell_type": "code",
                                "source": ["print(1)\n"],
                                "outputs": [{"text": ["1\n"]}],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (root / "app.py").write_text("x = 1\n# rename this AI!\n# why AI?\n", encoding="utf-8")
            (root / "mid.py").write_text("# AI! rename the helper\n", encoding="utf-8")
            (root / "big.py").write_text("# AI! hidden\n" + ("x" * 120_000), encoding="utf-8")
            parsed = notebook_text(nb)
            comments = find_ai_comments(root)
        self.assertTrue(parsed["ok"])
        self.assertIn("print(1)", parsed["cells"][0]["source"])
        self.assertIn("1", parsed["cells"][0]["output"])
        kinds = {row["kind"] for row in comments}
        texts = {row["text"] for row in comments}
        self.assertEqual(kinds, {"edit", "ask"})
        self.assertIn("# AI! rename the helper", texts)
        self.assertNotIn("# AI! hidden", texts)

    def test_encrypted_chat_roundtrip(self):
        import memory.chat_log as chat_log

        with tempfile.TemporaryDirectory() as td:
            chats = Path(td)
            with (
                patch.dict(os.environ, {"PROMETHEUS_ENCRYPT_CHATS": "1"}, clear=False),
                patch("memory.chat_log.chats_dir", return_value=chats),
            ):
                chat_log._CHATS_ROOT = None
                chat_log._CHATS_ROOT_KEY = None
                chat_log.append_chat_log("user", "secret plan", "enc1")
                chat_log.append_chat_log("assistant", "still sealed", "enc1")
                raw = (chats / "enc1.json").read_text(encoding="utf-8")
                self.assertNotIn("secret plan", raw)
                self.assertNotIn("still sealed", raw)
                self.assertEqual(raw.count("\n"), 0)
                self.assertNotIn(str(chats / "enc1.json"), chat_log._JSONL_PATHS)
                loaded = chat_log._load(chats / "enc1.json")
        self.assertEqual(loaded["messages"][0]["content"], "secret plan")
        self.assertEqual(loaded["messages"][1]["content"], "still sealed")

    def test_architect_blocks_writes(self):
        from agents.execution_policy import assert_allowed

        with patch("agents.execution_policy.get_run_mode", return_value="architect"):
            self.assertIsNotNone(assert_allowed("workspace_write"))
            self.assertIsNone(assert_allowed("read"))

    def test_launch_named_agent_without_restart(self):
        from custom_agents.launch import launch_named, launched_agent_id

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "custom_agents" / "abc"
            folder.mkdir(parents=True)
            (folder / "agent.json").write_text(
                json.dumps({"id": "abc", "name": "Analyst"}),
                encoding="utf-8",
            )
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.launch.data_root", return_value=root),
            ):
                found = launch_named("Analyst")
                self.assertEqual(found["id"], "abc")
                self.assertEqual(launched_agent_id(), "abc")


if __name__ == "__main__":
    unittest.main()
