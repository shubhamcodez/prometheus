"""G0 registry closure: owner/policy/test gaps must not reopen silently."""
from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SURFACE_YAML = ROOT / "docs" / "release" / "callable-surface-registry.yaml"
TRIGGER_YAML = ROOT / "docs" / "release" / "trigger-registry.yaml"
# Baseline after first honest attestation pass — raise only with an ADR/residual.
# Two honest dynamic-only residuals from G0 introspection (MCP tools + file slash).
MAX_EXPLICIT_UNKNOWN = 2
MIN_SURFACE_COUNT = 200
MIN_SURFACE_ATTESTED = 40


class G0SurfaceRegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SURFACE_YAML.is_file():
            raise unittest.SkipTest("callable-surface-registry.yaml not present")

    def test_validate_registry_ok(self):
        from surfaces.registry import validate_registry

        result = validate_registry(SURFACE_YAML)
        self.assertTrue(result["ok"], result["errors"])
        self.assertGreaterEqual(result["surface_count"], MIN_SURFACE_COUNT)

    def test_launch_critical_surfaces_are_attested(self):
        from surfaces.attestation import LAUNCH_CRITICAL_SURFACE_IDS
        from surfaces.registry import list_surfaces

        rows = {r["surface_id"]: r for r in list_surfaces(SURFACE_YAML)}
        missing = sorted(sid for sid in LAUNCH_CRITICAL_SURFACE_IDS if sid not in rows)
        self.assertEqual(missing, [], f"launch-critical ids missing from inventory: {missing}")
        for sid in sorted(LAUNCH_CRITICAL_SURFACE_IDS):
            row = rows[sid]
            self.assertNotEqual(row.get("owner"), "UNKNOWN_UNTIL_AUDITED", sid)
            self.assertNotEqual(row.get("current_policy"), "UNKNOWN_UNTIL_AUDITED", sid)
            self.assertTrue(row.get("test_ids"), f"{sid} needs linked tests")
            self.assertEqual(row.get("attestation"), "surface_attested", sid)

    def test_yaml_no_longer_blankets_unknown_policy(self):
        from surfaces.registry import list_surfaces

        # Owner/policy UNKNOWN is allowed only on explicit_unknown rows with residual.
        bad = []
        for row in list_surfaces(SURFACE_YAML):
            if row.get("owner") != "UNKNOWN_UNTIL_AUDITED" and row.get("current_policy") != "UNKNOWN_UNTIL_AUDITED":
                continue
            if row.get("attestation") != "explicit_unknown":
                bad.append(row.get("surface_id"))
            elif not (row.get("residual") or "").strip():
                bad.append(row.get("surface_id"))
        self.assertEqual(
            bad,
            [],
            "owner/policy UNKNOWN rows must be cleared or moved to explicit_unknown residuals",
        )

    def test_mutating_surfaces_have_tests_or_residual(self):
        from surfaces.attestation import MUTATING_EFFECTS
        from surfaces.registry import list_surfaces

        bad = []
        for row in list_surfaces(SURFACE_YAML):
            if row.get("effect_class") not in MUTATING_EFFECTS:
                continue
            if row.get("attestation") == "explicit_unknown":
                continue
            if row.get("test_ids"):
                continue
            if (row.get("residual") or "").strip():
                continue
            bad.append(row.get("surface_id"))
        self.assertEqual(bad, [], f"mutating surfaces without tests/residual: {bad[:20]}")

    def test_attestation_counts_within_budget(self):
        from surfaces.registry import coverage_report

        report = coverage_report(SURFACE_YAML)
        self.assertLessEqual(
            report["by_attestation"].get("explicit_unknown", 0),
            MAX_EXPLICIT_UNKNOWN,
        )
        self.assertGreaterEqual(
            report["by_attestation"].get("surface_attested", 0),
            MIN_SURFACE_ATTESTED,
        )
        self.assertEqual(report["launch_critical_gaps"], [])

    def test_owners_are_module_ids_not_people(self):
        from surfaces.registry import list_surfaces

        for row in list_surfaces(SURFACE_YAML):
            owner = str(row.get("owner") or "")
            self.assertTrue(owner, row.get("surface_id"))
            # Module ids are kebab/lowercase tokens — no spaces / emails.
            # Honest dynamic residuals may use UNKNOWN_UNTIL_AUDITED (uppercase token).
            if owner == "UNKNOWN_UNTIL_AUDITED":
                self.assertEqual(row.get("attestation"), "explicit_unknown", row.get("surface_id"))
                continue
            self.assertNotIn(" ", owner)
            self.assertNotIn("@", owner)
            self.assertEqual(owner, owner.lower())

    def test_new_mutating_inventory_row_without_rule_fails_closed(self):
        """Simulate an ungoverned mutating surface — attestation must be explicit_unknown."""
        from surfaces.attestation import UNKNOWN, attest_surface

        att = attest_surface(
            surface_id="http.post.evil.unregistered-mutate",
            family="http",
            entrypoint="POST /evil/unregistered-mutate",
        )
        # Prefix http.post. without a more specific rule still gets family/prefix defaults
        # for known prefixes; a totally novel family must stay UNKNOWN.
        att2 = attest_surface(
            surface_id="novel_family.bomb",
            family="novel_family",
            entrypoint="bomb",
        )
        self.assertEqual(att2.owner, UNKNOWN)
        self.assertEqual(att2.current_policy, UNKNOWN)
        self.assertEqual(att2.attestation, "explicit_unknown")
        self.assertTrue(att2.residual)
        # Known http prefix still classifies (honest default), not silent invent.
        self.assertNotEqual(att.owner, UNKNOWN)


class G0TriggerRegistryTests(unittest.TestCase):
    def test_trigger_yaml_policies_filled(self):
        if not TRIGGER_YAML.is_file():
            self.skipTest("trigger-registry.yaml missing")
        text = TRIGGER_YAML.read_text(encoding="utf-8")
        self.assertNotIn("misfire_policy: DEFINE", text)
        self.assertNotIn("idempotency_key: DEFINE", text)
        self.assertIn("policy_attested", text)


class G0CoverageReportArtifactTests(unittest.TestCase):
    def test_coverage_report_json_roundtrip_shape(self):
        from surfaces.registry import coverage_report, validate_registry

        payload = {"validation": validate_registry(SURFACE_YAML), "coverage": coverage_report(SURFACE_YAML)}
        raw = json.dumps(payload)
        loaded = json.loads(raw)
        self.assertIn("ok", loaded["validation"])
        self.assertIn("total", loaded["coverage"])


if __name__ == "__main__":
    unittest.main()
