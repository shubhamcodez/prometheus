"""Search evidence cites a path, a hash, and a line span."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class SearchEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._flag = os.environ.get("PROMETHEUS_CODING_ENGINE_V2")
        os.environ["PROMETHEUS_CODING_ENGINE_V2"] = "1"

    def tearDown(self) -> None:
        if self._flag is None:
            os.environ.pop("PROMETHEUS_CODING_ENGINE_V2", None)
        else:
            os.environ["PROMETHEUS_CODING_ENGINE_V2"] = self._flag
        from coding_v2.orchestrator import _OPEN, bind_task

        bind_task(None)
        for store in list(_OPEN.values()):
            store.close()
        _OPEN.clear()

    def test_a_unique_function_is_found_with_path_and_line(self) -> None:
        from coding_v2.search import search_evidence

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            body = b"\n\n\ndef only_once_in_repo():\n    return 3\n"
            target = root / "pkg" / "mod.py"
            target.parent.mkdir()
            target.write_bytes(body)
            (root / "node_modules").mkdir()
            (root / "node_modules" / "mod.py").write_bytes(body)
            (root / ".git").mkdir()
            (root / ".git" / "mod.py").write_bytes(body)
            (root / ".prometheus").mkdir()
            (root / ".prometheus" / "mod.py").write_bytes(body)
            hits = search_evidence(root, "only_once_in_repo")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["path"], "pkg/mod.py")
            self.assertEqual(hits[0]["line_start"], 4)
            self.assertEqual(hits[0]["line_end"], 4)
            self.assertEqual(hits[0]["sha256"], hashlib.sha256(body).hexdigest())
            self.assertLessEqual(len(hits[0]["snippet"]), 300)
            self.assertNotIn("node_modules", hits[0]["path"])

    def test_a_path_outside_the_repo_is_not_read(self) -> None:
        from coding_v2.search import evidence_for_message, search_evidence

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            root = base / "repo"
            root.mkdir()
            (root / "inside.py").write_bytes(b"def inside_fn():\n    return 1\n")
            outside = base / "outside.py"
            outside.write_bytes(b"def leaked_fn():\n    return 'SECRET_OUTSIDE'\n")
            opened: list[Path] = []
            real_open = Path.open

            def spy(self, *args, **kwargs):
                opened.append(Path(self))
                return real_open(self, *args, **kwargs)

            with patch.object(Path, "open", spy):
                denied = search_evidence(root, "leaked_fn", path=str(outside))
                climbed = search_evidence(root, "../outside.py")
                named = evidence_for_message(root, "read ../outside.py")
            self.assertEqual(denied, [])
            self.assertEqual(climbed, [])
            self.assertFalse(any("SECRET_OUTSIDE" in str(hit) for hit in named))
            root_real = root.resolve()
            for item in opened:
                self.assertTrue(item.resolve().is_relative_to(root_real), item)

    def test_two_files_with_the_same_basename_are_both_listed(self) -> None:
        from coding_v2.search import search_evidence

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "a").mkdir()
            (root / "b").mkdir()
            (root / "a" / "helper.py").write_bytes(b"def same_base_fn():\n    return 1\n")
            (root / "b" / "helper.py").write_bytes(b"def same_base_fn():\n    return 2\n")
            hits = search_evidence(root, "same_base_fn")
            self.assertEqual({hit["path"] for hit in hits}, {"a/helper.py", "b/helper.py"})

    def test_harness_cites_hash_and_span_without_the_whole_file(self) -> None:
        from coding_v2.search import SNIPPET_CAP
        from tools.coding_harness import harness_context

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            target = root / "pkg" / "wide.py"
            target.parent.mkdir()
            body = (
                "def target_fn():\n"
                + ("pad line\n" * 40)
                + "UNIQUE_TAIL_MARKER\n"
            )
            self.assertGreater(len(body), SNIPPET_CAP)
            target.write_bytes(body.encode("utf-8"))
            context = harness_context("explain pkg/wide.py", None, root)
            self.assertIn("pkg/wide.py", context)
            self.assertIn(hashlib.sha256(body.encode("utf-8")).hexdigest(), context)
            self.assertRegex(context, r"lines \d+-\d+")
            self.assertNotIn("UNIQUE_TAIL_MARKER", context)
            self.assertNotIn(body, context)

    def test_a_bound_task_records_search_completed(self) -> None:
        from coding_v2.orchestrator import CodingTask, TaskStore, bind_task, reset_task
        from coding_v2.search import search_evidence

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "pkg.py").write_bytes(b"def only_once_in_repo():\n    return 1\n")
            db = root / "tasks.sqlite"
            store = TaskStore(db)
            self.addCleanup(store.close)
            view = store.create("look up", str(root))
            view = store.transition(view.id, "CLASSIFIED", attempt_id="classify", expected_seq=view.seq)
            view = store.transition(view.id, "AUTHORIZED", attempt_id="authorize", expected_seq=view.seq)
            token = bind_task(CodingTask(store, view))
            try:
                hits = search_evidence(root, "only_once_in_repo")
            finally:
                reset_task(token)
            self.assertEqual(hits[0]["path"], "pkg.py")
            self.assertEqual(store.load(view.id).state, "AUTHORIZED")
            rows = sqlite3.connect(db).execute(
                "SELECT event, state FROM events WHERE task_id = ? ORDER BY seq",
                (view.id,),
            ).fetchall()
            self.assertIn(("search.completed", "AUTHORIZED"), rows)

    def test_thirty_matching_files_return_at_most_twenty_hits(self) -> None:
        from coding_v2.search import HIT_CAP, search_evidence

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            for index in range(30):
                (root / f"note{index}.txt").write_bytes(b"same_token\n")
            hits = search_evidence(root, "same_token", max_hits=100)
            self.assertLessEqual(len(hits), HIT_CAP)
            self.assertLessEqual(len(hits), 20)
            self.assertGreater(len(hits), 0)
            self.assertTrue(all(len(hit["snippet"]) <= 300 for hit in hits))

    def test_shared_prefix_files_have_different_full_hashes(self) -> None:
        from coding_v2.search import SNIPPET_CAP, search_evidence

        prefix = b"same_token\n" + (b"p" * (SNIPPET_CAP - len(b"same_token\n")))
        self.assertEqual(len(prefix), SNIPPET_CAP)
        one = prefix + b"TAIL_ONE\n"
        two = prefix + b"TAIL_TWO\n"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "one.txt").write_bytes(one)
            (root / "two.txt").write_bytes(two)
            hits = search_evidence(root, "same_token")
            by_path = {hit["path"]: hit for hit in hits}
            self.assertEqual(set(by_path), {"one.txt", "two.txt"})
            self.assertEqual(by_path["one.txt"]["sha256"], hashlib.sha256(one).hexdigest())
            self.assertEqual(by_path["two.txt"]["sha256"], hashlib.sha256(two).hexdigest())
            self.assertNotEqual(by_path["one.txt"]["sha256"], by_path["two.txt"]["sha256"])
            self.assertLessEqual(len(by_path["one.txt"]["snippet"]), SNIPPET_CAP)
            self.assertLessEqual(len(by_path["two.txt"]["snippet"]), SNIPPET_CAP)
            self.assertNotIn("TAIL_ONE", by_path["one.txt"]["snippet"])
            self.assertNotIn("TAIL_TWO", by_path["two.txt"]["snippet"])

    def test_R03_a_symbol_past_the_buffer_cap_is_found_on_disk(self) -> None:
        from coding_v2.search import SNIPPET_CAP, evidence_for_message

        filler = ".\n" * 13000
        body = filler + "def past_cap_only():\n    return 1\n"
        self.assertNotIn("past_cap_only", body[:12_000])
        self.assertGreater(body.index("def past_cap_only"), 12_000)
        encoded = body.encode("utf-8")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "long.py").write_bytes(encoded)
            (root / "other.py").write_bytes(b"def other_disk_fn():\n    return 2\n")
            hits = evidence_for_message(
                root,
                "past_cap_only other_disk_fn",
                buffers=[
                    {
                        "path": "long.py",
                        "text": body[:12_000],
                        "dirty": True,
                        "truncated": True,
                    }
                ],
            )
            disk = [
                hit
                for hit in hits
                if hit["path"] == "long.py" and hit.get("source") != "buffer"
            ]
            self.assertTrue(disk, hits)
            self.assertGreater(disk[0]["line_start"], 12_000)
            self.assertEqual(disk[0]["sha256"], hashlib.sha256(encoded).hexdigest())
            self.assertLessEqual(len(disk[0]["snippet"]), SNIPPET_CAP)
            self.assertIn("past_cap_only", disk[0]["snippet"])
            self.assertTrue(any(hit.get("source") == "buffer" and hit["path"] == "long.py" for hit in hits))
            self.assertTrue(any(hit["path"] == "other.py" and "other_disk_fn" in hit["snippet"] for hit in hits))


    def test_parallel_searches_stay_within_the_hit_cap(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        from coding_v2.search import HIT_CAP, search_evidence

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            for index in range(30):
                (root / f"note{index:02d}.txt").write_bytes(b"same_token\n")
            errors: list[BaseException] = []

            def once() -> list[str]:
                try:
                    hits = search_evidence(root, "same_token", max_hits=100)
                except BaseException as exc:
                    errors.append(exc)
                    return []
                self.assertLessEqual(len(hits), HIT_CAP)
                self.assertLessEqual(len(hits), 20)
                return sorted(str(hit["path"]) for hit in hits)

            with ThreadPoolExecutor(max_workers=8) as pool:
                sets = list(pool.map(lambda _index: once(), range(8)))
            self.assertEqual(errors, [])
            self.assertTrue(sets[0])
            self.assertEqual(len(sets[0]), len(set(sets[0])))
            for paths in sets[1:]:
                self.assertEqual(paths, sets[0])


if __name__ == "__main__":
    unittest.main()
