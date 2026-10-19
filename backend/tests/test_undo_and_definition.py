"""Combined undo and Python go-to-definition."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class DefinitionTests(unittest.TestCase):
    def test_finds_the_function_declared_above_the_call(self):
        from tools.prometheus_pylsp import find_definition

        source = "def greet():\n    return 1\n\nx = greet()\n"
        hit = find_definition(source, 4, 5)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["name"], "greet")
        self.assertEqual(hit["line"], 1)


class UndoPromptTests(unittest.TestCase):
    def test_restore_files_and_return_the_prompt(self):
        from agents.run_control import record_checkpoint
        from memory.chat_log import append_chat_log, undo_to_prompt
        import memory.chat_log as chat_log
        from tools import workspace_io

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            chats = root / "chats"
            ws.mkdir()
            chats.mkdir()
            (ws / "a.txt").write_text("changed", encoding="utf-8")
            with (
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("agents.run_control.chats_dir", return_value=chats),
                patch("tools.workspace_io.get_workspace_root", return_value=str(ws)),
            ):
                chat_log._CHATS_ROOT = None
                chat_log._CHATS_ROOT_KEY = None
                workspace_io._clear_ws_caches()
                append_chat_log("user", "rename the greeting", "undo1")
                record_checkpoint(
                    "runundo",
                    kind="overlay_turn",
                    summary="edit a.txt",
                    payload={"a.txt": {"before": "hello\n", "after": "changed"}},
                )
                append_chat_log("assistant", "done", "undo1")
                result = undo_to_prompt("undo1", 0, apply=True)
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(result.get("prompt"), "rename the greeting")
            self.assertIn("a.txt", result.get("restored") or [])
            self.assertEqual((ws / "a.txt").read_text(encoding="utf-8"), "hello\n")


if __name__ == "__main__":
    unittest.main()
