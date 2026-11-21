"""S1 TaskSpec / SQLite admission outbox foundations (PR-08 launch slice).

Covers:

1. TaskSpec admit → durable SQLite WAL row + event + outbox
2. Idempotent re-admit under the same key → one task
3. Crash between claim (sending) and mark_sent → reclaim → one delivery
4. Enrolled internal transport stamps durable_task_id
5. Journal mode is WAL; reopen sees committed rows

Does **not** claim S1 Go (product checkpointer ainvoke wiring, leap, Actions
still open; LangGraph checkpointer foundations are a sibling pack).
"""
from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


def _reset_runs() -> None:
    from agents import run_control

    rid = run_control.current_run_id()
    if rid:
        try:
            run_control.finish_run(rid, status="cancelled")
        except Exception:
            pass
    run_control.set_current_ids(run_id="", chat_id="")


class AdmissionTaskSpecTests(unittest.TestCase):
    def tearDown(self) -> None:
        from agents.admission_task_spec import clear_admission_stores_for_tests

        clear_admission_stores_for_tests()
        _reset_runs()

    def test_build_spec_shapes_master_fields(self) -> None:
        from agents.admission_task_spec import build_admission_task_spec

        spec = build_admission_task_spec(
            objective="Search memory for X",
            source="chat",
            conversation_id="chat_1",
            transport="non_stream",
            trigger="interactive",
            idempotency_key="ik-1",
        )
        data = spec.as_dict()
        self.assertEqual(data["objective"], "Search memory for X")
        self.assertEqual(data["source"], "chat")
        self.assertEqual(data["idempotency_key"], "ik-1")
        self.assertIn("max_steps", data["budget"])
        self.assertTrue(data["task_id"].startswith("tsk_"))


class SqliteAdmissionStoreTests(unittest.TestCase):
    def tearDown(self) -> None:
        from agents.admission_task_spec import clear_admission_stores_for_tests

        clear_admission_stores_for_tests()

    def test_wal_mode_and_idempotent_admit(self) -> None:
        from agents.admission_task_spec import admit_task_spec, build_admission_task_spec
        from runtime.admission_store import AdmissionStore

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "admission.sqlite"
            store = AdmissionStore(db)
            try:
                self.assertEqual(store.journal_mode(), "wal")
                self.assertEqual(store.schema_version(), 1)
                spec = build_admission_task_spec(
                    objective="patch one file",
                    source="chat",
                    conversation_id="c1",
                    idempotency_key="dup-key",
                )
                first = admit_task_spec(spec, store=store)
                self.assertTrue(first.created)
                self.assertFalse(first.deduped)
                self.assertTrue(first.outbox_id)
                second = admit_task_spec(spec, store=store)
                self.assertFalse(second.created)
                self.assertTrue(second.deduped)
                self.assertEqual(first.task_id, second.task_id)
                self.assertEqual(first.outbox_id, second.outbox_id)
                rows = store.list_outbox()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["event_key"], "admit:dup-key")
                events = store.list_events(first.task_id)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["event_type"], "admitted")
            finally:
                store.close()

    def test_reopen_survives_process_boundary(self) -> None:
        from agents.admission_task_spec import admit_task_spec, build_admission_task_spec
        from runtime.admission_store import AdmissionStore

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "admission.sqlite"
            store = AdmissionStore(db)
            try:
                spec = build_admission_task_spec(
                    objective="durable",
                    idempotency_key="survive-1",
                )
                result = admit_task_spec(spec, store=store)
                tid = result.task_id
            finally:
                store.close()

            again = AdmissionStore(db)
            try:
                loaded = again.get_task(tid)
                self.assertIsNotNone(loaded)
                assert loaded is not None
                self.assertEqual(loaded["idempotency_key"], "survive-1")
                self.assertEqual(loaded["spec"]["objective"], "durable")
                by_key = again.get_by_idempotency("survive-1")
                self.assertIsNotNone(by_key)
                self.assertEqual(by_key["id"], tid)
            finally:
                again.close()

    def test_concurrent_duplicate_admission_one_task(self) -> None:
        from agents.admission_task_spec import admit_task_spec, build_admission_task_spec
        from runtime.admission_store import AdmissionStore

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "admission.sqlite"
            # Bootstrap schema once, then race across separate connections.
            bootstrap = AdmissionStore(db)
            bootstrap.close()
            results: list = []
            errors: list = []
            gate = threading.Barrier(8)

            def worker() -> None:
                local = AdmissionStore(db)
                try:
                    spec = build_admission_task_spec(
                        objective="race",
                        idempotency_key="race-key",
                    )
                    gate.wait(timeout=5)
                    results.append(admit_task_spec(spec, store=local))
                except Exception as exc:  # pragma: no cover - surfaced below
                    errors.append(exc)
                finally:
                    local.close()

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 8)
            ids = {r.task_id for r in results}
            self.assertEqual(len(ids), 1)
            created = sum(1 for r in results if r.created)
            self.assertEqual(created, 1)
            check = AdmissionStore(db)
            try:
                self.assertEqual(len(check.list_outbox()), 1)
                self.assertIsNotNone(check.get_by_idempotency("race-key"))
            finally:
                check.close()

    def test_outbox_crash_reclaim_exactly_once(self) -> None:
        from agents.admission_task_spec import admit_task_spec, build_admission_task_spec
        from runtime.admission_store import (
            OUTBOX_PENDING,
            OUTBOX_SENDING,
            OUTBOX_SENT,
            AdmissionStore,
        )

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "admission.sqlite"
            store = AdmissionStore(db)
            try:
                spec = build_admission_task_spec(
                    objective="deliver once",
                    idempotency_key="out-1",
                )
                admitted = admit_task_spec(spec, store=store)
                claimed = store.claim_pending(limit=5)
                self.assertEqual(len(claimed), 1)
                self.assertEqual(claimed[0]["status"], OUTBOX_SENDING)
                self.assertEqual(claimed[0]["id"], admitted.outbox_id)

                # Crash: leave sending with an aged claim lease.
                store._conn.execute(
                    "UPDATE outbox SET claimed_at = ? WHERE id = ?",
                    ("2020-01-01T00:00:00Z", claimed[0]["id"]),
                )
                store._conn.commit()
                reclaimed = store.reclaim_stale(older_than_seconds=1.0)
                self.assertEqual(reclaimed, 1)
                pending = store.list_outbox(status=OUTBOX_PENDING)
                self.assertEqual(len(pending), 1)

                again = store.claim_pending(limit=5)
                self.assertEqual(len(again), 1)
                self.assertEqual(again[0]["id"], admitted.outbox_id)
                self.assertTrue(store.mark_sent(again[0]["id"]))
                self.assertEqual(store.list_outbox(status=OUTBOX_SENT)[0]["id"], admitted.outbox_id)
                self.assertEqual(store.list_outbox(status=OUTBOX_PENDING), [])
                # Second mark_sent is a no-op success-or-false; never a second row.
                self.assertEqual(len(store.list_outbox()), 1)
            finally:
                store.close()


