"""Wave91 — operator product-on soak runner (isolated DATA_DIR + env).

Oracles (8):
1. Live user_data / AppData Prometheus roots refused
2. Opt-in required without force=
3. Isolated run ok: 16 pairs both-on under armed env
4. Multi-store smoke ok under isolated DATA_DIR
5. Honesty: shipping_defaults_on / product_defaults_flipped / gates_go false
6. ci_yml_retouched / actions_remote_touched stay false
7. Env cleared after soak (no leaked cutover flags)
8. Foundations report nested and ok before arming

Does **not** claim S0–S5 Go, shipping product-on, leap, or Actions remote.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from runtime.operator_product_on_soak import (
    OPERATOR_SOAK_ENV,
    assert_isolated_data_dir,
    run_operator_product_on_soak,
)
from runtime.product_flag_soak import all_cutover_env_names, clear_cutover_flag_env


class IsolationGuardTests(unittest.TestCase):
    def test_refuses_user_data_name(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            live = Path(td) / "user_data"
            live.mkdir()
            with self.assertRaises(ValueError):
                assert_isolated_data_dir(live)

    def test_refuses_appdata_prometheus(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # Simulate ...\AppData\Roaming\Prometheus without using real AppData.
            fake = Path(td) / "AppData" / "Roaming" / "Prometheus"
            fake.mkdir(parents=True)
            # Not under system temp relative check if td IS under temp — td is
            # under temp, so relative_to(temp) succeeds and allows. Force a
            # non-temp path via a name-only check by patching gettempdir.
            import runtime.operator_product_on_soak as mod
            from unittest.mock import patch

            with patch.object(mod.tempfile, "gettempdir", return_value=str(Path(td) / "other-temp")):
                other = Path(td) / "other-temp"
                other.mkdir(exist_ok=True)
                with self.assertRaises(ValueError):
                    assert_isolated_data_dir(fake)


class OptInTests(unittest.TestCase):
    def tearDown(self) -> None:
        clear_cutover_flag_env()
        os.environ.pop(OPERATOR_SOAK_ENV, None)
        os.environ.pop("PROMETHEUS_DATA_DIR", None)

    def test_refuses_without_opt_in(self) -> None:
        os.environ.pop(OPERATOR_SOAK_ENV, None)
        with self.assertRaises(RuntimeError):
            run_operator_product_on_soak(force=False)


class OperatorSoakRunTests(unittest.TestCase):
    def tearDown(self) -> None:
        clear_cutover_flag_env()
        os.environ.pop(OPERATOR_SOAK_ENV, None)
        os.environ.pop("PROMETHEUS_DATA_DIR", None)
        try:
            from agents.hitl import clear_approvals_for_tests
            from agents.orchestrator_schedule import clear_schedules_for_tests
            from memory.bookmarks import clear_bookmarks_for_tests
            from runtime.store_migration import close_all_for_tests

            clear_bookmarks_for_tests()
            clear_approvals_for_tests()
            clear_schedules_for_tests()
            close_all_for_tests()
        except Exception:
            pass

    def test_isolated_soak_ok(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "soak-lab"
            report = run_operator_product_on_soak(root, force=True)
            self.assertTrue(report.ok, report.errors)
            self.assertEqual(report.code, "operator_product_on_soak_ok")
            self.assertEqual(report.pair_count, 16)
            self.assertEqual(len(report.both_on_under_isolation), 16)
            self.assertTrue(all(r["ok"] for r in report.both_on_under_isolation))
            self.assertIsNotNone(report.multi_store)
            self.assertTrue(report.multi_store.get("ok"), report.multi_store)
            self.assertIn("PROMETHEUS_DATA_DIR", report.env_armed)
            self.assertGreaterEqual(len(report.env_armed), 33)  # DATA_DIR + 32 flags

    def test_honesty_fields(self) -> None:
        report = run_operator_product_on_soak(force=True)
        blob = report.as_dict()
        self.assertTrue(blob["ok"], blob.get("errors"))
        self.assertTrue(blob["operator_product_on_soak_runner"])
        self.assertFalse(blob["product_defaults_flipped"])
        self.assertFalse(blob["shipping_defaults_on"])
        self.assertEqual(blob["operator_product_on_decision"], "open")
        self.assertFalse(blob["gates_go"])
        self.assertFalse(blob["s0_s5_go"])
        self.assertFalse(blob["leap_committed"])
        self.assertFalse(blob["actions_remote_touched"])
        self.assertFalse(blob["ci_yml_retouched"])

    def test_env_cleared_after(self) -> None:
        run_operator_product_on_soak(force=True)
        for name in all_cutover_env_names():
            self.assertIsNone(os.environ.get(name), name)
        # DATA_DIR should not leak from the soak either.
        self.assertIsNone(os.environ.get("PROMETHEUS_DATA_DIR"))

    def test_foundations_nested_ok(self) -> None:
        report = run_operator_product_on_soak(force=True)
        self.assertIsNotNone(report.foundations)
        self.assertTrue(report.foundations.get("ok"), report.foundations)
        self.assertFalse(report.foundations.get("product_defaults_flipped"))
        self.assertFalse(report.foundations.get("gates_go"))

    def test_temp_default_data_dir(self) -> None:
        report = run_operator_product_on_soak(force=True, keep_data_dir=False)
        self.assertTrue(report.ok, report.errors)
        # Temp dir cleaned up after run.
        self.assertFalse(Path(report.isolated_data_dir).exists())


if __name__ == "__main__":
    unittest.main()
