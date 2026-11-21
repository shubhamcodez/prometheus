"""S1 product ainvoke thread_id / invoke_config wiring foundations.

Covers:

1. stamp_thread_id + ainvoke_with_config pass RunnableConfig
2. Durable key priority (run_id over chat_id)
3. Missing durable key fails closed
4. Schedule / peer / custom-agent routine surfaces pass config
5. Uncheckpointed router accepts config
6. Checkpointed router + helper persists across reopen

Does **not** claim S1 Go (default graph still uncheckpointed; auto-replan
execution, full JSON→SQLite migration, leap, Actions still open).
"""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch


class AinvokeWiringHelperTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.graph_checkpointer import close_all_for_tests

        close_all_for_tests()

    def test_stamp_thread_id_prefers_run_id(self) -> None:
        from agents.graph_checkpoint import stamp_thread_id

        stamped = stamp_thread_id(
            {"chat_id": "c1", "run_id": "run-9", "message": "hi"}
        )
        self.assertEqual(stamped["thread_id"], "run-9")
        self.assertEqual(stamped["chat_id"], "c1")

    def test_ainvoke_with_config_passes_config_kwarg(self) -> None:
        from agents.graph_checkpoint import ainvoke_with_config

        graph = MagicMock()
        graph.ainvoke = AsyncMock(return_value={"reply": "ok", "route": "chat"})

        result = asyncio.run(
            ainvoke_with_config(
                graph,
                {"message": "ping", "run_id": "r1", "chat_id": "c1"},
            )
        )
        self.assertEqual(result["reply"], "ok")
        graph.ainvoke.assert_awaited_once()
        args, kwargs = graph.ainvoke.await_args
        state = args[0]
        self.assertEqual(state["thread_id"], "r1")
        self.assertEqual(state["run_id"], "r1")
        cfg = kwargs.get("config")
        self.assertIsInstance(cfg, dict)
        self.assertEqual(cfg["configurable"]["thread_id"], "r1")
        self.assertEqual(cfg["configurable"]["checkpoint_ns"], "")

    def test_ainvoke_with_config_requires_durable_key(self) -> None:
        from agents.graph_checkpoint import ainvoke_with_config

        graph = MagicMock()
        graph.ainvoke = AsyncMock(return_value={})
        with self.assertRaises(ValueError):
            asyncio.run(ainvoke_with_config(graph, {"message": "no keys"}))
        graph.ainvoke.assert_not_awaited()

    def test_uncheckpointed_graph_accepts_config(self) -> None:
        from typing import TypedDict

        from agents.graph_checkpoint import ainvoke_with_config
        from agents.router import create_router_graph
        from langgraph.graph import END, StateGraph

        class S(TypedDict, total=False):
            n: int
            thread_id: str
            run_id: str

        def bump(state: S) -> S:
            return {"n": int(state.get("n") or 0) + 1}

        builder = StateGraph(S)
        builder.add_node("bump", bump)
        builder.set_entry_point("bump")
        builder.add_edge("bump", END)
        graph = builder.compile()
        result = asyncio.run(
            ainvoke_with_config(graph, {"n": 1, "run_id": "wire-unckpt"})
        )
        self.assertEqual(result["n"], 2)
        self.assertEqual(result["thread_id"], "wire-unckpt")
        # Product default router remains uncheckpointed (compile-time).
        self.assertTrue(callable(getattr(create_router_graph(), "ainvoke", None)))

    def test_checkpointed_helper_persists_thread(self) -> None:
        from typing import TypedDict

        from agents.graph_checkpoint import ainvoke_with_config, invoke_config
        from langgraph.graph import END, StateGraph
        from runtime.graph_checkpointer import SqliteWalCheckpointer, close_all_for_tests

        class S(TypedDict, total=False):
            n: int
            thread_id: str
            run_id: str

        def bump(state: S) -> S:
            return {"n": int(state.get("n") or 0) + 5}

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "product-ainvoke.sqlite"
            close_all_for_tests()
            cp = SqliteWalCheckpointer(db)
            try:
                builder = StateGraph(S)
                builder.add_node("bump", bump)
                builder.set_entry_point("bump")
                builder.add_edge("bump", END)
                graph = builder.compile(checkpointer=cp)
                result = asyncio.run(
                    ainvoke_with_config(graph, {"n": 1, "run_id": "wire-ckpt-1"})
                )
                self.assertEqual(result["n"], 6)
                self.assertEqual(result["thread_id"], "wire-ckpt-1")
                snap = graph.get_state(invoke_config(run_id="wire-ckpt-1"))
                self.assertEqual(snap.values.get("n"), 6)
                self.assertEqual(snap.values.get("thread_id"), "wire-ckpt-1")
            finally:
                cp.close()
                close_all_for_tests()


