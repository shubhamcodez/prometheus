"""S1 launch-slice transport enrollment — schedule wake / peer ask / routine.

Proves the three internal adapters share ``admit_write_kind`` + pin freeze with
stream/non_stream. Does **not** claim S1 Go: leap commit, Actions, product
checkpointer ainvoke wiring, and broader trigger families remain open (TaskSpec/SQLite outbox
foundations are a sibling pack).
"""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch


class EnrollmentRegistryTests(unittest.TestCase):
    def test_launch_slice_transports_are_enrolled(self) -> None:
        from agents.admission import ENROLLED_TRANSPORTS, INTERNAL_TRANSPORTS

        for name in ("stream", "non_stream", "schedule_wake", "peer_ask", "custom_agent_routine"):
            self.assertIn(name, ENROLLED_TRANSPORTS)
        self.assertEqual(
            INTERNAL_TRANSPORTS,
            frozenset({"schedule_wake", "peer_ask", "custom_agent_routine"}),
        )

    def test_unenrolled_transport_rejects(self) -> None:
        from agents.admission import enrollment_write_gate, enroll_internal_transport

        with self.assertRaises(ValueError):
            enrollment_write_gate("shell", transport="voice_raw")
        with self.assertRaises(ValueError):
            enroll_internal_transport(transport="stream", message="x")


class SharedWriteGateParityTests(unittest.TestCase):
    def test_ask_denies_workspace_write_on_every_enrolled_transport(self) -> None:
        from agents.admission import ENROLLED_TRANSPORTS, enrollment_write_gate

        with patch("agents.execution_policy.get_run_mode", return_value="ask"):
            for transport in sorted(ENROLLED_TRANSPORTS):
                blocked = enrollment_write_gate("workspace_write", transport=transport)
                self.assertIsNotNone(blocked, transport)
                self.assertTrue(blocked.get("blocked"), transport)

    def test_unattended_ceiling_only_on_schedule_and_routine(self) -> None:
        from agents.admission import enrollment_write_gate

        with patch("agents.execution_policy.get_run_mode", return_value="agent"):
            peer = enrollment_write_gate("shell", transport="peer_ask")
            stream = enrollment_write_gate("shell", transport="stream")
            wake = enrollment_write_gate("shell", transport="schedule_wake")
            routine = enrollment_write_gate("shell", transport="custom_agent_routine")
        self.assertIsNone(peer)
        self.assertIsNone(stream)
        self.assertIsNotNone(wake)
        self.assertTrue(wake.get("unattended"))
        self.assertIsNotNone(routine)
        self.assertTrue(routine.get("unattended"))


class EnrollInternalTransportTests(unittest.TestCase):
    def tearDown(self) -> None:
        from agents import run_control

        rid = run_control.current_run_id()
        if rid:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")
        run_control.set_current_ids(run_id="", chat_id="")

    def test_schedule_wake_freezes_unattended_scheduled_pin(self) -> None:
        from agents.admission import enroll_internal_transport, finish_enrolled_turn

        with (
            patch("config.get_run_mode", return_value="agent"),
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_routing_model", return_value="gpt-test"),
            patch("config.get_autonomy_level", return_value="draft"),
        ):
            enrolled = enroll_internal_transport(
                transport="schedule_wake",
                message="check the build",
                chat_id="c-sched",
                task_id="sched-1",
            )
        try:
            self.assertEqual(enrolled.trigger, "scheduled")
            self.assertTrue(enrolled.unattended)
            self.assertTrue(enrolled.orchestrator_fire)
            self.assertTrue(enrolled.run_id)
            self.assertTrue(enrolled.pin.get("unattended"))
            self.assertEqual(enrolled.pin.get("trigger"), "scheduled")
            state = enrolled.apply_to_state({"message": "check the build"})
            self.assertTrue(state["orchestrator_fire"])
            self.assertEqual(state["admission_transport"], "schedule_wake")
            self.assertEqual(state["run_id"], enrolled.run_id)
        finally:
            finish_enrolled_turn(enrolled)

    def test_peer_ask_is_delegated_attended(self) -> None:
        from agents.admission import enroll_internal_transport, finish_enrolled_turn

        enrolled = enroll_internal_transport(
            transport="peer_ask",
            message="From Ada: summarize inbox",
            chat_id="c-peer",
            custom_profile={"id": "peer-1", "name": "Bea"},
        )
        try:
            self.assertEqual(enrolled.trigger, "delegated")
            self.assertFalse(enrolled.unattended)
            self.assertTrue(enrolled.orchestrator_fire)
            self.assertEqual(enrolled.meta.get("profile_id"), "peer-1")
        finally:
            finish_enrolled_turn(enrolled)

    def test_custom_agent_routine_is_scheduled_unattended(self) -> None:
        from agents.admission import enroll_internal_transport, finish_enrolled_turn

        enrolled = enroll_internal_transport(
            transport="custom_agent_routine",
            message="morning inbox",
            chat_id="c-r",
            custom_profile={"id": "a1"},
        )
        try:
            self.assertEqual(enrolled.trigger, "scheduled")
            self.assertTrue(enrolled.unattended)
        finally:
            finish_enrolled_turn(enrolled)


