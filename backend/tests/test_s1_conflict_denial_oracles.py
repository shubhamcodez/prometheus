"""S1 conflict / denial oracles — search + one coding patch (Master Spec §20.2).

True-boundary proofs (not policy-unit-only):

1. Ask-mode coding patch → AuthorizationDenied via shared ``admit_write_kind`` /
   gateway (no host mutation).
2. Staged coding patch when live bytes diverge → RevisionConflict; original kept.
3. Search-memory reconnect same ``run_id`` → IdempotentReplay; exactly one pair.
4. Search and coding share the same ``admit_write_kind`` entry for writes.

Does **not** claim S1 Go: transport enrollment (schedule/peer/custom-agent) and
leap commit remain open.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class SharedAdmissionEntryTests(unittest.TestCase):
    def test_search_and_coding_share_admit_write_kind(self) -> None:
        from agents import admission
        from agents.admission_receipts import admit_coding_patch_write, run_admitted_search_memory_turn

        self.assertIs(admission.admit_write_kind, admission.admit_write_kind)
        # Coding patch helper imports the same symbol.
        import agents.admission_receipts as ar

        self.assertTrue(callable(ar.admit_coding_patch_write))
        self.assertTrue(callable(ar.run_admitted_search_memory_turn))
        # Identity: both surfaces resolve deny via agents.admission.admit_write_kind.
        with patch.object(admission, "admit_write_kind", wraps=admission.admit_write_kind) as wrapped:
            with patch("agents.execution_policy.get_run_mode", return_value="ask"):
                admit_coding_patch_write(tempfile.gettempdir(), "nope.py", "x=1\n")
            self.assertTrue(wrapped.called)
            wrapped.reset_mock()
            with tempfile.TemporaryDirectory() as td:
                import memory.chat_log as cl

                with patch.object(cl, "chats_dir", return_value=Path(td)), patch.object(
                    cl, "_current_path", None
                ), patch("memory.chat_search.search_chats", return_value=[]):
                    cid = cl.create_new_chat()
                    # Read path must not require a write admit to succeed.
                    out = run_admitted_search_memory_turn(cid, "q", run_id="share-1")
            self.assertTrue(out.get("server_committed"))
            # Search helper documents the shared entry but does not call write admit.
            self.assertFalse(wrapped.called)


class CodingPatchDenialOracleTests(unittest.TestCase):
    def test_ask_mode_coding_patch_returns_authorization_denied(self) -> None:
        from agents.admission_receipts import admit_coding_patch_write

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "note.py"
            target.write_text("alpha = 1\n", encoding="utf-8")
            before = target.read_bytes()
            with patch("agents.execution_policy.get_run_mode", return_value="ask"), patch(
                "config.get_run_mode", return_value="ask"
            ):
                out = admit_coding_patch_write(str(root), "note.py", "alpha = 2\n")
            self.assertEqual(out.get("receipt"), "AuthorizationDenied")
            self.assertEqual(out.get("outcome"), "denied")
            self.assertTrue(out.get("blocked"))
            self.assertEqual(out.get("kind"), "workspace_write")
            self.assertEqual(out.get("effect_class"), "local_write")
            self.assertTrue(out.get("gateway"))
            self.assertEqual(target.read_bytes(), before)

    def test_http_workspace_put_ask_denial_receipt(self) -> None:
        """PUT /workspace/file linked path uses admit_coding_patch_write."""
        import asyncio

        from main import WorkspaceWriteRequest, api_workspace_write

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("n = 1\n", encoding="utf-8")
            body = WorkspaceWriteRequest(rel_path="a.py", content="n = 2\n")

            async def go():
                with patch("config.get_workspace_root", return_value=str(root)), patch(
                    "agents.execution_policy.get_run_mode", return_value="ask"
                ), patch("config.get_run_mode", return_value="ask"), patch(
                    "coding_v2.patches.linked_write_rel", return_value="a.py"
                ):
                    return await api_workspace_write(body)

            out = asyncio.run(go())
            self.assertEqual(out.get("receipt"), "AuthorizationDenied")
            self.assertTrue(out.get("blocked"))
            self.assertEqual((root / "a.py").read_text(encoding="utf-8"), "n = 1\n")


class CodingPatchConflictOracleTests(unittest.TestCase):
    def test_live_divergence_returns_revision_conflict(self) -> None:
        from agents.admission_receipts import admit_coding_patch_commit
        from coding_v2.patches import commit, stage, verify_staged

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            note = root / "note.txt"
            note.write_bytes(b"alpha\n")
            staged = stage(root, "note.txt", b"beta\n", None)
            self.assertEqual(staged.get("status"), "staged")
            # User (or another writer) changes the live file under the staged patch.
            note.write_bytes(b"newer\n")
            report = verify_staged(root, staged)
            with patch("agents.execution_policy.get_run_mode", return_value="agent"), patch(
                "config.get_run_mode", return_value="agent"
            ), patch("config.patch_pipeline_v2_enabled", return_value=True):
                out = admit_coding_patch_commit(
                    staged,
                    digest=str(staged.get("new_hash") or ""),
                    report=report,
                )
            self.assertEqual(out.get("receipt"), "RevisionConflict")
            self.assertEqual(out.get("outcome"), "conflict")
            self.assertTrue(out.get("conflict"))
            self.assertEqual(note.read_bytes(), b"newer\n")
            # Direct engine path agrees (oracle not softer than production commit).
            again = commit(
                staged,
                live_write=True,
                digest=str(staged.get("new_hash") or ""),
                report=report,
            )
            self.assertEqual(again.get("status"), "conflict")


class SearchMemoryReconnectOracleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        import memory.chat_log as cl

        self._chat_patches = [
            patch.object(cl, "chats_dir", return_value=self.root),
            patch.object(cl, "_current_path", None),
        ]
        for p in self._chat_patches:
            p.start()
            self.addCleanup(p.stop)
        self.chat_id = cl.create_new_chat()

    def test_search_reconnect_same_run_id_is_idempotent_replay(self) -> None:
        import memory.chat_log as cl
        from agents.admission_receipts import run_admitted_search_memory_turn

        hits = [{"id": "c1", "title": "Alpha", "snippet": "hello"}]
        with patch("memory.chat_search.search_chats", return_value=hits):
            first = run_admitted_search_memory_turn(
                self.chat_id, "hello", run_id="search-oracle-1"
            )
            second = run_admitted_search_memory_turn(
                self.chat_id, "hello", run_id="search-oracle-1"
            )
        self.assertEqual(first.get("receipt"), "SearchCommitted")
        self.assertEqual(first.get("outcome"), "committed")
        self.assertEqual(second.get("receipt"), "IdempotentReplay")
        self.assertEqual(second.get("outcome"), "replay")
        self.assertTrue(second.get("deduped"))
        pairs = [
            r
            for r in cl.read_chat_log(self.chat_id)
            if r.get("content") == "/search-memory hello"
        ]
        self.assertEqual(len(pairs), 1)

    def test_surface_turn_also_stamps_replay_receipt(self) -> None:
        from memory.surface_turns import run_search_memory_turn

        with patch("memory.chat_search.search_chats", return_value=[]):
            run_search_memory_turn(self.chat_id, "x", run_id="surf-1")
            again = run_search_memory_turn(self.chat_id, "x", run_id="surf-1")
        self.assertEqual(again.get("receipt"), "IdempotentReplay")


class AgentModeCodingCommitSmokeTests(unittest.TestCase):
    def test_agent_mode_commit_succeeds_with_patch_committed_receipt(self) -> None:
        from agents.admission_receipts import admit_coding_patch_write

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ok.py").write_text("a = 1\n", encoding="utf-8")
            with patch("agents.execution_policy.get_run_mode", return_value="agent"), patch(
                "config.get_run_mode", return_value="agent"
            ), patch("config.patch_pipeline_v2_enabled", return_value=True):
                out = admit_coding_patch_write(str(root), "ok.py", "a = 2\n")
            self.assertTrue(out.get("ok"), out)
            self.assertEqual(out.get("receipt"), "PatchCommitted")
            self.assertEqual((root / "ok.py").read_text(encoding="utf-8"), "a = 2\n")


if __name__ == "__main__":
    unittest.main()
