"""F08/F09 + PR-09 foundations: admission parity and server-owned chat commit."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ServerOwnedChatCommitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _chat_env(self):
        import memory.chat_log as cl

        return patch.object(cl, "chats_dir", return_value=self.root)

    def test_commit_assigns_id_and_seq(self) -> None:
        import memory.chat_log as cl

        with self._chat_env():
            cl.create_new_chat()
            first = cl.commit_chat_message("user", "hello", chat_id=None)
            cid = first["chat_id"]
            second = cl.commit_chat_message("assistant", "hi there", chat_id=cid)
            self.assertFalse(first.get("deduped"))
            self.assertEqual(first["seq"], 1)
            self.assertTrue(first["id"])
            self.assertEqual(second["seq"], 2)
            rows = cl.read_chat_log(cid)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["id"], first["id"])
            self.assertEqual(rows[1]["seq"], 2)
            self.assertEqual(rows[1]["state"], "completed")

    def test_idempotency_key_prevents_double_commit(self) -> None:
        import memory.chat_log as cl

        with self._chat_env():
            cid = cl.create_new_chat()
            a = cl.commit_chat_message(
                "assistant", "done", chat_id=cid, idempotency_key="run:r1:assistant"
            )
            b = cl.commit_chat_message(
                "assistant", "done again", chat_id=cid, idempotency_key="run:r1:assistant"
            )
            self.assertTrue(b.get("deduped"))
            self.assertEqual(a["id"], b["id"])
            self.assertEqual(len(cl.read_chat_log(cid)), 1)
            self.assertEqual(cl.read_chat_log(cid)[0]["content"], "done")

    def test_disconnect_safe_turn_pair_and_after_seq(self) -> None:
        import memory.chat_log as cl

        with self._chat_env():
            cid = cl.create_new_chat()
            pair = cl.commit_turn_pair(
                cid,
                user_content="ping",
                assistant_content="pong",
                run_id="run-disconnect-1",
            )
            self.assertTrue(pair.get("server_committed"))
            # Simulate reconnect retry with the same run id.
            again = cl.commit_turn_pair(
                cid,
                user_content="ping",
                assistant_content="pong-retry",
                run_id="run-disconnect-1",
            )
            self.assertTrue(again["user"]["deduped"])
            self.assertTrue(again["assistant"]["deduped"])
            messages = cl.read_chat_log(cid)
            self.assertEqual(len(messages), 2)
            self.assertEqual(messages[1]["content"], "pong")
            replay = cl.messages_after_seq(cid, after_seq=1)
            self.assertEqual(len(replay["messages"]), 1)
            self.assertEqual(replay["messages"][0]["content"], "pong")
            self.assertEqual(replay["after_seq"], 1)


class AdmissionTransportParityTests(unittest.TestCase):
    def test_schedule_before_preamble_for_stream_and_non_stream(self) -> None:
        from agents.admission import ADMISSION_ORDER, admit_turn_preamble

        self.assertEqual(ADMISSION_ORDER[0], "schedule")
        self.assertEqual(ADMISSION_ORDER[1], "preamble")

        deferred = {"id": "sched-1", "reply": "Scheduled for later.", "task": "do it"}
        calls: list[str] = []

        def fake_schedule(_state):
            calls.append("schedule")
            return deferred

        def fake_preamble(*_a, **_k):
            calls.append("preamble")
            return "Ada reports:\n\nok"

        profile = {"id": "a1", "name": "Ada", "scope_ready": True, "tools": ["coding"]}
        for transport in ("stream", "non_stream"):
            calls.clear()
            with patch(
                "agents.orchestrator_schedule.schedule_from_turn", side_effect=fake_schedule
            ), patch(
                "custom_agents.dialogue.agent_preamble", side_effect=fake_preamble
            ):
                result = admit_turn_preamble(
                    message="ask Ada to check the build in 30 minutes",
                    chat_id="c1",
                    custom_profile=profile,
                    api_key="k",
                    provider="openai",
                    transport=transport,  # type: ignore[arg-type]
                )
            self.assertEqual(calls, ["schedule"], transport)
            self.assertEqual(result.action, "scheduled")
            self.assertEqual(result.transport, transport)
            self.assertIn("Scheduled", result.reply)

    def test_preamble_runs_when_no_schedule(self) -> None:
        from agents.admission import admit_turn_preamble

        profile = {"id": "a1", "name": "Ada", "scope_ready": True, "tools": []}
        with patch(
            "agents.orchestrator_schedule.schedule_from_turn", return_value=None
        ), patch(
            "custom_agents.dialogue.agent_preamble", return_value="Ada reports:\n\nok"
        ):
            stream = admit_turn_preamble(
                message="ask Ada to summarize inbox",
                custom_profile=profile,
                api_key="k",
                transport="stream",
            )
            non_stream = admit_turn_preamble(
                message="ask Ada to summarize inbox",
                custom_profile=profile,
                api_key="k",
                transport="non_stream",
            )
        self.assertEqual(stream.action, non_stream.action)
        self.assertEqual(stream.reply, non_stream.reply)
        self.assertEqual(stream.action, "dialogue")


class SharedWriteDenyTests(unittest.TestCase):
    def test_schedule_and_interactive_share_deny_for_shell(self) -> None:
        from agents.admission import shared_deny_rules

        with patch("agents.execution_policy.get_run_mode", return_value="agent"):
            interactive = shared_deny_rules("shell", unattended=False)
            scheduled = shared_deny_rules("shell", unattended=True)
        self.assertIsNone(interactive)
        self.assertIsNotNone(scheduled)
        self.assertTrue(scheduled.get("blocked"))
        self.assertTrue(scheduled.get("unattended"))
        self.assertIn("Unattended", scheduled.get("error") or "")

    def test_ask_mode_denies_shell_for_both_triggers(self) -> None:
        from agents.admission import shared_deny_rules

        with patch("agents.execution_policy.get_run_mode", return_value="ask"):
            interactive = shared_deny_rules("workspace_write", unattended=False)
            scheduled = shared_deny_rules("workspace_write", unattended=True)
        self.assertIsNotNone(interactive)
        self.assertIsNotNone(scheduled)
        self.assertTrue(interactive.get("blocked"))
        self.assertTrue(scheduled.get("blocked"))


class AttachCommitFieldsTests(unittest.TestCase):
    def test_attach_commit_fields_copies_public_meta(self) -> None:
        from main import _attach_commit_fields

        payload = _attach_commit_fields(
            {"reply": "hi", "run_id": "r1"},
            {
                "server_committed": True,
                "chat_id": "c1",
                "user": {
                    "id": "u1",
                    "seq": 1,
                    "deduped": False,
                    "message": {"id": "u1", "seq": 1, "role": "user"},
                },
                "assistant": {
                    "id": "a1",
                    "seq": 2,
                    "deduped": False,
                    "message": {"id": "a1", "seq": 2, "role": "assistant"},
                },
            },
        )
        self.assertTrue(payload["server_committed"])
        self.assertEqual(payload["chat_id"], "c1")
        self.assertEqual(payload["user_message"]["id"], "u1")
        self.assertEqual(payload["assistant_message"]["seq"], 2)

    def test_attach_skips_when_not_committed(self) -> None:
        from main import _attach_commit_fields

        payload = _attach_commit_fields({"reply": "x"}, {"server_committed": False})
        self.assertNotIn("server_committed", payload)


class SendMessageServerCommitRouteTests(unittest.TestCase):
    """Primary non-stream send: user before generation, assistant in finally."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        import memory.chat_log as cl

        # Isolate the module's current-chat pointer from other tests.
        self._chat_patches = [
            patch.object(cl, "chats_dir", return_value=self.root),
            patch.object(cl, "_current_path", None),
        ]
        for p in self._chat_patches:
            p.start()
            self.addCleanup(p.stop)
        self.chat_id = cl.create_new_chat()

    def test_cancelled_send_still_commits_user_and_stopped_assistant(self) -> None:
        import asyncio

        import memory.chat_log as cl
        from main import SendMessageRequest, send_message

        class Req:
            cookies = {}

            async def is_disconnected(self):
                return False

        class Graph:
            async def ainvoke(self, state, config=None):
                raise asyncio.CancelledError()

        body = SendMessageRequest(message="hello durable", chat_id=self.chat_id)

        async def go():
            with (
                patch("main._get_router_graph", return_value=Graph()),
                patch("main.is_feedback_complaint", return_value=False),
                patch("main.get_llm_api_key", return_value="test-key"),
                patch("main.get_llm_provider", return_value="openai"),
                patch("main._custom_agent_for_turn", return_value=None),
                patch("agents.admission.admit_turn_preamble") as admit,
            ):
                from agents.admission import AdmissionResult

                admit.return_value = AdmissionResult(action="continue", transport="non_stream")
                with self.assertRaises(asyncio.CancelledError):
                    await send_message(body, Req())

        from tests._async_compat import run as asyncio_run

        asyncio_run(go())
        rows = cl.read_chat_log(self.chat_id)
        self.assertEqual(len(rows), 2, rows)
        self.assertEqual(rows[0]["role"], "user")
        self.assertEqual(rows[0]["content"], "hello durable")
        self.assertEqual(rows[1]["role"], "assistant")
        self.assertEqual(rows[1]["content"], "Stopped.")

    def test_scheduled_early_return_commits_pair_and_uses_admission(self) -> None:
        import asyncio

        import memory.chat_log as cl
        from agents.admission import AdmissionResult
        from main import SendMessageRequest, send_message

        class Req:
            cookies = {}

            async def is_disconnected(self):
                return False

        body = SendMessageRequest(message="remind me in 30 minutes", chat_id=self.chat_id)
        admitted = AdmissionResult(
            action="scheduled",
            reply="Scheduled for later.",
            route="scheduled",
            transport="non_stream",
            deferred={"id": "s1", "reply": "Scheduled for later."},
        )

        async def go():
            with (
                patch("main.is_feedback_complaint", return_value=False),
                patch("main.get_llm_api_key", return_value="test-key"),
                patch("main.get_llm_provider", return_value="openai"),
                patch("main._custom_agent_for_turn", return_value=None),
                patch("agents.admission.admit_turn_preamble", return_value=admitted) as admit,
                patch("main.schedule_post_turn_observability"),
                patch("main._schedule_turn_writeback"),
                patch("main.trace_log"),
            ):
                out = await send_message(body, Req())
            admit.assert_called_once()
            self.assertEqual(admit.call_args.kwargs.get("transport"), "non_stream")
            return out

        from tests._async_compat import run as asyncio_run

        out = asyncio_run(go())
        self.assertTrue(out.get("server_committed"))
        self.assertEqual(out.get("route"), "scheduled")
        self.assertIn("Scheduled", out.get("reply") or "")
        self.assertTrue(out.get("user_message", {}).get("id"))
        self.assertTrue(out.get("assistant_message", {}).get("id"))
        rows = cl.read_chat_log(self.chat_id)
        self.assertEqual([r["role"] for r in rows], ["user", "assistant"])


if __name__ == "__main__":
    unittest.main()
