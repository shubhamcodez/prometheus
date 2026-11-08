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
                patch("agents.execution_policy.get_run_mode", return_value="agent"),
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
                (ws / "notes.txt").write_text("unrelated\n", encoding="utf-8")
                preview = undo_to_prompt("undo1", 0, apply=False)
                self.assertFalse(preview.get("applied"))
                self.assertIn("a.txt", preview.get("files") or [])
                self.assertEqual((ws / "a.txt").read_text(encoding="utf-8"), "changed")
                self.assertEqual((ws / "notes.txt").read_text(encoding="utf-8"), "unrelated\n")
                result = undo_to_prompt("undo1", 0, apply=True)
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(result.get("prompt"), "rename the greeting")
            self.assertIn("a.txt", result.get("restored") or [])
            self.assertEqual((ws / "a.txt").read_text(encoding="utf-8"), "hello\n")
            self.assertEqual((ws / "notes.txt").read_text(encoding="utf-8"), "unrelated\n")

    def test_an_old_checkpoint_payload_is_not_loaded(self):
        import json

        from agents.run_control import undo_files_since

        reads: list[str] = []
        real_read = Path.read_text

        def wrapped(self, *args, **kwargs):
            if self.name == "cp_old.json":
                reads.append(self.name)
            return real_read(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "checkpoints" / "run1"
            folder.mkdir(parents=True)
            (folder / "cp_old.json").write_text(
                json.dumps(
                    {
                        "id": "cp_old",
                        "run_id": "run1",
                        "kind": "workspace_write",
                        "summary": "old",
                        "created_at": 1,
                        "payload": {"path": "old.txt", "before": "SECRET-TAIL" + ("A" * 5_000)},
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            (folder / "cp_new.json").write_text(
                json.dumps(
                    {
                        "id": "cp_new",
                        "run_id": "run1",
                        "kind": "workspace_write",
                        "summary": "new",
                        "created_at": 10,
                        "payload": {"path": "note.txt", "before": "keep"},
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            with (
                patch("agents.run_control.chats_dir", return_value=root),
                patch("agents.run_control._CP_HEAD", 300),
                patch.object(Path, "read_text", wrapped),
            ):
                result = undo_files_since(5)
        self.assertEqual(result.get("files"), ["note.txt"])
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(result))


if __name__ == "__main__":
    unittest.main()
