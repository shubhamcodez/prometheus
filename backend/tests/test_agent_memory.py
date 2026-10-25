"""Each custom agent keeps an open list of what it remembers to do."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class StandingMemoryTests(unittest.TestCase):
    def test_turn_adds_and_then_closes_an_item(self):
        from custom_agents.memory_log import update_standing_memory
        from custom_agents.store import get_agent

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.store.agents_root", return_value=root / "custom_agents"),
                patch("memory.chat_log.create_new_chat", return_value="chat-1"),
                patch("memory.chat_log.rename_chat"),
            ):
                from custom_agents.store import create_agent

                agent = create_agent(name="Inbox", brief="Watch mail")
                update_standing_memory(
                    agent["id"],
                    "Remember to check the inbox every morning",
                    "I'll check the inbox every morning before you sit down.",
                )
                saved = get_agent(agent["id"])
                self.assertIn("check the inbox every morning", saved["memory"])
                self.assertIn("Open:", saved["memory"])
                update_standing_memory(agent["id"], "The morning inbox check is done")
                saved = get_agent(agent["id"])
                self.assertIn("Done:", saved["memory"])
                self.assertNotIn("- check the inbox every morning", saved["memory"].split("Done:")[0])

    def test_knowledge_text_stops_before_the_tail(self):
        from custom_agents.store import create_agent, knowledge_dir, read_knowledge_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.store.agents_root", return_value=root / "custom_agents"),
                patch("memory.chat_log.create_new_chat", return_value="chat-1"),
                patch("memory.chat_log.rename_chat"),
            ):
                agent = create_agent(name="Inbox", brief="Watch mail")
                folder = knowledge_dir(agent["id"])
                (folder / "notes.txt").write_bytes(b"KEEP\n" + b"A" * 500 + b"SECRET-TAIL")
                (folder / "short.txt").write_bytes(b"hello note")
                long_text = read_knowledge_text(agent["id"], "notes.txt", limit=40)
                short_text = read_knowledge_text(agent["id"], "short.txt", limit=40)
        self.assertIn("KEEP", long_text)
        self.assertNotIn("SECRET-TAIL", long_text)
        self.assertLessEqual(len(long_text), 40)
        self.assertEqual(short_text, "hello note")

    def test_a_long_memory_note_keeps_the_newest_text(self):
        from custom_agents.store import append_memory_note, create_agent, get_agent, set_memory

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.store.agents_root", return_value=root / "custom_agents"),
                patch("memory.chat_log.create_new_chat", return_value="chat-1"),
                patch("memory.chat_log.rename_chat"),
                patch("custom_agents.store._MEMORY_MAX", 40),
            ):
                agent = create_agent(name="Inbox", brief="Watch mail")
                set_memory(agent["id"], "SECRET-TAIL\n" + ("A" * 80))
                append_memory_note(agent["id"], "keep this")
                saved = get_agent(agent["id"])
        self.assertIn("keep this", saved["memory"])
        self.assertNotIn("SECRET-TAIL", saved["memory"])
        self.assertLessEqual(len(saved["memory"]), 40)

    def test_a_long_skill_body_stops_before_the_tail(self):
        from custom_agents.store import create_agent, get_agent, upsert_skill

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.store.agents_root", return_value=root / "custom_agents"),
                patch("memory.chat_log.create_new_chat", return_value="chat-1"),
                patch("memory.chat_log.rename_chat"),
                patch("custom_agents.store._SKILL_BODY_MAX", 40),
                patch("custom_agents.store._SKILL_COUNT_MAX", 1),
            ):
                agent = create_agent(name="Inbox", brief="Watch mail")
                upsert_skill(
                    agent["id"],
                    name="notes",
                    description="short",
                    body="KEEP\n" + ("A" * 80) + "SECRET-TAIL",
                    skill_id=None,
                )
                extra = upsert_skill(
                    agent["id"],
                    name="other",
                    description="nope",
                    body="second",
                    skill_id=None,
                )
                saved = get_agent(agent["id"])
        skills = saved["skills"]
        self.assertEqual(len(skills), 1)
        self.assertEqual(extra["skills"][0]["name"], "notes")
        self.assertIn("KEEP", skills[0]["body"])
        self.assertNotIn("SECRET-TAIL", skills[0]["body"])
        self.assertLessEqual(len(skills[0]["body"]), 40)

    def test_a_long_brief_stops_before_the_tail(self):
        from custom_agents.store import create_agent, get_agent, update_agent

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.store.agents_root", return_value=root / "custom_agents"),
                patch("memory.chat_log.create_new_chat", return_value="chat-1"),
                patch("memory.chat_log.rename_chat"),
                patch("custom_agents.store._BRIEF_MAX", 40),
            ):
                agent = create_agent(name="Inbox", brief="KEEP\n" + ("A" * 80) + "SECRET-TAIL")
                saved = get_agent(agent["id"])
                self.assertIn("KEEP", saved["brief"])
                self.assertNotIn("SECRET-TAIL", saved["brief"])
                self.assertLessEqual(len(saved["brief"]), 40)
                update_agent(agent["id"], {"brief": "NEXT\n" + ("B" * 80) + "SECRET-TAIL"})
                updated = get_agent(agent["id"])
        self.assertIn("NEXT", updated["brief"])
        self.assertNotIn("SECRET-TAIL", updated["brief"])
        self.assertLessEqual(len(updated["brief"]), 40)

    def test_a_long_routine_prompt_stops_before_the_tail(self):
        from custom_agents.store import create_agent, get_agent, upsert_routine

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.store.agents_root", return_value=root / "custom_agents"),
                patch("memory.chat_log.create_new_chat", return_value="chat-1"),
                patch("memory.chat_log.rename_chat"),
                patch("custom_agents.store._ROUTINE_PROMPT_MAX", 40),
                patch("custom_agents.store._ROUTINE_MAX", 1),
            ):
                agent = create_agent(name="Inbox", brief="Watch mail")
                upsert_routine(
                    agent["id"],
                    {"name": "Morning", "prompt": "KEEP\n" + ("A" * 80) + "SECRET-TAIL", "schedule": {"kind": "daily", "time": "08:00"}},
                )
                extra = upsert_routine(
                    agent["id"],
                    {"name": "Later", "prompt": "second", "schedule": {"kind": "daily", "time": "09:00"}},
                )
                saved = get_agent(agent["id"])
        routines = saved["routines"]
        self.assertEqual(len(routines), 1)
        self.assertEqual(extra["routines"][0]["name"], "Morning")
        self.assertIn("KEEP", routines[0]["prompt"])
        self.assertNotIn("SECRET-TAIL", routines[0]["prompt"])
        self.assertLessEqual(len(routines[0]["prompt"]), 40)

    def test_a_huge_agent_file_is_not_loaded(self):
        from custom_agents.store import create_agent, get_agent

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "agent.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.store.agents_root", return_value=root / "custom_agents"),
                patch("memory.chat_log.create_new_chat", return_value="chat-1"),
                patch("memory.chat_log.rename_chat"),
            ):
                agent = create_agent(name="Inbox", brief="Watch mail")
                path = root / "custom_agents" / agent["id"] / "agent.json"
                path.write_text('{"id":"%s","name":"KEEP' % agent["id"] + ("A" * 80) + 'SECRET-TAIL"}', encoding="utf-8")
                from custom_agents import store as agent_store

                agent_store._AGENT_CACHE.clear()
                with patch("custom_agents.store._AGENT_FILE_MAX", 40), patch.object(Path, "open", wrapped):
                    loaded = get_agent(agent["id"])
        self.assertIsNone(loaded)
        self.assertEqual(reads, [])
        self.assertNotIn("SECRET-TAIL", str(loaded))

    def test_a_corrupt_agent_file_is_not_replaced(self):
        from custom_agents import store as agent_store
        from custom_agents.store import create_agent, save_agent

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.store.agents_root", return_value=root / "custom_agents"),
                patch("memory.chat_log.create_new_chat", return_value="chat-1"),
                patch("memory.chat_log.rename_chat"),
            ):
                agent = create_agent(name="Inbox", brief="Watch mail")
                path = root / "custom_agents" / agent["id"] / "agent.json"
                path.write_text('{"id":"%s","name":"Ada"} trailing\n' % agent["id"], encoding="utf-8")
                before = path.read_bytes()
                agent_store._AGENT_CACHE.clear()
                agent["name"] = "Grace"
                save_agent(agent)
            self.assertEqual(path.read_bytes(), before)

    def test_knowledge_upload_stops_at_the_size_cap(self):
        import asyncio

        from fastapi import HTTPException

        from custom_agents.api import upload_knowledge
        from custom_agents.store import create_agent, knowledge_dir

        class _Upload:
            filename = "note.txt"

            def __init__(self, blob: bytes):
                self.blob = blob
                self.asked: list[int] = []

            async def read(self, n: int = -1) -> bytes:
                self.asked.append(n)
                if n is None or n < 0:
                    return self.blob
                return self.blob[:n]

        blob = b"KEEP" + b"A" * 80 + b"SECRET-TAIL"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.store.agents_root", return_value=root / "custom_agents"),
                patch("memory.chat_log.create_new_chat", return_value="chat-1"),
                patch("memory.chat_log.rename_chat"),
                patch("custom_agents.store._KNOWLEDGE_MAX", 40),
            ):
                agent = create_agent(name="Inbox", brief="Watch mail")
                upload = _Upload(blob)
                with self.assertRaises(HTTPException) as raised:
                    asyncio.run(upload_knowledge(agent["id"], [upload]))
                self.assertEqual(raised.exception.status_code, 413)
                self.assertEqual(upload.asked, [41])
                folder = knowledge_dir(agent["id"])
                self.assertFalse((folder / "note.txt").exists())
                small = _Upload(b"hello note")
                saved = asyncio.run(upload_knowledge(agent["id"], [small]))
                self.assertEqual((folder / "note.txt").read_bytes(), b"hello note")
                self.assertEqual(saved["added"][0]["name"], "note.txt")


class AgentPathTests(unittest.TestCase):
    def test_an_agent_id_cannot_leave_the_agent_folder(self):
        from custom_agents.store import delete_agent, get_agent

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            (outside / "agent.json").write_text(
                '{"id":"x","name":"nope","memory":"secret"}',
                encoding="utf-8",
            )
            (outside / "keep.txt").write_text("stay", encoding="utf-8")
            with patch("custom_agents.store.data_root", return_value=root):
                found = get_agent("../outside")
                deleted = delete_agent("../outside")
            self.assertIsNone(found)
            self.assertFalse(deleted)
            self.assertEqual((outside / "keep.txt").read_text(encoding="utf-8"), "stay")
            self.assertTrue((outside / "agent.json").is_file())


if __name__ == "__main__":
    unittest.main()
