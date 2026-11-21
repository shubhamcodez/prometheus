"""S4 learning-consent SQLite dual-write foundations (Wave80).

Oracles (8):
1. Flag default off
2. Env override turns flag on
3. Flag-off enroll writes JSON only (no migration SQLite row)
4. Flag-on dual-write still writes consent.json and upserts SQLite
5. Enroll then re-enroll (revoke prior) yields two SQLite rows
6. Revoke updates SQLite revoked_at and keeps consent.json
7. list_product_learning_consents returns dual-written bodies
8. Inventory notes learning_consent_sqlite honesty

Does **not** claim S4 Go, product-default-on, JSON-off, attested pilot,
leap, or Actions.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_LEARNING_CONSENT_SQLITE"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)


def _reset() -> None:
    try:
        from runtime.store_migration import close_all_for_tests

        close_all_for_tests()
    except Exception:
        pass


class FlagDefaultTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_default_off(self) -> None:
        from config import learning_consent_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"learning_consent_sqlite": False},
        ):
            self.assertFalse(learning_consent_sqlite_enabled())

    def test_env_override(self) -> None:
        from config import learning_consent_sqlite_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={"learning_consent_sqlite": False},
        ):
            os.environ[ENV_SQLITE] = "1"
            self.assertTrue(learning_consent_sqlite_enabled())
            os.environ[ENV_SQLITE] = "0"
            self.assertFalse(learning_consent_sqlite_enabled())


class ConsentDualWriteTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

    def test_flag_off_writes_json_only(self) -> None:
        from learning.consent import ConsentStore
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            consent_path = root / "consent.json"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch(
                        "config.learning_consent_sqlite_enabled",
                        return_value=False,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = ConsentStore(path=consent_path)
                    store.enroll(owner_id="owner_off", scope_id="scope_off")
                    self.assertTrue(consent_path.is_file())
                    self.assertFalse(db.is_file())
            finally:
                close_all_for_tests()

    def test_dual_write_still_writes_json(self) -> None:
        from learning.consent import ConsentStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            consent_path = root / "consent.json"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch(
                        "config.learning_consent_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = ConsentStore(path=consent_path)
                    consent = store.enroll(
                        owner_id="owner_dual", scope_id="scope_dual"
                    )
                    self.assertTrue(consent_path.is_file())
                    payload = json.loads(
                        consent_path.read_text(encoding="utf-8")
                    )
                    self.assertEqual(len(payload.get("consents") or []), 1)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_learning_consent(consent.consent_id)
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("owner_id"), "owner_dual")
                        self.assertEqual(hit.get("scope_id"), "scope_dual")
                        self.assertIsNone(hit.get("revoked_at"))
                        self.assertEqual(mig.count_learning_consents(), 1)
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_reenroll_keeps_revoked_and_active(self) -> None:
        from learning.consent import ConsentStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            consent_path = root / "consent.json"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch(
                        "config.learning_consent_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = ConsentStore(path=consent_path)
                    first = store.enroll(
                        owner_id="owner_many", scope_id="scope_many"
                    )
                    second = store.enroll(
                        owner_id="owner_many", scope_id="scope_many"
                    )
                    self.assertNotEqual(first.consent_id, second.consent_id)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        self.assertEqual(
                            mig.count_learning_consents(owner_id="owner_many"),
                            2,
                        )
                        old = mig.get_learning_consent(first.consent_id)
                        new = mig.get_learning_consent(second.consent_id)
                        self.assertIsNotNone(old)
                        self.assertIsNotNone(new)
                        self.assertIsNotNone(old.get("revoked_at"))
                        self.assertIsNone(new.get("revoked_at"))
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_revoke_updates_sqlite(self) -> None:
        from learning.consent import ConsentStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            consent_path = root / "consent.json"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch(
                        "config.learning_consent_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = ConsentStore(path=consent_path)
                    consent = store.enroll(
                        owner_id="owner_rev", scope_id="scope_rev"
                    )
                    self.assertTrue(
                        store.revoke(
                            owner_id="owner_rev", scope_id="scope_rev"
                        )
                    )
                    self.assertTrue(consent_path.is_file())
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_learning_consent(consent.consent_id)
                        self.assertIsNotNone(hit)
                        self.assertIsNotNone(hit.get("revoked_at"))
                        self.assertEqual(
                            mig.count_learning_consents(owner_id="owner_rev"),
                            1,
                        )
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_list_product_learning_consents(self) -> None:
        from learning.consent import ConsentStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            consent_path = root / "consent.json"
            db = root / "runtime" / "store_migration.sqlite"
            close_all_for_tests()
            try:
                with (
                    patch(
                        "config.learning_consent_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = ConsentStore(path=consent_path)
                    store.enroll(owner_id="owner_list", scope_id="scope_a")
                    store.enroll(owner_id="owner_other", scope_id="scope_b")
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        rows = mig.list_product_learning_consents(
                            owner_id="owner_list"
                        )
                        self.assertEqual(len(rows), 1)
                        self.assertEqual(rows[0].get("owner_id"), "owner_list")
                        self.assertEqual(rows[0].get("scope_id"), "scope_a")
                        self.assertTrue(rows[0].get("_consent_id"))
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_inventory_notes_consent_dual_write(self) -> None:
        from runtime.store_migration import inventory_json_stores

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "learning"
            folder.mkdir(parents=True)
            (folder / "consent.json").write_text(
                json.dumps(
                    {
                        "consents": [
                            {
                                "consent_id": "c1",
                                "owner_id": "o1",
                                "scope_id": "s1",
                                "accepted_at": "2026-01-01T00:00:00+00:00",
                            }
                        ]
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            report = inventory_json_stores(root)
            kinds = {f.kind: f for f in report.files}
            self.assertIn("learning", kinds)
            note = kinds["learning"].note or ""
            self.assertIn("PROMETHEUS_LEARNING_CONSENT_SQLITE", note)
            self.assertIn("default off", note)
            self.assertEqual(kinds["learning"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
