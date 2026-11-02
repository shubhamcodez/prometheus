"""Large prompt bodies become an artifact id. The id still loads the full text."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memory.tokens import estimate_tokens


class ArtifactContextTests(unittest.TestCase):
    def test_handle_is_shorter_and_still_loads(self):
        from tools.artifact_store import prompt_handle, read_artifact

        tool_result = '{"ok": true, "stdout": "' + ("line of tool output\n" * 350) + '"}'
        tree = "\n".join(f"src/pkg/module_{i:03d}.py" for i in range(160))
        with tempfile.TemporaryDirectory() as td:
            with patch("tools.artifact_store.data_root", return_value=Path(td)):
                tool_stub = prompt_handle(tool_result, name="step-1-read_file.json", run_id="run1")
                tree_stub = prompt_handle(tree, name="workspace-tree.txt", run_id="run1")
                loaded = read_artifact("step-1-read_file.json", run_id="run1", max_chars=len(tool_result) + 10)
                loaded_tree = read_artifact("workspace-tree.txt", run_id="run1", max_chars=len(tree) + 10)
        self.assertLess(estimate_tokens(tool_stub), estimate_tokens(tool_result) // 5)
        self.assertLess(estimate_tokens(tree_stub), estimate_tokens(tree) // 2)
        self.assertIn("artifact://run1/step-1-read_file.json", tool_stub)
        self.assertEqual(loaded.get("content"), tool_result)
        self.assertFalse(loaded.get("truncated"))
        self.assertEqual(loaded_tree.get("content"), tree)
        self.assertNotIn("c01", tool_stub)
        self.assertNotIn("read_chunks", tool_stub)

    def test_coding_catalog_opens_an_artifact_uri(self):
        from agents.swe_tools import catalog_prompt, dispatch
        from tools.artifact_store import write_artifact
        from tools.overlay_workspace import OverlayWorkspace

        body = "FULL-BODY\n" + ("x" * 1200)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proj").mkdir()
            with patch("tools.artifact_store.data_root", return_value=root):
                with patch("config.get_context_pack_mode", return_value="off"):
                    saved = write_artifact("notes.md", body, run_id="run1")
                    ws = OverlayWorkspace(root / "proj")
                    opened = dispatch(
                        ws,
                        "read_note",
                        {"name": saved["uri"]},
                        run_id="run1",
                        plan=[],
                    )
        catalog = catalog_prompt()
        self.assertIn("read_note", catalog)
        self.assertNotIn("read_chunks", catalog)
        self.assertTrue(opened.get("ok"), opened)
        self.assertIn("FULL-BODY", opened.get("content") or "")

    def test_coding_read_note_query_packs_long_body(self):
        from agents.swe_tools import dispatch
        from tools.artifact_store import write_artifact
        from tools.overlay_workspace import OverlayWorkspace

        filler = "\n\n".join(
            f"Filler notes for module {i:02d} with no result and extra padding text."
            for i in range(30)
        )
        body = (
            "Build report section naming the result code.\nVERDICT-82\n\n"
            f"{filler}\n\n"
            "Validation notes include the expected rate.\n0.0825\n"
        )
        self.assertGreater(len(body), 900)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proj").mkdir()
            with patch("tools.artifact_store.data_root", return_value=root):
                with patch("config.get_context_pack_mode", return_value="query_pack"):
                    saved = write_artifact("notes.md", body, run_id="run1")
                    ws = OverlayWorkspace(root / "proj")
                    opened = dispatch(
                        ws,
                        "read_note",
                        {"name": saved["uri"]},
                        run_id="run1",
                        plan=[],
                        context_query="What release code and expected rate?",
                    )
        self.assertTrue(opened.get("ok"), opened)
        self.assertTrue(opened.get("packed"), opened)
        content = opened.get("content") or ""
        self.assertIn("VERDICT-82", content)
        self.assertIn("0.0825", content)
        self.assertLess(len(content), len(body))

    def test_chat_history_spills_and_a_later_turn_loads_it(self):
        from memory.prompt_assembly import assemble_turn_context
        from tools.runner import run_tools_for_turn

        long_turn = "Earlier report:\n" + ("detail line about the project\n" * 80)
        history = [
            {"role": "user", "content": "what happened"},
            {"role": "assistant", "content": long_turn},
        ]
        with tempfile.TemporaryDirectory() as td:
            with patch("tools.artifact_store.data_root", return_value=Path(td)):
                pack = assemble_turn_context(user_message="show the rest", history=history)
                block, tool = run_tools_for_turn(
                    "show the rest",
                    recent_turns=pack.history,
                )
        shown = pack.history[-1]["content"]
        self.assertLess(len(shown), len(long_turn) // 4)
        self.assertIn("artifact://chat/", shown)
        self.assertEqual(pack.stats["history"].get("artifacts_spilled"), 1)
        self.assertIn("artifact://", pack.system)
        self.assertNotIn("stored as chunks", pack.system.lower())
        self.assertIn("Earlier report:", block)
        self.assertEqual((tool or {}).get("name"), "read_note")
        self.assertEqual(pack.user_message, "show the rest")
        before = estimate_tokens(long_turn)
        after = estimate_tokens(shown)
        self.assertLess(after, before // 4)

    def test_chat_runner_query_packs_long_stored_note(self):
        from tools.artifact_store import write_artifact
        from tools.runner import run_tools_for_turn

        filler = "\n\n".join(
            f"Filler notes for module {i:02d} with no result and extra padding text."
            for i in range(30)
        )
        body = (
            "Build report section naming the result code.\nVERDICT-82\n\n"
            f"{filler}\n\n"
            "Validation notes include the expected rate.\n0.0825\n"
        )
        self.assertGreater(len(body), 900)
        with tempfile.TemporaryDirectory() as td:
            with patch("tools.artifact_store.data_root", return_value=Path(td)):
                with patch("config.get_context_pack_mode", return_value="query_pack"):
                    saved = write_artifact("long.txt", body, run_id="chat")
                    block, tool = run_tools_for_turn(
                        f"What code and rate? {saved['uri']}",
                        recent_turns=[],
                    )
        self.assertEqual((tool or {}).get("name"), "read_note")
        self.assertIn("query_pack", block)
        self.assertIn("VERDICT-82", block)
        self.assertIn("0.0825", block)
        self.assertLess(len(block), len(body) + 80)


if __name__ == "__main__":
    unittest.main()