class CallSiteEnrollmentTests(unittest.TestCase):
    """True adapters call enroll_internal_transport before the graph."""

    def test_schedule_fire_enrolls_before_graph(self) -> None:
        from agents.admission import EnrolledTurn

        enrolled = EnrolledTurn(
            transport="schedule_wake",
            trigger="scheduled",
            run={"run_id": "orch-fire:s1:t0"},
            pin={"unattended": True, "trigger": "scheduled"},
            unattended=True,
        )
        enroll = MagicMock(return_value=enrolled)
        finish = MagicMock()
        graph = MagicMock()
        graph.ainvoke = AsyncMock(return_value={"reply": "ok"})

        async def go():
            with (
                patch(
                    "agents.admission.enroll_internal_transport", enroll
                ),
                patch("agents.admission.finish_enrolled_turn", finish),
                patch("agents.router.create_router_graph", return_value=graph),
                patch("config.get_llm_api_key", return_value="k"),
                patch("config.get_llm_provider", return_value="openai"),
                patch("agents.orchestrator_schedule._advance"),
                patch("memory.chat_log.commit_turn_pair") as commit,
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
                return commit

        commit = asyncio.run(go())
        enroll.assert_called_once()
        self.assertEqual(enroll.call_args.kwargs.get("transport"), "schedule_wake")
        self.assertEqual(enroll.call_args.kwargs.get("run_id"), "orch-fire:s1:t0")
        finish.assert_called_once()
        graph.ainvoke.assert_awaited_once()
        state = graph.ainvoke.await_args.args[0]
        self.assertTrue(state.get("orchestrator_fire"))
        self.assertEqual(state.get("admission_transport"), "schedule_wake")
        commit.assert_called_once()
        self.assertTrue(
            str(commit.call_args.kwargs.get("run_id") or "").startswith("orch-fire:")
        )

    def test_custom_agent_routine_enrolls_before_graph(self) -> None:
        from agents.admission import EnrolledTurn

        enrolled = EnrolledTurn(
            transport="custom_agent_routine",
            trigger="scheduled",
            run={"run_id": "rid-r"},
            pin={"unattended": True},
            unattended=True,
        )
        enroll = MagicMock(return_value=enrolled)
        finish = MagicMock()
        graph = MagicMock()
        graph.ainvoke = AsyncMock(return_value={"reply": "routine ok"})

        async def go():
            with (
                patch(
                    "agents.admission.enroll_internal_transport", enroll
                ),
                patch("agents.admission.finish_enrolled_turn", finish),
                patch("agents.router.create_router_graph", return_value=graph),
                patch("config.get_llm_api_key", return_value="k"),
                patch("config.get_llm_provider", return_value="openai"),
                patch(
                    "custom_agents.context.build_agent_system_prompt",
                    return_value="sys",
                ),
                patch(
                    "custom_agents.context.apply_unattended_tool_ceiling",
                    side_effect=lambda tools: list(tools),
                ),
            ):
                from custom_agents.scheduler import _invoke

                return await _invoke(
                    {
                        "prompt": "standing check",
                        "chat_id": "c2",
                        "profile": {"id": "a1", "name": "Ada", "tools": ["coding"]},
                        "tools": ["coding"],
                    }
                )

        reply = asyncio.run(go())
        self.assertEqual(reply, "routine ok")
        enroll.assert_called_once()
        self.assertEqual(
            enroll.call_args.kwargs.get("transport"), "custom_agent_routine"
        )
        finish.assert_called_once()

    def test_typed_peer_enrolls_and_server_commits(self) -> None:
        from agents.admission import EnrolledTurn

        enrolled = EnrolledTurn(
            transport="peer_ask",
            trigger="delegated",
            run={"run_id": "rid-peer"},
            pin={"trigger": "delegated"},
        )
        enroll = MagicMock(return_value=enrolled)
        finish = MagicMock()
        graph = MagicMock()
        graph.ainvoke = AsyncMock(return_value={"reply": "peer report"})

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        with (
            patch("agents.admission.enroll_internal_transport", enroll),
            patch("agents.admission.finish_enrolled_turn", finish),
            patch("agents.router.create_router_graph", return_value=graph),
            patch(
                "custom_agents.context.build_agent_system_prompt",
                return_value="sys",
            ),
            patch("custom_agents.dialogue._run_coro_sync", side_effect=lambda c: asyncio.run(c)),
            patch("memory.chat_log.chats_dir", return_value=root),
        ):
            import memory.chat_log as cl

            cid = cl.create_new_chat()
            peer = {
                "id": "p1",
                "name": "Bea",
                "chat_id": cid,
                "scope_ready": True,
                "tools": ["coding"],
            }
            from custom_agents.dialogue import _typed_peer_reply

            reply, rid = _typed_peer_reply(
                peer,
                "summarize inbox",
                caller="Ada",
                grants=["coding"],
                api_key="k",
                provider="openai",
            )
            self.assertEqual(reply, "peer report")
            self.assertEqual(rid, "rid-peer")
            enroll.assert_called_once()
            self.assertEqual(enroll.call_args.kwargs.get("transport"), "peer_ask")
            finish.assert_called_once()

            # Full delegate path server-commits the pair.
            enroll.reset_mock()
            finish.reset_mock()
            graph.ainvoke = AsyncMock(return_value={"reply": "again"})
            with (
                patch("agents.admission.enroll_internal_transport", enroll),
                patch("agents.admission.finish_enrolled_turn", finish),
                patch("agents.router.create_router_graph", return_value=graph),
                patch(
                    "custom_agents.dialogue._peer",
                    return_value=(peer, "summarize inbox"),
                ),
                patch(
                    "custom_agents.capabilities.intersect_capabilities",
                    return_value=["coding"],
                ),
                patch(
                    "custom_agents.capabilities.has_specialist_grants",
                    return_value=True,
                ),
                patch(
                    "custom_agents.capabilities.format_delegation_header",
                    return_value="Bea reports:\n\n",
                ),
            ):
                from custom_agents.dialogue import delegate_turn

                out = delegate_turn(
                    {"name": "Ada", "tools": ["coding"]},
                    "ask Bea to summarize inbox",
                    api_key="k",
                    provider="openai",
                )
            self.assertIn("again", out or "")
            rows = cl.read_chat_log(cid)
            # One pair from delegate_turn commit (typed reply itself does not commit).
            self.assertGreaterEqual(len(rows), 2)
            self.assertEqual(rows[-2]["role"], "user")
            self.assertEqual(rows[-1]["role"], "assistant")


if __name__ == "__main__":
    unittest.main()
