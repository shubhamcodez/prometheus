"""S4 pilot/UI foundations: assistance surface, enroll gates, pilot fail-closed.

Does **not** claim S4 Go — results.attested stays false; claims_allowed false.
"""
from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from learning.pilot import (
    PILOT_PROTOCOL_YAML,
    evaluate_pilot_eligibility,
    load_pilot_protocol,
    pilot_status_snapshot,
)


class S4PilotUiFoundationsTests(unittest.TestCase):
    def setUp(self):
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

    def tearDown(self):
        for p in self._patches:
            p.stop()
        if hasattr(self._cfg, "_invalidate_config_cache"):
            self._cfg._invalidate_config_cache()
        if hasattr(self._cfg, "_DATA_ROOT_RESOLVED"):
            self._cfg._DATA_ROOT_RESOLVED = None
        self._tmp.cleanup()

    def test_pilot_protocol_exists_and_denies(self):
        self.assertTrue(PILOT_PROTOCOL_YAML.is_file())
        doc = load_pilot_protocol()
        self.assertEqual(doc.get("default_decision"), "deny")
        self.assertFalse((doc.get("results") or {}).get("attested"))
        decision = evaluate_pilot_eligibility(doc=doc)
        self.assertFalse(decision.ok)
        self.assertEqual(decision.reason_code, "PILOT_NOT_ATTESTED")
        snap = pilot_status_snapshot()
        self.assertFalse(snap["results_attested"])
        self.assertFalse(snap["eligibility"]["eligible"])
        self.assertFalse(snap["claims_allowed"])

    def test_synthetic_attested_still_needs_thresholds(self):
        doc = load_pilot_protocol()
        forged = copy.deepcopy(doc)
        forged["results"] = {
            "attested": True,
            "completers_per_arm": {"do": 2, "coach": 2},
            "primary_deltas": {"heldout_independent_performance_delta": 0.01},
            "attrition_rate": 0.9,
        }
        decision = evaluate_pilot_eligibility(doc=forged)
        self.assertFalse(decision.ok)
        self.assertEqual(decision.reason_code, "PILOT_THRESHOLD_MISS")

    def test_assistance_default_do_without_enrollment(self):
        from learning.ui_surface import runtime_learning_snapshot

        snap = runtime_learning_snapshot(owner_id="local", scope_id="local/default")
        self.assertEqual(snap["assistance_mode"], "do")
        self.assertFalse(snap["enrolled"])
        self.assertFalse(snap["claims_allowed"])
        self.assertTrue(snap["orthogonal_to_run_mode"])
        self.assertFalse(snap["pilot"]["eligible"])

    def test_coach_refused_without_enroll(self):
        from learning.gates import LearningDenied
        from learning.ui_surface import set_assistance_mode_for_owner

        with self.assertRaises(LearningDenied) as ctx:
            set_assistance_mode_for_owner(
                "coach",
                owner_id="local",
                scope_id="local/default",
                persist=True,
            )
        self.assertEqual(ctx.exception.code, "consent_required")

    def test_enroll_then_coach_persists(self):
        from learning.ui_surface import (
            enroll_learning,
            runtime_learning_snapshot,
            set_assistance_mode_for_owner,
        )

        enroll_learning(owner_id="local", scope_id="local/default")
        out = set_assistance_mode_for_owner(
            "coach",
            owner_id="local",
            scope_id="local/default",
            persist=True,
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["assistance_mode"], "coach")
        self.assertTrue(out["enrolled"])
        if hasattr(self._cfg, "_invalidate_config_cache"):
            self._cfg._invalidate_config_cache()
        snap = runtime_learning_snapshot(owner_id="local", scope_id="local/default")
        self.assertEqual(snap["assistance_mode"], "coach")
        self.assertTrue(snap["enrolled"])

    def test_collaborate_allowed_without_enrollment(self):
        from learning.ui_surface import set_assistance_mode_for_owner

        out = set_assistance_mode_for_owner(
            "collaborate",
            owner_id="local",
            scope_id="local/default",
            persist=True,
        )
        self.assertEqual(out["assistance_mode"], "collaborate")
        self.assertFalse(out["enrolled"])

    def test_revoke_resets_to_do(self):
        from learning.ui_surface import (
            enroll_learning,
            revoke_learning,
            runtime_learning_snapshot,
            set_assistance_mode_for_owner,
        )

        enroll_learning(owner_id="local", scope_id="local/default")
        set_assistance_mode_for_owner(
            "coach", owner_id="local", scope_id="local/default", persist=True
        )
        revoked = revoke_learning(owner_id="local", scope_id="local/default")
        self.assertTrue(revoked["revoked"])
        self.assertEqual(revoked["assistance_mode"], "do")
        if hasattr(self._cfg, "_invalidate_config_cache"):
            self._cfg._invalidate_config_cache()
        snap = runtime_learning_snapshot(owner_id="local", scope_id="local/default")
        self.assertEqual(snap["assistance_mode"], "do")
        self.assertFalse(snap["enrolled"])

    def test_progress_card_claims_denied(self):
        from learning.consent import enroll
        from learning.ui_surface import progress_card

        enroll(owner_id="local", scope_id="local/default")
        card = progress_card(owner_id="local")
        self.assertFalse(card["claims_allowed"])
        self.assertFalse(card["pilot"]["eligible"])

    def test_config_get_set_assistance_mode(self):
        self.assertEqual(self._cfg.get_assistance_mode(), "do")
        self.assertEqual(self._cfg.set_assistance_mode("collaborate"), "collaborate")
        if hasattr(self._cfg, "_invalidate_config_cache"):
            self._cfg._invalidate_config_cache()
        self.assertEqual(self._cfg.get_assistance_mode(), "collaborate")
        with self.assertRaises(ValueError):
            self._cfg.set_assistance_mode("not-a-mode")

    def test_http_routes_fail_closed(self):
        from fastapi.testclient import TestClient

        import auth.local_token as lt
        from main import app

        lt._TOKEN = None
        token_path = self.root / "secrets" / "prometheus-api-token"
        token_path.parent.mkdir(parents=True, exist_ok=True)
        with patch.dict(
            "os.environ",
            {"PROMETHEUS_API_TOKEN": "", "PROMETHEUS_API_TOKEN_PATH": str(token_path)},
            clear=False,
        ):
            lt._TOKEN = None
            token = lt.get_or_create_token()
            headers = {"X-Prometheus-Token": token}
            client = TestClient(app)

            status = client.get("/learning/status", headers=headers)
            self.assertEqual(status.status_code, 200, status.text)
            body = status.json()
            self.assertFalse(body.get("enrolled"))
            self.assertFalse(body.get("claims_allowed"))

            pilot = client.get("/learning/pilot", headers=headers)
            self.assertEqual(pilot.status_code, 200, pilot.text)
            self.assertFalse(pilot.json()["eligibility"]["eligible"])

            denied = client.post(
                "/settings/assistance-mode",
                headers=headers,
                json={
                    "assistance_mode": "coach",
                    "owner_id": "local",
                    "scope_id": "local/default",
                },
            )
            self.assertEqual(denied.status_code, 403, denied.text)

            enrolled = client.post(
                "/learning/enroll",
                headers=headers,
                json={"owner_id": "local", "scope_id": "local/default"},
            )
            self.assertEqual(enrolled.status_code, 200, enrolled.text)
            ok = client.post(
                "/settings/assistance-mode",
                headers=headers,
                json={
                    "assistance_mode": "coach",
                    "owner_id": "local",
                    "scope_id": "local/default",
                },
            )
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertEqual(ok.json()["assistance_mode"], "coach")

            rt = client.get("/settings/runtime", headers=headers)
            self.assertEqual(rt.status_code, 200, rt.text)
            learning = rt.json().get("learning") or {}
            self.assertIn("assistance_mode", learning)
            self.assertFalse(learning.get("claims_allowed"))
        lt._TOKEN = None


if __name__ == "__main__":
    unittest.main()
