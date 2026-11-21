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

    def test_ask_peer_without_shared_grants_is_prompt_only(self):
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
            from custom_agents.store import create_agent, set_scope, update_agent

            caller = create_agent(name="Lead")
            peer = create_agent(name="Inbox")
            set_scope(caller["id"], ready=True, scope={"outcome": "coordinate"})
            set_scope(peer["id"], ready=True, scope={"outcome": "sort mail"})
            # No shared specialist grants → honest prompt-only path (F23).
            update_agent(caller["id"], {"tools": ["coding"]})
            update_agent(peer["id"], {"tools": ["google"]})
            caller = {**caller, "scope_ready": True, "tools": ["coding"]}
            reply = agent_preamble(
                caller,
                "Ask Inbox to draft the morning summary",
                api_key="k",
                provider="openai",
            )
        self.assertIn("prompt-only", reply.lower())
        self.assertIn("not tool-executed", reply.lower())
        self.assertIn("Three messages need a reply.", reply)
        self.assertIn("From Lead:", calls["message"])

    def test_ask_peer_with_shared_grants_runs_typed_child(self):
        from custom_agents.dialogue import agent_preamble

        tmp, root = _root()
        self.addCleanup(tmp.cleanup)
        captured = {}

        class Graph:
            async def ainvoke(self, state, config=None):
                captured["state"] = dict(state)
                return {"reply": "Patched the failing test."}

        with (
            patch("custom_agents.store.data_root", return_value=root),
            patch("memory.chat_log.create_new_chat", side_effect=["c1", "c2"]),
            patch("memory.chat_log.rename_chat"),
            patch("memory.chat_log.append_chat_log"),
            patch("agents.router.create_router_graph", return_value=Graph()),
        ):
            from custom_agents.store import create_agent, set_scope, update_agent

            caller = create_agent(name="Lead")
            peer = create_agent(name="Coder")
            set_scope(caller["id"], ready=True, scope={"outcome": "coordinate"})
            set_scope(peer["id"], ready=True, scope={"outcome": "fix bugs"})
            update_agent(caller["id"], {"tools": ["coding", "finance"]})
            update_agent(peer["id"], {"tools": ["coding", "shell"]})
            caller = {**caller, "scope_ready": True, "tools": ["coding", "finance"]}
            reply = agent_preamble(
                caller,
                "Ask Coder to fix the failing test",
                api_key="k",
                provider="openai",
            )
        self.assertIn("Coder reports (tools: coding):", reply)
        self.assertIn("Patched the failing test.", reply)
        self.assertEqual(captured["state"].get("custom_agent_tools"), ["coding"])
        self.assertTrue(captured["state"].get("orchestrator_fire"))
        self.assertIn("From Lead:", captured["state"].get("message") or "")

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


class ScheduledPromptTests(unittest.TestCase):
    def test_scheduled_system_prompt_lists_finance_without_the_gated_tools(self):
        import asyncio

        from custom_agents.context import build_agent_system_prompt

        tools = ["desktop", "browser", "mcp", "send", "delete", "finance"]
        profile = {
            "id": "sched-244",
            "name": "Ledger",
            "scope_ready": True,
            "chat_id": "",
            "tools": list(tools),
            "skills": [],
            "knowledge": [],
            "routines": [
                {
                    "id": "r1",
                    "prompt": "Check the quote",
                    "enabled": True,
                    "respect_quiet_hours": False,
                    "schedule": {"kind": "once", "at": "2020-01-01T00:00:00+00:00"},
                }
            ],
        }
        direct = build_agent_system_prompt(profile, "Check the quote") or ""
        self.assertIn("send", direct)
        self.assertIn("browser", direct)

        class Graph:
            def __init__(self):
                self.state = None

            async def ainvoke(self, state, config=None):
                self.state = state
                return {"reply": "ok"}

        routine_graph = Graph()
        fire_row = Graph()
        fire_profile = Graph()
        saved = {}

        def _save(item):
            saved["tools"] = list(item.get("tools") or [])
            return item

        async def run():
            from agents.orchestrator_schedule import _fire_one
            from custom_agents.scheduler import execute_routine

            with (
                patch("custom_agents.store.get_agent", return_value=profile),
                patch("custom_agents.store.save_agent", side_effect=_save),
                patch("config.in_quiet_hours", return_value=False),
                patch("config.get_llm_api_key", return_value=""),
                patch("config.get_llm_provider", return_value="openai"),
                patch("memory.chat_log.append_chat_log"),
                patch("agents.router.create_router_graph", return_value=routine_graph),
                patch("agents.orchestrator_schedule._advance"),
            ):
                await execute_routine("sched-244", "r1")
            row = {
                "chat_id": "",
                "task": "Check the quote",
                "custom_agent_id": "sched-244",
            }
            with (
                patch("custom_agents.store.get_agent", return_value=profile),
                patch("config.get_llm_api_key", return_value=""),
                patch("config.get_llm_provider", return_value="openai"),
                patch("memory.chat_log.append_chat_log"),
                patch("agents.router.create_router_graph", return_value=fire_row),
                patch("agents.orchestrator_schedule._advance"),
            ):
                await _fire_one({**row, "id": "row-244", "custom_agent_tools": list(tools)})
            with (
                patch("custom_agents.store.get_agent", return_value=profile),
                patch("config.get_llm_api_key", return_value=""),
                patch("config.get_llm_provider", return_value="openai"),
                patch("memory.chat_log.append_chat_log"),
                patch("agents.router.create_router_graph", return_value=fire_profile),
                patch("agents.orchestrator_schedule._advance"),
            ):
                await _fire_one({**row, "id": "row-244b"})

        asyncio.run(run())

        for state in (routine_graph.state, fire_row.state, fire_profile.state):
            system = (state or {}).get("custom_agent_system") or ""
            self.assertIn("finance", system)
            for name in ("send", "delete", "browser", "desktop", "mcp"):
                self.assertNotIn(name, system)
            self.assertEqual((state or {}).get("custom_agent_tools"), ["finance"])
        self.assertEqual(profile["tools"], tools)
        self.assertEqual(saved["tools"], tools)


if __name__ == "__main__":
    unittest.main()