class EnrollmentDurableAdmitTests(unittest.TestCase):
    def tearDown(self) -> None:
        from agents.admission_task_spec import clear_admission_stores_for_tests

        clear_admission_stores_for_tests()
        _reset_runs()

    def test_enroll_schedule_wake_persists_taskspec(self) -> None:
        from agents.admission import enroll_internal_transport, finish_enrolled_turn
        from agents.admission_task_spec import clear_admission_stores_for_tests
        from runtime.admission_store import AdmissionStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "runtime" / "admission.sqlite"
            clear_admission_stores_for_tests()
            try:
                with (
                    patch("config.data_root", return_value=root),
                    patch("runtime.admission_store.default_db_path", return_value=db),
                ):
                    enrolled = enroll_internal_transport(
                        transport="schedule_wake",
                        message="check the build",
                        chat_id="chat_sched",
                        task_id="tsk_sched",
                    )
                    try:
                        self.assertTrue(enrolled.meta.get("enrolled"))
                        durable_id = enrolled.meta.get("durable_task_id")
                        self.assertTrue(durable_id)
                        # Re-enroll same logical wake → dedupe durable admit.
                        enrolled2 = enroll_internal_transport(
                            transport="schedule_wake",
                            message="check the build",
                            chat_id="chat_sched",
                            task_id="tsk_sched",
                        )
                        try:
                            self.assertEqual(
                                enrolled2.meta.get("durable_task_id"), durable_id
                            )
                            self.assertTrue(enrolled2.meta.get("durable_deduped"))
                        finally:
                            finish_enrolled_turn(enrolled2, status="cancelled")
                    finally:
                        finish_enrolled_turn(enrolled, status="cancelled")
                # Close cached handles before reading with a fresh connection.
                clear_admission_stores_for_tests()
                store = AdmissionStore(db)
                try:
                    row = store.get_task(str(durable_id))
                    self.assertIsNotNone(row)
                    assert row is not None
                    self.assertEqual(row["source"], "schedule")
                    self.assertIn("check the build", row["spec"]["objective"])
                    self.assertEqual(len(store.list_outbox()), 1)
                finally:
                    store.close()
            finally:
                clear_admission_stores_for_tests()


class SqliteWalOutboxProtocolTests(unittest.TestCase):
    def tearDown(self) -> None:
        from agents.admission_task_spec import clear_admission_stores_for_tests

        clear_admission_stores_for_tests()

    def test_protocol_enqueue_ack(self) -> None:
        from agents.task_machine import SqliteWalOutbox

        with tempfile.TemporaryDirectory() as td:
            box = SqliteWalOutbox(Path(td) / "o.sqlite")
            try:
                a = box.enqueue("task.event", {"goal": "g"}, idempotency_key="p1")
                b = box.enqueue("task.event", {"goal": "g2"}, idempotency_key="p1")
                self.assertEqual(a, b)
                self.assertEqual(len(box.list_pending()), 1)
                claimed = box.claim_pending()
                self.assertEqual(len(claimed), 1)
                self.assertTrue(box.ack(a))
                self.assertEqual(box.list_pending(), [])
            finally:
                box.close()


if __name__ == "__main__":
    unittest.main()
