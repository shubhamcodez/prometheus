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


if __name__ == "__main__":
    unittest.main()
