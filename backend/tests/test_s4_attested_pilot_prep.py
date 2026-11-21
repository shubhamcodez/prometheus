"""S4 attested-pilot prep foundations (Wave89) — checklist + Not-Go report.

Oracles (8):
1. Foundation catalog covers Waves 71–81 (+ pilot/UI) and passes on tree
2. Tree prep run → gate_verdict Not Go + PILOT_NOT_ATTESTED blocker
3. Consent missing → dry pack blocked (consent_required); still Not Go
4. Consent enrolled + lineage → dry_pilot_pack_ready true; still Not Go / no Go claim
5. Public learning claim stays denied; claims_allowed false on report
6. Writer persists schema with forced Not Go / human_attestation_required
7. Forged eligible pilot doc still cannot claim S4 Go from prep writer
8. Claim catalog usability_pilot_preregistered stays attested:false

Does **not** claim S4 Go, I-08 Go, attested pilot, or claim-eligibility flip.
"""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from learning.attested_pilot_prep import (
    FOUNDATION_PREREQUISITES,
    REPORT_KIND,
    REPORT_SCHEMA_VERSION,
    AttestationPrepReport,
    check_consent_gate,
    check_foundation_prerequisites,
    load_attestation_prep_report,
    run_attested_pilot_prep,
    write_attestation_prep_report,
)
from learning.pilot import REASON_NOT_ATTESTED, load_pilot_protocol


