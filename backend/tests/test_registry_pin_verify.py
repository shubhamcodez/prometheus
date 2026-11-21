"""Wave93 registry pin + verify — fail closed on starter/live/introspection drift."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
VERIFY = ROOT / "docs" / "release" / "verify_registry_pin.py"
SURFACE_YAML = ROOT / "docs" / "release" / "callable-surface-registry.yaml"
TRIGGER_YAML = ROOT / "docs" / "release" / "trigger-registry.yaml"
HANDOFF = ROOT / "Prometheus_V5_Final_Engineering_Handoff"
CANONICAL = HANDOFF / "Prometheus_V5_Canonical_Test_Registry.json"
SURFACE_STARTER = HANDOFF / "Prometheus_V5_Surface_Registry_STARTER.yaml"
TRIGGER_STARTER = HANDOFF / "Prometheus_V5_Trigger_Registry_STARTER.yaml"


def _load_verify_mod():
    spec = importlib.util.spec_from_file_location("verify_registry_pin", VERIFY)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class RegistryPinVerifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not VERIFY.is_file():
            raise unittest.SkipTest("verify_registry_pin.py missing")
        if not SURFACE_YAML.is_file():
            raise unittest.SkipTest("callable-surface-registry.yaml missing")

    def test_verify_module_ok(self):
        payload = _load_verify_mod().verify()
        self.assertTrue(payload["ok"], payload.get("errors")[:20])
        self.assertEqual(payload["live"]["missing_from_yaml"], [])
        self.assertTrue(payload["live"]["introspection_static_ok"])
        self.assertGreaterEqual(int(payload["live"]["surface_count"] or 0), 200)
        self.assertEqual(payload["canonical_test_registry"]["executable_true"], 0)
        self.assertEqual(payload["canonical_test_registry"]["tick_violations"], [])
        self.assertTrue(payload["starters"]["non_exhaustive"])

    def test_cli_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, str(VERIFY)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_learning_surfaces_present_after_wave93(self):
        from surfaces.registry import load_inventory_yaml

        inv = load_inventory_yaml(SURFACE_YAML)
        ids = {str(r.get("surface_id") or "") for r in inv["surfaces"]}
        required = {
            "http.delete.learning.data",
            "http.get.learning.export",
            "http.get.learning.lineage",
            "http.get.learning.pilot",
            "http.get.learning.progress",
            "http.get.learning.status",
            "http.post.learning.enroll",
            "http.post.learning.revoke",
            "http.post.settings.assistance-mode",
        }
        missing = sorted(required - ids)
        self.assertEqual(missing, [], f"Wave93 learning surfaces missing: {missing}")

    def test_starters_and_canonical_exist(self):
        self.assertTrue(SURFACE_STARTER.is_file())
        self.assertTrue(TRIGGER_STARTER.is_file())
        self.assertTrue(CANONICAL.is_file())
        self.assertTrue(TRIGGER_YAML.is_file())
        ctr = json.loads(CANONICAL.read_text(encoding="utf-8"))
        self.assertEqual(len(ctr.get("tests") or []), 490)

    def test_new_static_http_gap_fails_closed_via_verifier(self):
        mod = _load_verify_mod()
        with mock.patch(
            "surfaces.introspection.validate_introspection",
            return_value={
                "ok": False,
                "static_ok": False,
                "errors": [
                    "static_missing_from_yaml:http.post.evil.unregistered-wave93"
                ],
                "diff": {"missing_from_yaml": ["http.post.evil.unregistered-wave93"]},
            },
        ):
            payload = mod.verify()
        self.assertFalse(payload["ok"])
        self.assertTrue(
            any("evil.unregistered-wave93" in e for e in payload["errors"]),
            payload["errors"][:10],
        )


if __name__ == "__main__":
    unittest.main()
