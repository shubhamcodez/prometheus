"""Composer next-message suggestions after a reply."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def _fake_client(text: str, seen: dict):
    def create(**kw):
        seen.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


class ComposerPredictTests(unittest.TestCase):
    def test_skips_when_composer_has_text(self):
        from tools.composer_predict import predict_next_message

        with patch("agents.models.get_llm_client", side_effect=AssertionError("no call")):
            out = predict_next_message("c1", composer_text="already typing")
        self.assertEqual(out.get("suggestion"), "")
        self.assertTrue(out.get("ok"))

    def test_disabled_returns_empty(self):
        from tools.composer_predict import predict_next_message

        with (
            patch("config.get_composer_predictions", return_value={"enabled": False}),
            patch("agents.models.get_llm_client", side_effect=AssertionError("no call")),
        ):
            out = predict_next_message("c1")
        self.assertTrue(out.get("disabled"))
        self.assertEqual(out.get("suggestion"), "")

    def test_strips_fences_and_blocks_permission_phrasing(self):
        from tools.composer_predict import _clean

        self.assertEqual(_clean('```\nShow the failing test\n```'), "Show the failing test")
        self.assertEqual(_clean("Allow this change"), "")
        self.assertEqual(_clean("Yes, go ahead and delete it"), "")

    def test_suggests_from_recent_dialogue(self):
        from memory.chat_log import append_chat_log, create_new_chat
        import memory.chat_log as chat_log
        from tools.composer_predict import predict_next_message

        seen: dict = {}
        mod = SimpleNamespace(CHAT_MODEL="m", _client=lambda key: _fake_client("Run the tests next", seen))
        with tempfile.TemporaryDirectory() as td:
            chats = Path(td) / "chats"
            chats.mkdir()
            with (
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("agents.models.get_llm_client", return_value=mod),
                patch("config.get_llm_provider", return_value="openai"),
                patch("config.get_llm_api_key", return_value="k"),
                patch("config.get_composer_predictions", return_value={"enabled": True}),
            ):
                chat_log._CHATS_ROOT = None
                chat_log._CHATS_ROOT_KEY = None
                cid = create_new_chat()
                append_chat_log("user", "Fix the flaky login test", cid)
                append_chat_log("assistant", "I patched the race. Want me to run the suite?", cid)
                out = predict_next_message(cid)
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out.get("suggestion"), "Run the tests next")
        self.assertIn("Recent dialogue", seen["messages"][1]["content"])

    def test_settings_round_trip(self):
        from config import get_composer_predictions, set_composer_predictions

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = root / "prometheus-config.yaml"
            with (
                patch("config.data_root", return_value=root),
                patch("config.CONFIG_YAML", cfg),
                patch("config._CONFIG_CACHE", None),
                patch("config._CONFIG_CACHE_STAMP", None),
            ):
                self.assertTrue(get_composer_predictions()["enabled"])
                saved = set_composer_predictions(enabled=False)
                self.assertFalse(saved["enabled"])
                self.assertFalse(get_composer_predictions()["enabled"])


if __name__ == "__main__":
    unittest.main()
