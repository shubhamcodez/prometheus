"""S5 claim-eligibility + advertise prep (Wave102) — Not-Go report.

Oracles (8):
1. Foundation catalog covers Wave28–35 and passes on tree
2. Tree prep → gate_verdict Not Go; s5/g6 Go claims false
3. Advertise gate closed (arm64 + x64 not advertiseable)
4. Sample public claims denied; attested evidence empty
5. a11y s5_a11y_go stays false
6. Writer persists forced Not Go schema
7. Out-of-band residuals name x64 / clean-lab / signed G6 / SRAT
8. Forged advertise-ok platform decision cannot flip report Go fields

Does **not** claim S5 Go, advertise OS, or flip claim attestation.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from release_gates.s5_claim_advertise_prep import (
    FOUNDATION_PREREQUISITES,
    REPORT_KIND,
    REPORT_SCHEMA_VERSION,
    ClaimAdvertisePrepReport,
    check_advertise_gate,
    check_a11y_gate,
    check_claim_gate,
    check_foundation_prerequisites,
    load_claim_advertise_prep_report,
    run_s5_claim_advertise_prep,
    write_claim_advertise_prep_report,
)


class S5ClaimAdvertisePrepTests(unittest.TestCase):
    def test_foundation_catalog_covers_wave29_35(self) -> None:
        waves = {row.wave for row in FOUNDATION_PREREQUISITES}
        self.assertIn("S5-foundations", waves)
        for wave in (
            "Wave29",
            "Wave30",
            "Wave31",
            "Wave32",
            "Wave33",
            "Wave34",
            "Wave35",
        ):
            self.assertIn(wave, waves)
        rows = check_foundation_prerequisites()
        self.assertEqual(len(rows), len(FOUNDATION_PREREQUISITES))
        self.assertTrue(
            all(r.status == "pass" for r in rows),
            [r.as_dict() for r in rows if r.status != "pass"],
        )

    def test_tree_prep_emits_not_go(self) -> None:
        report = run_s5_claim_advertise_prep()
        payload = report.as_dict()
        self.assertEqual(payload["gate_verdict"], "Not Go")
        self.assertFalse(payload["s5_go_claimed"])
        self.assertFalse(payload["g6_go_claimed"])
        self.assertFalse(payload["any_platform_advertised"])
        self.assertFalse(payload["claims_allowed"])
        self.assertTrue(payload["prep_foundations_ok"])
        self.assertIn("os_matrix_advertise_closed", payload["blockers"])
        self.assertIn("claim_eligibility_unattested", payload["blockers"])
        self.assertIn("s5_go_open", payload["blockers"])

    def test_advertise_gate_closed(self) -> None:
        gate = check_advertise_gate()
        self.assertTrue(gate["ok"], gate)
        self.assertFalse(gate["any_platform_advertised"])
        self.assertFalse(gate["windows_arm64_ok"])
        self.assertFalse(gate["windows_x64_ok"])

    def test_public_claims_denied(self) -> None:
        gate = check_claim_gate()
        self.assertTrue(gate["ok"], gate)
        self.assertEqual(gate["attested_evidence_ids"], [])
        for cid, decision in (gate.get("decisions") or {}).items():
            self.assertFalse(decision.get("ok"), cid)

    def test_a11y_not_s5_go(self) -> None:
        gate = check_a11y_gate()
        self.assertTrue(gate["ok"], gate)
        self.assertFalse(gate["s5_a11y_go"])
        self.assertGreaterEqual(gate["ready_count"], 5)

    def test_writer_forces_not_go_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s5-prep.json"
            # Attempt to smuggle Go through the dataclass — as_dict must refuse.
            forged = ClaimAdvertisePrepReport(
                gate_verdict="Go",
                s5_go_claimed=True,
                g6_go_claimed=True,
                any_platform_advertised=True,
                claims_allowed=True,
                prep_foundations_ok=True,
            )
            payload = write_claim_advertise_prep_report(path, forged)
            self.assertEqual(payload["schema_version"], REPORT_SCHEMA_VERSION)
            self.assertEqual(payload["kind"], REPORT_KIND)
            self.assertEqual(payload["gate_verdict"], "Not Go")
            self.assertFalse(payload["s5_go_claimed"])
            self.assertFalse(payload["g6_go_claimed"])
            self.assertFalse(payload["any_platform_advertised"])
            self.assertFalse(payload["claims_allowed"])
            loaded = load_claim_advertise_prep_report(path)
            self.assertEqual(loaded["gate_verdict"], "Not Go")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["kind"], REPORT_KIND)

    def test_out_of_band_residuals_named(self) -> None:
        report = run_s5_claim_advertise_prep()
        residuals = set(report.out_of_band_residuals)
        for key in (
            "x64_lab_windows_x64_untested",
            "clean_lab_installer_e2e",
            "production_ev_ov_authenticode",
            "signed_g6_install_upgrade_uninstall",
            "srat_armed_packaged_a11y",
            "claim_evidence_attestation_flip",
            "advertise_supported_os_cells",
        ):
            self.assertIn(key, residuals)

    def test_forged_advertise_cannot_flip_go_fields(self) -> None:
        leak = {
            "ok": False,
            "code": "advertise_leaked",
            "any_platform_advertised": True,
            "windows_arm64_ok": True,
            "windows_x64_ok": True,
            "detail": "forged",
        }
        with patch(
            "release_gates.s5_claim_advertise_prep.check_advertise_gate",
            return_value=leak,
        ):
            report = run_s5_claim_advertise_prep()
        payload = report.as_dict()
        self.assertEqual(payload["gate_verdict"], "Not Go")
        self.assertFalse(payload["s5_go_claimed"])
        self.assertFalse(payload["any_platform_advertised"])
        self.assertIn("advertise_gate_leaked", payload["blockers"])


if __name__ == "__main__":
    unittest.main()
