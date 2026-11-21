"""F09 surface turns: help/compact/handoff/recap/slash/introduce server commit."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class SurfaceTurnServerCommitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        import memory.chat_log as cl

        self._chat_patches = [
            patch.object(cl, "chats_dir", return_value=self.root),
            patch.object(cl, "_current_path", None),
        ]
        for p in self._chat_patches:
            p.start()
            self.addCleanup(p.stop)
        self.chat_id = cl.create_new_chat()
        cl.commit_chat_message("user", "seed for compact", chat_id=self.chat_id)
        cl.commit_chat_message("assistant", "seed reply", chat_id=self.chat_id)

    def test_help_turn_commits_pair(self) -> None:
        import memory.chat_log as cl
        from memory.surface_turns import run_help_turn

        out = run_help_turn(self.chat_id, run_id="surface-help-1")
        self.assertTrue(out.get("server_committed"))
        self.assertIn("Chat manual", out.get("markdown") or "")
        self.assertTrue(out.get("user_message", {}).get("id"))
        self.assertTrue(out.get("assistant_message", {}).get("id"))
        rows = cl.read_chat_log(self.chat_id)
        self.assertEqual(rows[-2]["content"], "/help")
        self.assertIn("Chat manual", rows[-1]["content"])

        again = run_help_turn(self.chat_id, run_id="surface-help-1")
        self.assertTrue(again.get("user_message", {}).get("deduped"))
        self.assertTrue(again.get("assistant_message", {}).get("deduped"))
        self.assertEqual(
            sum(1 for r in cl.read_chat_log(self.chat_id) if r.get("content") == "/help"),
            1,
        )

    def test_compact_turn_commits_and_allows_repeat(self) -> None:
        import memory.chat_log as cl
        from memory.surface_turns import run_compact_turn

        first = run_compact_turn(self.chat_id)
        second = run_compact_turn(self.chat_id)
        self.assertTrue(first.get("server_committed"))
        self.assertTrue(second.get("server_committed"))
        helps = [r for r in cl.read_chat_log(self.chat_id) if r.get("content") == "/compact"]
        self.assertEqual(len(helps), 2)

    def test_handoff_and_recap_turns_commit(self) -> None:
        import memory.chat_log as cl
        from memory.surface_turns import run_handoff_turn, run_recap_turn

        with patch("agents.agent_state.load_state", return_value={}), patch(
            "agents.agent_state.structured_view", return_value={}
        ), patch(
            "memory.chat_search.handoff_markdown", return_value="# Handoff\n\nok"
        ), patch(
            "memory.chat_search.recap_markdown", return_value="# Recap\n\nok"
        ):
            handoff = run_handoff_turn(self.chat_id, run_id="h1")
            recap = run_recap_turn(self.chat_id, run_id="r1")
        self.assertTrue(handoff.get("server_committed"))
        self.assertTrue(recap.get("server_committed"))
        contents = [r.get("content") for r in cl.read_chat_log(self.chat_id)]
        self.assertIn("/handoff", contents)
        self.assertIn("/recap", contents)
        self.assertIn("# Handoff\n\nok", contents)
        self.assertIn("# Recap\n\nok", contents)

    def test_slash_turn_commits_unless_prompt_kind(self) -> None:
        import memory.chat_log as cl
        from memory.surface_turns import run_slash_turn

        with patch(
            "tools.slash_runtime.run_slash",
            return_value={"ok": True, "kind": "markdown", "markdown": "Doctor ok"},
        ):
            out = run_slash_turn("doctor", "", chat_id=self.chat_id, run_id="slash-1")
        self.assertTrue(out.get("server_committed"))
        self.assertEqual(out.get("markdown"), "Doctor ok")
        rows = cl.read_chat_log(self.chat_id)
        self.assertEqual(rows[-2]["content"], "/doctor")
        self.assertEqual(rows[-1]["content"], "Doctor ok")

        before = len(cl.read_chat_log(self.chat_id))
        with patch(
            "tools.slash_runtime.run_slash",
            return_value={"ok": True, "kind": "prompt", "prompt": "do the thing"},
        ):
            prompted = run_slash_turn("plan", "", chat_id=self.chat_id)
        self.assertNotIn("server_committed", prompted)
        self.assertEqual(len(cl.read_chat_log(self.chat_id)), before)

    def test_introduce_surface_turn_commits_pair(self) -> None:
        import memory.chat_log as cl
        from memory.surface_turns import commit_provided_surface_turn

        out = commit_provided_surface_turn(
            self.chat_id,
            user_content="/introduce",
            assistant_content="Q1 of N",
            surface="introduce",
            run_id="intro-1",
        )
        self.assertTrue(out.get("server_committed"))
        rows = cl.read_chat_log(self.chat_id)
        self.assertEqual(rows[-2]["content"], "/introduce")
        self.assertEqual(rows[-1]["content"], "Q1 of N")

    def test_search_memory_turn_commits_pair(self) -> None:
        import memory.chat_log as cl
        from memory.surface_turns import run_search_memory_turn

        hits = [{"id": "c1", "title": "Alpha", "snippet": "hello world"}]
        with patch("memory.chat_search.search_chats", return_value=hits):
            out = run_search_memory_turn(self.chat_id, "hello", run_id="search-1")
        self.assertTrue(out.get("server_committed"))
        self.assertIn("Alpha", out.get("markdown") or "")
        rows = cl.read_chat_log(self.chat_id)
        self.assertEqual(rows[-2]["content"], "/search-memory hello")
        self.assertIn("Alpha", rows[-1]["content"])
        again = run_search_memory_turn(self.chat_id, "hello", run_id="search-1")
        self.assertTrue(again.get("user_message", {}).get("deduped"))

    def test_side_turn_commits_pair(self) -> None:
        import memory.chat_log as cl
        from memory.surface_turns import run_side_turn

        out = run_side_turn(
            self.chat_id,
            user_line="/btw what time is it",
            reply="Around noon.",
            surface="btw",
            run_id="side-1",
        )
        self.assertTrue(out.get("server_committed"))
        self.assertIn("Side note", out.get("markdown") or "")
        rows = cl.read_chat_log(self.chat_id)
        self.assertEqual(rows[-2]["content"], "/btw what time is it")
        self.assertIn("Around noon.", rows[-1]["content"])

    def test_undo_restore_turn_commits_pair(self) -> None:
        import memory.chat_log as cl
        from memory.surface_turns import run_undo_restore_turn

        def fake_restore(checkpoint_id: str):
            return {
                "ok": True,
                "id": checkpoint_id,
                "kind": "workspace_write",
                "restored": "README.md",
            }

        out = run_undo_restore_turn(
            self.chat_id,
            checkpoint_id="cp1",
            user_content="/undo",
            run_id="undo-1",
            restore_fn=fake_restore,
        )
        self.assertTrue(out.get("ok"))
        self.assertTrue(out.get("server_committed"))
        self.assertIn("cp1", out.get("markdown") or "")
        rows = cl.read_chat_log(self.chat_id)
        self.assertEqual(rows[-2]["content"], "/undo")
        self.assertIn("cp1", rows[-1]["content"])


if __name__ == "__main__":
    unittest.main()