class ProductSurfaceWiringTests(unittest.TestCase):
    def test_schedule_fire_passes_invoke_config(self) -> None:
        graph = MagicMock()
        graph.ainvoke = AsyncMock(return_value={"reply": "scheduled"})
        enrolled = MagicMock()
        enrolled.run_id = "orch-fire:s1:t0"
        enrolled.apply_to_state = lambda state: {
            **dict(state or {}),
            "run_id": "orch-fire:s1:t0",
            "admission_transport": "schedule_wake",
            "orchestrator_fire": True,
        }

        async def go():
            with (
                patch(
                    "agents.admission.enroll_internal_transport",
                    return_value=enrolled,
                ),
                patch("agents.admission.finish_enrolled_turn"),
                patch("agents.router.create_router_graph", return_value=graph),
                patch("config.get_llm_api_key", return_value="k"),
                patch("config.get_llm_provider", return_value="openai"),
                patch("agents.orchestrator_schedule._advance"),
                patch("memory.chat_log.commit_turn_pair"),
            ):
                from agents.orchestrator_schedule import _fire_one

                await _fire_one(
                    {
                        "id": "s1",
                        "chat_id": "c1",
                        "task": "check deploy",
                        "next_run_at": "t0",
                    }
                )

        asyncio.run(go())
        graph.ainvoke.assert_awaited_once()
        args, kwargs = graph.ainvoke.await_args
        self.assertEqual(args[0]["thread_id"], "orch-fire:s1:t0")
        self.assertEqual(kwargs["config"]["configurable"]["thread_id"], "orch-fire:s1:t0")

    def test_custom_agent_routine_passes_invoke_config(self) -> None:
        graph = MagicMock()
        graph.ainvoke = AsyncMock(return_value={"reply": "routine ok"})
        enrolled = MagicMock()
        enrolled.run_id = "routine-run-1"
        enrolled.apply_to_state = lambda state: {
            **dict(state or {}),
            "run_id": "routine-run-1",
            "admission_transport": "custom_agent_routine",
            "orchestrator_fire": True,
        }

        async def go():
            with (
                patch(
                    "agents.admission.enroll_internal_transport",
                    return_value=enrolled,
                ),
                patch("agents.admission.finish_enrolled_turn"),
                patch("agents.router.create_router_graph", return_value=graph),
                patch("config.get_llm_api_key", return_value="k"),
                patch("config.get_llm_provider", return_value="openai"),
                patch(
                    "custom_agents.context.build_agent_system_prompt",
                    return_value="sys",
                ),
                patch(
                    "custom_agents.context.apply_unattended_tool_ceiling",
                    side_effect=lambda tools: list(tools or []),
                ),
            ):
                from custom_agents.scheduler import _invoke

                return await _invoke(
                    {
                        "profile": {"id": "agent-a", "tools": []},
                        "tools": [],
                        "prompt": "standup",
                        "chat_id": "c-routine",
                    }
                )

        reply = asyncio.run(go())
        self.assertEqual(reply, "routine ok")
        args, kwargs = graph.ainvoke.await_args
        self.assertEqual(args[0]["thread_id"], "routine-run-1")
        self.assertEqual(kwargs["config"]["configurable"]["thread_id"], "routine-run-1")

    def test_peer_ask_passes_invoke_config(self) -> None:
        graph = MagicMock()
        graph.ainvoke = AsyncMock(return_value={"reply": "peer report"})
        enrolled = MagicMock()
        enrolled.run_id = "peer-run-9"
        enrolled.apply_to_state = lambda state: {
            **dict(state or {}),
            "run_id": "peer-run-9",
            "admission_transport": "peer_ask",
            "orchestrator_fire": True,
        }

        with (
            patch(
                "agents.admission.enroll_internal_transport",
                return_value=enrolled,
            ),
            patch("agents.admission.finish_enrolled_turn"),
            patch("agents.router.create_router_graph", return_value=graph),
            patch(
                "custom_agents.context.build_agent_system_prompt",
                return_value="sys",
            ),
            patch(
                "custom_agents.dialogue._run_coro_sync",
                side_effect=lambda coro: asyncio.run(coro),
            ),
        ):
            from custom_agents.dialogue import _typed_peer_reply

            reply, run_id = _typed_peer_reply(
                {"id": "peer-a", "chat_id": "c-peer", "tools": ["shell"]},
                "summarize inbox",
                caller="caller",
                grants=["shell"],
                api_key="k",
                provider="openai",
            )
        self.assertEqual(reply, "peer report")
        self.assertEqual(run_id, "peer-run-9")
        args, kwargs = graph.ainvoke.await_args
        self.assertEqual(args[0]["thread_id"], "peer-run-9")
        self.assertEqual(kwargs["config"]["configurable"]["thread_id"], "peer-run-9")

    def test_interactive_send_message_helper_shape(self) -> None:
        """Mirrors main send-message / stream: run_id + chat_id → config."""
        from agents.graph_checkpoint import ainvoke_with_config

        graph = MagicMock()
        graph.ainvoke = AsyncMock(return_value={"reply": "streamed"})
        initial_state: dict[str, Any] = {
            "message": "hello",
            "chat_id": "chat-42",
            "run_id": "ns-run-42",
            "api_key": "",
            "provider": "openai",
        }
        asyncio.run(ainvoke_with_config(graph, initial_state))
        cfg = graph.ainvoke.await_args.kwargs["config"]
        self.assertEqual(cfg["configurable"]["thread_id"], "ns-run-42")


if __name__ == "__main__":
    unittest.main()
