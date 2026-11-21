"""S1 product writer cutover / broader admit_task_spec wiring (Wave20).

Oracles:
1. Flags default off (safe dual-path)
2. Env overrides settings for both flags
3. Default create_task does not touch AdmissionStore
4. Flag-on create_task dual-writes stable id + status
5. Flag-on update/transition mirrors status into SQLite
6. Idempotent dual-write (no second SQLite row)
7. Interactive admit_turn_preamble default: no durable TaskSpec
8. Flag-on interactive continue path persists + dedupes
9. Schedule/dialogue early exits still skip interactive durable admit

Does **not** claim S1 Go, JSON-off cutover, leap, Actions, or
always-on graph_checkpoint.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_TASK = "PROMETHEUS_TASK_STORE_SQLITE"
ENV_ADMIT = "PROMETHEUS_ADMIT_TASK_SPEC"


def _clear_env() -> None:
    os.environ.pop(ENV_TASK, None)
    os.environ.pop(ENV_ADMIT, None)


class FlagDefaultTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()

    def test_flags_default_off(self) -> None:
        from config import admit_task_spec_enabled, task_store_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"task_store_sqlite": False, "admit_task_spec": False},
        ):
            self.assertFalse(task_store_sqlite_enabled())
            self.assertFalse(admit_task_spec_enabled())

    def test_env_overrides_settings(self) -> None:
        from config import admit_task_spec_enabled, task_store_sqlite_enabled

        with patch(
            "config._merged_config",
            return_value={"task_store_sqlite": False, "admit_task_spec": False},
        ):
            os.environ[ENV_TASK] = "1"
            os.environ[ENV_ADMIT] = "true"
            self.assertTrue(task_store_sqlite_enabled())
            self.assertTrue(admit_task_spec_enabled())
            os.environ[ENV_TASK] = "0"
            os.environ[ENV_ADMIT] = "off"
            self.assertFalse(task_store_sqlite_enabled())
            self.assertFalse(admit_task_spec_enabled())


class DualWriteCutoverTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        from agents.admission_task_spec import clear_admission_stores_for_tests
        from agents import tasks as tasks_mod

        clear_admission_stores_for_tests()
        tasks_mod._CACHE = None
        tasks_mod._CACHE_STAMP = None
        tasks_mod._PATH = None

    def test_default_create_skips_sqlite(self) -> None:
        from agents import tasks as tasks_mod
        from agents.admission_task_spec import clear_admission_stores_for_tests
        from runtime.admission_store import AdmissionStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            clear_admission_stores_for_tests()
            _clear_env()
            with (
                patch("config.data_root", return_value=root),
                patch("agents.tasks.data_root", return_value=root),
                patch("runtime.admission_store.default_db_path", return_value=db),
                patch("config.task_store_sqlite_enabled", return_value=False),
            ):
                created = tasks_mod.create_task(goal="json only", chat_id="c1")
                self.assertTrue(created.get("id"))
                json_path = root / "memory" / "tasks.json"
                self.assertTrue(json_path.is_file())
                clear_admission_stores_for_tests()
                self.assertFalse(db.is_file())

    def test_flag_on_create_dual_writes(self) -> None:
        from agents import tasks as tasks_mod
        from agents.admission_task_spec import clear_admission_stores_for_tests
        from runtime.admission_store import AdmissionStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            clear_admission_stores_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("agents.tasks.data_root", return_value=root),
                patch("runtime.admission_store.default_db_path", return_value=db),
                patch("config.task_store_sqlite_enabled", return_value=True),
            ):
                created = tasks_mod.create_task(
                    goal="dual write me", chat_id="c_dual", title="Dual"
                )
                tid = created["id"]
                self.assertTrue((root / "memory" / "tasks.json").is_file())
                clear_admission_stores_for_tests()
                store = AdmissionStore(db)
                try:
                    row = store.get_task(tid)
                    self.assertIsNotNone(row)
                    assert row is not None
                    self.assertEqual(row["idempotency_key"], f"legacy:task:{tid}")
                    self.assertIn("dual write me", row["spec"]["objective"])
                    self.assertEqual(row["status"], "running")
                finally:
                    store.close()

    def test_flag_on_transition_mirrors_status(self) -> None:
        from agents import tasks as tasks_mod
        from agents.admission_task_spec import clear_admission_stores_for_tests
        from runtime.admission_store import AdmissionStore, TASK_COMPLETED

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            clear_admission_stores_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("agents.tasks.data_root", return_value=root),
                patch("runtime.admission_store.default_db_path", return_value=db),
                patch("config.task_store_sqlite_enabled", return_value=True),
            ):
                created = tasks_mod.create_task(goal="finish me", chat_id="c2")
                tid = created["id"]
                updated = tasks_mod.transition_task(tid, "complete", reason="done")
                self.assertEqual(updated.get("status"), "complete")
                clear_admission_stores_for_tests()
                store = AdmissionStore(db)
                try:
                    row = store.get_task(tid)
                    self.assertIsNotNone(row)
                    assert row is not None
                    self.assertEqual(row["status"], TASK_COMPLETED)
                    events = store.list_events(tid)
                    self.assertTrue(any(e.get("event_type") == "legacy_mirror" for e in events))
                finally:
                    store.close()

    def test_dual_write_idempotent(self) -> None:
        from agents import tasks as tasks_mod
        from agents.admission_task_spec import clear_admission_stores_for_tests
        from runtime.admission_store import AdmissionStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            clear_admission_stores_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("agents.tasks.data_root", return_value=root),
                patch("runtime.admission_store.default_db_path", return_value=db),
                patch("config.task_store_sqlite_enabled", return_value=True),
            ):
                created = tasks_mod.create_task(goal="once", chat_id="c3")
                tid = created["id"]
                tasks_mod.update_task(tid, next_action="nudge")
                tasks_mod.update_task(tid, next_action="nudge2")
                clear_admission_stores_for_tests()
                store = AdmissionStore(db)
                try:
                    self.assertIsNotNone(store.get_task(tid))
                    # One tasks row only (idempotency_key unique).
                    with store._lock:
                        n = store._conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]
                    self.assertEqual(int(n), 1)
                finally:
                    store.close()


class InteractiveAdmitWiringTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        from agents.admission_task_spec import clear_admission_stores_for_tests

        clear_admission_stores_for_tests()

    def test_interactive_default_no_durable(self) -> None:
        from agents.admission import admit_turn_preamble
        from agents.admission_task_spec import clear_admission_stores_for_tests
        from runtime.admission_store import AdmissionStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            clear_admission_stores_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("runtime.admission_store.default_db_path", return_value=db),
                patch("config.admit_task_spec_enabled", return_value=False),
                patch(
                    "agents.orchestrator_schedule.schedule_from_turn",
                    return_value=None,
                ),
            ):
                result = admit_turn_preamble(
                    message="hello interactive",
                    chat_id="chat_i",
                    transport="stream",
                )
                self.assertEqual(result.action, "continue")
                self.assertNotIn("durable_task_id", result.meta)
                clear_admission_stores_for_tests()
                self.assertFalse(db.is_file())

    def test_interactive_flag_on_persists_and_dedupes(self) -> None:
        from agents.admission import admit_turn_preamble
        from agents.admission_task_spec import clear_admission_stores_for_tests
        from runtime.admission_store import AdmissionStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            clear_admission_stores_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("runtime.admission_store.default_db_path", return_value=db),
                patch("config.admit_task_spec_enabled", return_value=True),
                patch(
                    "agents.orchestrator_schedule.schedule_from_turn",
                    return_value=None,
                ),
            ):
                first = admit_turn_preamble(
                    message="search memory for X",
                    chat_id="chat_wire",
                    transport="non_stream",
                )
                self.assertEqual(first.action, "continue")
                durable = first.meta.get("durable_task_id")
                self.assertTrue(durable)
                second = admit_turn_preamble(
                    message="search memory for X",
                    chat_id="chat_wire",
                    transport="non_stream",
                )
                self.assertEqual(second.meta.get("durable_task_id"), durable)
                self.assertTrue(second.meta.get("durable_deduped"))
                clear_admission_stores_for_tests()
                store = AdmissionStore(db)
                try:
                    row = store.get_task(str(durable))
                    self.assertIsNotNone(row)
                    assert row is not None
                    self.assertEqual(row["source"], "chat")
                    self.assertIn("search memory for X", row["spec"]["objective"])
                    with store._lock:
                        n = store._conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]
                    self.assertEqual(int(n), 1)
                finally:
                    store.close()

    def test_scheduled_early_exit_skips_interactive_admit(self) -> None:
        from agents.admission import admit_turn_preamble
        from agents.admission_task_spec import clear_admission_stores_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            clear_admission_stores_for_tests()
            with (
                patch("config.data_root", return_value=root),
                patch("runtime.admission_store.default_db_path", return_value=db),
                patch("config.admit_task_spec_enabled", return_value=True),
                patch(
                    "agents.orchestrator_schedule.schedule_from_turn",
                    return_value={"id": "sched_1", "reply": "Scheduled."},
                ),
            ):
                result = admit_turn_preamble(
                    message="remind me at 5pm",
                    chat_id="chat_s",
                    transport="stream",
                )
                self.assertEqual(result.action, "scheduled")
                self.assertNotIn("durable_task_id", result.meta)
                clear_admission_stores_for_tests()
                self.assertFalse(db.is_file())


if __name__ == "__main__":
    unittest.main()
