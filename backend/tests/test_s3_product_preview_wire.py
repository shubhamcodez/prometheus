"""S3 product coding→preview→browser wire foundations (Not Go).

Proves V4-CM-01 / XMO-01/02 in-process fixture without Playwright, installer,
live Google, or desktop VM E2E.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch


class ProductWireExtractTests(unittest.TestCase):
    def tearDown(self):
        from cross_modal.product_wire import clear_preview_handoffs

        clear_preview_handoffs()

    def test_extracts_prometheus_preview_html_tag(self):
        from cross_modal.product_wire import extract_preview_markup

        stdout = 'noise\nPROMETHEUS_PREVIEW_HTML:<h1 data-prometheus-preview="ok">Hi</h1>\n'
        markup = extract_preview_markup(stdout=stdout)
        self.assertIn("data-prometheus-preview", markup)

    def test_extracts_html_fence_and_index_file(self):
        from cross_modal.product_wire import extract_preview_markup

        fenced = extract_preview_markup(stdout="```html\n<div id='x'>ok</div>\n```")
        self.assertIn("<div", fenced)
        from_file = extract_preview_markup(files={"index.html": "<main>preview</main>"})
        self.assertIn("<main>", from_file)


class ProductWirePipelineTests(unittest.TestCase):
    def tearDown(self):
        from cross_modal.product_wire import clear_preview_handoffs

        clear_preview_handoffs()

    def test_sandbox_coding_preview_verifies_independent_state(self):
        from cross_modal.product_wire import run_coding_to_preview_browser

        html = '<html><body><h1 data-prometheus-preview="ok">Ready</h1></body></html>'
        result = run_coding_to_preview_browser(
            task_id="cm-t1",
            stdout=f"PROMETHEUS_PREVIEW_HTML:{html}",
            agent_trace="looks verified SUCCESS",
        )
        self.assertTrue(result.ok, result.as_dict())
        self.assertEqual(result.code, "verified")
        self.assertEqual(result.task_id, "cm-t1")
        self.assertEqual(result.independent_state.get("task_id"), "cm-t1")
        self.assertTrue(result.independent_state.get("preview_ok"))
        self.assertTrue(str(result.origin).startswith("sandbox://"))

    def test_trace_only_without_markup_fails(self):
        from cross_modal.product_wire import (
            candidate_from_coding_output,
            revision_digest,
            run_coding_to_preview_browser,
        )

        # Fail-marked markup → independent state preview_ok false even with gold trace.
        stdout = 'PROMETHEUS_PREVIEW_HTML:<div data-preview-ok="false"></div>'
        rev = revision_digest(candidate_from_coding_output(stdout=stdout))
        result = run_coding_to_preview_browser(
            task_id="cm-t2",
            stdout=stdout,
            agent_trace=f"verified {rev[:12]} SUCCESS gold phrase",
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "independent_state_mismatch")
        self.assertTrue((result.verdict.evidence or {}).get("trace_only_false_positive"))

    def test_revision_drift_refuses_browser_evidence(self):
        from cross_modal.product_wire import (
            start_coding_preview_browser,
            verify_coding_preview_session,
        )

        candidate = {"preview_markup": "<h1 data-prometheus-preview=\"ok\">v1</h1>", "build": "1"}
        bind, session, denied = start_coding_preview_browser(
            task_id="cm-t3",
            candidate=candidate,
            markup=candidate["preview_markup"],
        )
        self.assertIsNone(denied)
        drifted = verify_coding_preview_session(
            bind=bind,
            candidate={"preview_markup": candidate["preview_markup"], "build": "2"},
            session=session,
            agent_trace="ok",
        )
        self.assertFalse(drifted.ok)
        self.assertEqual(drifted.code, "revision_mismatch")

    def test_http_origin_without_allowlist_refused(self):
        from cross_modal.product_wire import run_coding_to_preview_browser

        result = run_coding_to_preview_browser(
            task_id="cm-t4",
            files={"index.html": "<h1 data-prometheus-preview=\"ok\">x</h1>"},
            origin="https://evil.example/app",
            allow_hosts=["preview.local"],
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "origin_not_allowlisted")

    def test_preview_session_refuses_unbound_host(self):
        from cross_modal.product_wire import start_coding_preview_browser

        bind, session, denied = start_coding_preview_browser(
            task_id="cm-t5",
            candidate={"preview_markup": "<p>x</p>"},
            markup="<p>x</p>",
        )
        self.assertIsNone(denied)
        note = session.goto("sandbox://admin")
        self.assertIn("Refusing", note)
        state = session.get_independent_state()
        self.assertTrue(str(state.get("refuse") or "").startswith("origin_refused"))

    def test_task_id_preserved_on_wire(self):
        from cross_modal.product_wire import run_coding_to_preview_browser

        result = run_coding_to_preview_browser(
            task_id="preserve-me",
            files={"preview.html": '<section data-prometheus-preview="ok">ui</section>'},
        )
        self.assertTrue(result.ok, result.as_dict())
        self.assertEqual(result.independent_state.get("task_id"), "preserve-me")
        self.assertEqual(result.bind.task_id, "preserve-me")


class ProductWireHandoffTests(unittest.TestCase):
    def tearDown(self):
        from cross_modal.product_wire import clear_preview_handoffs

        clear_preview_handoffs()

    def test_coding_stamp_publishes_handoff_consumed_by_browser_agent(self):
        from cross_modal.product_wire import attach_preview_candidate_to_tool, peek_preview_handoff

        html = '<html><body data-prometheus-preview="ok"><p>ui</p></body></html>'
        tool = attach_preview_candidate_to_tool(
            {"name": "python_sandbox", "input": "print preview"},
            task_id="run-handoff-1",
            run_id="run-handoff-1",
            stdout=f"PROMETHEUS_PREVIEW_HTML:{html}",
        )
        self.assertIn("cross_modal", tool)
        self.assertEqual(tool["cross_modal"]["task_id"], "run-handoff-1")
        self.assertIsNotNone(peek_preview_handoff("run-handoff-1"))

        from agents.browser_use.agent import run_browser_agent

        with patch("agents.execution_policy.assert_allowed", return_value=None):
            with patch("agents.hitl.needs_approval", return_value=False):
                msg = run_browser_agent(
                    "Verify the coding UI preview in the browser",
                    run_id="run-handoff-1",
                    api_key="test-key",
                    planner=lambda *_a, **_k: {"done": True, "note": "unused"},
                )
        self.assertIn("verified", msg.lower())
        self.assertIn("run-handoff-1", msg)
        self.assertIsNone(peek_preview_handoff("run-handoff-1"))

    def test_lease_fencing_blocks_second_preview_holder(self):
        from cross_modal.product_wire import run_coding_to_preview_browser
        from cross_modal.leases import ResourceLeaseStore

        store_holder = ResourceLeaseStore()
        # Occupy the same resource id the product wire uses.
        held = store_holder.acquire(resource_id="tab:preview:lease-t", holder="scheduled:wake")
        self.assertTrue(held.allowed)

        # Product wire uses a module-level lease store — seed it the same way.
        from cross_modal import product_wire as pw

        pw._LEASES.acquire(resource_id="tab:preview:lease-t", holder="scheduled:wake")
        result = run_coding_to_preview_browser(
            task_id="lease-t",
            files={"index.html": '<h1 data-prometheus-preview="ok">x</h1>'},
            run_id="typed-1",
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "lease_held")


class ProductWireSkillPathTests(unittest.TestCase):
    def tearDown(self):
        from cross_modal.product_wire import clear_preview_handoffs

        clear_preview_handoffs()

    def test_coding_runtime_goal_triggers_inline_preview_wire(self):
        from agents.skill_subagent import _run_subagent

        html = '<div data-prometheus-preview="ok">wired</div>'

        def fake_coding(*_a, **_k):
            from cross_modal.product_wire import attach_preview_candidate_to_tool

            tool = attach_preview_candidate_to_tool(
                {"name": "python_sandbox", "outcome": "unverified"},
                task_id="skill-wire",
                run_id="skill-wire",
                stdout=f"PROMETHEUS_PREVIEW_HTML:{html}",
            )
            return "sandbox ran", tool

        with patch("agents.coding_agent.run_coding_agent", side_effect=fake_coding):
            reply, meta = _run_subagent(
                "Build a widget and verify the UI preview in the browser",
                skill_name="code-task",
                tool="coding",
                api_key="k",
                provider="openai",
                on_step=None,
                run_id="skill-wire",
            )
        self.assertIn("Preview browser", reply)
        self.assertTrue((meta or {}).get("preview_browser", {}).get("ok"), meta)


if __name__ == "__main__":
    unittest.main()
