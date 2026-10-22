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

    def test_a_notebook_image_is_not_held(self):
        import json as jsonlib

        from tools.product_wave2 import notebook_text

        seen: dict[str, str] = {}
        real_loads = jsonlib.loads

        def wrapped(text, *args, **kwargs):
            if isinstance(text, str):
                seen["text"] = text
            return real_loads(text, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            nb = Path(td) / "notes.ipynb"
            image = ("A" * 40) + "SECRET-TAIL"
            nb.write_text(
                '{"cells":[{"cell_type":"code","source":"KEEP\\n","outputs":'
                '[{"text":"1\\n"},{"data":{"image/png":"' + image + '"}}]}]}',
                encoding="utf-8",
            )
            with (
                patch("tools.product_wave2._NOTEBOOK_FULL_MAX", 20),
                patch("tools.product_wave2._NOTEBOOK_STRING_MAX", 20),
                patch("tools.product_wave2.json.loads", wrapped),
            ):
                parsed = notebook_text(nb)
        self.assertTrue(parsed["ok"])
        self.assertIn("KEEP", parsed["cells"][0]["source"])
        self.assertIn("1", parsed["cells"][0]["output"])
        self.assertNotIn("SECRET-TAIL", seen["text"])
        self.assertLess(len(seen["text"]), 200)

    def test_a_huge_notebook_is_not_loaded(self):
        from tools.product_wave2 import edit_notebook_cell, notebook_text

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "notes.ipynb" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            nb = Path(td) / "notes.ipynb"
            nb.write_text('{"cells":[{"source":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}]}', encoding="utf-8")
            before = nb.read_bytes()
            with patch("tools.product_wave2._NOTEBOOK_FILE_MAX", 40), patch.object(Path, "open", wrapped):
                parsed = notebook_text(nb)
                edited = edit_notebook_cell(nb, 0, "print(2)\n")
            after = nb.read_bytes()
        self.assertFalse(parsed["ok"])
        self.assertFalse(edited["ok"])
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertNotIn("SECRET-TAIL", str(parsed) + str(edited))

    def test_ai_comment_scan_stops_before_the_tail(self):
        from tools.product_wave2 import find_ai_comments

        seen = {"n": 0}
        real_open = Path.open

        class _Stop:
            def __init__(self, raw):
                self.raw = raw

            def readline(self, limit=-1):
                data = self.raw.readline(limit)
                seen["n"] = max(seen["n"], self.raw.tell())
                return data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.raw.close()
                return False

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.name == "scan.py":
                return _Stop(raw)
            return raw

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scan.py").write_text("# AI! keep\n" + ("A" * 40_000) + "SECRET-TAIL\n", encoding="utf-8")
            with patch.object(Path, "open", wrapped):
                comments = find_ai_comments(root, limit=1)
        self.assertEqual(len(comments), 1)
        self.assertIn("keep", comments[0]["text"])
        self.assertNotIn("SECRET-TAIL", comments[0]["text"])
        self.assertLess(seen["n"], 1000)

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

    def test_a_huge_launch_pointer_is_not_read(self):
        from custom_agents.launch import launched_agent_id

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "cli-agent.txt" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "cli-agent.txt"
            path.write_text("abc", encoding="utf-8")
            with patch("custom_agents.launch.data_root", return_value=root):
                self.assertEqual(launched_agent_id(), "abc")
                path.write_text("KEEP" + ("A" * 80) + "SECRET-TAIL", encoding="utf-8")
                before = path.read_bytes()
                with (
                    patch("custom_agents.launch._LAUNCH_ID_MAX", 40),
                    patch.object(Path, "open", wrapped),
                ):
                    found = launched_agent_id()
                after = path.read_bytes()
        self.assertEqual(found, "")
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertNotIn("SECRET-TAIL", found)


if __name__ == "__main__":
    unittest.main()
