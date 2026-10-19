"""Correctness for the hot-path performance changes."""
from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memory.schemas import Chunk
from memory.store import W_COSINE, W_IMPORTANCE, W_LEXICAL, W_RETENTION, MemoryStore
from memory.tokens import clip_tail_to_tokens, clip_to_tokens, estimate_tokens
from parallel_work import call_concurrent


def _reference_search(store: MemoryStore, query, *, top_k=10, min_score=None, source_types=None, query_text=""):
    """Python-loop hybrid score, same weights as MemoryStore.search."""
    import time

    word = __import__("re").compile(r"[a-z0-9]{3,}")

    def tokens(text: str) -> set[str]:
        return set(word.findall((text or "").lower()))

    def norm(vec) -> float:
        return math.sqrt(sum(x * x for x in vec)) if vec else 0.0

    q_norm = norm(query)
    q_words = tokens(query_text) if query_text else set()
    now = time.time()
    st = set(source_types) if source_types is not None else None
    scored = []
    for i, chunk in enumerate(store._chunks):
        if st is not None and chunk.source_type not in st:
            continue
        emb = store._mat[i]
        nb = float(store._norms[i])
        if not q_norm or not nb:
            cosine = 0.0
        else:
            cosine = float(sum(float(a) * float(b) for a, b in zip(query, emb))) / (q_norm * nb)
        lex = (len(q_words & store._lex[i]) / len(q_words)) if q_words else 0.0
        strength = max(1.0, float(store._strength[i]))
        last_used = float(store._last_used[i])
        age_days = max(0.0, (now - last_used) / 86400.0) if last_used else 30.0
        retention = math.exp(-age_days / strength)
        importance = float(store._importance[i])
        score = W_COSINE * cosine + W_LEXICAL * lex + W_RETENTION * retention + W_IMPORTANCE * importance
        if min_score is not None and score < min_score:
            continue
        scored.append((score, i))
    scored.sort(key=lambda row: (-row[0], -row[1]))
    return [(store._chunks[i].chunk_id, round(score, 4)) for score, i in scored[:top_k]]


