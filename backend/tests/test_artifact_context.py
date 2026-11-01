"""Large prompt chunks become an artifact id. The id still loads the full text."""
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
        print(
            f"tool {estimate_tokens(tool_result)} -> {estimate_tokens(tool_stub)} tokens; "
            f"tree {estimate_tokens(tree)} -> {estimate_tokens(tree_stub)} tokens"
        )

    def test_coding_catalog_opens_an_artifact_uri(self):
        from agents.swe_tools import catalog_prompt, dispatch
        from tools.artifact_store import write_artifact
        from tools.overlay_workspace import OverlayWorkspace

        body = "FULL-BODY\n" + ("x" * 1200)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proj").mkdir()
            with patch("tools.artifact_store.data_root", return_value=root):
                saved = write_artifact("notes.md", body, run_id="run1")
                ws = OverlayWorkspace(root / "proj")
                opened = dispatch(
                    ws,
                    "read_note",
                    {"name": saved["uri"]},
                    run_id="run1",
                    plan=[],
                )
        self.assertIn("read_note", catalog_prompt())
        self.assertIn("read_chunks", catalog_prompt())
        self.assertTrue(opened.get("ok"), opened)
        self.assertIn("FULL-BODY", opened.get("content") or "")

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
        self.assertIn("artifact://chat/", shown)
        self.assertIn("chunks", pack.system)
        self.assertIn("Earlier report:", block)
        self.assertEqual((tool or {}).get("name"), "read_note")
        self.assertEqual(pack.user_message, "show the rest")
        before = estimate_tokens(long_turn)
        after = estimate_tokens(shown)
        self.assertLess(after, before // 4)
        print(f"chat turn {before} -> {after} tokens")

    def test_agent_opens_the_chunks_it_picks(self):
        from tools.artifact_store import prompt_handle, read_chunks
        from tools.chunk_lookup import gather_long_turns, open_relevant

        def block(lead: str, secret: str = "") -> str:
            core = lead.rstrip() + "\n" + ("y" * 80) + "\n" + (secret + "\n" if secret else "")
            if len(core) > 799:
                return core[:799] + "\n"
            return core + ("y" * (799 - len(core))) + "\n"

        pieces = [block("This chunk states the release code.", "VERDICT-82")]
        pieces.extend(block(f"ONLY-FILLER-{i}.") for i in range(2, 15))
        pieces.append(block("This chunk states the expected rate.", "0.0825"))
        document = "".join(pieces)
        with tempfile.TemporaryDirectory() as td:
            with patch("tools.artifact_store.data_root", return_value=Path(td)):
                catalog = prompt_handle(document, name="report.txt", run_id="run1")
                opened = open_relevant(
                    "What result code and expected rate does the text report?",
                    catalog,
                    complete=lambda _messages: '{"chunks":["c01","c15"]}',
                )
                loaded = read_chunks("report.txt", ["c01", "c15"], run_id="run1")
                gathered = gather_long_turns(
                    "What is the release code and the expected rate?",
                    [{"role": "assistant", "content": document}],
                    complete=lambda _messages: '{"chunks":["c01","c15"]}',
                )
        self.assertIn("c01", catalog)
        self.assertIn("c15", catalog)
        self.assertNotIn("VERDICT-82", catalog)
        self.assertNotIn("0.0825", catalog)
        self.assertEqual(opened.get("how"), "model")
        self.assertEqual(opened.get("chunks"), ["c01", "c15"])
        self.assertIn("VERDICT-82", opened.get("content") or "")
        self.assertIn("0.0825", opened.get("content") or "")
        self.assertNotIn("ONLY-FILLER-8", opened.get("content") or "")
        self.assertTrue(loaded.get("ok"), loaded)
        self.assertEqual(gathered.get("chunks"), ["c01", "c15"])
        self.assertIn("VERDICT-82", gathered.get("content") or "")


if __name__ == "__main__":
    unittest.main()