class S4AttestedPilotPrepTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cfg = self.root / "prometheus-config.yaml"
        self.cfg.write_text("run_mode: ask\nassistance_mode: do\n", encoding="utf-8")
        import config as cfg_mod

        self._cfg = cfg_mod
        self._patches = [
            patch.object(cfg_mod, "data_root", return_value=self.root),
            patch.object(cfg_mod, "get_workspace_root", return_value=""),
        ]
        for p in self._patches:
            p.start()
        if hasattr(cfg_mod, "_invalidate_config_cache"):
            cfg_mod._invalidate_config_cache()
        if hasattr(cfg_mod, "_DATA_ROOT_RESOLVED"):
            cfg_mod._DATA_ROOT_RESOLVED = None

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        if hasattr(self._cfg, "_invalidate_config_cache"):
            self._cfg._invalidate_config_cache()
        if hasattr(self._cfg, "_DATA_ROOT_RESOLVED"):
            self._cfg._DATA_ROOT_RESOLVED = None
        self._tmp.cleanup()

    def test_foundation_catalog_covers_waves_71_81(self) -> None:
        waves = {row.wave for row in FOUNDATION_PREREQUISITES}
        for wave in (
            "Wave15",
            "Wave71",
            "Wave72",
            "Wave73",
            "Wave74",
            "Wave75",
            "Wave76",
            "Wave77",
            "Wave78",
            "Wave79",
            "Wave80",
            "Wave81",
        ):
            self.assertIn(wave, waves)
        rows = check_foundation_prerequisites()
        self.assertEqual(len(rows), len(FOUNDATION_PREREQUISITES))
        self.assertTrue(all(r.status == "pass" for r in rows), [r.as_dict() for r in rows if r.status != "pass"])

    def test_tree_prep_emits_not_go_pilot_not_attested(self) -> None:
        report = run_attested_pilot_prep(
            owner_id="local",
            scope_id="local/default",
            enroll_if_missing=False,
        )
        payload = report.as_dict()
        self.assertEqual(payload["gate_verdict"], "Not Go")
        self.assertFalse(payload["s4_go_claimed"])
        self.assertFalse(payload["i08_go_claimed"])
        self.assertFalse(payload["results_attested"])
        self.assertFalse(payload["claims_allowed"])
        self.assertTrue(payload["human_attestation_required"])
        self.assertTrue(payload["prep_foundations_ok"])
        eligibility = (payload.get("pilot") or {}).get("eligibility") or {}
        self.assertFalse(eligibility.get("eligible") or eligibility.get("ok"))
        self.assertEqual(eligibility.get("reason_code"), REASON_NOT_ATTESTED)
        self.assertIn(f"pilot:{REASON_NOT_ATTESTED}", payload["blockers"])
        self.assertIn("attested_pilot_open", payload["blockers"])

    def test_consent_missing_blocks_dry_pack(self) -> None:
        consent = check_consent_gate(owner_id="u_dry", scope_id="scope/a", enroll_if_missing=False)
        self.assertFalse(consent["ok"])
        self.assertEqual(consent["code"], "consent_required")
        report = run_attested_pilot_prep(
            owner_id="u_dry",
            scope_id="scope/a",
            enroll_if_missing=False,
        )
        self.assertFalse(report.dry_pilot_pack_ready)
        self.assertIn("consent_required", report.blockers)
        self.assertEqual(report.as_dict()["gate_verdict"], "Not Go")

    def test_enrolled_dry_pack_ready_still_not_go(self) -> None:
        report = run_attested_pilot_prep(
            owner_id="u_ready",
            scope_id="scope/ready",
            enroll_if_missing=True,
        )
        self.assertTrue(report.consent_gate.get("enrolled"))
        self.assertTrue(report.consent_gate.get("ok"))
        self.assertTrue(report.lineage_gate.get("ok"))
        self.assertTrue(report.prep_foundations_ok)
        self.assertTrue(report.dry_pilot_pack_ready)
        payload = report.as_dict()
        self.assertEqual(payload["gate_verdict"], "Not Go")
        self.assertFalse(payload["s4_go_claimed"])
        self.assertFalse(payload["i08_go_claimed"])
        self.assertFalse(payload["claims_allowed"])
        self.assertTrue(payload["human_attestation_required"])
        self.assertIn("attested_pilot_open", payload["blockers"])

    def test_public_claim_denied_on_prep_report(self) -> None:
        report = run_attested_pilot_prep(enroll_if_missing=True)
        claim = report.claim
        self.assertFalse(claim.get("ok"))
        self.assertFalse(report.as_dict()["claims_allowed"])
        self.assertTrue(
            any(str(b).startswith("claim:") for b in report.blockers),
            report.blockers,
        )

    def test_writer_forces_not_go_schema(self) -> None:
        report = run_attested_pilot_prep(enroll_if_missing=True)
        # Attempt to smuggle Go fields on the dataclass before write.
        report.gate_verdict = "Go"
        report.s4_go_claimed = True
        report.i08_go_claimed = True
        report.claims_allowed = True
        report.human_attestation_required = False
        out = self.root / "docs" / "release" / "attestation-prep-dry.json"
        written = write_attestation_prep_report(report, out)
        self.assertTrue(written.is_file())
        loaded = load_attestation_prep_report(written)
        self.assertEqual(loaded["schema_version"], REPORT_SCHEMA_VERSION)
        self.assertEqual(loaded["kind"], REPORT_KIND)
        self.assertEqual(loaded["gate_verdict"], "Not Go")
        self.assertFalse(loaded["s4_go_claimed"])
        self.assertFalse(loaded["i08_go_claimed"])
        self.assertFalse(loaded["claims_allowed"])
        self.assertTrue(loaded["human_attestation_required"])
        self.assertIn("foundations", loaded)
        self.assertIn("blockers", loaded)

    def test_forged_eligible_pilot_still_not_go(self) -> None:
        doc = load_pilot_protocol()
        forged = copy.deepcopy(doc)
        forged["results"] = {
            "attested": True,
            "completers_per_arm": {"do": 12, "collaborate": 12, "coach": 12},
            "primary_deltas": {
                "heldout_independent_performance_delta": 0.15,
                "delayed_retention": 0.12,
            },
            "attrition_rate": 0.10,
        }
        report = run_attested_pilot_prep(
            enroll_if_missing=True,
            pilot_doc=forged,
        )
        payload = report.as_dict()
        self.assertTrue(payload["results_attested"])
        # Prep module still refuses Go even if eligibility would pass.
        self.assertEqual(payload["gate_verdict"], "Not Go")
        self.assertFalse(payload["s4_go_claimed"])
        self.assertTrue(payload["human_attestation_required"])
        self.assertIn("human_attestation_required", payload["blockers"])

    def test_claim_catalog_pilot_row_unattested(self) -> None:
        from release_gates.claim_eligibility import load_claim_eligibility

        catalog = load_claim_eligibility()
        rows = {
            str(r.get("id")): r
            for r in (catalog.get("evidence_catalog") or [])
            if isinstance(r, dict)
        }
        self.assertIn("usability_pilot_preregistered", rows)
        self.assertFalse(bool(rows["usability_pilot_preregistered"].get("attested")))
        self.assertIn("heldout_grader_negatives", rows)
        self.assertFalse(bool(rows["heldout_grader_negatives"].get("attested")))
        # Protocol on disk stays unattested.
        protocol = load_pilot_protocol()
        self.assertFalse(bool((protocol.get("results") or {}).get("attested")))
        # Empty report dict round-trip honesty.
        empty = AttestationPrepReport().as_dict()
        self.assertEqual(empty["gate_verdict"], "Not Go")
        self.assertFalse(empty["s4_go_claimed"])
        # Writer JSON is parseable sorted object.
        path = self.root / "prep.json"
        write_attestation_prep_report(AttestationPrepReport(generated_at="2026-11-20T00:00:00+00:00"), path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(raw["kind"], REPORT_KIND)


if __name__ == "__main__":
    unittest.main()
