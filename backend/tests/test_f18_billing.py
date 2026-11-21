"""F18: separate effort / spend caps / usage / pricing; reservation + cancel."""
from __future__ import annotations

import unittest
from unittest.mock import patch


class PricingHonestyTests(unittest.TestCase):
    def tearDown(self):
        from agents import run_control

        rid = run_control.current_run_id()
        if rid:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")
        run_control.set_current_ids(run_id="", chat_id="")

    def test_model_specific_rates_differ_from_legacy_flat(self):
        from agents.models.pricing import estimate_usd, rates_for

        legacy = estimate_usd(1_000_000, 0, provider="openai", model_id="gpt-5.4")
        # Legacy flat was $0.50/M in; gpt-5.4 list is higher.
        self.assertNotEqual(legacy["usd"], 0.5)
        self.assertEqual(legacy["usd"], 2.5)
        self.assertEqual(rates_for("local", "qwen")["usd_per_million_in"], 0.0)
        local = estimate_usd(1_000_000, 500_000, provider="local", model_id="qwen")
        self.assertEqual(local["usd"], 0.0)
        self.assertEqual(local["cost_basis"], "estimated")

    def test_provider_usage_preferred_over_character_estimate(self):
        from agents.models.pricing import extract_provider_usage
        from agents.run_control import charge_model_call, finish_run, start_run

        usage = extract_provider_usage({"usage": {"prompt_tokens": 100, "completion_tokens": 20}})
        self.assertEqual(usage["tokens_in"], 100)
        self.assertEqual(usage["source"], "provider")

        with (
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.models.effort.capability", return_value={"model": "gpt-5.4"}),
        ):
            started = start_run(chat_id="f18-usage")
        rid = started["run_id"]
        # Character estimate would be tiny; provider says 100/20.
        charge_model_call(
            rid,
            "hi",
            "there",
            provider_usage={"usage": {"prompt_tokens": 100, "completion_tokens": 20}},
        )
        from agents.run_control import get_run

        row = get_run(rid)
        self.assertEqual(row["tokens_in"], 100)
        self.assertEqual(row["tokens_out"], 20)
        self.assertEqual(row["usage_source"], "provider")
        self.assertEqual(row["cost_basis"], "actual")
        finish_run(rid, "cancelled")


class EffortVsSpendSlashTests(unittest.TestCase):
    def test_effort_sets_reasoning_not_spend_cap(self):
        from tools.slash_runtime import run_slash

        with (
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_model_generation", return_value={"effort": "none", "fast": False}),
            patch("config.set_model_generation", return_value={"effort": "high", "fast": False}) as set_gen,
            patch("config.get_spend_limits", return_value={"max_tokens_per_run": 80000, "warn_tokens": 40000}),
            patch("config.set_spend_limits") as set_spend,
        ):
            out = run_slash("effort", "high", chat_id="c1")
        self.assertTrue(out.get("ok"))
        self.assertIn("Reasoning effort", out.get("markdown") or "")
        self.assertNotIn("Spend cap is now", out.get("markdown") or "")
        set_gen.assert_called()
        set_spend.assert_not_called()

    def test_spend_slash_sets_token_cap(self):
        from tools.slash_runtime import run_slash

        with patch("config.set_spend_limits") as set_spend:
            set_spend.return_value = {"max_tokens_per_run": 200_000, "warn_tokens": 100_000}
            out = run_slash("spend", "high", chat_id="c1")
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("spend_cap"), 200_000)
        set_spend.assert_called_once()
        kwargs = set_spend.call_args.kwargs
        self.assertEqual(kwargs.get("max_tokens_per_run"), 200_000)


class BillingPinAndReservationTests(unittest.TestCase):
    def tearDown(self):
        from agents import run_control

        rid = run_control.current_run_id()
        if rid:
            run_control.cancel_run(rid)
            run_control.finish_run(rid, status="cancelled")
        run_control.set_current_ids(run_id="", chat_id="")

    def test_billing_pin_frozen_across_provider_switch(self):
        from agents.run_control import get_run, start_run

        with (
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.models.effort.capability", return_value={"model": "gpt-5.4"}),
        ):
            started = start_run(chat_id="pin-bill", task_id="t1")
        rid = started["run_id"]
        self.assertEqual(started["billing_pin"]["provider"], "openai")
        self.assertEqual(started["billing_pin"]["model_id"], "gpt-5.4")

        with (
            patch("config.get_llm_provider", return_value="xai"),
            patch("agents.models.effort.capability", return_value={"model": "grok-4.7"}),
        ):
            again = start_run(chat_id="pin-bill", task_id="t1", run_id=rid)
        self.assertEqual(again["billing_pin"]["provider"], "openai")
        self.assertEqual(again["billing_pin"]["model_id"], "gpt-5.4")
        self.assertEqual(get_run(rid)["billing_pin"]["provider"], "openai")

    def test_reservation_counts_against_cap_and_cancel_releases(self):
        from agents.run_control import (
            cancel_run,
            get_run,
            reserve_tokens,
            spend_ok,
            start_run,
        )

        with (
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.models.effort.capability", return_value={"model": "gpt-5.4"}),
            patch(
                "agents.run_control.get_spend_limits",
                return_value={"max_tokens_per_run": 1000, "warn_tokens": 500},
            ),
        ):
            started = start_run(chat_id="reserve")
            rid = started["run_id"]
            reserve_tokens(rid, 1000)
            ok, info = spend_ok(rid)
            self.assertFalse(ok)
            self.assertEqual(info.get("reserved_tokens"), 1000)
            # Tokens used for charging are still zero — reservation is not billed progress.
            self.assertEqual(info.get("tokens_used"), 0)
            cancelled = cancel_run(rid)
            self.assertEqual(cancelled.get("reserved_tokens"), 0)
            self.assertEqual(get_run(rid)["tokens_used"], 0)

    def test_openai_pricing_uses_pinned_model_not_flat_rate(self):
        from agents.run_control import add_tokens, finish_run, start_run

        with (
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.models.effort.capability", return_value={"model": "gpt-5.4"}),
            patch("agents.tasks.update_task"),
        ):
            rec = start_run(chat_id="cost", task_id="t-cost")
            add_tokens(rec["run_id"], 1_000_000, 0)
            done = finish_run(rec["run_id"], "complete")
        # $2.50 / M in for gpt-5.4 — not the old flat $0.50.
        self.assertEqual(done.get("usd"), 2.5)
        self.assertEqual(done.get("cost_basis"), "estimated")
        self.assertEqual(done["cost_rates"]["usd_per_million_in"], 2.5)


if __name__ == "__main__":
    unittest.main()
