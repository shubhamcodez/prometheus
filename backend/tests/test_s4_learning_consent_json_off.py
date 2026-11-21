"""S4 learning-consent JSON-off cutover foundations (Wave81).

Oracles (8):
1. Flags default off
2. json_off fail-closed without learning_consent_sqlite
3. Env overrides when sqlite on
4. Dual-write (sqlite on, json_off off) still writes consent.json
5. json_off+sqlite enroll does not write consent.json
6. Roundtrip after close_all reloads from SQLite (skips stale consent.json)
7. Revoke under json_off updates SQLite; reload does not resurrect active
8. Inventory notes json_off honesty

Does **not** claim S4 Go, product-default-on, leap, Actions, attested pilot,
or wipe of existing consent.json files.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ENV_SQLITE = "PROMETHEUS_LEARNING_CONSENT_SQLITE"
ENV_JSON_OFF = "PROMETHEUS_LEARNING_CONSENT_JSON_OFF"


def _clear_env() -> None:
    os.environ.pop(ENV_SQLITE, None)
    os.environ.pop(ENV_JSON_OFF, None)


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

    def test_flags_default_off(self) -> None:
        from config import (
            learning_consent_json_off_enabled,
            learning_consent_sqlite_enabled,
        )

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "learning_consent_sqlite": False,
                "learning_consent_json_off": False,
            },
        ):
            self.assertFalse(learning_consent_sqlite_enabled())
            self.assertFalse(learning_consent_json_off_enabled())

    def test_json_off_fail_closed_without_sqlite(self) -> None:
        from config import learning_consent_json_off_enabled

        _clear_env()
        with patch(
            "config._merged_config",
            return_value={
                "learning_consent_sqlite": False,
                "learning_consent_json_off": True,
            },
        ):
            os.environ[ENV_JSON_OFF] = "1"
            self.assertFalse(learning_consent_json_off_enabled())

    def test_env_overrides_when_sqlite_on(self) -> None:
        from config import learning_consent_json_off_enabled

        with patch(
            "config._merged_config",
            return_value={
                "learning_consent_sqlite": False,
                "learning_consent_json_off": False,
            },
        ):
            os.environ[ENV_SQLITE] = "1"
            os.environ[ENV_JSON_OFF] = "true"
            self.assertTrue(learning_consent_json_off_enabled())
            os.environ[ENV_JSON_OFF] = "0"
            self.assertFalse(learning_consent_json_off_enabled())


class ConsentJsonOffTests(unittest.TestCase):
    def tearDown(self) -> None:
        _clear_env()
        _reset()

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
                        "config.learning_consent_json_off_enabled",
                        return_value=False,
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
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_json_off_enroll_skips_json(self) -> None:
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
                        "config.learning_consent_json_off_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = ConsentStore(path=consent_path)
                    consent = store.enroll(
                        owner_id="owner_off", scope_id="scope_off"
                    )
                    self.assertFalse(consent_path.exists())
                    active = store.get_active("owner_off", "scope_off")
                    self.assertIsNotNone(active)
                    assert active is not None
                    self.assertEqual(active.consent_id, consent.consent_id)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_learning_consent(consent.consent_id)
                        self.assertIsNotNone(hit)
                        self.assertEqual(hit.get("scope_id"), "scope_off")
                    finally:
                        mig.close()
            finally:
                close_all_for_tests()

    def test_json_off_roundtrip_ignores_stale_json(self) -> None:
        from learning.consent import ConsentStore
        from runtime.store_migration import close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            consent_path = root / "consent.json"
            db = root / "runtime" / "store_migration.sqlite"
            # Stale JSON must be ignored when json_off is armed.
            consent_path.write_text(
                json.dumps(
                    {
                        "consents": [
                            {
                                "consent_id": "stale",
                                "owner_id": "owner_reload",
                                "scope_id": "scope_stale",
                                "accepted_at": "2026-01-01T00:00:00+00:00",
                            }
                        ]
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            close_all_for_tests()
            try:
                with (
                    patch(
                        "config.learning_consent_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "config.learning_consent_json_off_enabled",
                        return_value=True,
                    ),
                    patch(
                        "runtime.store_migration.default_migration_db_path",
                        return_value=db,
                    ),
                ):
                    store = ConsentStore(path=consent_path)
                    consent = store.enroll(
                        owner_id="owner_reload", scope_id="scope_sqlite"
                    )
                    close_all_for_tests()
                    again = ConsentStore(path=consent_path)
                    listed = again.list_consents(
                        owner_id="owner_reload", active_only=False
                    )
                    ids = [c.consent_id for c in listed]
                    self.assertIn(consent.consent_id, ids)
                    self.assertNotIn("stale", ids)
                    scopes = [c.scope_id for c in listed]
                    self.assertIn("scope_sqlite", scopes)
                    self.assertNotIn("scope_stale", scopes)
                    # Stale file left on disk; product path did not rewrite it.
                    self.assertTrue(consent_path.is_file())
                    body = consent_path.read_text(encoding="utf-8")
                    self.assertIn("scope_stale", body)
                    self.assertNotIn(consent.consent_id, body)
            finally:
                close_all_for_tests()

    def test_json_off_revoke_does_not_resurrect(self) -> None:
        from learning.consent import ConsentStore
        from runtime.store_migration import MigrationStore, close_all_for_tests

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            consent_path = root / "consent.json"
            db = root / "runtime" / "store_migration.sqlite"
            consent_path.write_text(
                json.dumps(
                    {
                        "consents": [
                            {
                                "consent_id": "ghost",
                                "owner_id": "owner_rev",
                                "scope_id": "scope_ghost",
                                "accepted_at": "2026-01-01T00:00:00+00:00",
                            }
                        ]
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            close_all_for_tests()
            try:
                with (
                    patch(
                        "config.learning_consent_sqlite_enabled",
                        return_value=True,
                    ),
                    patch(
                        "config.learning_consent_json_off_enabled",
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
                    self.assertIsNone(
                        store.get_active("owner_rev", "scope_rev")
                    )
                    # Stale seed file may remain; product path must not rewrite.
                    self.assertTrue(consent_path.is_file())
                    body = consent_path.read_text(encoding="utf-8")
                    self.assertIn("ghost", body)
                    self.assertNotIn(consent.consent_id, body)
                    close_all_for_tests()
                    mig = MigrationStore(db)
                    try:
                        hit = mig.get_learning_consent(consent.consent_id)
                        self.assertIsNotNone(hit)
                        self.assertIsNotNone(hit.get("revoked_at"))
                        self.assertIsNone(
                            mig.get_learning_consent("ghost")
                        )
                    finally:
                        mig.close()
                    close_all_for_tests()
                    # After reload, revoked consent stays revoked; ghost ignored.
                    again = ConsentStore(path=consent_path)
                    self.assertIsNone(
                        again.get_active("owner_rev", "scope_rev")
                    )
                    self.assertIsNone(
                        again.get_active("owner_rev", "scope_ghost")
                    )
                    revoked = again.list_consents(
                        owner_id="owner_rev", active_only=False
                    )
                    self.assertEqual(len(revoked), 1)
                    self.assertEqual(revoked[0].consent_id, consent.consent_id)
                    self.assertIsNotNone(revoked[0].revoked_at)
            finally:
                close_all_for_tests()

    def test_inventory_notes_json_off(self) -> None:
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
            self.assertIn("PROMETHEUS_LEARNING_CONSENT_JSON_OFF", note)
            self.assertIn("fail-closed", note)
            self.assertEqual(kinds["learning"].record_count, 1)


if __name__ == "__main__":
    unittest.main()
