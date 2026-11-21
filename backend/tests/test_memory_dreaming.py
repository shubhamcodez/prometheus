"""Nightly memory dreaming: consolidate recent chats into MEMORY.md and facts."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch


class DreamingSettingsTests(unittest.TestCase):
    def test_defaults_and_clamp(self):
        from config import get_dreaming_settings, set_dreaming_settings

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = root / "prometheus-config.yaml"
            with (
                patch("config.data_root", return_value=root),
                patch("config.CONFIG_YAML", cfg),
                patch("config._CONFIG_CACHE", None),
                patch("config._CONFIG_CACHE_STAMP", None),
            ):
                defaults = get_dreaming_settings()
                self.assertFalse(defaults["enabled"])
                self.assertFalse(defaults["cloud_consent"])
                self.assertEqual(defaults["hour_local"], 3)
                saved = set_dreaming_settings(
                    enabled=True,
                    cloud_consent=True,
                    hour_local=27,
                    lookback_hours=2,
                )
                self.assertTrue(saved["enabled"])
                self.assertTrue(saved["cloud_consent"])
                self.assertEqual(saved["hour_local"], 23)
                self.assertEqual(saved["lookback_hours"], 6)
                local_only = set_dreaming_settings(cloud_consent=False)
                self.assertFalse(local_only["cloud_consent"])


class HeuristicDreamTests(unittest.TestCase):
    def test_heuristic_adds_durable_facts_and_rewrites_memory(self):
        from memory.dreaming import apply_dream, propose_dream
        from memory.identity import read_identity, write_identity
        import memory.identity as identity_mod
        import memory as memory_pkg

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "identity").mkdir()
            (root / "memory").mkdir()
            store_items = root / "memory" / "items.jsonl"
            store_items.write_text("", encoding="utf-8")

            class FakeStore:
                def __init__(self):
                    self.facts = {}
                    self._n = 0

                def add_fact(self, text, key="", source="user", confidence=0.8, embedding=None):
                    self._n += 1
                    fid = f"f{self._n}"
                    row = {"id": fid, "text": text, "key": key, "source": source}
                    self.facts[fid] = row
                    return row

                def delete(self, fid):
                    return self.facts.pop(fid, None) is not None

                def list_facts(self, limit=40):
                    return list(self.facts.values())[:limit]

                def fact_count(self):
                    return len(self.facts)

            fake = FakeStore()
            with (
                patch("config.data_root", return_value=root),
                patch.object(identity_mod, "_CACHE", None),
                patch.object(identity_mod, "_CACHE_KEY", None),
                patch.object(identity_mod, "_FORMAT_CACHE", None),
                patch.object(memory_pkg, "get_memory_store", return_value=fake),
                patch("memory.dreaming._propose_with_llm", return_value=None),
            ):
                write_identity(memory="# MEMORY\n\n## Preferences\n\n- keep metric units\n")
                sessions = [
                    {
                        "id": "c1",
                        "title": "setup",
                        "excerpt": "user: My name is Sam and I work on Prometheus every day\nassistant: Noted.",
                    }
                ]
                proposal = propose_dream(
                    sessions=sessions,
                    memory_md=read_identity()["memory"],
                    facts=[],
                )
                self.assertEqual(proposal.get("mode"), "heuristic")
                self.assertGreaterEqual(len(proposal.get("add_facts") or []), 1)
                applied = apply_dream(
                    proposal,
                    memory_before=read_identity()["memory"],
                    facts_before=[],
                )
                self.assertTrue(applied.get("ok"))
                self.assertGreaterEqual(applied.get("facts_added") or 0, 1)
                mem = read_identity()["memory"]
                self.assertIn("Sam", mem)
                self.assertTrue((root / "memory" / "dreaming-revisions.jsonl").is_file())


class DreamScheduleTests(unittest.TestCase):
    def test_maybe_run_skips_before_hour_and_same_day(self):
        from memory.dreaming import maybe_run_dreaming, _save_state

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            with (
                patch("config.data_root", return_value=root),
                patch(
                    "config.get_dreaming_settings",
                    return_value={
                        "enabled": True,
                        "hour_local": 3,
                        "lookback_hours": 36,
                        "max_chats": 12,
                        "max_turns_per_chat": 24,
                    },
                ),
                patch("memory.dreaming.run_dream") as run,
            ):
                self.assertIsNone(maybe_run_dreaming(now=datetime(2026, 11, 1, 2, 15)))
                run.assert_not_called()
                _save_state({"last_run_at": datetime(2026, 11, 1, 3, 5).timestamp(), "last_ok": True})
                self.assertIsNone(maybe_run_dreaming(now=datetime(2026, 11, 1, 10, 0)))
                run.assert_not_called()
                maybe_run_dreaming(now=datetime(2026, 11, 2, 4, 0))
                run.assert_called_once()


class DreamRevertAndSlashTests(unittest.TestCase):
    def test_revert_restores_memory_and_facts(self):
        from memory.dreaming import apply_dream, revert_last_dream
        from memory.identity import read_identity, write_identity
        import memory.identity as identity_mod
        import memory as memory_pkg

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "identity").mkdir()
            (root / "memory").mkdir()

            class FakeStore:
                def __init__(self):
                    self.facts = {"old": {"id": "old", "text": "I prefer dark mode", "key": ""}}
                    self._n = 0

                def add_fact(self, text, key="", source="user", confidence=0.8, embedding=None):
                    self._n += 1
                    fid = f"n{self._n}"
                    row = {"id": fid, "text": text, "key": key, "source": source}
                    self.facts[fid] = row
                    return row

                def delete(self, fid):
                    return self.facts.pop(str(fid), None) is not None

                def list_facts(self, limit=40):
                    return list(self.facts.values())[:limit]

            fake = FakeStore()
            with (
                patch("config.data_root", return_value=root),
                patch.object(identity_mod, "_CACHE", None),
                patch.object(identity_mod, "_CACHE_KEY", None),
                patch.object(identity_mod, "_FORMAT_CACHE", None),
                patch.object(memory_pkg, "get_memory_store", return_value=fake),
                patch("memory.facts.list_facts", side_effect=lambda limit=40: fake.list_facts(limit)),
            ):
                write_identity(memory="# MEMORY\n\nbefore\n")
                before_facts = fake.list_facts()
                apply_dream(
                    {
                        "mode": "heuristic",
                        "memory_md": "# MEMORY\n\nafter dream\n",
                        "add_facts": [{"text": "My timezone is Pacific", "key": "timezone"}],
                        "remove_fact_ids": ["old"],
                        "summary": "test",
                    },
                    memory_before="# MEMORY\n\nbefore\n",
                    facts_before=before_facts,
                )
                self.assertIn("after dream", read_identity()["memory"])
                self.assertNotIn("old", fake.facts)
                out = revert_last_dream()
                self.assertTrue(out.get("ok"), out)
                self.assertIn("before", read_identity()["memory"])
                texts = {row.get("text") for row in fake.facts.values()}
                self.assertIn("I prefer dark mode", texts)
                self.assertNotIn("My timezone is Pacific", texts)

    def test_slash_dream_status_and_toggle(self):
        from tools.slash_runtime import run_slash

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = root / "prometheus-config.yaml"
            (root / "memory").mkdir()
            with (
                patch("config.data_root", return_value=root),
                patch("config.CONFIG_YAML", cfg),
                patch("config._CONFIG_CACHE", None),
                patch("config._CONFIG_CACHE_STAMP", None),
                patch("config._load_raw_for_write", return_value={"dreaming": {"enabled": True}}),
                patch("config._write_merged_yaml"),
            ):
                status = run_slash("dream", "", chat_id="c1")
                self.assertTrue(status.get("ok"))
                self.assertIn("Nightly dreaming", status.get("markdown") or "")
                off = run_slash("dream", "off", chat_id="c1")
                self.assertTrue(off.get("ok"))
                self.assertIn("off", (off.get("markdown") or "").lower())


class CollectSessionsTests(unittest.TestCase):
    def test_collects_recent_user_excerpts(self):
        from memory.chat_log import append_chat_log, create_new_chat
        import memory.chat_log as chat_log
        from memory.dreaming import collect_recent_sessions

        with tempfile.TemporaryDirectory() as td:
            chats = Path(td) / "chats"
            chats.mkdir()
            with patch("memory.chat_log.chats_dir", return_value=chats):
                chat_log._CHATS_ROOT = None
                chat_log._CHATS_ROOT_KEY = None
                chat_log._LIST_CACHE = None
                cid = create_new_chat()
                append_chat_log("user", "I prefer pytest for everything in this repo", cid)
                append_chat_log("assistant", "Got it.", cid)
                rows = collect_recent_sessions(lookback_hours=48, max_chats=5, max_turns_per_chat=10)
            self.assertEqual(len(rows), 1)
            self.assertIn("pytest", rows[0]["excerpt"])


class DreamingCloudConsentTests(unittest.TestCase):
    def test_consent_off_skips_cloud_llm(self):
        from memory.dreaming import propose_dream

        sessions = [
            {
                "id": "c1",
                "title": "prefs",
                "excerpt": "user: I prefer dark mode in every editor\nassistant: Noted.",
            }
        ]
        with patch("memory.dreaming._propose_with_llm") as cloud:
            proposal = propose_dream(
                sessions=sessions,
                memory_md="",
                facts=[],
                cloud_consent=False,
            )
            cloud.assert_not_called()
            self.assertEqual(proposal.get("mode"), "heuristic")

    def test_consent_on_may_call_cloud_llm(self):
        from memory.dreaming import propose_dream

        sessions = [{"id": "c1", "title": "t", "excerpt": "user: hello\nassistant: hi"}]
        with patch(
            "memory.dreaming._propose_with_llm",
            return_value={
                "memory_md": "",
                "add_facts": [],
                "remove_fact_ids": [],
                "summary": "cloud pass",
            },
        ) as cloud:
            proposal = propose_dream(
                sessions=sessions,
                memory_md="",
                facts=[],
                cloud_consent=True,
            )
            cloud.assert_called_once()
            self.assertEqual(proposal.get("mode"), "llm")
            self.assertEqual(proposal.get("summary"), "cloud pass")


if __name__ == "__main__":
    unittest.main()
