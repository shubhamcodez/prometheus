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
                        "Stored as artifact://chat/msg-abc.txt with chunks.",
                        chat_id=chat_id,
                    )
                    pack = build_switch_handoff(chat_id)
        self.assertEqual(pack.get("kind"), "model_switch_handoff")
        self.assertFalse(pack.get("kv_reuse"))
        self.assertTrue(any("artifact://" in u for u in pack.get("artifact_uris") or []))

    def test_force_switch_persists_local_for_npu_alias(self):
        from agents.model_switch import switch_provider
        from config import get_llm_provider

        previous = get_llm_provider()
        try:
            with patch("agents.model_switch.switch_blocked_reason", return_value=None):
                with patch("config.set_llm_provider") as set_p:
                    with patch("config.set_local_model_id"):
                        result = switch_provider("npu", chat_id="", force=True)
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(result.get("routing_provider"), "npu")
            self.assertEqual(result.get("provider"), "local")
            self.assertFalse(result.get("kv_reuse"))
            set_p.assert_called_with("local")
        finally:
            pass


if __name__ == "__main__":
    unittest.main()
