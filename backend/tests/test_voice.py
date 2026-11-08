"""Voice session context, ephemeral-token parsing, and the dev log sink."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memory.prompt_assembly import ContextPack
from tools.voice_log import accept_voice_log, voice_log_enabled
from tools.voice_session import (
    compose_instructions,
    dialogue_turns,
    extract_ephemeral_token,
    record_voice_turn,
    voice_tools,
)


class VoiceContextTests(unittest.TestCase):
    def test_dialogue_skips_tools_and_clips(self):
        rows = dialogue_turns(
            [
                {"role": "tool", "content": "hidden"},
                {"role": "user", "content": "hello " * 800},
                {"role": "assistant", "content": "  noted  "},
                {"role": "user", "content": "   "},
            ]
        )
        self.assertEqual([row["role"] for row in rows], ["user", "assistant"])
        self.assertLessEqual(len(rows[0]["content"]), 1500)
        self.assertTrue(rows[0]["content"].endswith("…"))
        self.assertEqual(rows[1]["content"], "noted")

    def test_instructions_keep_memory_and_recent_talk(self):
        turns = dialogue_turns(
            [
                {"role": "user", "content": "My timezone is Pacific."},
                {"role": "assistant", "content": "I'll use Pacific."},
            ]
        )
        text = compose_instructions("IDENTITY\nName: Ada\n\nMEMORY: likes tea", turns)
        self.assertIn("likes tea", text)
        self.assertIn("My timezone is Pacific.", text)
        self.assertIn("untrusted context", text)
        self.assertIn("recall_memory", text)

    def test_tools_add_web_search_only_when_asked(self):
        names = [tool["name"] for tool in voice_tools() if tool["type"] == "function"]
        self.assertEqual(names, ["recall_memory", "remember_this"])
        self.assertFalse(any(tool["type"] == "web_search" for tool in voice_tools()))
        self.assertTrue(any(tool["type"] == "web_search" for tool in voice_tools(web_search=True)))

    def test_extract_token_ignores_api_key_field(self):
        self.assertEqual(extract_ephemeral_token({"value": "ephemeral-1", "api_key": "long-lived"}), "ephemeral-1")
        self.assertEqual(
            extract_ephemeral_token({"client_secret": {"value": "ephemeral-2", "expires_at": 1}}),
            "ephemeral-2",
        )
        self.assertEqual(extract_ephemeral_token({"token": "ephemeral-3"}), "ephemeral-3")
        self.assertIsNone(extract_ephemeral_token({"error": "no"}))
        self.assertIsNone(extract_ephemeral_token("nope"))

    def test_build_passes_retrieved_memory_into_the_spoken_prompt(self):
        from tools.voice_session import build_voice_context

        def fake_assemble(**kwargs):
            self.assertIn("likes tea", kwargs.get("memory_context") or "")
            self.assertIn("Pacific", kwargs.get("user_message") or "")
            return ContextPack(system="SYS " + kwargs["memory_context"], history=[], user_message="x", stats={})

        history = (
            [
                {"role": "user", "content": "My timezone is Pacific."},
                {"role": "assistant", "content": "Noted."},
            ],
            None,
            0,
        )
        with (
            patch("memory.chat_log.prompt_history", return_value=history),
            patch("memory.get_memory_store", return_value=[object()]),
            patch("memory.run_retrieval_pipeline", return_value=("MEMORY: likes tea", [])),
            patch("config.get_llm_api_key", side_effect=ValueError("no key")),
            patch("custom_agents.store.resolve_agent", return_value=None),
            patch("agents.agent_state.load_state", return_value={}),
            patch("memory.prompt_assembly.assemble_turn_context", side_effect=fake_assemble),
        ):
            brief = build_voice_context("chat123", web_search=False)
        self.assertIn("likes tea", brief["instructions"])
        self.assertIn("Pacific", brief["instructions"])
        self.assertEqual(brief["history"][0]["content"], "My timezone is Pacific.")
        self.assertNotIn("token", brief)
        self.assertEqual(brief["voice"], "eve")
        self.assertIn("grok-voice-latest", brief["url"])

    def test_record_turn_appends_both_sides_and_schedules_writeback(self):
        with (
            patch("memory.chat_log.append_chat_log") as append,
            patch("memory.schedule_write_back") as writeback,
            patch("memory.chat_log.get_current_chat_id", return_value="chat123"),
        ):
            saved = record_voice_turn("chat123", "hello there", "hi back")
        self.assertEqual(saved, "chat123")
        self.assertEqual(append.call_count, 2)
        self.assertEqual(append.call_args_list[0].args[0], "user")
        self.assertEqual(append.call_args_list[1].args[0], "assistant")
        writeback.assert_called_once()
        self.assertEqual(writeback.call_args.kwargs["user_message"], "hello there")

    def test_record_turn_rejects_empty(self):
        with self.assertRaises(ValueError):
            record_voice_turn("chat123", "  ", "   ")


class VoiceLogTests(unittest.TestCase):
    def test_sink_writes_redacted_ndjson(self):
        with tempfile.TemporaryDirectory() as td:
            with patch("tools.voice_log.voice_log_dir", return_value=Path(td)):
                status = accept_voice_log(
                    "abc12345",
                    [
                        {
                            "kind": "server",
                            "token": "sekret",
                            "type": "response.output_audio.delta",
                            "delta": "AAAA",
                        },
                        {"kind": "start", "url": "wss://api.x.ai/v1/realtime"},
                    ],
                )
            self.assertEqual(status, 204)
            text = (Path(td) / "abc12345.ndjson").read_text(encoding="utf-8")
        self.assertNotIn("sekret", text)
        self.assertIn('"bytes"', text)
        self.assertIn("wss://api.x.ai/v1/realtime", text)
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        self.assertEqual(rows[0]["type"], "response.output_audio.delta")

    def test_summary_keeps_the_tail_and_skips_a_huge_line(self):
        from tools.voice_log import summarize_voice_log

        seen = {"max": 0}
        real_open = Path.open

        class _Cap:
            def __init__(self, raw):
                self.raw = raw

            def readline(self, limit=-1):
                data = self.raw.readline(limit)
                seen["max"] = max(seen["max"], len(data))
                return data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.raw.close()
                return False

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.suffix == ".ndjson":
                return _Cap(raw)
            return raw

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "abc12345.ndjson"
            path.write_text(
                '{"kind":"start","message":"hello"}\n'
                + '{"kind":"error","message":"'
                + ("A" * 80)
                + 'SECRET-TAIL"}\n'
                + "".join(f'{{"kind":"stop","message":"{i}"}}\n' for i in range(30))
                + '{"kind":"stop","message":"KEEP"}\n',
                encoding="utf-8",
            )
            with (
                patch("tools.voice_log.voice_log_dir", return_value=Path(td)),
                patch("tools.voice_log._SUMMARY_LINE_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                text = summarize_voice_log("abc12345")
        self.assertIn("hello", text)
        self.assertIn("KEEP", text)
        self.assertNotIn("SECRET-TAIL", text)
        self.assertIn("(32 lines)", text)
        self.assertLessEqual(seen["max"], 40)

    def test_bad_session_id_is_400(self):
        with patch("tools.voice_log.voice_log_enabled", return_value=True):
            self.assertEqual(accept_voice_log("../x", []), 400)
            self.assertEqual(accept_voice_log("ok12", "nope"), 400)

    def test_packaged_without_flag_is_off(self):
        env = os.environ.copy()
        env.pop("VOICE_LOG", None)
        with patch.dict(os.environ, env, clear=True):
            with patch("config.is_packaged", return_value=True):
                self.assertFalse(voice_log_enabled())
                self.assertEqual(accept_voice_log("abc12345", [{"kind": "start"}]), 404)
            with patch("config.is_packaged", return_value=False):
                self.assertTrue(voice_log_enabled())
        with patch.dict(os.environ, {"VOICE_LOG": "1"}):
            with patch("config.is_packaged", return_value=True):
                self.assertTrue(voice_log_enabled())


if __name__ == "__main__":
    unittest.main()