class VectorStoreTests(unittest.TestCase):
    def test_search_matches_python_reference(self):
        import random

        rng = random.Random(7)
        store = MemoryStore(max_chunks=500)
        dim = 96
        for i in range(180):
            emb = [rng.uniform(-1, 1) for _ in range(dim)]
            kind = "fact" if i % 5 == 0 else "chat"
            store.add(
                Chunk(
                    chunk_id=f"c{i}",
                    content=f"alpha shared token{i % 7} body {i}",
                    source_type=kind,
                    source_id="s",
                    summary="sum",
                    metadata={"ingested_at": 1_700_000_000 + i * 3600},
                ),
                emb,
            )
        query = [rng.uniform(-1, 1) for _ in range(dim)]
        got = store.search(query, top_k=8, query_text="shared token1")
        ref = _reference_search(store, query, top_k=8, query_text="shared token1")
        self.assertEqual([hit.chunk_id for hit in got], [cid for cid, _ in ref])
        for hit, (_, score) in zip(got, ref):
            self.assertAlmostEqual(hit.score, score, delta=0.0002)

        facts = store.search(query, top_k=5, query_text="shared", source_types=["fact"], min_score=0.0)
        ref_facts = _reference_search(
            store, query, top_k=5, query_text="shared", source_types=["fact"], min_score=0.0
        )
        self.assertEqual([hit.chunk_id for hit in facts], [cid for cid, _ in ref_facts])

    def test_upsert_and_evict(self):
        store = MemoryStore(max_chunks=2)
        for i, when in enumerate((10.0, 20.0, 30.0)):
            store.add(
                Chunk(
                    chunk_id=f"id{i}",
                    content=f"row {i}",
                    source_type="chat",
                    source_id="s",
                    metadata={"ingested_at": when},
                ),
                [1.0, 0.0, float(i)],
            )
        store.add(
            Chunk(
                chunk_id="id2",
                content="replaced",
                source_type="note",
                source_id="s",
                metadata={"ingested_at": 40.0},
            ),
            [0.0, 1.0, 0.0],
        )
        self.assertEqual(len(store), 2)
        self.assertTrue(store.has("id2"))
        self.assertFalse(store.has("id0"))
        hits = store.search([0.0, 1.0, 0.0], top_k=2, query_text="replaced")
        self.assertEqual(hits[0].chunk_id, "id2")
        self.assertEqual(hits[0].raw_content, "replaced")

    def test_persist_roundtrip(self):
        store = MemoryStore()
        store.add(
            Chunk(chunk_id="a", content="hello memory", source_type="fact", source_id="s", summary="hi"),
            [0.2, 0.4, 0.6],
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "items.jsonl"
            with patch("memory.store._items_path", return_value=path):
                store.persist()
                loaded = MemoryStore()
                self.assertEqual(loaded.load(), 1)
            self.assertEqual(len(loaded), 1)
            self.assertTrue(loaded.has("a"))
            hits = loaded.search([0.2, 0.4, 0.6], top_k=1, query_text="hello")
            self.assertEqual(hits[0].chunk_id, "a")


class TokenTests(unittest.TestCase):
    def test_ascii_estimate_and_clip(self):
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("abcd"), (4 + 2) // 3)
        self.assertEqual(estimate_tokens("abé"), 2)
        text = "n" * 300
        clipped = clip_to_tokens(text, 10)
        self.assertLessEqual(estimate_tokens(clipped), 10)
        self.assertTrue(clipped.endswith("…"))
        tail = clip_tail_to_tokens(text, 10)
        self.assertLessEqual(estimate_tokens(tail), 10)
        self.assertTrue(tail.startswith("…"))
        self.assertEqual(clip_to_tokens("short", 50), "short")

    def test_clip_matches_binary_search(self):
        text = "The quick brown fox " * 20

        def slow(budget: int) -> str:
            suffix = "…"
            if estimate_tokens(text) <= budget:
                return text
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if estimate_tokens(text[:mid] + suffix) <= budget:
                    lo = mid
                else:
                    hi = mid - 1
            return (text[:lo] + suffix) if lo else suffix

        for budget in (1, 2, 5, 8, 20, 40):
            self.assertEqual(clip_to_tokens(text, budget), slow(budget))


class GrepTests(unittest.TestCase):
    def test_python_scan_skips_non_matching_bytes(self):
        from tools.file_grep import search_python_scan

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "hit.txt").write_text("alpha\nHello World\n", encoding="utf-8")
            (root / "miss.txt").write_text("nothing to see\n", encoding="utf-8")
            (root / "skip.bin").write_bytes(b"\x00\x01Hello")
            matches, _truncated = search_python_scan(root, "hello", max_results=10, ignore_case=True)
            self.assertEqual(len(matches), 1)
            self.assertIn("Hello", matches[0]["snippet"])


class ParallelTests(unittest.TestCase):
    def test_call_concurrent_preserves_order(self):
        self.assertEqual(call_concurrent(lambda: 1, lambda: 2, lambda: 3), (1, 2, 3))


class ChatLogTests(unittest.TestCase):
    def test_compact_save_and_parallel_search(self):
        import memory.chat_log as cl
        from memory.chat_search import search_chats

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cl._CHATS_ROOT = root
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()
            with patch("memory.chat_log.chats_dir", return_value=root):
                for i in range(10):
                    cid = f"chat{i:02d}"
                    cl.append_chat_log("user", f"unique-needle-{i} in the log", chat_id=cid)
                raw = (root / "chat03.json").read_text(encoding="utf-8")
                self.assertNotIn("\n  ", raw)
                self.assertIn("unique-needle-3", raw)
                before = (root / "chat03.json").read_bytes()
                cl.append_chat_log("assistant", "follow-up line", chat_id="chat03")
                after = (root / "chat03.json").read_bytes()
                self.assertTrue(after.startswith(before))
                self.assertTrue(after.strip().endswith(b"follow-up line\"}"))
                titles = {row["id"] for row in cl.list_chats()}
                self.assertEqual(len(titles), 10)
                legacy_id = "legacychat"
                (root / f"{legacy_id}.json").write_text(
                    '{"id":"legacychat","title":"Legacy","messages":[{"role":"user","content":"legacy-body"}]}',
                    encoding="utf-8",
                )
                cl._LIST_CACHE = None
                self.assertEqual(cl.read_chat_log(legacy_id)[0]["content"], "legacy-body")
                found = search_chats("unique-needle-3", limit=5)
                self.assertTrue(found)
                self.assertEqual(found[0]["id"], "chat03")
            cl._CHATS_ROOT = None
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()


if __name__ == "__main__":
    unittest.main()
