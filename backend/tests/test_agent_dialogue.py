"""A new custom agent asks until its scope is clear, then can hand work to a peer."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _root():
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    return tmp, root


class AgentDialogueTests(unittest.TestCase):
    def test_questions_then_ready(self):
        from custom_agents.dialogue import agent_preamble
        from custom_agents.store import create_agent, get_agent

        tmp, root = _root()
        self.addCleanup(tmp.cleanup)
        with (
            patch("custom_agents.store.data_root", return_value=root),
            patch("memory.chat_log.create_new_chat", return_value="c1"),
            patch("memory.chat_log.rename_chat"),
        ):
            agent = create_agent(name="Inbox")
            self.assertFalse(agent["scope_ready"])
            first = agent_preamble(agent, "Sort my mail")
            self.assertIn("never do without asking", first)
            agent = get_agent(agent["id"])
            second = agent_preamble(agent, "Never send mail")
            self.assertIn("schedule", second.lower())
            agent = get_agent(agent["id"])
            third = agent_preamble(agent, "Only when I ask")
            self.assertIn("ready", third.lower())
            self.assertTrue(get_agent(agent["id"])["scope_ready"])

    def test_a_boundary_sentence_is_not_treated_as_skip(self):
        from custom_agents.dialogue import agent_preamble, scope_turn
        from custom_agents.store import create_agent, get_agent

        tmp, root = _root()
        self.addCleanup(tmp.cleanup)
        with (
            patch("custom_agents.store.data_root", return_value=root),
            patch("memory.chat_log.create_new_chat", return_value="c1"),
            patch("memory.chat_log.rename_chat"),
        ):
            agent = create_agent(name="Inbox")
            self.assertIn("never do without asking", agent_preamble(agent, "Sort my mail"))
            agent = get_agent(agent["id"])
            boundary = scope_turn(agent, "Never stop asking before you send mail")
            self.assertIn("schedule", boundary.lower())
            self.assertFalse(get_agent(agent["id"])["scope_ready"])
            agent = get_agent(agent["id"])
            ready = scope_turn(agent, "stop asking")
            self.assertIn("ready", ready.lower())
            self.assertTrue(get_agent(agent["id"])["scope_ready"])

    def test_ask_peer_returns_the_report(self):
        from custom_agents.dialogue import agent_preamble

        tmp, root = _root()
        self.addCleanup(tmp.cleanup)
        calls = {}

        class Client:
            def chat(self, api_key, message, system_content=None, **kwargs):
                calls["message"] = message
                calls["system"] = system_content
                return "Three messages need a reply."

        with (
            patch("custom_agents.store.data_root", return_value=root),
            patch("memory.chat_log.create_new_chat", side_effect=["c1", "c2"]),
            patch("memory.chat_log.rename_chat"),
            patch("memory.chat_log.append_chat_log"),
            patch("agents.models.get_llm_client", return_value=Client()),
        ):
            from custom_agents.store import create_agent, set_scope

            caller = create_agent(name="Lead")
            peer = create_agent(name="Inbox")
            set_scope(caller["id"], ready=True, scope={"outcome": "coordinate"})
            set_scope(peer["id"], ready=True, scope={"outcome": "sort mail"})
            caller = {**caller, "scope_ready": True}
            reply = agent_preamble(
                caller,
                "Ask Inbox to draft the morning summary",
                api_key="k",
                provider="openai",
            )
        self.assertIn("Inbox reports:", reply)
        self.assertIn("Three messages need a reply.", reply)
        self.assertIn("From Lead:", calls["message"])

    def test_agent_profile_is_read_once_until_the_file_changes(self):
        import json

        from custom_agents import store

        store._AGENT_CACHE.clear()
        store._CHAT_INDEX.clear()
        tmp, root = _root()
        self.addCleanup(tmp.cleanup)
        with (
            patch("custom_agents.store.data_root", return_value=root),
            patch("memory.chat_log.create_new_chat", return_value="c1"),
            patch("memory.chat_log.rename_chat"),
        ):
            agent = store.create_agent(name="Inbox")
            path = root / "custom_agents" / agent["id"] / "agent.json"
            renamed = json.loads(path.read_text(encoding="utf-8"))
            renamed["name"] = "Renamed Inbox"
            renamed_text = json.dumps(renamed)
            store._AGENT_CACHE.clear()
            store._CHAT_INDEX.clear()
            reads = {"n": 0}
            real_open = Path.open

            def wrapped(self, mode="r", *args, **kwargs):
                text_mode = mode if isinstance(mode, str) else "r"
                if (
                    self.name == "agent.json"
                    and "r" in text_mode
                    and "w" not in text_mode
                    and "a" not in text_mode
                ):
                    reads["n"] += 1
                return real_open(self, mode, *args, **kwargs)

            with patch.object(Path, "open", wrapped):
                first = store.get_agent(agent["id"])
                after_first = reads["n"]
                first["name"] = "mutated"
                second = store.get_agent(agent["id"])
                by_chat = store.resolve_agent(None, "c1")
                after_second = reads["n"]
                path.write_text(renamed_text, encoding="utf-8")
                third = store.get_agent(agent["id"])
                missing = store.resolve_agent(None, "nobody")
        store._AGENT_CACHE.clear()
        store._CHAT_INDEX.clear()
        self.assertEqual(after_first, 1)
        self.assertEqual(after_second, after_first)
        self.assertEqual(second["name"], "Inbox")
        self.assertEqual(by_chat["name"], "Inbox")
        self.assertEqual(third["name"], "Renamed Inbox")
        self.assertIsNone(missing)
        self.assertEqual(reads["n"], 2)


class RoutineScopeTests(unittest.TestCase):
    def test_a_routine_does_not_run_before_scope_is_ready(self):
        import asyncio

        from custom_agents.scheduler import execute_routine
        from custom_agents.store import create_agent, upsert_routine

        tmp, root = _root()
        self.addCleanup(tmp.cleanup)
        calls = {"n": 0}

        def graph():
            calls["n"] += 1
            raise AssertionError("the router should not run")

        with (
            patch("custom_agents.store.data_root", return_value=root),
            patch("memory.chat_log.create_new_chat", return_value="c1"),
            patch("memory.chat_log.rename_chat"),
            patch("agents.router.create_router_graph", side_effect=graph),
        ):
            agent = create_agent(name="Inbox", brief="Sort mail")
            self.assertFalse(agent["scope_ready"])
            saved = upsert_routine(
                agent["id"],
                {
                    "name": "Morning",
                    "prompt": "Sort the inbox",
                    "enabled": True,
                    "schedule": {"kind": "once", "at": "2020-01-01T00:00:00+00:00"},
                },
            )
            routine_id = saved["routines"][0]["id"]
            out = asyncio.run(execute_routine(agent["id"], routine_id))
        self.assertEqual(calls["n"], 0)
        self.assertEqual(out["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
