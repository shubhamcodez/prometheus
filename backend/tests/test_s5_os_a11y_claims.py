"""S5 launch-slice foundations: OS matrix / a11y / claim eligibility fail-closed."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
ARCH = ROOT / "docs" / "architecture"
PLATFORM_YAML = ARCH / "supported-platform-capabilities.yaml"
CLAIM_YAML = ARCH / "learning-claim-eligibility.yaml"
A11Y_YAML = ARCH / "accessibility-readiness.yaml"


class S5ContractFilesTests(unittest.TestCase):
    def test_normative_architecture_files_exist(self):
        self.assertTrue(PLATFORM_YAML.is_file(), PLATFORM_YAML)
        self.assertTrue(CLAIM_YAML.is_file(), CLAIM_YAML)
        self.assertTrue(A11Y_YAML.is_file(), A11Y_YAML)

    def test_platform_matrix_advertises_nothing_yet(self):
        doc = yaml.safe_load(PLATFORM_YAML.read_text(encoding="utf-8"))
        platforms = doc.get("platforms") or []
        self.assertGreaterEqual(len(platforms), 3)
        for row in platforms:
            self.assertFalse(
                row.get("advertised_supported"),
                f"{row.get('id')} must not be advertised without tested evidence",
            )
            self.assertNotEqual(
                str(row.get("evidence_status") or "").lower(),
                "tested",
                f"{row.get('id')} must not claim tested without packaging proof",
            )


class S5PlatformCapabilitiesTests(unittest.TestCase):
    def test_unknown_platform_fails_closed(self):
        from release_gates.platform_capabilities import advertise_platform

        d = advertise_platform("haiku-riscv")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "UNSUPPORTED_PLATFORM")

    def test_windows_arm64_not_advertiseable_while_automated_partial(self):
        from release_gates.platform_capabilities import advertise_platform

        d = advertise_platform("windows-arm64")
        self.assertFalse(d.ok)
        self.assertIn(d.reason_code, {"UNTESTED_PLATFORM", "NOT_ADVERTISED"})

    def test_macos_surface_unavailable(self):
        from release_gates.platform_capabilities import platform_surface_status

        d = platform_surface_status("macos-arm64", "desktop_control")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "SURFACE_UNAVAILABLE")

    def test_automated_partial_windows_surface_not_ok_for_support_claim(self):
        from release_gates.platform_capabilities import platform_surface_status

        # Wave30 host attestation ≠ public support claim (I-11 / ADR-17).
        d = platform_surface_status("windows-arm64", "file_sandbox")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "SURFACE_UNAVAILABLE")


class S5ClaimEligibilityTests(unittest.TestCase):
    def test_default_decision_is_deny(self):
        doc = yaml.safe_load(CLAIM_YAML.read_text(encoding="utf-8"))
        self.assertEqual(str(doc.get("default_decision")).lower(), "deny")
        for row in doc.get("evidence_catalog") or []:
            self.assertIs(row.get("attested"), False, row.get("id"))
        for rule in doc.get("claim_rules") or []:
            self.assertIs(rule.get("eligible"), False, rule.get("claim_id"))

    def test_unknown_claim_denied(self):
        from release_gates.claim_eligibility import evaluate_public_claim

        d = evaluate_public_claim("totally_made_up_claim")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "CLAIM_UNKNOWN")

    def test_s5_gate_go_ineligible(self):
        from release_gates.claim_eligibility import evaluate_public_claim

        d = evaluate_public_claim("s5_gate_go")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "CLAIM_INELIGIBLE")
        self.assertTrue(d.missing_evidence)

    def test_supported_multi_os_ineligible(self):
        from release_gates.claim_eligibility import evaluate_public_claim

        d = evaluate_public_claim("supported_multi_os")
        self.assertFalse(d.ok)

    def test_accessibility_ready_claim_ineligible(self):
        from release_gates.claim_eligibility import evaluate_public_claim

        d = evaluate_public_claim("accessibility_ready")
        self.assertFalse(d.ok)

    def test_eligible_true_still_needs_attested_evidence(self):
        from release_gates.claim_eligibility import evaluate_public_claim

        doc = yaml.safe_load(CLAIM_YAML.read_text(encoding="utf-8"))
        # Flip only the rule flag — evidence stays unattested → still deny.
        for rule in doc["claim_rules"]:
            if rule["claim_id"] == "accessibility_ready":
                rule["eligible"] = True
                break
        d = evaluate_public_claim("accessibility_ready", doc=doc)
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "EVIDENCE_MISSING")
        self.assertIn("a11y_e2e_flows_tested", d.missing_evidence)

    def test_open_by_default_catalog_rejected(self):
        from release_gates.claim_eligibility import evaluate_public_claim

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad.yaml"
            path.write_text(
                "default_decision: allow\nclaim_rules: []\nevidence_catalog: []\n",
                encoding="utf-8",
            )
            d = evaluate_public_claim("anything", path=path)
            self.assertFalse(d.ok)
            self.assertEqual(d.reason_code, "CLAIM_INELIGIBLE")


class S5A11yReadinessTests(unittest.TestCase):
    def test_default_ready_false_and_s5_go_closed(self):
        from release_gates.a11y_readiness import a11y_readiness_report

        report = a11y_readiness_report()
        self.assertFalse(report["default_ready"])
        # Wave29/31: keyboard_only fixture flows may be ready; S5 a11y Go stays closed.
        self.assertIs(report["s5_a11y_go"], False)
        self.assertFalse(report["all_flows_ready"])
        self.assertGreaterEqual(report["flow_count"], 5)
        self.assertEqual(report["ready_count"], 5)
        self.assertIn("desktop_human_takeover", report["untested_ids"])
        self.assertIn("task_status_screen_reader", report["automated_partial_ids"])
        self.assertEqual(len(report["automated_partial_ids"]), 1)

    def test_unknown_flow_fails_closed(self):
        from release_gates.a11y_readiness import a11y_flow_ready

        d = a11y_flow_ready("not-a-real-flow")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "A11Y_UNKNOWN_FLOW")

    def test_composer_keyboard_ready_on_fixture_evidence(self):
        from release_gates.a11y_readiness import a11y_flow_ready

        d = a11y_flow_ready("composer_send_keyboard")
        self.assertTrue(d.ok)
        self.assertEqual(d.reason_code, "OK")

    def test_wave31_keyboard_flows_ready_on_fixture_evidence(self):
        from release_gates.a11y_readiness import a11y_flow_ready

        for flow_id in (
            "mode_switch_while_running",
            "first_run_no_model",
            "sidecar_unavailable",
            "approval_confirm_keyboard",
        ):
            d = a11y_flow_ready(flow_id)
            self.assertTrue(d.ok, flow_id)
            self.assertEqual(d.reason_code, "OK", flow_id)

    def test_screen_reader_task_status_still_not_ready(self):
        from release_gates.a11y_readiness import a11y_flow_ready

        d = a11y_flow_ready("task_status_screen_reader")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "A11Y_NOT_READY")

    def test_desktop_human_takeover_still_untested(self):
        from release_gates.a11y_readiness import a11y_flow_ready

        d = a11y_flow_ready("desktop_human_takeover")
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "A11Y_NOT_READY")

    def test_ready_flag_without_tested_evidence_fails(self):
        from release_gates.a11y_readiness import a11y_flow_ready

        doc = yaml.safe_load(A11Y_YAML.read_text(encoding="utf-8"))
        doc["flows"][0]["ready"] = True
        doc["flows"][0]["evidence_status"] = "untested"
        d = a11y_flow_ready(doc["flows"][0]["id"], doc=doc)
        self.assertFalse(d.ok)
        self.assertEqual(d.reason_code, "A11Y_NOT_READY")

    def test_tested_and_ready_passes_unit_gate_only(self):
        from release_gates.a11y_readiness import a11y_flow_ready, a11y_readiness_report

        # Synthetic single-flow catalog — real YAML may already have Wave29 ready rows.
        doc = {
            "default_ready": False,
            "flows": [
                {
                    "id": "synthetic_ready_flow",
                    "ready": True,
                    "evidence_status": "tested",
                }
            ],
        }
        d = a11y_flow_ready("synthetic_ready_flow", doc=doc)
        self.assertTrue(d.ok)
        # Report helper still refuses to declare S5 a11y Go.
        report = a11y_readiness_report(doc=doc)
        self.assertIs(report["s5_a11y_go"], False)
        self.assertEqual(report["ready_count"], 1)
        self.assertTrue(report["all_flows_ready"])


if __name__ == "__main__":
    unittest.main()
