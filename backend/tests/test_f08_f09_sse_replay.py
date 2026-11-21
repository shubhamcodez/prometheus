"""F09 SSE / disconnect replay E2E (chat-log seq + outbox).

Proves the strongest automated reconnect path without a live browser EventSource:

1. Server commits a turn pair under a run id (as stream/send do).
2. Client "disconnects" with only ``after_seq`` known (stream ``accepted`` cursor).
3. ``messages_after_seq`` (same helper as ``GET /chat/messages/{id}``) returns
   exactly the missing rows once.
4. Retry of the same run id dedupes; replay stays stable.
5. Process-local outbox records the same seqs for the future SQLite outbox.
6. Mid-frame: client held ``after_seq`` from the accepted user seq; assistant
   committed after hangup still replays exactly once.

UI merge / no-dupe assistant turns: ``frontend/src/sseReplayReconcile.test.js``
(fetch + ReadableStream SSE; product does not use ``window.EventSource``).
Native Chromium EventSource E2E is N/A for this client (see residuals doc).
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class SseReplayChatLogE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        import memory.chat_log as cl
        from memory.conversation_outbox import clear_outbox_for_tests

        clear_outbox_for_tests()
        self.addCleanup(clear_outbox_for_tests)
        self._chat_patches = [
            patch.object(cl, "chats_dir", return_value=self.root),
            patch.object(cl, "_current_path", None),
        ]
        for p in self._chat_patches:
            p.start()
            self.addCleanup(p.stop)
        self.chat_id = cl.create_new_chat()

    def test_messages_after_seq_replays_exactly_once_after_disconnect(self) -> None:
        import memory.chat_log as cl
        from memory.conversation_outbox import peek_outbox

        pair = cl.commit_turn_pair(
            self.chat_id,
            user_content="ping",
            assistant_content="pong durable",
            run_id="sse-replay-run-1",
        )
        self.assertTrue(pair.get("server_committed"))
        user_seq = int(pair["user"]["seq"])
        asst_seq = int(pair["assistant"]["seq"])
        self.assertEqual(user_seq + 1, asst_seq)

        # Client saw user seq (or run id), then lost the SSE done frame.
        body = cl.messages_after_seq(self.chat_id, after_seq=user_seq)
        self.assertEqual(body.get("chat_id"), self.chat_id)
        self.assertEqual(body.get("after_seq"), user_seq)
        msgs = body.get("messages") or []
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].get("content"), "pong durable")
        self.assertEqual(int(msgs[0].get("seq")), asst_seq)

        # Disconnect retry of the same stream run must not double-append.
        again = cl.commit_turn_pair(
            self.chat_id,
            user_content="ping",
            assistant_content="pong-retry-should-dedupe",
            run_id="sse-replay-run-1",
        )
        self.assertTrue(again["user"]["deduped"])
        self.assertTrue(again["assistant"]["deduped"])

        msgs2 = cl.messages_after_seq(self.chat_id, after_seq=user_seq).get("messages") or []
        self.assertEqual(len(msgs2), 1)
        self.assertEqual(msgs2[0].get("content"), "pong durable")

        outbox = peek_outbox(chat_id=self.chat_id, after_seq=0, limit=50)
        seqs = {int(r.get("seq") or 0) for r in outbox}
        self.assertIn(user_seq, seqs)
        self.assertIn(asst_seq, seqs)

    def test_replay_empty_when_client_already_caught_up(self) -> None:
        import memory.chat_log as cl

        pair = cl.commit_turn_pair(
            self.chat_id,
            user_content="a",
            assistant_content="b",
            run_id="sse-replay-run-2",
        )
        last = int(pair["assistant"]["seq"])
        self.assertEqual(
            cl.messages_after_seq(self.chat_id, after_seq=last).get("messages") or [],
            [],
        )

    def test_mid_frame_accepted_after_seq_replays_assistant_once(self) -> None:
        """Client saw stream ``accepted.after_seq`` (= user seq), then body closed mid-frame."""
        import memory.chat_log as cl

        user = cl.commit_chat_message(
            "user",
            "ping mid-frame",
            chat_id=self.chat_id,
            idempotency_key="run:mid-frame-1:user",
        )
        user_seq = int(user["seq"])
        # Same cursor the stream ``accepted`` event publishes before tokens.
        accepted_after_seq = user_seq

        asst = cl.commit_chat_message(
            "assistant",
            "durable after hangup",
            chat_id=self.chat_id,
            idempotency_key="run:mid-frame-1:assistant",
        )
        asst_seq = int(asst["seq"])

        body = cl.messages_after_seq(self.chat_id, after_seq=accepted_after_seq)
        self.assertEqual(body.get("after_seq"), accepted_after_seq)
        msgs = body.get("messages") or []
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].get("role"), "assistant")
        self.assertEqual(msgs[0].get("content"), "durable after hangup")
        self.assertEqual(int(msgs[0].get("seq")), asst_seq)

        # Reconnect with the same cursor must not invent a second assistant row.
        again = cl.messages_after_seq(self.chat_id, after_seq=accepted_after_seq)
        self.assertEqual(len(again.get("messages") or []), 1)
        self.assertEqual((again.get("messages") or [])[0].get("id"), asst.get("id"))


if __name__ == "__main__":
    unittest.main()
