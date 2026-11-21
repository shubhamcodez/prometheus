"""Wave102 — Spec verdict: shipping dual-write/json-off defaults stay opt-in.

Oracles (8):
1. Spec verdict constant is opt_in_only
2. shipping_defaults_required_for_s1_s2_go is False
3. Defaults-off probe passes for all 16 pairs
4. evaluate report ok with shipping_defaults_on false
5. as_dict forces gates_go / s0_s5_go_claimed / product_defaults_flipped false
6. Catalog honesty fields stay false
7. Spec refs include §20 / §18.3 / §21(13) / §20.2
8. Optional canary flag is True (shipping-on is optional, not required)

Does **not** flip product yaml defaults or claim S0–S5 Go.
"""
from __future__ import annotations

import unittest

from runtime.product_defaults_spec_verdict import (
    REPORT_KIND,
    SPEC_REFS,
    SPEC_VERDICT,
    evaluate_product_defaults_spec_verdict,
)
from runtime.product_flag_soak import CUTOVER_FLAG_PAIRS, catalog_as_dict


class ProductDefaultsSpecVerdictTests(unittest.TestCase):
    def test_spec_verdict_is_opt_in_only(self) -> None:
        self.assertEqual(SPEC_VERDICT, "opt_in_only")

    def test_shipping_defaults_not_required_for_s1_s2_go(self) -> None:
        report = evaluate_product_defaults_spec_verdict()
        self.assertFalse(report.shipping_defaults_required_for_s1_s2_go)
        self.assertFalse(report.as_dict()["shipping_defaults_required_for_s1_s2_go"])

    def test_defaults_off_for_all_pairs(self) -> None:
        self.assertEqual(len(CUTOVER_FLAG_PAIRS), 16)
        report = evaluate_product_defaults_spec_verdict()
        self.assertTrue(report.defaults_off_ok)
        self.assertEqual(report.pair_count, 16)

    def test_evaluate_ok_shipping_defaults_off(self) -> None:
        report = evaluate_product_defaults_spec_verdict()
        self.assertTrue(report.ok, report.errors)
        self.assertFalse(report.shipping_defaults_on)
        self.assertFalse(report.product_defaults_flipped)
        self.assertEqual(report.spec_verdict, "opt_in_only")

    def test_as_dict_forces_no_go_fields(self) -> None:
        payload = evaluate_product_defaults_spec_verdict().as_dict()
        self.assertEqual(payload["kind"], REPORT_KIND)
        self.assertFalse(payload["gates_go"])
        self.assertFalse(payload["s0_s5_go_claimed"])
        self.assertFalse(payload["product_defaults_flipped"])
        self.assertFalse(payload["shipping_defaults_on"])
        self.assertTrue(payload["ok"])

    def test_catalog_honesty_unchanged(self) -> None:
        cat = catalog_as_dict()
        self.assertFalse(cat.get("product_defaults_flipped"))
        self.assertFalse(cat.get("gates_go"))
        self.assertFalse(cat.get("operator_product_on"))

    def test_spec_refs_cover_normative_sections(self) -> None:
        joined = " ".join(SPEC_REFS)
        self.assertIn("§20", joined)
        self.assertIn("§18.3", joined)
        self.assertIn("§21(13)", joined)
        self.assertIn("§20.2", joined)

    def test_optional_canary_acknowledged(self) -> None:
        report = evaluate_product_defaults_spec_verdict()
        self.assertTrue(report.optional_canary_shipping_defaults_on)
        self.assertTrue(report.operator_opt_in_soak_accepted)
        self.assertTrue(report.as_dict()["optional_canary_shipping_defaults_on"])


if __name__ == "__main__":
    unittest.main()
