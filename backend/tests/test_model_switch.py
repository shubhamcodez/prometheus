"""Mid-conversation provider switch: block in-flight runs; hand off text not KV."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ModelSwitchTests(unittest.TestCase):
    def test_blocks_when_a_run_is_active(self):
        from agents import run_control
        from agents.model_switch import switch_blocked_reason, switch_provider

        started = run_control.start_run(chat_id="switch-chat", task_id="t1")
        rid = started["run_id"]
        try:
            reason = switch_blocked_reason("switch-chat")
            self.assertTrue(reason)
            result = switch_provider("xai", chat_id="switch-chat")
            self.assertFalse(result.get("ok"))
            self.assertTrue(result.get("blocked"))
        finally:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")

    def test_blocks_when_live_status_is_editing(self):
        from agents import run_control
        from agents.model_switch import switch_blocked_reason

        started = run_control.start_run(chat_id="switch-edit", task_id="t-edit")
        rid = started["run_id"]
        try:
            run_control.set_live_status(rid, "editing")
            reason = switch_blocked_reason("switch-edit")
            self.assertTrue(reason)
            self.assertIn("tool or edit", reason.lower())
        finally:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")

    def test_blocks_when_child_tool_is_running(self):
        from agents import run_control
        from agents.model_switch import switch_blocked_reason

        started = run_control.start_run(chat_id="switch-child", task_id="t-child")
        rid = started["run_id"]
        try:
            cid = run_control.register_child(rid, name="apply_patch", agent="coding", line="edit")
            self.assertTrue(cid)
            reason = switch_blocked_reason("switch-child")
            self.assertTrue(reason)
            self.assertIn("tool or edit", reason.lower())
        finally:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")

    def test_handoff_lists_artifact_uris_without_kv_reuse(self):
        from agents.model_switch import build_switch_handoff
        from memory.chat_log import append_chat_log, create_new_chat

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                with patch("config.chats_dir", return_value=root):
                    chat_id = create_new_chat()
                    append_chat_log("user", "remember this", chat_id=chat_id)
                    append_chat_log(
                        "assistant",
                        "Stored as artifact://chat/msg-abc.txt with notes.",
                        chat_id=chat_id,
                    )
                    pack = build_switch_handoff(chat_id)
        self.assertEqual(pack.get("kind"), "model_switch_handoff")
        self.assertFalse(pack.get("kv_reuse"))
        self.assertTrue(any("artifact://" in u for u in pack.get("artifact_uris") or []))

    def test_handoff_query_packs_long_recent_turns(self):
        from agents.model_switch import build_switch_handoff
        from memory.chat_log import append_chat_log, create_new_chat

        long_body = ("filler line about widgets\n" * 80) + "Hidden code VERDICT-82 rate 0.0825.\n"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                with patch("config.chats_dir", return_value=root):
                    chat_id = create_new_chat()
                    append_chat_log("user", "What code and rate?", chat_id=chat_id)
                    append_chat_log("assistant", long_body, chat_id=chat_id)
                    pack = build_switch_handoff(chat_id)
        blob = "\n".join(str(r.get("content") or "") for r in pack.get("recent") or [])
        self.assertIn("VERDICT-82", blob)
        self.assertIn("0.0825", blob)
        self.assertLess(len(blob), len(long_body))

    def test_force_switch_persists_local_for_npu_alias(self):
        from agents.model_switch import switch_provider

        with patch("agents.model_switch.switch_blocked_reason", return_value=None):
            with patch("config.set_llm_provider") as set_p:
                with patch("config.set_local_model_id"):
                    with patch("config.get_local_model_id", return_value=""):
                        result = switch_provider("npu", chat_id="", force=True)
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result.get("routing_provider"), "npu")
        self.assertEqual(result.get("provider"), "local")
        self.assertFalse(result.get("kv_reuse"))
        set_p.assert_called_with("local")

    def test_same_family_kv_still_prefers_text_handoff(self):
        from agents.model_switch import same_family_kv_reuse

        ok, note = same_family_kv_reuse("openai", "xai")
        self.assertFalse(ok)
        self.assertIn("providers", note.lower())
        ok2, note2 = same_family_kv_reuse(
            "local",
            "npu",
            previous_local_model_id="phi-qnn",
            target_local_model_id="phi-qnn",
        )
        self.assertFalse(ok2)
        self.assertIn("re-prefill", note2.lower())

    def test_switch_seals_handoff_for_forced_reprefill(self):
        from agents.kv_continuity import kv_stack_limits, seal_handoff_pack
        from agents.model_switch import build_switch_handoff

        limits = kv_stack_limits()
        self.assertFalse(limits.get("raw_kv_portable"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                with patch("config.chats_dir", return_value=root):
                    from memory.chat_log import append_chat_log, create_new_chat

                    chat_id = create_new_chat()
                    append_chat_log("user", "keep this fact CODE-9", chat_id=chat_id)
                    append_chat_log("assistant", "noted CODE-9", chat_id=chat_id)
                    pack = seal_handoff_pack(build_switch_handoff(chat_id))
        self.assertTrue(pack.get("sealed"))
        self.assertTrue(pack.get("seal_sha256"))
        self.assertEqual(pack.get("prefix_cache_mode"), "sealed_reprefill")
        self.assertFalse(pack.get("kv_reuse"))

    def test_switch_persists_handoff_for_next_turn_consume(self):
        from agents.model_switch import (
            consume_switch_handoff,
            format_handoff_system_block,
            switch_provider,
        )
        from memory.chat_log import append_chat_log, create_new_chat

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                with patch("config.chats_dir", return_value=root):
                    with patch("agents.agent_state.chats_dir", return_value=root):
                        chat_id = create_new_chat()
                        append_chat_log("user", "prior goal", chat_id=chat_id)
                        append_chat_log(
                            "assistant",
                            "See artifact://chat/msg-1.txt for the dump.",
                            chat_id=chat_id,
                        )
                        with patch("agents.model_switch.switch_blocked_reason", return_value=None):
                            with patch("config.set_llm_provider"):
                                result = switch_provider("xai", chat_id=chat_id, force=True)
                        self.assertTrue(result.get("ok"), result)
                        self.assertTrue(result.get("handoff_persisted"))
                        pack = consume_switch_handoff(chat_id)
                        self.assertIsNotNone(pack)
                        block = format_handoff_system_block(pack or {})
                        self.assertIn("MODEL SWITCH HANDOFF", block)
                        self.assertIn("artifact://chat/msg-1.txt", block)
                        self.assertIsNone(consume_switch_handoff(chat_id))

    def test_handoff_keeps_the_task_brief_ahead_of_the_summary(self):
        from agents.model_switch import format_handoff_system_block

        brief = "TASK STATE (canonical brief): GOAL_NEEDLE_PARSER stays whole."
        block = format_handoff_system_block(
            {
                "older_count": 40,
                "summary": "x" * 4000,
                "task_brief": brief,
            },
            max_chars=1200,
        )
        self.assertTrue(block.startswith(brief))
        self.assertLess(block.find("GOAL_NEEDLE_PARSER"), block.find("MODEL SWITCH HANDOFF"))
        self.assertLessEqual(len(block), 1200)

    def test_handoff_keeps_a_decision_past_the_turn_head_clip(self):
        """A Decision line past the 500-character head clip stays inside that cap."""
        from agents.model_switch import format_handoff_system_block

        decision = "Decision: do not retry the same edit"
        filler = "FILLERWORD " * 50
        content = f"{filler}\nHIDDENWORD\n{decision}"
        self.assertGreater(len(filler), 500)
        self.assertGreater(content.find("HIDDENWORD"), 499)
        self.assertNotIn("Decision:", content[:499])
        self.assertNotIn("HIDDENWORD", content[:499])
        block = format_handoff_system_block(
            {
                "older_count": 0,
                "summary": "",
                "recent": [{"role": "assistant", "content": content}],
            }
        )
        self.assertIn("MODEL SWITCH HANDOFF", block)
        self.assertIn(decision, block)
        self.assertNotIn("HIDDENWORD", block)
        clipped = block.split("- assistant: ", 1)[1]
        self.assertLessEqual(len(clipped), 500)
        self.assertLess(len(clipped), len(content))

    def test_handoff_keeps_each_decision_the_head_clip_drops(self):
        """Every Decision line past the 500-character head clip stays inside that cap."""
        from agents.model_switch import format_handoff_system_block

        first = "Decision: do not retry the same edit"
        second = "Decision: SECONDDECISION stays out"
        filler = "FILLERWORD " * 50
        content = f"{filler}\nHIDDENWORD\n{first}\nBETWEENWORD\n{second}"
        self.assertGreater(len(filler), 500)
        self.assertGreater(content.find("HIDDENWORD"), 499)
        self.assertGreater(content.find(first), 499)
        self.assertGreater(content.find(second), 499)
        self.assertNotIn(first, content[:499])
        self.assertNotIn(second, content[:499])
        block = format_handoff_system_block(
            {
                "older_count": 0,
                "summary": "",
                "recent": [{"role": "assistant", "content": content}],
            }
        )
        self.assertIn("MODEL SWITCH HANDOFF", block)
        self.assertIn(first, block)
        self.assertIn(second, block)
        self.assertNotIn("HIDDENWORD", block)
        self.assertNotIn("BETWEENWORD", block)
        clipped = block.split("- assistant: ", 1)[1]
        self.assertLessEqual(len(clipped), 500)
        self.assertLess(len(clipped), len(content))

    def test_handoff_keeps_the_tail_of_a_decision_the_room_clips(self):
        """A Decision line longer than the turn cap keeps its opening and its tail."""
        from agents.model_switch import format_handoff_system_block

        tail = "TAILWORD"
        prefix = "Decision: "
        middle = ("MIDWORD " * 65) + ".."
        decision = prefix + middle + tail
        filler = "FILLERWORD " * 50
        content = f"{filler}\nHIDDENWORD\n{decision}"
        self.assertEqual(len(decision), 540)
        self.assertTrue(decision.startswith("Decision: "))
        self.assertTrue(decision.endswith(tail))
        self.assertGreater(decision.find(tail), 498)
        self.assertNotIn(tail, decision[:499])
        self.assertIn("MIDWORD", decision)
        self.assertGreater(len(filler), 500)
        self.assertGreater(content.find("HIDDENWORD"), 499)
        self.assertNotIn("Decision:", content[:499])
        block = format_handoff_system_block(
            {
                "older_count": 0,
                "summary": "",
                "recent": [{"role": "assistant", "content": content}],
            }
        )
        self.assertIn("MODEL SWITCH HANDOFF", block)
        self.assertNotIn("HIDDENWORD", block)
        self.assertNotIn("FILLERWORD", block)
        self.assertIn("Decision:", block)
        clipped = block.split("- assistant: ", 1)[1]
        self.assertLessEqual(len(clipped), 500)
        self.assertLess(len(clipped), len(decision))
        self.assertIn(tail, block)
        self.assertIn(tail, clipped)
        self.assertTrue(clipped.startswith("Decision:"))
        self.assertLess(clipped.count("MIDWORD"), decision.count("MIDWORD"))

    def test_handoff_keeps_the_next_decision_tail_without_dropping_the_first(self):
        """The earlier Decision line stays whole; the next line keeps its tail."""
        from agents.model_switch import format_handoff_system_block

        first_tail = "FIRSTTAIL"
        first = "Decision: " + ("a" * 302) + first_tail
        second_tail = "SECONTAIL"
        second = "Decision: " + ("SECONDWORD " * 28) + ("." * 7) + second_tail
        filler = "FILLERWORD " * 50
        content = f"{filler}\nHIDDENWORD\n{first}\n{second}"
        joined = f"{first}\n{second}"
        self.assertEqual(len(first), 321)
        self.assertEqual(len(second), 334)
        self.assertTrue(first.startswith("Decision: "))
        self.assertTrue(first.endswith(first_tail))
        self.assertTrue(second.startswith("Decision: "))
        self.assertTrue(second.endswith(second_tail))
        self.assertIn("SECONDWORD", second)
        self.assertNotIn(second_tail, first)
        self.assertNotIn(first_tail, second)
        self.assertGreater(len(filler), 500)
        self.assertGreater(len(joined), 500)
        self.assertEqual(len(joined), 656)
        self.assertNotIn("\n", first)
        self.assertNotIn("\n", second)
        block = format_handoff_system_block(
            {
                "older_count": 0,
                "summary": "",
                "recent": [{"role": "assistant", "content": content}],
            }
        )
        self.assertIn("MODEL SWITCH HANDOFF", block)
        self.assertIn(first_tail, block)
        self.assertIn(first, block)
        self.assertNotIn("HIDDENWORD", block)
        self.assertNotIn("FILLERWORD", block)
        clipped = block.split("- assistant: ", 1)[1]
        self.assertLessEqual(len(clipped), 500)
        self.assertLess(len(clipped), len(joined))
        self.assertTrue(clipped.startswith(first + "\n"))
        self.assertIn(second_tail, block)
        self.assertIn(second_tail, clipped)
        packed_second = clipped[len(first) + 1 :]
        self.assertLess(len(packed_second), len(second))
        self.assertTrue(packed_second.startswith("Decision:"))
        self.assertLess(packed_second.count("SECONDWORD"), second.count("SECONDWORD"))

    def test_handoff_keeps_a_decision_the_block_head_clip_drops(self):
        """A short Decision line past the 3500-character block clip stays inside that cap."""
        from agents.model_switch import format_handoff_system_block

        decision = "Decision: do not retry the same edit"
        summary = ("x" * (4000 - len("SUMTAIL"))) + "SUMTAIL"
        self.assertEqual(len(summary), 4000)
        self.assertTrue(summary.endswith("SUMTAIL"))
        self.assertGreater(summary.find("SUMTAIL"), 3499)
        self.assertNotIn("SUMTAIL", summary[:3500])
        self.assertLess(len(decision), 500)
        self.assertNotIn("\n", decision)
        block = format_handoff_system_block(
            {
                "summary": summary,
                "recent": [{"role": "assistant", "content": decision}],
            }
        )
        self.assertIn("MODEL SWITCH HANDOFF", block)
        self.assertNotIn("SUMTAIL", block)
        self.assertNotIn(summary, block)
        self.assertIn(decision, block)
        self.assertLessEqual(len(block), 3500)
        self.assertLess(len(block), len(summary))

    def test_handoff_keeps_a_decision_the_brief_remainder_clip_drops(self):
        """A short Decision line past the task-brief remainder clip stays in that room."""
        from agents.model_switch import format_handoff_system_block

        brief = "TASK STATE (canonical brief): GOAL_NEEDLE_PARSER stays whole."
        decision = "Decision: do not retry the same edit"
        summary = ("x" * (4000 - len("SUMTAIL"))) + "SUMTAIL"
        max_chars = 1200
        self.assertEqual(len(brief), 61)
        self.assertLess(len(brief), max_chars)
        self.assertNotIn("(empty —", brief)
        self.assertEqual(len(summary), 4000)
        self.assertTrue(summary.endswith("SUMTAIL"))
        self.assertEqual(summary.find("SUMTAIL"), 3993)
        self.assertEqual(len(decision), 36)
        self.assertLess(len(decision), 500)
        self.assertNotIn("\n", decision)
        rest_room = max_chars - len(brief) - 2
        self.assertEqual(rest_room, 1137)
        self.assertGreater(rest_room, 0)
        text = "\n".join(
            [
                "MODEL SWITCH HANDOFF (text continuity only; KV was not transferred).",
                "Previous summary (0 older turns compacted):",
                summary,
                "Recent turns:",
                f"- assistant: {decision}",
            ]
        )
        self.assertEqual(text.find(summary), 113)
        self.assertEqual(text.find("SUMTAIL"), 4106)
        self.assertEqual(text.find(decision), 4141)
        cut = rest_room - 1
        self.assertEqual(cut, 1136)
        self.assertGreater(text.find("SUMTAIL"), cut)
        self.assertGreater(text.find(decision), cut)
        head = text[:cut] + "…"
        self.assertEqual(len(head), rest_room)
        self.assertNotIn("SUMTAIL", head)
        self.assertNotIn(decision, head)
        self.assertNotIn(summary, head)
        block = format_handoff_system_block(
            {
                "summary": summary,
                "task_brief": brief,
                "recent": [{"role": "assistant", "content": decision}],
            },
            max_chars=max_chars,
        )
        self.assertTrue(block.startswith(brief))
        self.assertTrue(block.startswith(brief + "\n\n"))
        self.assertLess(block.find("GOAL_NEEDLE_PARSER"), block.find("MODEL SWITCH HANDOFF"))
        self.assertLessEqual(len(block), max_chars)
        self.assertNotIn("SUMTAIL", block)
        self.assertNotIn(summary, block)
        self.assertLess(len(block), len(summary))
        self.assertIn(decision, block)
        self.assertIn(decision, block[len(brief) :].lstrip("\n"))

    def test_handoff_keeps_a_summary_decision_the_block_head_clip_drops(self):
        """A Decision line in the unsealed summary stays inside the 3500-character cap.

        The line is not in a recent turn and there is no sealed body. The head
        clip ``text[:3499] + "…"`` drops it. The line is 36 characters, so it
        fits in that same cap. The cap is not raised.
        """
        from agents.model_switch import format_handoff_system_block

        decision = "Decision: do not retry the same edit"
        marker = "SUMTAIL"
        summary = ("S" * (4000 - len(marker))) + marker + "\n" + decision
        recent = "RECENTNOTE"
        handoff = {
            "older_count": 3,
            "summary": summary,
            "recent": [{"role": "user", "content": recent}],
        }
        self.assertNotIn("sealed", handoff)
        self.assertNotIn("seal_text", handoff)
        self.assertNotIn("task_brief", handoff)
        self.assertEqual(len(decision), 36)
        self.assertLessEqual(len(decision), 3500)
        self.assertNotIn(decision, recent)
        self.assertNotIn(recent, summary)
        text = "\n".join(
            [
                "MODEL SWITCH HANDOFF (text continuity only; KV was not transferred).",
                "Previous summary (3 older turns compacted):",
                summary,
                "Recent turns:",
                f"- user: {recent}",
            ]
        ).strip()
        decision_at = text.find(decision)
        marker_at = text.find(marker)
        cut = 3499
        self.assertEqual(decision_at, 4114)
        self.assertEqual(marker_at, 4106)
        self.assertGreater(decision_at, cut)
        self.assertGreater(marker_at, cut)
        self.assertNotIn(decision, text[:cut])
        self.assertNotIn("Decision:", text[:cut])
        self.assertNotIn(marker, text[:cut])
        head = text[:cut] + "…"
        self.assertEqual(len(head), 3500)
        self.assertNotIn(decision, head)
        self.assertNotIn(marker, head)
        self.assertNotIn(recent, head)
        block = format_handoff_system_block(handoff)
        self.assertIn(
            decision,
            block,
            (
                "the summary decision was absent before the block clip keeps it; "
                f"cap=3500 decision_chars={len(decision)} decision_at={decision_at} "
                f"block_chars={len(block)}"
            ),
        )
        self.assertLessEqual(len(block), 3500)
        self.assertTrue(block.endswith(decision))
        self.assertEqual(block.count(decision), 1)
        self.assertIn("MODEL SWITCH HANDOFF", block)
        self.assertNotIn(marker, block)
        self.assertNotIn(recent, block)
        self.assertNotIn(summary, block)
        self.assertLess(len(block), len(text))

    def test_handoff_keeps_a_summary_decision_the_brief_remainder_drops(self):
        """A Decision line in the unsealed summary stays inside the task-brief remainder.

        The line is not in a recent turn and there is no sealed body. The brief
        is 61 characters and stays first. At max_chars 1200, rest_room is 1137.
        The remainder head clip drops the line. The line is 36 characters, so it
        fits in that same remainder. The caps are not raised.
        """
        from agents.model_switch import format_handoff_system_block

        decision = "Decision: do not retry the same edit"
        marker = "SUMTAIL"
        summary = ("S" * (4000 - len(marker))) + marker + "\n" + decision
        recent = "RECENTNOTE"
        brief = "TASK STATE (canonical brief): GOAL_NEEDLE_PARSER stays whole."
        max_chars = 1200
        handoff = {
            "older_count": 3,
            "summary": summary,
            "recent": [{"role": "user", "content": recent}],
            "task_brief": brief,
        }
        self.assertNotIn("sealed", handoff)
        self.assertNotIn("seal_text", handoff)
        self.assertEqual(len(brief), 61)
        self.assertLess(len(brief), max_chars)
        self.assertNotIn("(empty —", brief)
        self.assertEqual(len(decision), 36)
        rest_room = max_chars - len(brief) - 2
        self.assertEqual(rest_room, 1137)
        self.assertLessEqual(len(decision), rest_room)
        self.assertNotIn(decision, recent)
        self.assertNotIn(recent, summary)
        self.assertNotIn(decision, brief)
        text = "\n".join(
            [
                "MODEL SWITCH HANDOFF (text continuity only; KV was not transferred).",
                "Previous summary (3 older turns compacted):",
                summary,
                "Recent turns:",
                f"- user: {recent}",
            ]
        ).strip()
        decision_at = text.find(decision)
        marker_at = text.find(marker)
        cut = rest_room - 1
        self.assertEqual(decision_at, 4114)
        self.assertEqual(marker_at, 4106)
        self.assertEqual(cut, 1136)
        self.assertGreater(decision_at, cut)
        self.assertGreater(marker_at, cut)
        self.assertNotIn(decision, text[:cut])
        self.assertNotIn("Decision:", text[:cut])
        self.assertNotIn(marker, text[:cut])
        self.assertNotIn(recent, text[:cut])
        head = text[:cut] + "…"
        self.assertEqual(len(head), rest_room)
        self.assertNotIn(decision, head)
        self.assertNotIn(marker, head)
        self.assertNotIn(recent, head)
        block = format_handoff_system_block(handoff, max_chars=max_chars)
        self.assertTrue(block.startswith(brief))
        self.assertTrue(block.startswith(brief + "\n\n"))
        self.assertLess(block.find("GOAL_NEEDLE_PARSER"), block.find("MODEL SWITCH HANDOFF"))
        self.assertLessEqual(len(block), max_chars)
        self.assertNotIn(marker, block)
        self.assertIn(
            decision,
            block,
            (
                "the summary decision was absent before the brief remainder keeps it; "
                f"cap={max_chars} rest_room={rest_room} decision_chars={len(decision)} "
                f"decision_at={decision_at} block_chars={len(block)}"
            ),
        )
        self.assertEqual(block.count(decision), 1)
        self.assertLess(len(block), len(text))
        self.assertNotIn(recent, block)
        self.assertNotIn(summary, block)


if __name__ == "__main__":
    unittest.main()
