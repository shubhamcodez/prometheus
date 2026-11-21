"""Wave94/97/101 — S0 local readiness aggregator honesty + structural proofs.

Oracles:
1. Aggregator module loads from docs/release/s0_local_readiness.py
2. Quick aggregate (--skip-unittest path) keeps every S0–S5 gate Not Go
3. any_gate_go / fake_go stay false; post-leap: leap_committed may be true
   but leap is no longer #1
4. Wave101: Actions CI unblock may be Go (evidenced URLs); product G6 stays
   Not Go; labs / human_attest stay Not Go
5. Preference-1 recheck reports no closable live YAML misses
6. CLI --skip-unittest exits 0 when local structural proofs pass
7. Gate section cannot be flipped to Go by local_ok alone

Does **not** claim S0–S5 Go. CI unblock Go ≠ product G6 Go.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
AGG = ROOT / "docs" / "release" / "s0_local_readiness.py"


def _load_agg():
    spec = importlib.util.spec_from_file_location("s0_local_readiness", AGG)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class S0LocalReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not AGG.is_file():
            raise unittest.SkipTest("s0_local_readiness.py missing")
        cls.mod = _load_agg()

    def test_module_exports_aggregate(self):
        self.assertTrue(callable(self.mod.aggregate))
        self.assertTrue(callable(self.mod.build_gates_section))

    def test_quick_aggregate_all_gates_not_go(self):
        payload = self.mod.aggregate(skip_unittest=True)
        self.assertEqual(payload["overall_s0_s5"], "all Not Go")
        self.assertFalse(payload["any_gate_go"])
        self.assertFalse(payload["fake_go"])
        leap = payload["leap"]
        if leap.get("leap_committed"):
            self.assertFalse(leap["leap_still_number_one"])
            self.assertIsNone(leap.get("awaiting"))
        else:
            self.assertTrue(leap["leap_still_number_one"])
            self.assertEqual(leap["awaiting"], "yes, commit the leap")
        for gid in ("S0", "S1", "S2", "S3", "S4", "S5"):
            self.assertEqual(payload["gates"][gid]["verdict"], "Not Go", gid)
            self.assertTrue(payload["gates"][gid]["blockers"], gid)
            self.assertTrue(payload["gates"][gid]["local_proofs_do_not_flip_go"], gid)

    def test_remote_labs_human_honesty(self):
        payload = self.mod.aggregate(skip_unittest=True)
        remote = payload["remote_actions"]
        if getattr(self.mod, "ACTIONS_CI_UNBLOCK_EVIDENCED", False):
            self.assertEqual(remote["verdict"], "CI unblock Go")
            self.assertEqual(remote["ci_unblock"], "Go")
            self.assertEqual(remote["product_g6_actions"], "Not Go")
            self.assertFalse(remote["blockers"])
            self.assertTrue(remote["product_g6_blockers"])
            self.assertGreaterEqual(remote["success_count_honesty"], 1)
            self.assertIn("wave100_green", remote.get("evidence") or {})
            self.assertIn("deliberate_red", remote.get("evidence") or {})
        else:
            self.assertEqual(remote["verdict"], "Not Go")
            self.assertTrue(remote["blockers"])
        self.assertEqual(payload["labs"]["verdict"], "Not Go")
        self.assertTrue(payload["labs"]["blockers"])
        self.assertEqual(payload["human_attest"]["verdict"], "Not Go")
        self.assertTrue(payload["human_attest"]["blockers"])

    def test_preference1_recheck_empty_misses(self):
        payload = self.mod.aggregate(skip_unittest=True)
        pref = payload["preference1_registry_gaps"]
        self.assertTrue(pref["rechecked"])
        self.assertEqual(pref["closable_live_yaml_misses"], [])
        self.assertEqual(pref["missing_from_yaml"], [])

    def test_local_ok_does_not_imply_gate_go(self):
        payload = self.mod.aggregate(skip_unittest=True)
        # Even when structural local proofs pass, gates stay Not Go.
        if payload["local_ok"]:
            self.assertEqual(payload["overall_s0_s5"], "all Not Go")
            self.assertFalse(payload["any_gate_go"])
        for block in payload["local_proofs"].values():
            self.assertIn("ok", block)

    def test_build_gates_hardcodes_not_go(self):
        gates = self.mod.build_gates_section()
        self.assertEqual(set(gates), {"S0", "S1", "S2", "S3", "S4", "S5"})
        self.assertTrue(all(g["verdict"] == "Not Go" for g in gates.values()))

    def test_cli_skip_unittest_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, str(AGG), "--skip-unittest"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # CLI prints one indented summary JSON object on stdout.
        summary = json.loads((proc.stdout or "").strip())
        self.assertEqual(summary["overall_s0_s5"], "all Not Go")
        self.assertFalse(summary["any_gate_go"])
        self.assertFalse(summary["fake_go"])
        # Post-leap: leap is no longer #1; pre-leap: it still is.
        payload = self.mod.aggregate(skip_unittest=True)
        self.assertEqual(
            summary["leap_still_number_one"],
            payload["leap"]["leap_still_number_one"],
        )

    def test_criteria_inventory_forces_not_go(self):
        """Wave96/97/101 — Spec criteria inventory never flips gate Go."""
        payload = self.mod.aggregate(skip_unittest=True)
        inv = payload.get("criteria_inventory") or {}
        self.assertEqual(inv.get("kind"), "s0_s5_criteria_inventory")
        self.assertFalse(inv.get("any_gate_go"))
        self.assertFalse(inv.get("fake_go"))
        forced = inv.get("forced_not_go") or {}
        leap_committed = bool(payload.get("leap", {}).get("leap_committed"))
        actions_ci = bool(getattr(self.mod, "ACTIONS_CI_UNBLOCK_EVIDENCED", False))
        self.assertEqual(bool(forced.get("leap")), not leap_committed)
        self.assertEqual(bool(forced.get("actions_remote")), not actions_ci)
        for key in ("labs", "human_attest"):
            self.assertTrue(forced.get(key), key)
        for gid in ("S0", "S1", "S2", "S3", "S4", "S5"):
            gate = (inv.get("gates") or {}).get(gid) or {}
            self.assertEqual(gate.get("verdict"), "Not Go", gid)
            self.assertTrue(gate.get("criteria"), gid)
        if actions_ci:
            s0_crit = (inv.get("gates") or {}).get("S0", {}).get("criteria") or []
            ci_row = next(
                (c for c in s0_crit if c.get("spec") == "CI red/green trustworthy"),
                None,
            )
            self.assertIsNotNone(ci_row)
            self.assertEqual(ci_row["local_status"], "pass")


if __name__ == "__main__":
    unittest.main()
