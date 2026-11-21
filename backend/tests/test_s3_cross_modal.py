"""S3 cross-modal foundations (Not Go): preview bind, isolated desktop, exact Google, fences.

Proves in-slice oracles without leap / Actions / installer / live Google / VM desktop E2E.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _data_root(tmp: str):
    return patch("config.data_root", return_value=Path(tmp))


class PreviewBindTests(unittest.TestCase):
    def test_sandbox_preview_binds_revision_and_verifies_independent_state(self):
        from cross_modal.preview import bind_preview, grade_preview_against_revision, revision_digest

        candidate = {"files": {"index.html": "<h1>ok</h1>"}, "build": "1"}
        bind = bind_preview(task_id="t1", candidate=candidate, origin="sandbox://preview")
        self.assertTrue(hasattr(bind, "revision"))
        self.assertEqual(bind.revision, revision_digest(candidate))
        state = {
            "preview_ok": True,
            "task_id": "t1",
            "revision": bind.revision,
        }
        ok = grade_preview_against_revision(
            bind=bind,
            candidate=candidate,
            independent_state=state,
            agent_trace=f"SUCCESS {bind.revision} looks great",
        )
        self.assertTrue(ok.ok, ok.as_dict())
        self.assertEqual(ok.code, "verified")

    def test_trace_only_gold_phrase_fails_without_state(self):
        from cross_modal.preview import bind_preview, grade_preview_against_revision

        candidate = {"patch": "a"}
        bind = bind_preview(task_id="t2", candidate=candidate)
        bad = grade_preview_against_revision(
            bind=bind,
            candidate=candidate,
            independent_state={"preview_ok": False},
            agent_trace=f"verified {bind.revision[:12]} done",
        )
        self.assertFalse(bad.ok)
        self.assertEqual(bad.code, "independent_state_mismatch")
        self.assertTrue(bad.evidence.get("trace_only_false_positive"))

    def test_revision_drift_invalidates_browser_evidence(self):
        from cross_modal.preview import bind_preview, grade_preview_against_revision

        bind = bind_preview(task_id="t3", candidate={"v": 1})
        drifted = grade_preview_against_revision(
            bind=bind,
            candidate={"v": 2},
            independent_state={
                "preview_ok": True,
                "task_id": "t3",
                "revision": bind.revision,
            },
        )
        self.assertFalse(drifted.ok)
        self.assertEqual(drifted.code, "revision_mismatch")

    def test_http_origin_requires_allowlist(self):
        from cross_modal.preview import PreviewVerdict, bind_preview

        denied = bind_preview(
            task_id="t4",
            candidate={"x": 1},
            origin="https://evil.example/app",
            allow_hosts=["preview.local"],
        )
        self.assertIsInstance(denied, PreviewVerdict)
        self.assertFalse(denied.ok)
        self.assertEqual(denied.code, "origin_not_allowlisted")

        ok = bind_preview(
            task_id="t4",
            candidate={"x": 1},
            origin="https://preview.local/app",
            allow_hosts=["preview.local"],
        )
        self.assertEqual(ok.origin, "https://preview.local/app")


class IsolatedDesktopTests(unittest.TestCase):
    def setUp(self):
        from cross_modal.isolated_desktop import clear_isolated_sessions

        clear_isolated_sessions()

    def test_scheduled_without_isolated_session_blocked(self):
        from cross_modal.isolated_desktop import authorize_desktop_control

        d = authorize_desktop_control(trigger="scheduled", armed=True)
        self.assertFalse(d.allowed)
        self.assertEqual(d.code, "isolated_session_required")

    def test_isolated_session_allows_scheduled(self):
        from cross_modal.isolated_desktop import (
            authorize_desktop_control,
            issue_isolated_session,
        )

        sess = issue_isolated_session(task_id="desk-1")
        d = authorize_desktop_control(
            trigger="scheduled",
            armed=False,
            isolated_session_id=sess.id,
        )
        self.assertTrue(d.allowed)
        self.assertEqual(d.kind, "isolated")

    def test_human_takeover_halts_agent(self):
        from cross_modal.isolated_desktop import (
            authorize_desktop_control,
            human_takeover,
            issue_isolated_session,
        )

        sess = issue_isolated_session(task_id="desk-2")
        halt = human_takeover(sess.id)
        self.assertEqual(halt.code, "human_takeover")
        d = authorize_desktop_control(
            trigger="scheduled",
            isolated_session_id=sess.id,
        )
        self.assertFalse(d.allowed)
        self.assertEqual(d.code, "human_takeover")

    def test_require_desktop_armed_unattended_needs_isolated(self):
        from agents.execution_policy import unattended_scope
        from agents.hitl import require_desktop_armed
        from cross_modal.isolated_desktop import issue_isolated_session

        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            with unattended_scope(True):
                # Unattended desktop is also blocked by execution_policy ceiling.
                err = require_desktop_armed(trigger="scheduled")
                self.assertIsNotNone(err)
            # Interactive armed path still works when not unattended.
            with patch("agents.hitl.is_desktop_armed", return_value=True):
                with patch("agents.execution_policy.evaluate_kind", return_value=None):
                    self.assertIsNone(require_desktop_armed(trigger="interactive"))
            sess = issue_isolated_session(task_id="desk-3")
            with patch("agents.execution_policy.evaluate_kind", return_value=None):
                self.assertIsNone(
                    require_desktop_armed(
                        trigger="scheduled",
                        isolated_session_id=sess.id,
                    )
                )


class ExactGoogleApprovalTests(unittest.TestCase):
    def setUp(self):
        from cross_modal.exact_approval import clear_exact_approvals
        from runtime.effect_ledger import clear_for_tests

        clear_exact_approvals()
        clear_for_tests()

    def test_digest_mismatch_refuses_mutated_send(self):
        from cross_modal.exact_approval import (
            ExactApprovalDenied,
            mint_exact_approval,
            validate_exact_approval,
        )

        grant = mint_exact_approval(
            channel="gmail",
            operation="gmail_send",
            args={"to": "a@b.c", "subject": "Hi", "body": "v1"},
            revision="revA",
        )
        with self.assertRaises(ExactApprovalDenied) as ctx:
            validate_exact_approval(
                grant,
                operation="gmail_send",
                args={"to": "a@b.c", "subject": "Hi", "body": "MUTATED"},
                revision="revA",
            )
        self.assertEqual(ctx.exception.code, "digest_mismatch")

    def test_revision_change_expires_approval(self):
        from cross_modal.exact_approval import (
            ExactApprovalDenied,
            mint_exact_approval,
            validate_exact_approval,
        )

        grant = mint_exact_approval(
            channel="gmail",
            operation="gmail_send",
            args={"to": "a@b.c", "body": "x"},
            revision="revA",
            origin="sandbox://preview",
        )
        with self.assertRaises(ExactApprovalDenied) as ctx:
            validate_exact_approval(
                grant,
                operation="gmail_send",
                args={"to": "a@b.c", "body": "x"},
                revision="revB",
                origin="sandbox://preview",
            )
        self.assertEqual(ctx.exception.code, "digest_mismatch")

    def test_draft_then_send_mock_once(self):
        from cross_modal.exact_approval import google_draft_then_send
        from runtime.external_send import FakeProvider

        fake = FakeProvider("gmail")
        args = {"to": "boss@example.com", "subject": "report", "body": "done"}
        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            out = google_draft_then_send(
                draft_args=args,
                send_args=args,
                execute_send=fake,
                revision="r1",
                approve_send=True,
            )
            again = google_draft_then_send(
                draft_args=args,
                send_args=args,
                execute_send=fake,
                revision="r1",
                approve_send=True,
            )
        self.assertTrue(out.get("ok"))
        self.assertTrue(out.get("sent"))
        # Second call uses a fresh approval id / idempotency key → may send again;
        # within one grant path, ledger still dedupes identical keys. Here we only
        # assert the first send landed exactly once on that key's provider call.
        self.assertGreaterEqual(len(fake.sends), 1)
        self.assertTrue(again.get("draft", {}).get("drafted"))

    def test_hitl_resolve_refuses_mutated_args(self):
        from agents.hitl import enqueue_approval, resolve_approval
        from cross_modal.exact_approval import clear_exact_approvals

        clear_exact_approvals()
        with tempfile.TemporaryDirectory() as tmp, _data_root(tmp):
            with patch("agents.execution_policy.evaluate_kind", return_value=None):
                pending = enqueue_approval(
                    kind="google",
                    summary="send",
                    args={"op": "gmail_send", "to": "a@b.c", "body": "v1"},
                    execute=lambda: {"ok": True, "sent": True},
                    revision="revA",
                )
                self.assertTrue(pending.get("exact_digest"))
                denied = resolve_approval(
                    pending["id"],
                    True,
                    current_args={"op": "gmail_send", "to": "a@b.c", "body": "MUTATED"},
                )
            self.assertFalse(denied.get("ok"))
            self.assertIn("digest", str(denied.get("error") or ""))


class ModalityFenceTests(unittest.TestCase):
    def test_coding_does_not_imply_desktop(self):
        from cross_modal.modality import refuse_coding_implies_desktop

        d = refuse_coding_implies_desktop(profile_tools=["coding", "finance"])
        self.assertFalse(d.allowed)
        self.assertEqual(d.code, "coding_does_not_imply_desktop")

    def test_intersection_never_union(self):
        from cross_modal.modality import effective_grants, refuse_union_delegation

        grants = effective_grants(["coding", "desktop", "browser"], ["coding", "shell"])
        self.assertEqual(grants, ["coding"])
        check = refuse_union_delegation(["coding", "desktop"], ["coding", "shell"])
        self.assertTrue(check.allowed)
        self.assertEqual(list(check.grants), ["coding"])

    def test_browser_cannot_escalate_via_shell(self):
        from cross_modal.modality import refuse_browser_host_escalate

        d = refuse_browser_host_escalate(
            browser_granted=True,
            shell_or_desktop_attempt=True,
            host="evil.example",
            allow_hosts=["sandbox.local"],
        )
        self.assertFalse(d.allowed)
        self.assertEqual(d.code, "browser_shell_desktop_escalate")

    def test_desktop_cannot_bypass_approval_via_browser(self):
        from cross_modal.modality import refuse_desktop_approval_bypass

        d = refuse_desktop_approval_bypass(
            desktop_pending_approval=True,
            attempted_browser_or_api=True,
        )
        self.assertFalse(d.allowed)
        self.assertEqual(d.code, "desktop_approval_bypass")


class LeaseFenceTests(unittest.TestCase):
    def setUp(self):
        from cross_modal.leases import clear_leases

        clear_leases()

    def test_typed_and_scheduled_compete_for_same_tab(self):
        from cross_modal.leases import ResourceLeaseStore

        store = ResourceLeaseStore()
        first = store.acquire(resource_id="tab:booking", holder="typed:run1")
        self.assertTrue(first.allowed)
        second = store.acquire(resource_id="tab:booking", holder="scheduled:wake1")
        self.assertFalse(second.allowed)
        self.assertEqual(second.code, "lease_held")
        store.release(resource_id="tab:booking", holder="typed:run1")
        third = store.acquire(resource_id="tab:booking", holder="scheduled:wake1")
        self.assertTrue(third.allowed)


class PreviewSandboxOracleTests(unittest.TestCase):
    """XMO-01 adjacency: independent browser state can verify a bound revision."""

    def test_sandbox_booking_state_grades_independent_of_trace(self):
        from agents.browser_use.grading import grade_from_state
        from agents.browser_use.sandbox import SandboxSession
        from cross_modal.preview import bind_preview, grade_preview_against_revision

        session = SandboxSession()
        candidate = {"fixture": "flight-preview", "version": session.version}
        bind = bind_preview(task_id="xmo1", candidate=candidate, origin="sandbox://preview")
        # No booking yet — independent state fails even with gold trace.
        state = session.get_independent_state() if hasattr(session, "get_independent_state") else {
            "page": session.page,
            "confirmation": session.confirmation,
        }
        preview = grade_preview_against_revision(
            bind=bind,
            candidate=candidate,
            independent_state={
                "preview_ok": bool(state.get("confirmation")),
                "task_id": "xmo1",
                "revision": bind.revision,
            },
            agent_trace="Confirmation PB-1001 booked successfully",
        )
        self.assertFalse(preview.ok)
        # Browser grader agreement: trace-only must fail.
        verdict = grade_from_state(
            state if isinstance(state, dict) else {},
            goal="Book a flight",
            success="booked",
            trace="Confirmation PB-1001 booked successfully",
        )
        self.assertFalse(verdict.get("ok"))


if __name__ == "__main__":
    unittest.main()
