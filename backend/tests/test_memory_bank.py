"""Unified memory index, legacy migration, chat checkpoint, and PCA map."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np

from memory.compaction import compact_history
from memory.projection import project_pca
from memory.schemas import Chunk, SearchResult
from memory.store import W_COSINE, W_IMPORTANCE, W_LEXICAL, W_RETENTION, MemoryStore


class ScoreContractTests(unittest.TestCase):
    def test_weights_are_the_documented_mix(self):
        self.assertEqual((W_COSINE, W_LEXICAL, W_RETENTION, W_IMPORTANCE), (0.50, 0.20, 0.15, 0.15))


class ProjectionTests(unittest.TestCase):
    def test_pca_separates_two_clouds_and_is_stable(self):
        rng = np.random.default_rng(0)
        left = rng.normal(size=(30, 8)) + np.array([6.0, 0, 0, 0, 0, 0, 0, 0])
        right = rng.normal(size=(30, 8)) + np.array([-6.0, 0, 0, 0, 0, 0, 0, 0])
        data = np.vstack([left, right])
        coords = project_pca(data)
        again = project_pca(data)
        np.testing.assert_allclose(coords, again)
        gap = abs(float(coords[:30, 0].mean() - coords[30:, 0].mean()))
        self.assertGreater(gap, 0.4)
        self.assertLessEqual(float(np.max(np.abs(coords))), 1.0 + 1e-9)


class MemoryStoreTests(unittest.TestCase):
    def test_new_file_shape_does_not_need_the_legacy_wrapper(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "items.jsonl"
            path.write_text(
                json.dumps(
                    {
                        "id": "ep1",
                        "text": "alpha episodic note",
                        "summary": "alpha",
                        "source_type": "chat",
                        "source_id": "chat9",
                        "metadata": {
                            "kind": "episodic",
                            "strength": 1,
                            "importance": 0.4,
                            "ingested_at": 1_700_000_000,
                            "last_used": 1_700_000_000,
                            "created_at": 1_700_000_000,
                        },
                        "embedding": [1, 0, 0],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with patch("memory.store._items_path", return_value=path):
                store = MemoryStore()
                self.assertEqual(store.load(), 1)
            self.assertNotIn('"chunk"', path.read_text(encoding="utf-8"))
            hits = store.search([1, 0, 0], top_k=2, query_text="alpha episodic")
            self.assertEqual(hits[0].chunk_id, "ep1")
            self.assertEqual(hits[0].raw_content, "alpha episodic note")

    def test_migrates_legacy_vector_store_and_facts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            items = root / "items.jsonl"
            legacy_vec = root / "vector_store.jsonl"
            legacy_facts = root / "facts.json"
            legacy_vec.write_text(
                json.dumps(
                    {
                        "chunk": {
                            "chunk_id": "c1",
                            "content": "episodic alpha",
                            "source_type": "chat",
                            "source_id": "chat1",
                            "summary": "episodic alpha",
                            "metadata": {"ingested_at": 100, "last_used": 100, "created_at": 100},
                        },
                        "embedding": [1, 0, 0],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            legacy_facts.write_text(
                json.dumps(
                    [
                        {
                            "id": "fct_old",
                            "key": "name",
                            "text": "User likes tea",
                            "source": "user",
                            "confidence": 0.9,
                            "uses": 2,
                            "created_at": 100,
                            "last_used": 100,
                        }
                    ]
                ),
                encoding="utf-8",
            )
            with patch("memory.store._items_path", return_value=items), patch(
                "memory.store._legacy_vector_path", return_value=legacy_vec
            ), patch("memory.store._legacy_facts_path", return_value=legacy_facts):
                store = MemoryStore()
                n = store.load()
            self.assertGreaterEqual(n, 2)
            self.assertTrue(items.exists())
            self.assertTrue(legacy_vec.exists())
            self.assertTrue(legacy_facts.exists())
            saved = items.read_text(encoding="utf-8")
            self.assertNotIn('"chunk"', saved)
            self.assertIn("episodic alpha", saved)
            self.assertIn("User likes tea", saved)
            hits = store.search([1, 0, 0], top_k=3, query_text="alpha")
            self.assertTrue(any(hit.chunk_id == "c1" for hit in hits))
            facts = store.list_facts()
            self.assertTrue(any("tea" in fact["text"] for fact in facts))

    def test_fact_without_embedding_is_still_retrievable(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "items.jsonl"
            with patch("memory.store._items_path", return_value=path):
                store = MemoryStore()
                saved = store.add_fact("User prefers dark roast coffee", key="coffee")
            self.assertTrue(saved)
            hits = store.search([], top_k=3, query_text="dark roast coffee", source_types=["fact"])
            self.assertTrue(hits)
            self.assertIn("dark roast", hits[0].raw_content or "")

    def test_reinforce_grows_strength(self):
        with tempfile.TemporaryDirectory() as td:
            with patch("memory.store._items_path", return_value=Path(td) / "items.jsonl"):
                store = MemoryStore()
                store.add(
                    Chunk(chunk_id="c", content="alpha token", source_type="chat", source_id="s"),
                    [1.0, 0.0],
                )
                before = float(store._strength[0])
                store.search([1.0, 0.0], top_k=1, query_text="alpha", reinforce=True)
                self.assertGreater(float(store._strength[0]), before)

    def test_strength_survives_reload(self):
        with tempfile.TemporaryDirectory() as td:
            items = Path(td) / "items.jsonl"
            with patch("memory.store._items_path", return_value=items):
                store = MemoryStore()
                store.add(
                    Chunk(chunk_id="c", content="alpha token", source_type="chat", source_id="s"),
                    [1.0, 0.0],
                )
                store.persist()
                items_before = items.read_bytes()
                store.search([1.0, 0.0], top_k=1, query_text="alpha", reinforce=True)
                live = float(store._strength[0])
                live_uses = int(store._chunks[0].metadata["uses"])
                self.assertGreater(live, 1.0)
                self.assertEqual(items.read_bytes(), items_before)
                side = json.loads(items.with_name("strength.json").read_text(encoding="utf-8"))
                self.assertEqual(side["c"]["strength"], live)
                self.assertEqual(side["c"]["uses"], live_uses)
                reloaded = MemoryStore()
                self.assertEqual(reloaded.load(), 1)
                self.assertEqual(float(reloaded._strength[0]), live)
                self.assertEqual(float(reloaded._chunks[0].metadata["strength"]), live)
                self.assertEqual(int(reloaded._chunks[0].metadata["uses"]), live_uses)
                self.assertEqual(
                    float(reloaded._chunks[0].metadata["last_used"]),
                    float(store._chunks[0].metadata["last_used"]),
                )

    def test_neighbor_link_follows_cosine(self):
        store = MemoryStore()
        store.add(Chunk(chunk_id="c0", content="a", source_type="chat", source_id="s"), [1.0, 0.0, 0.0])
        store.add(Chunk(chunk_id="c1", content="b", source_type="chat", source_id="s"), [0.0, 1.0, 0.0])
        store.add(Chunk(chunk_id="c2", content="c", source_type="chat", source_id="s"), [0.95, 0.05, 0.0])
        links = store._chunks[store._index["c2"]].metadata["links"]
        self.assertIn("c0", links)
        self.assertNotIn("c1", links)

    def test_map_coordinates_match_pca_of_stored_embeddings(self):
        store = MemoryStore()
        store.add(Chunk(chunk_id="a", content="alpha", source_type="chat", source_id="s"), [1.0, 0.0, 0.0])
        store.add(Chunk(chunk_id="b", content="beta", source_type="note", source_id="s"), [0.0, 1.0, 0.0])
        with tempfile.TemporaryDirectory() as td:
            with patch("memory.store._items_path", return_value=Path(td) / "items.jsonl"):
                store.add_fact("plain fact with no vector", key="plain")
        plotted = store.embedding_map()
        self.assertEqual(plotted["method"], "pca")
        self.assertEqual(len(plotted["points"]), 2)
        self.assertEqual(plotted["unprojected"], 1)
        coords = project_pca(np.array(store._mat[:2], dtype=np.float64, copy=True))
        self.assertAlmostEqual(plotted["points"][0]["x"], round(float(coords[0, 0]), 4))
        self.assertAlmostEqual(plotted["points"][0]["y"], round(float(coords[0, 1]), 4))
        self.assertAlmostEqual(plotted["points"][1]["x"], round(float(coords[1, 0]), 4))
        self.assertTrue(all(-1.0 <= point["x"] <= 1.0 and -1.0 <= point["y"] <= 1.0 for point in plotted["points"]))


class ChatCheckpointTests(unittest.TestCase):
    def test_checkpoint_keeps_raw_turns_and_append_stays_a_suffix(self):
        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cl._CHATS_ROOT = root
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()
            with patch("memory.chat_log.chats_dir", return_value=root):
                cid = cl.create_new_chat()
                cl.append_chat_log("user", "hello falcon", cid)
                cl.append_chat_log("assistant", "noted", cid)
                self.assertTrue(cl.set_summary_checkpoint(cid, 1, "User said falcon."))
                msgs = cl.read_chat_log(cid)
                self.assertEqual([m["content"] for m in msgs], ["hello falcon", "noted"])
                self.assertIn("falcon", cl.get_summary_checkpoint(cid)["text"])
                mid = (root / f"{cid}.json").read_bytes()
                cl.append_chat_log("assistant", "follow-up line", cid)
                after = (root / f"{cid}.json").read_bytes()
                self.assertTrue(after.startswith(mid))
                self.assertTrue(after.strip().endswith(b"follow-up line\"}"))
                self.assertEqual(
                    [m["content"] for m in cl.read_chat_log(cid)],
                    ["hello falcon", "noted", "follow-up line"],
                )
            cl._CHATS_ROOT = None
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()

    def test_compact_history_uses_checkpoint_without_dropping_the_tail(self):
        messages = [{"role": "user", "content": f"turn {i}"} for i in range(6)]
        packed, stats = compact_history(
            messages,
            token_budget=5000,
            checkpoint={"through_count": 4, "text": "prefix mentioned falcon"},
        )
        self.assertTrue(stats.get("checkpoint"))
        self.assertIn("falcon", packed[0]["content"])
        self.assertEqual(packed[-1]["content"], "turn 5")
        dialogue = [m for m in packed if m["role"] == "user"]
        self.assertEqual(len(dialogue), 2)

        tail = messages[4:]
        packed_tail, _stats = compact_history(
            tail,
            token_budget=5000,
            checkpoint={"through_count": 4, "text": "kept falcon"},
            prefix_offset=4,
        )
        self.assertIn("falcon", packed_tail[0]["content"])
        self.assertEqual(len([m for m in packed_tail if m["role"] == "user"]), 2)

    def test_placeholder_title_takes_the_first_user_line(self):
        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cl._CHATS_ROOT = root
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_PATHS.clear()
            with patch("memory.chat_log.chats_dir", return_value=root):
                cid = cl.create_new_chat()
                self.assertEqual(cl.get_chat_meta(cid)["title"], "New chat")
                cl.append_chat_log("user", "plan the falcon migration", cid)
                self.assertEqual(cl.get_chat_meta(cid)["title"], "plan the falcon migration")
                mid = (root / f"{cid}.json").read_bytes()
                cl.append_chat_log("assistant", "follow-up line", cid)
                after = (root / f"{cid}.json").read_bytes()
                self.assertTrue(after.startswith(mid))
                self.assertTrue(after.strip().endswith(b"follow-up line\"}"))
            cl._CHATS_ROOT = None
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_PATHS.clear()


class IngestWindowTests(unittest.TestCase):
    def test_tail_grows_in_place_and_keeps_strength(self):
        from memory.ingest import ingest_chat

        with tempfile.TemporaryDirectory() as td:
            with patch("memory.store._items_path", return_value=Path(td) / "items.jsonl"):
                store = MemoryStore()
                store.add(
                    Chunk(
                        chunk_id="cwin:0:1",
                        content="user: falcon one",
                        source_type="chat",
                        source_id="cwin",
                        summary="user: falcon one",
                        metadata={"turn_start": 0, "turn_end": 1, "kind": "episodic"},
                    ),
                    [1.0, 0.0, 0.0],
                )
                store.search([1.0, 0.0, 0.0], top_k=1, query_text="falcon", reinforce=True)
                messages = [
                    {"role": "user", "content": "falcon one", "ts": 1_700_000_000.0},
                    {"role": "assistant", "content": "falcon two", "ts": 1_700_000_050.0},
                ]
                with patch("memory.ingest.read_chat_log", return_value=messages), patch(
                    "memory.ingest.embed_texts", return_value=[[0.2, 0.9, 0.0]]
                ):
                    added = ingest_chat(store, "key", "cwin", persist=False)
                self.assertEqual(added, 1)
                self.assertTrue(store.has("cwin:0"))
                self.assertFalse(store.has("cwin:0:1"))
                rows = store.rows_for_source("chat", "cwin")
                self.assertEqual(len(rows), 1)
                self.assertIn("falcon two", rows[0]["content"])
                self.assertEqual(rows[0]["metadata"]["ts_start"], 1_700_000_000.0)
                self.assertEqual(rows[0]["metadata"]["ts_end"], 1_700_000_050.0)
                self.assertGreater(float(rows[0]["metadata"]["strength"]), 1.0)
                with patch("memory.ingest.read_chat_log", return_value=messages), patch(
                    "memory.ingest.embed_texts", side_effect=AssertionError("unchanged window must not be embedded again")
                ):
                    self.assertEqual(ingest_chat(store, "key", "cwin", persist=False), 0)


class RetrievalTimeTests(unittest.TestCase):
    def _chat(self, store: MemoryStore, chunk_id: str, when: float) -> None:
        store.add(
            Chunk(
                chunk_id=chunk_id,
                content="user: falcon museum visit",
                source_type="chat",
                source_id="c",
                summary="falcon museum",
                metadata={"ts_start": when, "ts_end": when, "kind": "episodic"},
            ),
            [1.0, 0.0],
        )

    def test_explicit_day_and_yesterday_keep_that_span(self):
        from memory.retrieval import format_retrieved_for_prompt, retrieve

        with tempfile.TemporaryDirectory() as td:
            with patch("memory.store._items_path", return_value=Path(td) / "items.jsonl"):
                store = MemoryStore()
                june = datetime(2024, 6, 2, 15, 0).timestamp()
                january = datetime(2024, 1, 2, 15, 0).timestamp()
                self._chat(store, "june", june)
                self._chat(store, "january", january)
                named = retrieve(store, "", "falcon museum on 2024-06-02", top_k=4, min_score=0.0)
                self.assertEqual([hit.chunk_id for hit in named], ["june"])
                shown = format_retrieved_for_prompt(named)
                self.assertIn("2024-06-02", shown)
                missing = retrieve(store, "", "falcon museum on 1999-01-01", top_k=4, min_score=0.0)
                self.assertEqual({hit.chunk_id for hit in missing}, {"june", "january"})
                noon_yesterday = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=1)
                self._chat(store, "yday", noon_yesterday.timestamp())
                self._chat(store, "old", (noon_yesterday - timedelta(days=40)).timestamp())
                recalled = retrieve(store, "", "what did I say yesterday about falcon", top_k=6, min_score=0.0)
                self.assertIn("yday", [hit.chunk_id for hit in recalled])
                self.assertNotIn("old", [hit.chunk_id for hit in recalled])
                casual = retrieve(store, "", "I finished the falcon patch yesterday", top_k=6, min_score=0.0)
                self.assertIn("old", [hit.chunk_id for hit in casual])


class MmrRerankTests(unittest.TestCase):
    def test_near_duplicate_loses_the_second_slot(self):
        store = MemoryStore()
        store.add(Chunk(chunk_id="w1", content="falcon museum", source_type="chat", source_id="s"), [1.0, 0.0, 0.0])
        store.add(Chunk(chunk_id="w2", content="falcon museum copy", source_type="chat", source_id="s"), [0.99, 0.01, 0.0])
        store.add(Chunk(chunk_id="other", content="harbor tide", source_type="chat", source_id="s"), [0.0, 1.0, 0.0])
        hits = [
            SearchResult(chunk_id="w1", score=0.90, raw_content="falcon museum"),
            SearchResult(chunk_id="w2", score=0.88, raw_content="falcon museum copy"),
            SearchResult(chunk_id="other", score=0.72, raw_content="harbor tide"),
        ]
        self.assertEqual([hit.chunk_id for hit in store.rerank_mmr(hits, limit=2, lam=0.7)], ["w1", "other"])
        self.assertEqual([hit.chunk_id for hit in store.rerank_mmr(hits, limit=2, lam=1.0)], ["w1", "w2"])

    def test_retrieve_keeps_a_second_topic_and_does_not_link_the_duplicate_back(self):
        from memory.retrieval import retrieve

        store = MemoryStore()
        store.add(
            Chunk(chunk_id="w1", content="falcon museum visit notes", source_type="chat", source_id="s"),
            [0.95, 0.2, 0.05],
        )
        store.add(
            Chunk(chunk_id="w2", content="falcon museum visit notes again", source_type="chat", source_id="s"),
            [0.93, 0.22, 0.06],
        )
        store.add(
            Chunk(chunk_id="other", content="falcon harbor tide schedule", source_type="chat", source_id="s"),
            [0.62, -0.7, 0.35],
        )
        with patch("memory.retrieval.embed_single", return_value=[1.0, 0.0, 0.0]):
            hits = retrieve(store, "test-key", "falcon", top_k=2, min_score=0.0)
        self.assertEqual([hit.chunk_id for hit in hits], ["w1", "other"])


class WritebackSlotTests(unittest.TestCase):
    def test_name_replaces_and_preferences_stay(self):
        from memory.writeback import write_back_turn

        with tempfile.TemporaryDirectory() as td:
            items = Path(td) / "items.jsonl"
            rev = Path(td) / "rev.jsonl"
            store = MemoryStore()
            with patch("memory.store._items_path", return_value=items), patch(
                "memory.facts._revision_path", return_value=rev
            ), patch("memory.get_memory_store", return_value=store):
                write_back_turn(chat_id="", user_message="my name is Alice")
                write_back_turn(chat_id="", user_message="my name is Bob")
                write_back_turn(chat_id="", user_message="I prefer tea at breakfast")
                write_back_turn(chat_id="", user_message="I prefer dark mode at night")
            texts = [fact["text"] for fact in store.list_facts(limit=10)]
            self.assertTrue(any("Bob" in text for text in texts))
            self.assertFalse(any("Alice" in text for text in texts))
            self.assertTrue(any("tea" in text for text in texts))
            self.assertTrue(any("dark mode" in text for text in texts))
            self.assertEqual(len(texts), 3)


if __name__ == "__main__":
    unittest.main()
