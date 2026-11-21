"""S1/S2/S4 product dual-write→off flag soak foundations (Wave88).

Oracles (8):
1. Catalog has 16 inventoried cutover pairs (S1+S2+S4)
2. All pair defaults are off (clean env + empty settings)
3. Fail-closed: off env alone never arms off without sqlite
4. Both-on: sqlite+off env arms both for every pair
5. arm_cutover_flag_env sets all env names; clear restores defaults
6. Multi-store smoke: bookmarks + approvals + schedule_offers skip JSON, SQLite holds
7. Full soak report ok + honesty fields (no defaults flipped / no gates Go)
8. Report as_dict redacts operator_product_on / gates_go as false

Does **not** claim S0–S5 Go, flip product yaml defaults, leap, Actions,
clean-lab, or attested pilot.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from runtime.product_flag_soak import (
    CUTOVER_FLAG_PAIRS,
    all_cutover_env_names,
    arm_cutover_flag_env,
    catalog_as_dict,
    clear_cutover_flag_env,
    probe_both_on,
    probe_defaults_off,
    probe_fail_closed,
    run_multi_store_smoke,
    run_product_flag_soak,
)


class CatalogTests(unittest.TestCase):
    def test_catalog_has_sixteen_pairs(self) -> None:
        self.assertEqual(len(CUTOVER_FLAG_PAIRS), 16)
        kinds = {p.kind for p in CUTOVER_FLAG_PAIRS}
        self.assertIn("bookmarks", kinds)
        self.assertIn("schedule_offers", kinds)
        self.assertIn("effect_ledger", kinds)
        self.assertIn("learning_consent", kinds)
        cat = catalog_as_dict()
        self.assertEqual(cat["pair_count"], 16)
        self.assertFalse(cat["product_defaults_flipped"])
        self.assertFalse(cat["gates_go"])


class FlagProbeTests(unittest.TestCase):
    def tearDown(self) -> None:
        clear_cutover_flag_env()

    def test_defaults_off(self) -> None:
        rows = probe_defaults_off()
        self.assertEqual(len(rows), 16)
        self.assertTrue(all(r.ok for r in rows))
        self.assertTrue(all(r.sqlite_on is False and r.off_on is False for r in rows))

    def test_fail_closed_without_sqlite(self) -> None:
        rows = probe_fail_closed()
        self.assertEqual(len(rows), 16)
        self.assertTrue(all(r.ok for r in rows))
        self.assertTrue(all(r.off_on is False for r in rows))

    def test_both_on_via_env(self) -> None:
        rows = probe_both_on()
        self.assertEqual(len(rows), 16)
        self.assertTrue(all(r.ok for r in rows))
        self.assertTrue(all(r.sqlite_on and r.off_on for r in rows))

    def test_arm_and_clear_env(self) -> None:
        clear_cutover_flag_env()
        applied = arm_cutover_flag_env(sqlite=True, off=True)
        names = all_cutover_env_names()
        self.assertEqual(len(names), 32)
        for name in names:
            self.assertEqual(os.environ.get(name), "1")
            self.assertIn(name, applied)
        with patch(
            "config._merged_config",
            return_value={p.sqlite_setting: False for p in CUTOVER_FLAG_PAIRS}
            | {p.off_setting: False for p in CUTOVER_FLAG_PAIRS},
        ):
            # Spot-check one S1 + one S2 pair while env armed.
            from config import (
                bookmarks_json_off_enabled,
                bookmarks_sqlite_enabled,
                schedule_offers_json_off_enabled,
                schedule_offers_sqlite_enabled,
            )

            self.assertTrue(bookmarks_sqlite_enabled())
            self.assertTrue(bookmarks_json_off_enabled())
            self.assertTrue(schedule_offers_sqlite_enabled())
            self.assertTrue(schedule_offers_json_off_enabled())
        clear_cutover_flag_env()
        for name in names:
            self.assertIsNone(os.environ.get(name))
        # Defaults restored after clear.
        rows = probe_defaults_off()
        self.assertTrue(all(r.ok for r in rows))


class MultiStoreSmokeTests(unittest.TestCase):
    def tearDown(self) -> None:
        clear_cutover_flag_env()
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

    def test_multi_store_json_off_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            result = run_multi_store_smoke(root)
            self.assertTrue(result["ok"], result.get("errors"))
            self.assertTrue(result["bookmark_id"])
            self.assertTrue(result["approval_id"])
            self.assertFalse(result["product_defaults_flipped"])
            bm_path = root / "memory" / "bookmarks.json"
            if bm_path.exists():
                self.assertNotIn("soak bookmark", bm_path.read_text(encoding="utf-8"))


class FullSoakReportTests(unittest.TestCase):
    def tearDown(self) -> None:
        clear_cutover_flag_env()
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

    def test_full_soak_report_ok(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            report = run_product_flag_soak(root, include_multi_store=True)
            self.assertTrue(report.ok, report.errors)
            self.assertEqual(report.code, "product_flag_soak_ok")
            self.assertEqual(report.pair_count, 16)
            self.assertFalse(report.product_defaults_flipped)
            self.assertFalse(report.operator_product_on)
            self.assertFalse(report.gates_go)
            self.assertIsNotNone(report.multi_store)
            self.assertTrue(report.multi_store.get("ok"))

    def test_report_as_dict_honesty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            report = run_product_flag_soak(root, include_multi_store=True)
            blob = report.as_dict()
            self.assertTrue(blob["ok"])
            self.assertTrue(blob["product_flag_soak"])
            self.assertFalse(blob["product_defaults_flipped"])
            self.assertFalse(blob["operator_product_on"])
            self.assertFalse(blob["gates_go"])
            self.assertFalse(blob["s0_s5_go"])
            self.assertFalse(blob["leap_committed"])
            self.assertEqual(len(blob["defaults_off"]), 16)
            self.assertEqual(len(blob["fail_closed"]), 16)
            self.assertEqual(len(blob["both_on"]), 16)


if __name__ == "__main__":
    unittest.main()
