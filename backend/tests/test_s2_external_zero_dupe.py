"""S2 Go fixtures: zero duplicate external sends (simulated).

Proves scheduled/external deliveries cannot double-send under duplicate ticks
or ambiguous timeouts (ADR-06/07). Uses deterministic FakeProvider — no live
Google keys required.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _data_root(tmp: str):
    return patch("config.data_root", return_value=Path(tmp))


class LedgerBasicsTests(unittest.TestCase):
    def setUp(self):
        from runtime.effect_ledger import clear_for_tests

        clear_for_tests()

    def test_begin_intent_dedupes_succeeded_key(self):
        from runtime.effect_ledger import begin_intent, mark_succeeded

        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            first = begin_intent(
                idempotency_key="orch:a:2026-11-19T09:00:00+00:00",
                channel="gmail",
                operation="gmail_send",
                args={"to": "a@b.c", "subject": "Hi"},
            )
            self.assertTrue(first.allowed)
            mark_succeeded(first.record["id"], receipt="msg_1")
            second = begin_intent(
                idempotency_key="orch:a:2026-11-19T09:00:00+00:00",
                channel="gmail",
                operation="gmail_send",
                args={"to": "a@b.c", "subject": "Hi"},
            )
            self.assertFalse(second.allowed)
            self.assertTrue(second.deduped)


class ZeroDupeSendTests(unittest.TestCase):
    def setUp(self):
        from runtime.effect_ledger import clear_for_tests

        clear_for_tests()

    def test_duplicate_tick_gmail_sends_once(self):
        from runtime.external_send import FakeProvider, execute_external_send

        fake = FakeProvider("gmail")
        key = "routine:agent1:r1:2026-11-19T09:00:00+00:00"
        args = {"to": "boss@example.com", "subject": "standup", "body": "done"}
        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            first = execute_external_send(
                channel="gmail",
                operation="gmail_send",
                args=args,
                idempotency_key=key,
                fake=fake,
            )
            second = execute_external_send(
                channel="gmail",
                operation="gmail_send",
                args=args,
                idempotency_key=key,
                fake=fake,
            )
        self.assertTrue(first.get("ok"))
        self.assertTrue(first.get("sent"))
        self.assertFalse(second.get("ok"))
        self.assertTrue(second.get("deduped"))
        self.assertEqual(len(fake.sends), 1)

    def test_duplicate_tick_calendar_create_sends_once(self):
        from runtime.external_send import FakeProvider, execute_external_send

        fake = FakeProvider("calendar")
        key = "orch:sched1:2026-11-19T15:00:00+00:00"
        args = {
            "summary": "Standup",
            "start_datetime": "2026-11-20T09:00:00",
            "end_datetime": "2026-11-20T09:30:00",
        }
        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            a = execute_external_send(
                channel="calendar",
                operation="event_create",
                args=args,
                idempotency_key=key,
                fake=fake,
            )
            b = execute_external_send(
                channel="calendar",
                operation="event_create",
                args=args,
                idempotency_key=key,
                fake=fake,
            )
        self.assertTrue(a.get("sent"))
        self.assertTrue(b.get("deduped"))
        self.assertEqual(len(fake.sends), 1)

    def test_social_and_mcp_outbox_paths_zero_dupe(self):
        from runtime.external_send import FakeProvider, execute_external_send

        for channel, op in (("social", "social_publish"), ("mcp", "mcp_call")):
            from runtime.effect_ledger import clear_for_tests

            clear_for_tests()
            fake = FakeProvider(channel)
            key = f"{channel}:occ:2026-11-19T10:00:00+00:00"
            with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
                first = execute_external_send(
                    channel=channel,
                    operation=op,
                    args={"text": "hello", "account": "ada"},
                    idempotency_key=key,
                    fake=fake,
                )
                again = execute_external_send(
                    channel=channel,
                    operation=op,
                    args={"text": "hello", "account": "ada"},
                    idempotency_key=key,
                    fake=fake,
                )
            self.assertTrue(first.get("sent"), channel)
            self.assertTrue(again.get("deduped"), channel)
            self.assertEqual(len(fake.sends), 1, channel)

    def test_ambiguous_timeout_blocks_blind_retry(self):
        from runtime.external_send import FakeProvider, execute_external_send

        fake = FakeProvider("gmail")
        fake.ambiguous_next = True
        key = "routine:a1:r1:2026-11-19T08:00:00+00:00"
        args = {"to": "a@b.c", "subject": "x", "body": "y"}
        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            first = execute_external_send(
                channel="gmail",
                operation="gmail_send",
                args=args,
                idempotency_key=key,
                fake=fake,
            )
            self.assertTrue(first.get("ambiguous"))
            self.assertEqual(first.get("effect_status"), "unknown")
            self.assertEqual(len(fake.sends), 0)
            # Blind retry must not send.
            second = execute_external_send(
                channel="gmail",
                operation="gmail_send",
                args=args,
                idempotency_key=key,
                fake=fake,
            )
            self.assertTrue(second.get("deduped"))
            self.assertEqual(len(fake.sends), 0)

    def test_reconcile_absent_allows_exactly_one_retry(self):
        from runtime.external_send import FakeProvider, execute_external_send, retry_after_reconcile

        fake = FakeProvider("gmail")
        fake.ambiguous_next = True
        key = "loop:1:2026-11-19T07:00:00+00:00"
        args = {"to": "a@b.c", "subject": "retry", "body": "once"}
        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            first = execute_external_send(
                channel="gmail",
                operation="gmail_send",
                args=args,
                idempotency_key=key,
                fake=fake,
            )
            effect_id = first["effect_id"]
            retried = retry_after_reconcile(
                effect_id=effect_id,
                channel="gmail",
                operation="gmail_send",
                args=args,
                idempotency_key=key,
                provider_has_effect=False,
                fake=fake,
            )
            self.assertTrue(retried.get("sent"))
            self.assertEqual(len(fake.sends), 1)
            third = execute_external_send(
                channel="gmail",
                operation="gmail_send",
                args=args,
                idempotency_key=key,
                fake=fake,
            )
            self.assertTrue(third.get("deduped"))
            self.assertEqual(len(fake.sends), 1)

    def test_reconcile_found_effect_does_not_resend(self):
        from runtime.external_send import FakeProvider, execute_external_send, retry_after_reconcile

        fake = FakeProvider("calendar")
        fake.ambiguous_next = True
        key = "orch:cal:2026-11-19T12:00:00+00:00"
        args = {"summary": "Sync"}
        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            first = execute_external_send(
                channel="calendar",
                operation="event_create",
                args=args,
                idempotency_key=key,
                fake=fake,
            )
            # Simulate provider actually created the event during the timeout.
            fake.sends.append({"operation": "event_create", "args": args, "receipt": "evt_ghost"})
            fake.remote["evt_ghost"] = fake.sends[-1]
            out = retry_after_reconcile(
                effect_id=first["effect_id"],
                channel="calendar",
                operation="event_create",
                args=args,
                idempotency_key=key,
                provider_has_effect=True,
                receipt="evt_ghost",
                fake=fake,
            )
            self.assertTrue(out.get("deduped"))
            self.assertEqual(out.get("error"), "reconciled_already_sent")
            # Only the simulated ghost — no second provider send from retry.
            self.assertEqual(len(fake.sends), 1)


class ScheduledOccurrenceTests(unittest.TestCase):
    def setUp(self):
        from runtime.effect_ledger import clear_for_tests

        clear_for_tests()

    def test_duplicate_scheduler_ticks_fire_send_once(self):
        from runtime.external_send import FakeProvider, scheduled_send_tick

        fake = FakeProvider("gmail")
        store: dict = {}
        kwargs = dict(
            occurrence_store=store,
            trigger_id="custom_agent_routine",
            owner="agent_inbox",
            due_at="2026-11-19T09:00:00+00:00",
            channel="gmail",
            operation="gmail_send",
            args={"to": "ops@example.com", "subject": "daily", "body": "ok"},
            fake=fake,
        )
        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            first = scheduled_send_tick(**kwargs)
            second = scheduled_send_tick(**kwargs)
        self.assertTrue(first.get("sent"))
        self.assertEqual(first.get("occurrence_status"), "admitted")
        self.assertTrue(second.get("deduped"))
        self.assertEqual(second.get("occurrence_status"), "duplicate")
        self.assertEqual(len(fake.sends), 1)

    def test_misfire_high_impact_never_replays_week_of_sends(self):
        from runtime.external_send import FakeProvider, execute_external_send
        from triggers.misfire import apply_misfire

        decision = apply_misfire("catch_up", missed_slots=10, max_catch_up=3, high_impact=True)
        self.assertEqual(decision.fire_count, 1)
        fake = FakeProvider("gmail")
        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            sent = 0
            for slot in range(decision.fire_count):
                key = f"routine:a1:r1:slot-{slot}"
                out = execute_external_send(
                    channel="gmail",
                    operation="gmail_send",
                    args={"to": "a@b.c", "subject": "catchup", "body": str(slot)},
                    idempotency_key=key,
                    fake=fake,
                )
                if out.get("sent"):
                    sent += 1
            # A duplicate wake for the same slot still does not multiply.
            again = execute_external_send(
                channel="gmail",
                operation="gmail_send",
                args={"to": "a@b.c", "subject": "catchup", "body": "0"},
                idempotency_key="routine:a1:r1:slot-0",
                fake=fake,
            )
        self.assertEqual(sent, 1)
        self.assertTrue(again.get("deduped"))
        self.assertEqual(len(fake.sends), 1)


class HitlGoogleWrapTests(unittest.TestCase):
    def setUp(self):
        from runtime.effect_ledger import clear_for_tests

        clear_for_tests()

    def test_maybe_gate_google_honors_idempotency_key(self):
        from agents.hitl import maybe_gate_google

        calls = {"n": 0}

        def execute():
            calls["n"] += 1
            return {"ok": True, "receipt": f"live-{calls['n']}", "id": f"msg-{calls['n']}"}

        args = {
            "to": "a@b.c",
            "subject": "Hi",
            "body": "x",
            "idempotency_key": "orch:g1:2026-11-19T09:00:00+00:00",
        }
        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            # Force the no-approval path; ledger still wraps the execute callable.
            with patch("agents.hitl.needs_approval", return_value=False), patch(
                "agents.execution_policy.deny_if_blocked", return_value=None
            ):
                first = maybe_gate_google("gmail_send", args, execute=execute)
                second = maybe_gate_google("gmail_send", args, execute=execute)
        self.assertTrue(first.get("ok") or first.get("sent"))
        self.assertEqual(calls["n"], 1)
        self.assertTrue(second.get("deduped") or second.get("blocked"))
        self.assertEqual(calls["n"], 1)

    def test_read_ops_skip_ledger(self):
        from agents.hitl import maybe_gate_google

        calls = {"n": 0}

        def execute():
            calls["n"] += 1
            return {"ok": True, "messages": []}

        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            with patch("agents.hitl.needs_approval", return_value=False), patch(
                "agents.execution_policy.deny_if_blocked", return_value=None
            ):
                maybe_gate_google("gmail_list", {"query": "in:inbox"}, execute=execute)
                maybe_gate_google("gmail_list", {"query": "in:inbox"}, execute=execute)
        self.assertEqual(calls["n"], 2)


class LiveGoogleResidualTests(unittest.TestCase):
    """Document residual: live Google reconcile is not required for S2 Go."""

    def test_live_google_not_required_for_zero_dupe_oracle(self):
        import os

        # Fixture suite stays green without OAuth tokens.
        self.assertFalse(bool((os.environ.get("GOOGLE_ACCESS_TOKEN") or "").strip()))
        from runtime.external_send import FakeProvider

        self.assertEqual(FakeProvider("gmail").name, "gmail")


if __name__ == "__main__":
    unittest.main()
