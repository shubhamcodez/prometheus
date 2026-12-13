"""Unit & integration tests for Phase 3: W3C PROV-O Lineage & Workspace Impact Graph."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class OntologyLineageAndWorkspaceTests(unittest.TestCase):
    def test_transitive_prov_o_chat_to_dream_to_fact_and_spill_retraction(self) -> None:
        import memory as memory_pkg
        import memory.chat_log as chat_log
        import memory.identity as identity_mod
        from memory.chat_log import append_chat_log, create_new_chat, delete_chat
        from memory.dreaming import apply_dream
        from memory.identity import write_identity
        from memory.prompt_assembly import _spill_large_turns
        from memory.store import MemoryStore
        from memory.writeback import write_back_turn
        from ontology.store import get_ontology_store

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chats = root / "chats"
            chats.mkdir()
            (root / "identity").mkdir()
            (root / "memory").mkdir()
            items = root / "memory" / "items.jsonl"
            rev = root / "memory-revisions.jsonl"
            store = MemoryStore()

            with (
                patch("config.data_root", return_value=root),
                patch("config.chats_dir", return_value=chats),
                patch("memory.chat_log.chats_dir", return_value=chats),
                patch("tools.artifact_store.data_root", return_value=root),
                patch("memory.store._items_path", return_value=items),
                patch("memory.facts._revision_path", return_value=rev),
                patch.object(identity_mod, "_CACHE", None),
                patch.object(identity_mod, "_CACHE_KEY", None),
                patch.object(identity_mod, "_FORMAT_CACHE", None),
                patch.object(memory_pkg, "get_memory_store", return_value=store),
            ):
                chat_log.clear_chat_caches_for_tests()
                write_identity(memory="# MEMORY\n")
                cid = create_new_chat()
                append_chat_log("user", "My stack is Rust and Tauri", cid)
                write_back_turn(chat_id=cid, user_message="My stack is Rust and Tauri")

                # 2-hop derivation: chat -> dream -> consolidated fact
                apply_dream(
                    {
                        "mode": "heuristic",
                        "memory_md": "# MEMORY\n\n- Rust\n",
                        "add_facts": [{"text": "My branch is release-2026", "key": "branch"}],
                        "remove_fact_ids": [],
                        "summary": "consolidated",
                    },
                    memory_before="# MEMORY\n",
                    facts_before=store.list_facts(),
                    session_ids=[cid],
                )

                # Spilled oversized message artifact derived from chat
                huge_msg = [{"role": "user", "content": "X" * 20_000}]
                _out_msgs, spilled_n = _spill_large_turns(huge_msg, chat_id=cid)
                self.assertEqual(spilled_n, 1)

                ont = get_ontology_store()
                closure = ont.downstream_closure(f"chat:{cid}")
                uris = [r["uri"] for r in closure]
                self.assertTrue(any(u.startswith("dream:") for u in uris))
                self.assertEqual(sum(1 for u in uris if u.startswith("fact:")), 2)
                self.assertTrue(any(u.startswith("artifact://") for u in uris))

                # Deleting source chat transitively retracts both 1-hop writeback fact, 2-hop dream fact, and spilled artifact!
                self.assertTrue(delete_chat(cid))
                self.assertEqual(store.list_facts(), [])
                self.assertEqual(ont.list_claims(active_only=True), [])

    def test_learning_owner_delete_cascades_prov_o_graph(self) -> None:
        from learning.assess import AssessmentService
        from learning.consent import enroll
        from learning.progress import delete_learning_data
        from ontology.store import default_ontology_db_path, get_ontology_store

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("config.data_root", return_value=root):
                enroll(owner_id="u_prov", scope_id="repo/x")
                AssessmentService().score(
                    owner_id="u_prov",
                    scope_id="repo/x",
                    skill_id="sql_joins",
                    item_version="v1",
                    oracle="select_join_oracle_v1",
                    passed=True,
                    authorship="user",
                    independence="verified_within_platform",
                    held_out_family="assess:sql_joins:v1",
                )
                ont = get_ontology_store(default_ontology_db_path(root))
                edges_before = ont.list_provenance_for_owner("u_prov")
                self.assertGreaterEqual(len(edges_before), 2)

                report = delete_learning_data("u_prov", root=root)
                self.assertEqual(report["status"], "complete")
                self.assertGreaterEqual(report["deleted"]["ontology_provenance_deleted"], 1)
                self.assertEqual(ont.list_provenance_for_owner("u_prov"), [])

    def test_workspace_ast_impact_subgraph_and_scoped_decisions(self) -> None:
        from ontology.workspace_graph import (
            build_workspace_graph,
            impact_subgraph,
            scoped_decisions_for_files,
        )

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "pkg").mkdir()
            (ws / "tests").mkdir()
            (ws / "pkg" / "core.py").write_text(
                "class BaseEngine:\n    pass\n\ndef compute(x):\n    return x + 1\n",
                encoding="utf-8",
            )
            (ws / "pkg" / "service.py").write_text(
                "from pkg.core import BaseEngine, compute\n\nclass LiveEngine(BaseEngine):\n    def run(self):\n        return compute(2)\n",
                encoding="utf-8",
            )
            (ws / "tests" / "test_service.py").write_text(
                "from pkg.service import LiveEngine\n\ndef test_run():\n    assert LiveEngine().run() == 3\n",
                encoding="utf-8",
            )
            noise_lines = "\n".join(
                f"- 2026-11-01T00:00:00Z Unrelated global note {i} padding" for i in range(40)
            )
            (ws / "DECISIONS.md").write_text(
                "- 2026-10-01T00:00:00Z Keep `pkg/core.py` deterministic with zero network calls.\n"
                + noise_lines
                + "\n",
                encoding="utf-8",
            )

            summary = build_workspace_graph(ws, persist_to_ontology=False)
            self.assertTrue(summary["ok"])
            self.assertEqual(summary["file_count"], 3)

            impact = impact_subgraph(ws, ["pkg/core.py"], hops=1)
            self.assertIn("pkg/service.py", impact["importers"])
            self.assertIn("tests/test_service.py", impact["covering_tests"])
            self.assertEqual(len(impact["governing_decisions"]), 1)
            self.assertIn("deterministic", impact["governing_decisions"][0]["body"])

            # Scoped decisions keep the early pkg/core.py rule even under a small max_chars budget!
            scoped = scoped_decisions_for_files(ws, ["pkg/core.py"], max_chars=450)
            self.assertIn("pkg/core.py", scoped)
            self.assertIn("deterministic", scoped)

    def test_task_brief_structured_tool_events_beat_prose_mentions(self) -> None:
        from memory.task_brief import snapshot_from_messages

        messages = [
            {"role": "user", "content": "Inspect alpha.py and patch beta.py; do not modify gamma.py."},
            {
                "role": "assistant",
                "content": "I read gamma.py and updated delta.py in my head, but only patched beta.py.",
                "tool_events": [
                    {"tool": "read_file", "args": {"path": "alpha.py"}, "result": {"ok": True}},
                    {"tool": "apply_patch", "args": {"path": "beta.py"}, "result": {"ok": True}},
                    {"tool": "write_file", "args": {"path": "gamma.py"}, "result": {"ok": False, "blocked": True}},
                ],
            },
        ]
        snap = snapshot_from_messages(messages)
        self.assertEqual(snap["files_examined"], ["alpha.py"])
        self.assertEqual(snap["files_modified"], ["beta.py"])
        self.assertNotIn("gamma.py", snap["files_modified"])
        self.assertNotIn("delta.py", snap["files_modified"])


if __name__ == "__main__":
    unittest.main()
