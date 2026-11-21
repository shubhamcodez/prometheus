"""S1 JSON-off task-store cutover foundations (Wave52).

Oracles:
1. Flags default off (safe JSON-primary path)
2. Env overrides; json_off fail-closed when sqlite off
3. Dual-write (sqlite on, json_off off) still writes tasks.json
4. json_off+sqlite create does not write tasks.json
5. Product roundtrip via legacy.product after cache clear
6. update/transition persist under json_off and reload from SQLite
7. Inventory / helper notes json_off residual honesty

Does **not** claim S1 Go, product-default-on, leap, Actions, or wipe of
existing tasks.json files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_TASK = "PROMETHEUS_TASK_STORE_SQLITE"
ENV_JSON_OFF = "PROMETHEUS_TASK_STORE_JSON_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_TASK, None)
    os.environ.pop(ENV_JSON_OFF, None)


def _reset_tasks_mod() -> None:
    from agents import tasks as tasks_mod
    from agents.admission_task_spec import clear_admission_stores_for_tests

    clear_admission_stores_for_tests()
    tasks_mod._CACHE = None
    tasks_mod._CACHE_STAMP = None
    tasks_mod._PATH = None


class FlagDefaultTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()

    def test_flags_default_off(self) -> None:
        from config import task_store_json_off_enabled, task_store_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"task_store_sqlite": False, "task_store_json_off": False},
        ):
            self.assertFalse(task_store_sqlite_enabled())
            self.assertFalse(task_store_json_off_enabled())

    def test_json_off_fail_closed_without_sqlite(self) -> None:
        from config import task_store_json_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"task_store_sqlite": False, "task_store_json_off": True},
        ):
            os.environ[ENV_JSON_OFF] = "1"
            self.assertFalse(task_store_json_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import task_store_json_off_enabled

        with patch(
            "config._merged_config",
            return_value={"task_store_sqlite": False, "task_store_json_off": False},
        ):
            os.environ[ENV_TASK] = "1"
            os.environ[ENV_JSON_OFF] = "true"
            self.assertTrue(task_store_json_off_enabled())
            os.environ[ENV_JSON_OFF] = "0"
            self.assertFalse(task_store_json_off_enabled())


class JsonOffCutoverTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset_tasks_mod()

    def test_dual_write_still_writes_json(self) -> None:
        from agents import tasks as tasks_mod

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            _reset_tasks_mod()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("agents.tasks.data_root", return_value=root),
                    patch("runtime.admission_store.default_db_path", return_value=db),
                    patch("config.task_store_sqlite_enabled", return_value=True),
                    patch("config.task_store_json_off_enabled", return_value=False),
                ):
                    created = tasks_mod.create_task(goal="keep json", chat_id="c_json")
                    self.assertTrue(created.get("id"))
                    json_path = root / "memory" / "tasks.json"
                    self.assertTrue(json_path.is_file())
                    payload = json.loads(json_path.read_text(encoding="utf-8"))
                    self.assertEqual(payload["tasks"][0]["id"], created["id"])
            finally:
                _reset_tasks_mod()

    def test_json_off_create_skips_tasks_json(self) -> None:
        from agents import tasks as tasks_mod
        from runtime.admission_store import AdmissionStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            _reset_tasks_mod()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("agents.tasks.data_root", return_value=root),
                    patch("runtime.admission_store.default_db_path", return_value=db),
                    patch("config.task_store_sqlite_enabled", return_value=True),
                    patch("config.task_store_json_off_enabled", return_value=True),
                ):
                    created = tasks_mod.create_task(
                        goal="sqlite primary", chat_id="c_off", title="Off"
                    )
                    tid = created["id"]
                    self.assertTrue(tid)
                    self.assertFalse((root / "memory" / "tasks.json").exists())
                    _reset_tasks_mod()
                    store = AdmissionStore(db)
                    try:
                        row = store.get_task(tid)
                        self.assertIsNotNone(row)
                        assert row is not None
                        product = row["spec"]["legacy"]["product"]
                        self.assertEqual(product["id"], tid)
                        self.assertEqual(product["goal"], "sqlite primary")
                    finally:
                        store.close()
            finally:
                _reset_tasks_mod()

    def test_json_off_roundtrip_after_cache_clear(self) -> None:
        from agents import tasks as tasks_mod

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            _reset_tasks_mod()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("agents.tasks.data_root", return_value=root),
                    patch("runtime.admission_store.default_db_path", return_value=db),
                    patch("config.task_store_sqlite_enabled", return_value=True),
                    patch("config.task_store_json_off_enabled", return_value=True),
                ):
                    created = tasks_mod.create_task(
                        goal="reload me", chat_id="c_reload", title="Reload"
                    )
                    tid = created["id"]
                    tasks_mod._CACHE = None
                    tasks_mod._CACHE_STAMP = None
                    loaded = tasks_mod.get_task(tid)
                    self.assertIsNotNone(loaded)
                    assert loaded is not None
                    self.assertEqual(loaded["id"], tid)
                    self.assertEqual(loaded["goal"], "reload me")
                    listed = tasks_mod.list_tasks(chat_id="c_reload")
                    self.assertEqual(len(listed), 1)
                    self.assertEqual(listed[0]["id"], tid)
            finally:
                _reset_tasks_mod()

    def test_json_off_update_and_transition(self) -> None:
        from agents import tasks as tasks_mod

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            _reset_tasks_mod()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("agents.tasks.data_root", return_value=root),
                    patch("runtime.admission_store.default_db_path", return_value=db),
                    patch("config.task_store_sqlite_enabled", return_value=True),
                    patch("config.task_store_json_off_enabled", return_value=True),
                ):
                    created = tasks_mod.create_task(goal="mutate", chat_id="c_mut")
                    tid = created["id"]
                    updated = tasks_mod.update_task(tid, next_action="nudge")
                    self.assertIsNotNone(updated)
                    assert updated is not None
                    self.assertEqual(updated.get("next_action"), "nudge")
                    done = tasks_mod.transition_task(tid, "complete", reason="wave52")
                    self.assertEqual(done.get("status"), "complete")
                    # transition_task_row sets next_action from reason — preserved in product blob
                    self.assertEqual(done.get("next_action"), "wave52")
                    tasks_mod._CACHE = None
                    tasks_mod._CACHE_STAMP = None
                    again = tasks_mod.get_task(tid)
                    self.assertIsNotNone(again)
                    assert again is not None
                    self.assertEqual(again["status"], "complete")
                    self.assertEqual(again["next_action"], "wave52")
                    self.assertFalse((root / "memory" / "tasks.json").exists())
            finally:
                _reset_tasks_mod()

    def test_product_helper_prefers_legacy_product(self) -> None:
        from runtime.store_migration import (
            legacy_task_to_spec,
            product_task_from_spec,
        )

        task = {
            "id": "tsk_wave52",
            "chat_id": "c1",
            "run_id": "run1",
            "title": "T",
            "goal": "G",
            "owner": "prometheus",
            "status": "active",
            "next_action": "go",
            "artifact": "",
            "plan": [],
            "error": "",
            "resumable": True,
            "version": 2,
            "sequence": 1,
            "snapshot_id": "snap1",
            "created_at": 1.0,
            "updated_at": 2.0,
        }
        spec, reason = legacy_task_to_spec(task)
        self.assertEqual(reason, "")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertIn("product", spec["legacy"])
        rebuilt = product_task_from_spec(spec)
        self.assertIsNotNone(rebuilt)
        assert rebuilt is not None
        self.assertEqual(rebuilt["id"], "tsk_wave52")
        self.assertEqual(rebuilt["next_action"], "go")
        self.assertEqual(rebuilt["version"], 2)


if __name__ == "__main__":
    unittest.main()
