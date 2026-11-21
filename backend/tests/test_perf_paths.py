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


def _reference_search(
    store: MemoryStore,
    query,
    *,
    top_k=10,
    min_score=None,
    source_types=None,
    exclude_source_types=None,
    query_text="",
):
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
    banned = set(exclude_source_types) if exclude_source_types else None
    scored = []
    for i, chunk in enumerate(store._chunks):
        if st is not None and chunk.source_type not in st:
            continue
        if banned and chunk.source_type in banned:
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
        self.assertEqual(str(store._mat.dtype), "float32")
        plain = MemoryStore()
        plain.add(
            Chunk(chunk_id="p1", content="alpha falcon note", source_type="fact", source_id="s"),
            [],
        )
        plain.add(
            Chunk(chunk_id="p2", content="unrelated zebra", source_type="fact", source_id="s"),
            [],
        )
        plain_hits = plain.search([], top_k=5, query_text="falcon")
        self.assertEqual([hit.chunk_id for hit in plain_hits], ["p1"])
        plain.add(
            Chunk(chunk_id="p1", content="beta otter note", source_type="fact", source_id="s"),
            [],
        )
        self.assertEqual(plain.search([], top_k=5, query_text="falcon"), [])
        self.assertEqual([hit.chunk_id for hit in plain.search([], top_k=5, query_text="otter")], ["p1"])
        plain.add(
            Chunk(chunk_id="c1", content="window one", source_type="chat", source_id="chat-a"),
            [],
        )
        plain.add(
            Chunk(chunk_id="c2", content="window two", source_type="chat", source_id="chat-b"),
            [],
        )
        self.assertEqual([row["id"] for row in plain.rows_for_source("chat", "chat-a")], ["c1"])
        self.assertEqual({item["id"] for item in plain.list_facts(limit=10)}, {"p1", "p2"})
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

        excluded = store.search(query, top_k=5, query_text="shared", exclude_source_types=["fact"])
        ref_excluded = _reference_search(store, query, top_k=5, query_text="shared", exclude_source_types=["fact"])
        self.assertEqual([hit.chunk_id for hit in excluded], [cid for cid, _ in ref_excluded])
        self.assertTrue(excluded)
        self.assertTrue(all(hit.source_type != "fact" for hit in excluded))
        self.assertEqual(store.search(query, top_k=5, query_text="shared", source_types=[]), [])

    def test_a_search_hit_does_not_change_stored_links(self):
        store = MemoryStore()
        store.add(
            Chunk(
                chunk_id="c1",
                content="alpha falcon note",
                source_type="chat",
                source_id="s",
                metadata={"links": ["c0"]},
            ),
            [],
        )
        hits = store.search([], top_k=3, query_text="falcon")
        hits[0].metadata["links"].append("CHANGED")
        hits[0].metadata["kind"] = "CHANGED"
        stored = store._plain[store._plain_index["c1"]].metadata
        self.assertEqual(stored["links"], ["c0"])
        self.assertEqual(stored["kind"], "episodic")

    def test_keyed_fact_replaces_without_counting_chat_rows(self):
        store = MemoryStore()
        store.add(
            Chunk(chunk_id="chat1", content="Name is someone else", source_type="chat", source_id="c"),
            [1.0, 0.0],
        )
        with tempfile.TemporaryDirectory() as td:
            with patch("memory.store._items_path", return_value=Path(td) / "items.jsonl"):
                store.add_fact("Name is Ada", key="name")
                store.add_fact("Name is Grace", key="name")
                facts = store.list_facts()
        self.assertEqual(store.fact_count(), 1)
        self.assertEqual([item["text"] for item in facts], ["Name is Grace"])
        self.assertTrue(store.has("chat1"))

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
        notes = store.search([0.0, 1.0, 0.0], top_k=2, query_text="replaced", source_types=["note"])
        self.assertEqual([hit.chunk_id for hit in notes], ["id2"])
        chats = store.search([0.0, 1.0, 0.0], top_k=2, query_text="replaced", source_types=["chat"])
        self.assertFalse(any(hit.chunk_id == "id2" for hit in chats))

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

    def test_persist_writes_one_embedding_at_a_time(self):
        import json as json_mod

        import memory.store as store_mod

        store = MemoryStore()
        store.add(
            Chunk(chunk_id="a", content="alpha note", source_type="chat", source_id="s"),
            [0.1, 0.2, 0.3],
        )
        store.add(
            Chunk(chunk_id="b", content="beta note SECRET-TAIL", source_type="fact", source_id="s"),
            [],
        )
        store.add(
            Chunk(chunk_id="c", content="gamma note", source_type="chat", source_id="s"),
            [0.4, 0.5, 0.6],
        )
        held: list[list] = []
        real_list = store_mod._embedding_list
        real_dumps = json_mod.dumps

        def wrapped_list(row):
            listed = real_list(row)
            held.append(listed)
            return listed

        def wrapped_dumps(obj, **kwargs):
            self.assertLessEqual(len(held), 1)
            text = real_dumps(obj, **kwargs)
            held.clear()
            return text

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "items.jsonl"
            with (
                patch("memory.store._items_path", return_value=path),
                patch("memory.store._embedding_list", wrapped_list),
                patch("memory.store.json.dumps", wrapped_dumps),
            ):
                store.persist()
            lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 3)
            self.assertIn("SECRET-TAIL", lines[2])
            loaded = MemoryStore()
            with patch("memory.store._items_path", return_value=path):
                self.assertEqual(loaded.load(), 3)
        self.assertEqual([chunk.chunk_id for chunk in loaded._chunks], ["a", "c"])
        self.assertEqual(loaded._plain[0].chunk_id, "b")
        self.assertIn("SECRET-TAIL", loaded._plain[0].content)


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


class EmbeddingCacheTests(unittest.TestCase):
    def test_same_text_is_embedded_once(self):
        from memory.embeddings import _EMBED_CACHE, embed_single

        _EMBED_CACHE.clear()
        calls = {"n": 0}

        def fake(_api_key, texts):
            calls["n"] += 1
            return [[1.0, 2.0, 3.0] for _ in texts]

        with patch("memory.embeddings.embed_texts", side_effect=fake):
            first = embed_single("key", "What is the build status?")
            first[0] = 9.0
            second = embed_single("key", "What is the build status?")
            third = embed_single("key", "A different question")
        self.assertEqual(calls["n"], 2)
        self.assertEqual(second, [1.0, 2.0, 3.0])
        self.assertEqual(third, [1.0, 2.0, 3.0])
        self.assertIsNot(first, second)
        _EMBED_CACHE.clear()


class GrepTests(unittest.TestCase):
    def test_python_scan_skips_non_matching_bytes(self):
        from tools.file_grep import search_python_scan

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "hit.txt").write_text("alpha\nHello World\n", encoding="utf-8")
            (root / "miss.txt").write_text("nothing to see\n", encoding="utf-8")
            nested = root / "sub"
            nested.mkdir()
            (nested / "nested.txt").write_text("hello nested\n", encoding="utf-8")
            (root / "skip.bin").write_bytes(b"\x00\x01Hello")
            (root / "late.bin").write_bytes(b"\x00" + b"hello needle " * 2000)
            matches, _truncated = search_python_scan(root, "hello", max_results=10, ignore_case=True)
            self.assertEqual(len(matches), 2)
            snippets = " ".join(hit["snippet"] for hit in matches)
            self.assertIn("Hello", snippets)
            self.assertIn("nested", snippets)
            self.assertTrue(any(str(hit["path"]).endswith("nested.txt") for hit in matches))
            root_s = str(root.resolve()).lower()
            self.assertTrue(
                all(root_s in str(Path(hit["path"]).resolve()).lower() for hit in matches)
            )


class SnapshotTests(unittest.TestCase):
    def test_snapshot_does_not_open_binaries_or_heavy_dirs(self):
        from tools.project_repository import _read_prefix, build_repository_snapshot

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "readme.md").write_text("# Hello\n", encoding="utf-8")
            (root / "pic.png").write_bytes(b"\x89PNG" + b"\x00" * 20)
            heavy = root / "node_modules"
            heavy.mkdir()
            (heavy / "pkg.js").write_text("secret-package\n", encoding="utf-8")
            opened: list[str] = []
            real = _read_prefix

            def wrapped(path, limit):
                opened.append(Path(path).name)
                return real(path, limit)

            with patch("tools.project_repository._read_prefix", side_effect=wrapped):
                text = build_repository_snapshot(str(root))
        self.assertIn("readme.md", text)
        self.assertIn("[binary]", text)
        self.assertNotIn("secret-package", text)
        self.assertNotIn("pkg.js", text)
        self.assertNotIn("pic.png", opened)
        self.assertIn("readme.md", opened)

    def test_grep_does_not_return_ignored_secrets(self):
        from tools.file_grep import grep_files

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "app.py").write_text("NEEDLE in the app\n", encoding="utf-8")
            (root / "credentials.json").write_text('{"token":"NEEDLE-sekret"}\n', encoding="utf-8")
            found = grep_files(root, "NEEDLE", max_results=20)
        names = {Path(str(hit.get("path") or "")).name for hit in found.get("matches") or []}
        blob = " ".join(str(hit.get("snippet") or "") for hit in found.get("matches") or [])
        self.assertIn("app.py", names)
        self.assertNotIn("credentials.json", names)
        self.assertNotIn("NEEDLE-sekret", blob)

    def test_grep_stops_after_the_result_cap(self):
        from tools.file_grep import grep_files

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for i in range(4):
                (root / f"f{i}.py").write_text(f"NEEDLE {i}\nSECRET-TAIL\n", encoding="utf-8")
            found = grep_files(root, "NEEDLE", max_results=1)
        matches = found.get("matches") or []
        self.assertEqual(len(matches), 1)
        self.assertTrue(found.get("truncated"))
        self.assertNotIn("SECRET-TAIL", matches[0].get("snippet") or "")

    def test_lsp_frame_over_the_cap_is_not_read(self):
        from tools.lsp_client import _LSP_FRAME_MAX, _frame_length

        self.assertEqual(_frame_length({"content-length": "128"}), 128)
        self.assertEqual(_frame_length({"content-length": "0"}), 0)
        self.assertLess(_frame_length({"content-length": str(_LSP_FRAME_MAX + 1)}), 0)
        self.assertLess(_frame_length({"content-length": "nope"}), 0)

    def test_snapshot_omits_ignored_secrets(self):
        from tools.project_repository import build_repository_snapshot

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "app.py").write_text("print(1)\n", encoding="utf-8")
            (root / "credentials.json").write_text('{"token":"sekret-value"}\n', encoding="utf-8")
            secret_dir = root / "pkg" / "secrets"
            secret_dir.mkdir(parents=True)
            (secret_dir / "token.txt").write_text("sekret-value\n", encoding="utf-8")
            text = build_repository_snapshot(str(root))
        self.assertIn("app.py", text)
        self.assertNotIn("sekret-value", text)
        self.assertNotIn("credentials.json", text)
        self.assertNotIn("token.txt", text)


class ChatListCacheTests(unittest.TestCase):
    def test_editing_a_peeked_header_does_not_change_the_cache(self):
        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cl._CHATS_ROOT = root
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()
            cl._HEADER_CACHE.clear()
            with patch("memory.chat_log.chats_dir", return_value=root):
                cid = cl.create_new_chat()
                cl.append_chat_log("user", "hello header", cid)
                path = root / f"{cid}.json"
                first = cl._peek_header(path)
                first["title"] = "CHANGED"
                first["messages"].append({"role": "user", "content": "SECRET-TAIL"})
                second = cl._peek_header(path)
                listed = cl.list_chats()
        cl._HEADER_CACHE.clear()
        cl._CHAT_DATA_CACHE.clear()
        cl._LIST_CACHE = None
        self.assertEqual(second.get("title"), "hello header")
        self.assertEqual(second.get("messages"), [])
        self.assertEqual(listed[0]["title"], "hello header")
        self.assertNotIn("SECRET-TAIL", str(listed))

    def test_a_huge_chat_file_is_not_loaded_for_its_title(self):
        import memory.chat_log as cl

        seen = {"n": 0}
        real_open = Path.open

        class _Count:
            def __init__(self, raw):
                self.raw = raw

            def readline(self, limit=-1):
                data = self.raw.readline(limit)
                seen["n"] += len(data)
                return data

            def read(self, n=-1):
                data = self.raw.read(n)
                seen["n"] += len(data)
                return data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.raw.close()
                return False

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.suffix == ".json":
                return _Count(raw)
            return raw

        line = (
            '{"id":"chatbig","title":"KEEP","messages":[{"role":"user","content":"'
            + ("A" * 200)
            + 'SECRET-TAIL"}]}'
        ).encode()
        pretty = (
            '{\n  "title": "KEEP",\n  "messages": [{"content": "'
            + ("A" * 400)
            + 'SECRET-TAIL"}]\n}\n'
        ).encode()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            one = root / "chatbig.json"
            wide = root / "chatwide.json"
            one.write_bytes(line)
            wide.write_bytes(pretty)
            cl._HEADER_CACHE.clear()
            cl._CHAT_DATA_CACHE.clear()
            with patch("memory.chat_log._PEEK_MAX", 48), patch.object(Path, "open", wrapped):
                peeked = cl._peek_header(one)
                one_read = seen["n"]
                seen["n"] = 0
                wide_peek = cl._peek_header(wide)
                wide_read = seen["n"]
        cl._HEADER_CACHE.clear()
        cl._CHAT_DATA_CACHE.clear()
        self.assertEqual(peeked.get("title"), "KEEP")
        self.assertEqual(peeked.get("messages"), [])
        self.assertNotIn("SECRET-TAIL", str(peeked))
        self.assertLessEqual(one_read, 49)
        self.assertEqual(wide_peek.get("title"), "KEEP")
        self.assertNotIn("SECRET-TAIL", str(wide_peek))
        self.assertLess(wide_read, pretty.index(b"SECRET-TAIL"))

    def test_list_rereads_only_the_chat_that_changed(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cl._CHATS_ROOT = root
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()
            cl._HEADER_CACHE.clear()
            for name, title in (("one", "Alpha"), ("two", "Beta"), ("three", "Gamma")):
                lines = [
                    json.dumps({"id": name, "title": title, "messages": []}),
                    json.dumps({"role": "user", "content": f"body {name}"}),
                ]
                (root / f"{name}.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            opens = {"names": []}
            real_open = Path.open

            def wrapped(self, mode="r", *args, **kwargs):
                if self.suffix == ".json" and self.parent == root and "r" in str(mode):
                    opens["names"].append(self.name)
                return real_open(self, mode, *args, **kwargs)

            with (
                patch("memory.chat_log.chats_dir", return_value=root),
                patch.object(Path, "open", wrapped),
            ):
                first = {row["id"]: row["title"] for row in cl.list_chats()}
                stats = {"n": 0}
                real_stat = Path.stat

                def wrapped_stat(self, *args, **kwargs):
                    if self.suffix == ".json" and self.parent == root:
                        stats["n"] += 1
                    return real_stat(self, *args, **kwargs)

                with patch.object(Path, "stat", wrapped_stat):
                    again = cl.list_chats()
                    self.assertEqual(stats["n"], 0)
                    self.assertEqual({row["id"]: row["title"] for row in again}, first)
                    again[0]["title"] = "mutated-by-caller"
                    fresh = cl.list_chats()
                    self.assertEqual(stats["n"], 0)
                self.assertEqual({row["id"]: row["title"] for row in fresh}, first)
                self.assertNotIn("mutated-by-caller", [row["title"] for row in fresh])
                opens["names"].clear()
                target = root / "two.json"
                target.write_text(
                    "\n".join(
                        [
                            json.dumps({"id": "two", "title": "Beta 2", "messages": []}),
                            json.dumps({"role": "user", "content": "body two"}),
                        ]
                    )
                    + "\n",
                    encoding="utf-8",
                )
                # Windows mtime can stay in the same second as the first write;
                # bump so the list cache cannot keep the old header.
                import os
                import time

                now = time.time() + 2
                os.utime(target, (now, now))
                second = {row["id"]: row["title"] for row in cl.list_chats()}
            cl._CHATS_ROOT = None
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()
            cl._HEADER_CACHE.clear()
        self.assertEqual(first["one"], "Alpha")
        self.assertEqual(second["two"], "Beta 2")
        self.assertEqual(second["one"], "Alpha")
        self.assertEqual(opens["names"], ["two.json"])

    def test_listing_does_not_read_the_first_message_body(self):
        import json

        import memory.chat_log as cl

        cl._HEADER_CACHE.clear()
        cl._CHAT_DATA_CACHE.clear()
        cl._LIST_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            body = "Z" * 200_000
            (root / "big.json").write_text(
                json.dumps({"id": "big", "title": "Listed"})
                + "\n"
                + json.dumps({"role": "user", "content": body})
                + "\n",
                encoding="utf-8",
            )
            read_bytes = {"n": 0}
            real_open = Path.open

            def wrapped_open(self, mode="r", *args, **kwargs):
                handle = real_open(self, mode, *args, **kwargs)
                if self.name != "big.json":
                    return handle

                class Counting:
                    def readline(self, *args, **kwargs):
                        data = handle.readline(*args, **kwargs)
                        read_bytes["n"] += len(data or b"")
                        return data

                    def read(self, *args, **kwargs):
                        data = handle.read(*args, **kwargs)
                        read_bytes["n"] += len(data or b"")
                        return data

                    def __enter__(self):
                        return self

                    def __exit__(self, *args):
                        handle.close()
                        return False

                return Counting()

            with (
                patch("memory.chat_log.chats_dir", return_value=root),
                patch.object(Path, "open", wrapped_open),
            ):
                rows = cl.list_chats()
        cl._HEADER_CACHE.clear()
        cl._CHAT_DATA_CACHE.clear()
        cl._LIST_CACHE = None
        self.assertEqual(rows[0]["title"], "Listed")
        self.assertLess(read_bytes["n"], 10_000)


class OverlayReadTests(unittest.TestCase):
    def test_line_window_stops_when_the_slice_is_full(self):
        from tools.overlay_workspace import OverlayWorkspace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "short.txt").write_text("one\ntwo\nthree\nfour\nfive\n", encoding="utf-8")
            (root / "long.txt").write_text("".join(f"line {i}\n" for i in range(1, 4000)) + "TAILMARKER\n", encoding="utf-8")
            ws = OverlayWorkspace(root)
            short = ws.read("short.txt", offset=1, limit=2)
            full = ws.read("short.txt", offset=1, limit=20)
            window = ws.read("long.txt", offset=1, limit=2)
        self.assertEqual(short["content"], "1|one\n2|two")
        self.assertTrue(short["truncated"])
        self.assertEqual(full["line_count"], 5)
        self.assertFalse(full["truncated"])
        self.assertIn("five", full["content"])
        self.assertTrue(window["ok"])
        self.assertTrue(window["truncated"])
        self.assertNotIn("TAILMARKER", window["content"])
        self.assertLess(window["line_count"], 100)

    def test_a_line_window_opens_the_file_once(self):
        from tools.overlay_workspace import OverlayWorkspace

        opens = {"n": 0}
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            if self.name in {"long.txt", "bin.dat"}:
                opens["n"] += 1
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "long.txt").write_text("".join(f"line {i}\n" for i in range(1, 50)), encoding="utf-8")
            (root / "bin.dat").write_bytes(b"hello\x00SECRET-TAIL")
            ws = OverlayWorkspace(root)
            with patch.object(Path, "open", wrapped):
                window = ws.read("long.txt", offset=1, limit=2)
                binary = ws.read("bin.dat", offset=1, limit=2)
        self.assertEqual(opens["n"], 2)
        self.assertTrue(window["ok"])
        self.assertIn("line 1", window["content"])
        self.assertFalse(binary["ok"])
        self.assertIn("Binary", binary["error"])
        self.assertNotIn("SECRET-TAIL", str(binary))

    def test_raw_text_does_not_load_a_large_or_binary_file(self):
        from tools.overlay_workspace import OverlayWorkspace, _SNAPSHOT_MAX

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "big.txt").write_text("KEEP" + ("A" * 80) + "SECRET-TAIL", encoding="utf-8")
            (root / "bin.dat").write_bytes(b"hello\x00SECRET-TAIL")
            (root / "small.txt").write_text("keep this\n", encoding="utf-8")
            reads: list[str] = []
            real_open = Path.open

            def wrapped(self, *args, **kwargs):
                if self.name == "big.txt":
                    reads.append(self.name)
                return real_open(self, *args, **kwargs)

            ws = OverlayWorkspace(root)
            with patch("tools.overlay_workspace._SNAPSHOT_MAX", 40), patch.object(Path, "open", wrapped):
                with self.assertRaises(ValueError) as big:
                    ws.raw_text("big.txt")
                with self.assertRaises(ValueError) as binary:
                    ws.raw_text("bin.dat")
                small = ws.raw_text("small.txt")
                patched = ws.apply_patch("big.txt", "KEEP", "NEXT")
        self.assertEqual(reads, [])
        self.assertIn("read cap", str(big.exception))
        self.assertNotIn("SECRET-TAIL", str(big.exception))
        self.assertIn("Binary", str(binary.exception))
        self.assertNotIn("SECRET-TAIL", str(binary.exception))
        self.assertEqual(small, "keep this\n")
        self.assertFalse(patched["ok"])
        self.assertNotIn("SECRET-TAIL", str(patched))
        self.assertGreater(_SNAPSHOT_MAX, 40)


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

    def test_encryption_flag_is_read_once_until_it_changes(self):
        import os

        import memory.chat_log as cl

        cl._ENCRYPT_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            flag = Path(td) / "chat-encryption.txt"
            flag.write_text("1\n", encoding="utf-8")
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "chat-encryption.txt":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with (
                patch.dict(os.environ, {}, clear=False),
                patch("memory.chat_log._encryption_flag_path", return_value=flag),
                patch.object(Path, "read_text", wrapped),
            ):
                os.environ.pop("PROMETHEUS_ENCRYPT_CHATS", None)
                cl._ENCRYPT_CACHE = None
                self.assertTrue(cl._chats_encrypted())
                after_first = reads["n"]
                self.assertTrue(cl._chats_encrypted())
                after_second = reads["n"]
                flag.write_text("off\n", encoding="utf-8")
                self.assertFalse(cl._chats_encrypted())
        cl._ENCRYPT_CACHE = None
        self.assertEqual(after_first, 1)
        self.assertEqual(after_second, after_first)
        self.assertEqual(reads["n"], 2)

    def test_a_huge_encryption_flag_is_not_read(self):
        import os

        import memory.chat_log as cl

        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "chat-encryption.txt" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        cl._ENCRYPT_CACHE = None
        try:
            with tempfile.TemporaryDirectory() as td:
                flag = Path(td) / "chat-encryption.txt"
                flag.write_text("1\n", encoding="utf-8")
                with (
                    patch.dict(os.environ, {}, clear=False),
                    patch("memory.chat_log._encryption_flag_path", return_value=flag),
                ):
                    os.environ.pop("PROMETHEUS_ENCRYPT_CHATS", None)
                    cl._ENCRYPT_CACHE = None
                    self.assertTrue(cl._chats_encrypted())
                    flag.write_text("KEEP" + ("A" * 80) + "SECRET-TAIL\n", encoding="utf-8")
                    before = flag.read_bytes()
                    cl._ENCRYPT_CACHE = None
                    with (
                        patch("memory.chat_log._ENCRYPT_FLAG_MAX", 8),
                        patch.object(Path, "open", wrapped),
                    ):
                        enabled = cl._chats_encrypted()
                        again = cl._chats_encrypted()
                    after = flag.read_bytes()
            self.assertFalse(enabled)
            self.assertFalse(again)
            self.assertEqual(reads, [])
            self.assertEqual(after, before)
            self.assertNotIn("SECRET-TAIL", str(enabled))
        finally:
            cl._ENCRYPT_CACHE = None

    def test_a_huge_chat_file_is_not_loaded(self):
        import memory.chat_log as cl

        cl._CHAT_DATA_CACHE.clear()
        cl._JSONL_PATHS.clear()
        seen = {"n": 0}
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.name != "chatbig.json":
                return raw
            reads.append(self.name)

            class _Count:
                def read(self, n=-1):
                    data = raw.read(n)
                    seen["n"] += len(data)
                    return data

                def readline(self, limit=-1):
                    data = raw.readline(limit)
                    seen["n"] += len(data)
                    return data

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    raw.close()
                    return False

            return _Count()

        body = (
            '{"id":"chatbig","title":"KEEP","messages":[{"role":"user","content":"'
            + ("A" * 200)
            + 'SECRET-TAIL"}]}'
        ).encode()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                path = root / "chatbig.json"
                path.write_bytes(body)
                before = path.read_bytes()
                with (
                    patch("memory.chat_log.chats_dir", return_value=root),
                    patch("memory.chat_log._CHAT_FILE_MAX", 40),
                    patch("memory.chat_log._PEEK_MAX", 40),
                ):
                    with patch.object(Path, "open", wrapped):
                        messages = cl.read_chat_log("chatbig")
                    opened = list(reads)
                    seen["n"] = 0
                    reads.clear()
                    with patch.object(Path, "open", wrapped):
                        cl.append_chat_log("user", "hello", chat_id="chatbig")
                    after = path.read_bytes()
            self.assertEqual(messages, [])
            self.assertEqual(opened, [])
            self.assertEqual(after, before)
            self.assertLessEqual(seen["n"], 40)
            self.assertNotIn("SECRET-TAIL", str(messages))
        finally:
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_PATHS.clear()

    def test_a_corrupt_chat_file_is_not_replaced(self):
        import memory.chat_log as cl

        cl._CHAT_DATA_CACHE.clear()
        cl._JSONL_PATHS.clear()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                path = root / "chat-keep.json"
                path.write_text(
                    '{"id":"chat-keep","title":"Ada","messages":[{"role":"user","content":"hi"}]} trailing\n',
                    encoding="utf-8",
                )
                before = path.read_bytes()
                with patch("memory.chat_log.chats_dir", return_value=root):
                    cl.append_chat_log("user", "hello", chat_id="chat-keep")
                self.assertEqual(path.read_bytes(), before)
        finally:
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_PATHS.clear()

    def test_recent_messages_stop_before_a_long_line(self):
        import memory.chat_log as cl

        cl._CHAT_DATA_CACHE.clear()
        seen = {"n": 0}
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.name != "chatbig.json":
                return raw

            class _Count:
                def read(self, n=-1):
                    data = raw.read(n)
                    seen["n"] += len(data)
                    return data

                def readline(self, limit=-1):
                    data = raw.readline(limit)
                    seen["n"] += len(data)
                    return data

                def seek(self, *args, **kwargs):
                    return raw.seek(*args, **kwargs)

                def tell(self):
                    return raw.tell()

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    raw.close()
                    return False

            return _Count()

        header = b'{"id":"chatbig","title":"Chat"}\n'
        huge = b'{"role":"user","content":"' + (b"A" * 200) + b"SECRET-TAIL" + (b"A" * 200) + b'"}\n'
        keep = b'{"role":"assistant","content":"KEEP"}\n'
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                path = root / "chatbig.json"
                path.write_bytes(header + huge + keep)
                with (
                    patch("memory.chat_log.chats_dir", return_value=root),
                    patch("memory.chat_log._TAIL_BYTES", 80),
                    patch.object(Path, "open", wrapped),
                ):
                    messages = cl.recent_stored_messages("chatbig", 80)
            self.assertEqual([item.get("content") for item in messages], ["KEEP"])
            self.assertNotIn("SECRET-TAIL", str(messages))
            self.assertLessEqual(seen["n"], 80 + len(header) + 64)
        finally:
            cl._CHAT_DATA_CACHE.clear()

    def test_recent_turns_do_not_copy_the_prefix(self):
        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                for i in range(12):
                    cl.append_chat_log("user", f"turn-{i}-PREFIX" if i == 0 else f"turn-{i}", chat_id="long")
                recent = cl.recent_chat_turns("long", 8)
                full = cl.read_chat_log("long")
        self.assertEqual(len(recent), 8)
        self.assertEqual(recent[0]["content"], "turn-4")
        self.assertEqual(recent[-1]["content"], "turn-11")
        self.assertTrue(all("PREFIX" not in row["content"] for row in recent))
        self.assertEqual(len(full), 12)
        self.assertIn("PREFIX", full[0]["content"])

    def test_cold_recent_turns_leave_the_prefix_on_disk(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": "cold", "title": "Cold"})]
            for i in range(12):
                text = f"turn-{i}-PREFIX" if i == 0 else f"turn-{i}"
                lines.append(json.dumps({"role": "user", "content": text, "ts": i}))
            (root / "cold.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "cold.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                recent = cl.recent_chat_turns("cold", 8)
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        cl._JSONL_SCAN.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertEqual(len(recent), 8)
        self.assertEqual(recent[0]["content"], "turn-4")
        self.assertEqual(recent[-1]["content"], "turn-11")
        self.assertEqual(recent[-1]["ts"], 11)
        self.assertTrue(all("PREFIX" not in row["content"] for row in recent))

    def test_cold_checkpoint_does_not_load_the_messages(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            header = {
                "id": "sum",
                "title": "Sum",
                "summary_checkpoint": {"text": "earlier falcon", "through_count": 2, "updated_at": 9},
            }
            lines = [
                json.dumps(header),
                json.dumps({"role": "user", "content": "SECRET-TAIL" + ("A" * 1000)}),
            ]
            (root / "sum.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "sum.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                got = cl.get_summary_checkpoint("sum")
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertEqual(got["text"], "earlier falcon")
        self.assertEqual(got["through_count"], 2)
        self.assertEqual(got["updated_at"], 9)
        self.assertNotIn("SECRET-TAIL", str(got))

    def test_chat_turn_keeps_a_short_tail_for_retrieval(self):
        import memory.chat_log as cl
        from agents.router import recent_turns_for_chat

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("memory.chat_log.chats_dir", return_value=root),
                patch("config.get_memory_query_recent_turns", return_value=16),
            ):
                for i in range(30):
                    cl.append_chat_log("user", "OLD-PREFIX" if i == 0 else f"turn-{i}", chat_id="long")
                recent = recent_turns_for_chat("long")
        self.assertEqual(len(recent), 16)
        self.assertEqual(recent[0]["content"], "turn-14")
        self.assertEqual(recent[-1]["content"], "turn-29")
        self.assertTrue(all("OLD-PREFIX" not in row["content"] for row in recent))

    def test_summary_checkpoint_skips_a_short_chat_without_copying_bodies(self):
        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                for i in range(10):
                    cl.append_chat_log("user", "x" * 5000, chat_id="short")
                    cl.append_chat_log("assistant", f"reply-{i}-" + ("y" * 5000), chat_id="short")
                empty = cl.dialogue_prefix_for_checkpoint("short")
                latest = cl.last_assistant_text("short", 1)
                second = cl.last_assistant_text("short", 2)
                for i in range(25):
                    cl.append_chat_log("user", "FIRST_TURN" if i == 0 else f"user-{i}", chat_id="long")
                    cl.append_chat_log("assistant", f"assistant-{i}", chat_id="long")
                got = cl.dialogue_prefix_for_checkpoint("long")
                from memory.compaction import dialogue_prefix_summary

                expected = dialogue_prefix_summary(cl.read_chat_log("long"))
        self.assertEqual(empty, (0, ""))
        self.assertTrue(latest["ok"])
        self.assertTrue(latest["text"].startswith("reply-9-"))
        self.assertEqual(latest["total"], 10)
        self.assertTrue(second["text"].startswith("reply-8-"))
        self.assertNotIn("x" * 100, latest["text"])
        self.assertEqual(got, expected)
        self.assertGreater(got[0], 0)
        self.assertIn("FIRST_TURN", got[1])
        self.assertNotIn("assistant-24", got[1])

    def test_cold_assistant_text_counts_without_loading_the_log(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": "copy", "title": "Copy"})]
            for i in range(8):
                lines.append(json.dumps({"role": "user", "content": f"SECRET-TAIL {i}"}))
                lines.append(json.dumps({"role": "assistant", "content": f"reply-{i}"}))
            (root / "copy.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "copy.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                latest = cl.last_assistant_text("copy", 1)
                second = cl.last_assistant_text("copy", 2)
                missing = cl.last_assistant_text("copy", 9)
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertEqual(latest["text"], "reply-7")
        self.assertEqual(latest["total"], 8)
        self.assertEqual(second["text"], "reply-6")
        self.assertEqual(second["total"], 8)
        self.assertFalse(missing["ok"])
        self.assertIn("only 8", missing["error"])
        self.assertNotIn("SECRET-TAIL", str(latest) + str(second))

    def test_cold_context_stats_do_not_keep_the_message_text(self):
        import json

        import memory.chat_log as cl
        from memory.tokens import estimate_tokens

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [
                json.dumps({"id": "stats", "title": "Stats"}),
                json.dumps({"role": "user", "content": "SECRET-TAIL"}),
                json.dumps({"role": "assistant", "content": "hello"}),
            ]
            (root / "stats.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "stats.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                stats = cl.chat_context_stats("stats")
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertEqual(stats["messages"], 2)
        self.assertEqual(stats["tokens"], estimate_tokens("SECRET-TAIL") + estimate_tokens("hello"))
        self.assertEqual(stats["by_role"]["user"], estimate_tokens("SECRET-TAIL"))
        self.assertEqual(stats["by_role"]["assistant"], estimate_tokens("hello"))
        self.assertNotIn("SECRET-TAIL", str(stats))

    def test_cold_checkpoint_prefix_keeps_only_the_older_lines(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": "long", "title": "Long"})]
            for i in range(30):
                lines.append(json.dumps({"role": "user", "content": "FIRST_TURN" if i == 0 else f"user-{i}"}))
                late = f"SECRET-TAIL {i}" if i == 29 else f"assistant-{i}"
                lines.append(json.dumps({"role": "assistant", "content": late}))
            (root / "long.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "long.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                short_lines = [json.dumps({"id": "short", "title": "Short"})]
                for i in range(10):
                    short_lines.append(json.dumps({"role": "user", "content": "x"}))
                    short_lines.append(json.dumps({"role": "assistant", "content": "y"}))
                (root / "short.json").write_text("\n".join(short_lines) + "\n", encoding="utf-8")
                empty = cl.dialogue_prefix_for_checkpoint("short")
                got = cl.dialogue_prefix_for_checkpoint("long")
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertEqual(empty, (0, ""))
        self.assertEqual(got[0], 48)
        self.assertIn("FIRST_TURN", got[1])
        self.assertNotIn("assistant-24", got[1])
        self.assertNotIn("SECRET-TAIL", got[1])
        self.assertIn("8 older lines omitted", got[1])

    def test_cold_compact_keeps_the_excerpt_and_the_tail(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": "compact", "title": "Compact"})]
            for i in range(50):
                text = "FIRST " + ("x" * 300) if i == 0 else (f"SECRET-TAIL {i}" if i == 41 else f"user-{i}")
                lines.append(json.dumps({"role": "user", "content": text}))
            lines.append(json.dumps({"role": "assistant", "content": "tail-end"}))
            (root / "compact.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "compact.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                parts = cl.compact_sections("compact", keep_recent=8)
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        cl._JSONL_SCAN.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertFalse(parts["empty"])
        self.assertEqual(parts["older_count"], 43)
        self.assertEqual(parts["omitted"], 3)
        self.assertEqual(len(parts["older_lines"]), 40)
        self.assertIn("FIRST", parts["older_lines"][0])
        self.assertNotIn("x" * 200, parts["older_lines"][0])
        self.assertEqual(parts["recent_count"], 8)
        self.assertEqual(parts["recent"][-1], ("assistant", "tail-end"))
        self.assertNotIn("SECRET-TAIL", str(parts))

    def test_cold_chat_meta_does_not_load_the_messages(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            header = {
                "id": "meta",
                "title": "Sprint notes",
                "goal_condition": "tests pass",
                "plan": [{"id": "1", "status": "pending", "text": "ship"}],
                "branches": ["child"],
            }
            lines = [
                json.dumps(header),
                json.dumps({"role": "user", "content": "SECRET-TAIL"}),
                json.dumps({"role": "assistant", "content": "done"}),
            ]
            (root / "meta.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "meta.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                meta = cl.get_chat_meta("meta")
                meta["plan"][0]["text"] = "CHANGED"
                meta["branches"].append("other")
                again = cl.get_chat_meta("meta")
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        cl._JSONL_SCAN.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertTrue(meta["ok"])
        self.assertEqual(meta["title"], "Sprint notes")
        self.assertEqual(meta["message_count"], 2)
        self.assertEqual(meta["goal_condition"], "tests pass")
        self.assertEqual(meta["plan"][0]["text"], "CHANGED")
        self.assertEqual(again["plan"][0]["text"], "ship")
        self.assertEqual(again["branches"], ["child"])
        self.assertNotIn("SECRET-TAIL", str(again))

    def test_context_stats_and_phone_transcript_skip_the_old_prefix(self):
        import memory.chat_log as cl
        from tools.product_asks import remote_transcript

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                cl.append_chat_log("user", "OLD-PREFIX " + ("x" * 3000), chat_id="phone")
                cl.append_chat_log("tool", "tool output", chat_id="phone")
                for i in range(14):
                    cl.append_chat_log("user" if i % 2 == 0 else "assistant", f"line-{i}", chat_id="phone")
                stats = cl.chat_context_stats("phone")
                phone = remote_transcript("phone", limit=12)
        self.assertEqual(stats["messages"], 16)
        self.assertGreater(stats["tokens"], 0)
        self.assertEqual(len(phone), 12)
        self.assertEqual(phone[0]["content"], "line-2")
        self.assertEqual(phone[-1]["content"], "line-13")
        self.assertTrue(all("OLD-PREFIX" not in row["content"] for row in phone))
        self.assertTrue(all(row["role"] in {"user", "assistant"} for row in phone))

    def test_cold_dialogue_tail_leaves_the_prefix_on_disk(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": "phone", "title": "Phone"})]
            for i in range(10):
                lines.append(json.dumps({"role": "user", "content": f"SECRET-TAIL {i}"}))
            for i in range(30):
                role = "user" if i % 2 == 0 else "assistant"
                lines.append(json.dumps({"role": role, "content": f"line-{i}"}))
            (root / "phone.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "phone.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                rows = cl.recent_dialogue_turns("phone", 12)
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        cl._JSONL_SCAN.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0]["content"], "line-18")
        self.assertEqual(rows[-1]["content"], "line-29")
        self.assertTrue(all(row["role"] in {"user", "assistant"} for row in rows))
        self.assertNotIn("SECRET-TAIL", str(rows))

    def test_recap_and_compact_leave_out_the_old_prefix(self):
        import memory.chat_log as cl
        from memory.chat_search import extractive_compact, handoff_markdown, recap_markdown

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                cl.append_chat_log("user", "OLD-PREFIX " + ("x" * 3000), chat_id="recap")
                for i in range(28):
                    cl.append_chat_log("user", f"turn-{i}", chat_id="recap")
                cl.append_chat_log(
                    "assistant",
                    "done\n```prometheus-file:src/app.py\n",
                    chat_id="recap",
                )
                recap = recap_markdown("recap")
                compact = extractive_compact("recap", keep_recent=8)
                handoff = handoff_markdown("recap")
        self.assertIn("**turns:** 30", recap)
        self.assertIn("turn-27", recap)
        self.assertIn("done", recap)
        self.assertIn("src/app.py", recap)
        self.assertNotIn("OLD-PREFIX", recap)
        self.assertIn("OLD-PREFIX", compact)
        self.assertLess(compact.index("OLD-PREFIX"), compact.index("## Recent"))
        self.assertNotIn("x" * 400, compact)
        self.assertNotIn("OLD-PREFIX", handoff)

    def test_recap_does_not_keep_the_whole_last_reply(self):
        from memory.chat_log import recap_snapshot
        from memory.chat_search import recap_markdown

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                cl.append_chat_log("user", "U" * 5000 + "SECRET-USER", chat_id="recap2")
                cl.append_chat_log("assistant", "A" * 5000 + "SECRET-BOT", chat_id="recap2")
                snap = recap_snapshot("recap2")
                recap = recap_markdown("recap2")
        self.assertLessEqual(len(snap["last_user"]), 800)
        self.assertLessEqual(len(snap["last_assistant"]), 1200)
        self.assertNotIn("SECRET-USER", snap["last_user"])
        self.assertNotIn("SECRET-BOT", snap["last_assistant"])
        self.assertNotIn("SECRET-BOT", recap)
        self.assertIn("A" * 40, recap)

    def test_cold_recap_counts_without_loading_the_log(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": "recap", "title": "Recap"})]
            lines.append(json.dumps({"role": "user", "content": "OLD SECRET-TAIL " + ("x" * 500)}))
            for i in range(5):
                lines.append(json.dumps({"role": "user", "content": f"turn-{i}"}))
            lines.append(
                json.dumps({"role": "assistant", "content": "done\n```prometheus-file:src/app.py\n"})
            )
            (root / "recap.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "recap.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                snap = cl.recap_snapshot("recap")
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertEqual(snap["total"], 7)
        self.assertEqual(snap["users"], 6)
        self.assertEqual(snap["assistants"], 1)
        self.assertEqual(snap["last_user"], "turn-4")
        self.assertEqual(snap["last_assistant"], "done\n```prometheus-file:src/app.py")
        self.assertEqual(snap["files"], ["src/app.py"])
        self.assertNotIn("SECRET-TAIL", str(snap))

    def test_feedback_window_keeps_the_latest_exchange_only(self):
        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                cl.append_chat_log("user", "HUGE-PREFIX " + ("x" * 9000), chat_id="fb")
                cl.append_chat_log("tool", "old tool", chat_id="fb")
                for i in range(55):
                    cl.append_chat_log("user", f"ask-{i}", chat_id="fb")
                    cl.append_chat_log("assistant", f"answer-{i}", chat_id="fb")
                cl.append_chat_log("tool", "latest tool output", chat_id="fb")
                for i in range(5):
                    cl.append_chat_log("tool", f"tool-{i}", chat_id="fb")
                cl.append_chat_log("user", "this response was not helpful", chat_id="fb")
                window = cl.feedback_window("fb")
        self.assertFalse(window["empty"])
        self.assertEqual(window["last_role"], "user")
        self.assertIn("not helpful", window["last_content"])
        self.assertEqual(window["trigger_user"], "ask-54")
        self.assertEqual(window["bad_assistant"], "answer-54")
        self.assertEqual(len(window["dialogue"]), 50)
        self.assertEqual(window["dialogue"][0]["content"], "ask-30")
        self.assertEqual(window["dialogue"][-1]["content"], "answer-54")
        self.assertTrue(all("HUGE-PREFIX" not in row["content"] for row in window["dialogue"]))
        self.assertEqual(
            [row["content"] for row in window["tools"]],
            ["tool-0", "tool-1", "tool-2", "tool-3", "tool-4"],
        )
        self.assertNotIn("old tool", [row["content"] for row in window["tools"]])

    def test_feedback_window_clips_a_huge_reply(self):
        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                cl.append_chat_log("user", "ask " + ("Q" * 20000) + "SECRET-ASK", chat_id="fb2")
                cl.append_chat_log("assistant", "B" * 20000 + "SECRET-ANSWER", chat_id="fb2")
                cl.append_chat_log("user", "this response isn't right", chat_id="fb2")
                window = cl.feedback_window("fb2")
        self.assertIn("isn't right", window["last_content"])
        self.assertLessEqual(len(window["last_content"]), 400)
        self.assertNotIn("SECRET-ANSWER", window["bad_assistant"])
        self.assertNotIn("SECRET-ASK", window["trigger_user"] or "")
        self.assertLessEqual(len(window["bad_assistant"]), 12000)
        self.assertLessEqual(len(window["trigger_user"]), 12000)

    def test_cold_feedback_window_leaves_the_prefix_on_disk(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": "fb", "title": "Feedback"})]
            for i in range(6):
                lines.append(json.dumps({"role": "user", "content": f"SECRET-TAIL {i}"}))
            for i in range(4):
                lines.append(json.dumps({"role": "user", "content": f"ask-{i}"}))
                lines.append(json.dumps({"role": "assistant", "content": f"answer-{i}"}))
            lines.append(json.dumps({"role": "tool", "content": "extra tool"}))
            lines.append(json.dumps({"role": "tool", "content": "tool-0"}))
            lines.append(json.dumps({"role": "tool", "content": "tool-1"}))
            lines.append(json.dumps({"role": "user", "content": "this response was not helpful"}))
            (root / "fb.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "fb.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                window = cl.feedback_window("fb", transcript_turns=4, tool_tail=2)
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        cl._JSONL_SCAN.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertEqual(window["last_role"], "user")
        self.assertIn("not helpful", window["last_content"])
        self.assertEqual(window["trigger_user"], "ask-3")
        self.assertEqual(window["bad_assistant"], "answer-3")
        self.assertEqual([row["content"] for row in window["dialogue"]], ["ask-2", "answer-2", "ask-3", "answer-3"])
        self.assertEqual([row["content"] for row in window["tools"]], ["tool-0", "tool-1"])
        self.assertNotIn("SECRET-TAIL", str(window))


class ToolCacheTests(unittest.TestCase):
    def test_ttl_cache_expires_and_caps(self):
        import time

        from tools.tool_cache import TtlCache, cache_key

        cache = TtlCache(ttl_sec=10, max_entries=2)
        cache.put("a", 1)
        cache.put("b", 2)
        cache.put("c", 3)
        self.assertIsNone(cache.get("a"))
        self.assertEqual(cache.get("c"), 3)
        cache._data["b"] = (time.monotonic() - 100, 2)
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache_key("  Paris ", "F"), cache_key("paris", "f"))
        self.assertNotEqual(cache_key("paris"), cache_key("london"))
        payload = {"current": {"temperature_2m": 20}, "labels": ["bug"]}
        cache.put("w", payload)
        payload["current"]["temperature_2m"] = 99
        payload["labels"].append("nope")
        first = cache.get("w")
        self.assertEqual(first["current"]["temperature_2m"], 20)
        self.assertEqual(first["labels"], ["bug"])
        first["current"]["temperature_2m"] = 5
        first["labels"].append("x")
        second = cache.get("w")
        self.assertEqual(second["current"]["temperature_2m"], 20)
        self.assertEqual(second["labels"], ["bug"])

    def test_search_web_reuses_a_hit_and_retries_a_failure(self):
        from tools.web_search import _SEARCH_CACHE, search_web

        _SEARCH_CACHE.clear()
        calls = {"n": 0}

        def fetch(query: str, n_results: int):
            calls["n"] += 1
            if calls["n"] == 1:
                return "Web search failed: boom"
            return [{"title": "T", "href": "https://example.com/a", "body": "body"}]

        with patch("tools.web_search._fetch_hits", side_effect=fetch):
            failed = search_web("cache probe")
            self.assertIn("failed", failed)
            first = search_web("  Cache   Probe ")
            second = search_web("cache probe")
        self.assertEqual(calls["n"], 2)
        self.assertEqual(first, second)
        self.assertIn("https://example.com/a", second)
        _SEARCH_CACHE.clear()

    def test_weather_reuses_geocode_and_forecast(self):
        from tools.weather import _FORECAST_CACHE, _GEO_CACHE, weather_lookup

        _GEO_CACHE.clear()
        _FORECAST_CACHE.clear()
        calls = {"n": 0}

        def fake_open(url, timeout=0):
            calls["n"] += 1

            class Resp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self, n=-1):
                    if "geocoding" in url:
                        return b'{"results":[{"latitude":1.25,"longitude":2.5,"name":"Paris"}]}'
                    return (
                        b'{"current":{"temperature_2m":20,"relative_humidity_2m":50,'
                        b'"weather_code":0,"wind_speed_10m":3},"current_units":'
                        b'{"temperature_2m":"C","wind_speed_10m":"km/h"}}'
                    )

            return Resp()

        with patch("tools.weather.urllib.request.urlopen", side_effect=fake_open):
            first = weather_lookup("Paris")
            second = weather_lookup("  paris ")
        self.assertEqual(first["result"], second["result"])
        self.assertIn("Paris", first["result"])
        self.assertEqual(calls["n"], 2)
        _GEO_CACHE.clear()
        _FORECAST_CACHE.clear()

    def test_a_weather_error_body_is_not_cached(self):
        from tools.weather import _FORECAST_CACHE, _fetch_weather_json

        _FORECAST_CACHE.clear()
        calls = {"n": 0}

        def fake_open(url, timeout=0):
            calls["n"] += 1

            class Resp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self, n=-1):
                    return b'{"error":true,"reason":"no data"}'

            return Resp()

        with patch("tools.weather.urllib.request.urlopen", side_effect=fake_open):
            first = _fetch_weather_json(1.0, 2.0)
            second = _fetch_weather_json(1.0, 2.0)
        # Error payloads are not observations: drop them and do not cache.
        self.assertIsNone(first)
        self.assertIsNone(second)
        self.assertEqual(calls["n"], 2)
        _FORECAST_CACHE.clear()

    def test_an_empty_forecast_is_not_cached(self):
        from tools.weather import (
            _FORECAST_CACHE,
            _GEO_CACHE,
            _fetch_weather_json,
            _geocode,
            _reverse_geocode,
        )

        _FORECAST_CACHE.clear()
        _GEO_CACHE.clear()
        for payload in (b"{}", b'{"current":{}}', b'{"current":{"temperature_2m":"   "}}', b'{"title":"   "}'):
            calls = {"n": 0}

            def fake_open(url, timeout=0):
                calls["n"] += 1

                class Resp:
                    def __enter__(self):
                        return self

                    def __exit__(self, *args):
                        return False

                    def read(self, n=-1):
                        return payload

                return Resp()

            with patch("tools.weather.urllib.request.urlopen", side_effect=fake_open):
                first = _fetch_weather_json(1.0, 2.0)
                second = _fetch_weather_json(1.0, 2.0)
            self.assertIsNone(first, payload)
            self.assertIsNone(second, payload)
            self.assertEqual(calls["n"], 2, payload)
            self.assertEqual(len(_FORECAST_CACHE._data), 0, payload)
        calls = {"n": 0}
        geo_bodies = (
            b"{}",
            b"{}",
            b'{"results":[{"latitude":1,"longitude":2,"name":"   "}]}',
        )

        def fake_geo(url, timeout=0):
            calls["n"] += 1

            class Resp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self, n=-1):
                    return geo_bodies[min(calls["n"] - 1, len(geo_bodies) - 1)]

            return Resp()

        with patch("tools.weather.urllib.request.urlopen", side_effect=fake_geo):
            self.assertIsNone(_geocode("Paris"))
            self.assertIsNone(_geocode("Paris"))
            named = _geocode("Paris")
        self.assertEqual(calls["n"], 3)
        self.assertEqual(named, (1.0, 2.0, "Paris"))
        with patch("tools.weather.urllib.request.urlopen", side_effect=AssertionError("cached geocode")):
            self.assertEqual(_geocode("Paris"), (1.0, 2.0, "Paris"))
        rev_calls = {"n": 0}

        def fake_rev(url, timeout=0):
            rev_calls["n"] += 1

            class Resp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self, n=-1):
                    return b"{}" if rev_calls["n"] == 1 else b'{"city":"   ","locality":"  "}'

            return Resp()

        with patch("tools.weather.urllib.request.urlopen", side_effect=fake_rev):
            self.assertIsNone(_reverse_geocode(47.6, -122.3))
            self.assertIsNone(_reverse_geocode(47.6, -122.3))
        self.assertEqual(rev_calls["n"], 2)
        _FORECAST_CACHE.clear()
        _GEO_CACHE.clear()

    def test_a_geocode_error_body_is_not_cached(self):
        from tools.weather import _GEO_CACHE, _geocode

        _GEO_CACHE.clear()
        calls = {"n": 0}

        def fake_open(url, timeout=0):
            calls["n"] += 1

            class Resp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self, n=-1):
                    return b'{"error":true,"reason":"no place","results":[{"latitude":1,"longitude":2,"name":"Nowhere"}]}'

            return Resp()

        with patch("tools.weather.urllib.request.urlopen", side_effect=fake_open):
            self.assertIsNone(_geocode("Nowhere"))
            self.assertIsNone(_geocode("Nowhere"))
        self.assertEqual(calls["n"], 2)
        _GEO_CACHE.clear()

    def test_a_search_error_object_is_not_cached(self):
        from tools.web_search import _SEARCH_CACHE, search_web

        _SEARCH_CACHE.clear()
        calls = {"n": 0}

        def hits(_query, _n):
            calls["n"] += 1
            return [{"error": "rate limited"}]

        with patch("tools.web_search._fetch_hits", side_effect=hits):
            first = search_web("prometheus audit")
            second = search_web("prometheus audit")
        self.assertIn("rate limited", first)
        self.assertEqual(second, first)
        self.assertEqual(calls["n"], 2)
        _SEARCH_CACHE.clear()

    def test_an_empty_search_hit_is_not_cached(self):
        from tools.web_search import _SEARCH_CACHE, search_web

        _SEARCH_CACHE.clear()
        for hits in (
            [{}],
            [{"title": "   ", "href": "  ", "body": "   "}],
            [{"title": "", "url": "", "body": "snippet only"}],
        ):
            calls = {"n": 0}

            def fetch(_query, _n, rows=hits):
                calls["n"] += 1
                return rows

            with patch("tools.web_search._fetch_hits", side_effect=fetch):
                first = search_web("empty hits")
                second = search_web("empty hits")
            self.assertIn("No web results", first, hits)
            self.assertEqual(second, first)
            self.assertEqual(calls["n"], 2, hits)
            self.assertEqual(len(_SEARCH_CACHE._data), 0, hits)
        _SEARCH_CACHE.clear()

    def test_a_github_error_object_is_not_cached(self):
        from tools.github_issues import _ISSUE_CACHE, fetch_issue

        _ISSUE_CACHE.clear()
        calls = {"n": 0}

        class Text:
            def __init__(self, text: str) -> None:
                self.text = text
                self.i = 0

            def read(self, n: int = 8192) -> str:
                if self.i >= len(self.text):
                    return ""
                part = self.text[self.i : self.i + n]
                self.i += len(part)
                return part

            def close(self) -> None:
                return None

        class Proc:
            returncode = 0

            def __init__(self) -> None:
                self.stdout = Text('{"message":"Not Found","status":"404"}')
                self.stderr = Text("")

            def wait(self, timeout=None):
                return 0

            def kill(self) -> None:
                return None

        def popen_hidden(*_args, **_kwargs):
            calls["n"] += 1
            return Proc()

        with (
            patch("tools.github_issues.shutil.which", return_value="gh"),
            patch("tools.win_subprocess.popen_hidden", side_effect=popen_hidden),
        ):
            first = fetch_issue("owner/repo#9")
            second = fetch_issue("owner/repo#9")
        self.assertFalse(first["ok"])
        self.assertFalse(second["ok"])
        self.assertEqual(calls["n"], 2)
        _ISSUE_CACHE.clear()

    def test_an_empty_issue_document_is_not_cached(self):
        from tools.github_issues import _ISSUE_CACHE, fetch_issue

        class Text:
            def __init__(self, text: str) -> None:
                self.text = text
                self.i = 0

            def read(self, n: int = 8192) -> str:
                if self.i >= len(self.text):
                    return ""
                part = self.text[self.i : self.i + n]
                self.i += len(part)
                return part

            def close(self) -> None:
                return None

        class Proc:
            returncode = 0

            def __init__(self, text: str) -> None:
                self.stdout = Text(text)
                self.stderr = Text("")

            def wait(self, timeout=None):
                return 0

            def kill(self) -> None:
                return None

        for payload in ("{}", '{"title":"   ","body":"nope"}', '{"errors":[{"message":"no"}],"title":"Bug"}'):
            calls = {"n": 0}

            def popen_hidden(*_args, **_kwargs):
                calls["n"] += 1
                return Proc(payload)

            _ISSUE_CACHE.clear()
            with (
                patch("tools.github_issues.shutil.which", return_value="gh"),
                patch("tools.win_subprocess.popen_hidden", side_effect=popen_hidden),
            ):
                first = fetch_issue("owner/repo#77")
                second = fetch_issue("owner/repo#77")
            self.assertFalse(first["ok"], payload)
            self.assertFalse(second["ok"], payload)
            self.assertEqual(calls["n"], 2, payload)
            self.assertEqual(len(_ISSUE_CACHE._data), 0, payload)
        _ISSUE_CACHE.clear()

    def test_a_page_error_document_is_not_cached(self):
        from tools.web_research import research

        calls = {"n": 0}
        cache: dict = {}

        def fetch(_url: str) -> str:
            calls["n"] += 1
            return '{"error": true, "message": "nope"}'

        first = research(
            "audit",
            ["https://example.com/a"],
            fetch=fetch,
            cache=cache,
            max_age_sec=3600,
            now=1,
        )
        after = calls["n"]
        second = research(
            "audit",
            ["https://example.com/a"],
            fetch=fetch,
            cache=cache,
            max_age_sec=3600,
            now=2,
        )
        self.assertEqual(first, [])
        self.assertEqual(second, [])
        self.assertEqual(cache, {})
        self.assertGreater(after, 0)
        self.assertEqual(calls["n"], after * 2)

    def test_an_empty_page_is_not_cached(self):
        from tools.web_research import research

        for body in ("{}", "   ", '{"title":"   ","body":"nope"}', '{"title":""}'):
            calls = {"n": 0}
            cache: dict = {}

            def fetch(_url: str, page=body) -> str:
                calls["n"] += 1
                return page

            first = research(
                "audit",
                ["https://example.com/a"],
                fetch=fetch,
                cache=cache,
                max_age_sec=3600,
                now=1,
            )
            after = calls["n"]
            second = research(
                "audit",
                ["https://example.com/a"],
                fetch=fetch,
                cache=cache,
                max_age_sec=3600,
                now=2,
            )
            self.assertEqual(first, [], body)
            self.assertEqual(second, [], body)
            self.assertEqual(cache, {}, body)
            self.assertGreater(after, 0, body)
            self.assertEqual(calls["n"], after * 2, body)

    def test_a_huge_weather_body_is_not_parsed(self):
        from tools.weather import _FORECAST_CACHE, _GEO_CACHE, weather_lookup

        _GEO_CACHE.clear()
        _FORECAST_CACHE.clear()
        seen = {"n": -1}

        def fake_open(url, timeout=0):
            class Resp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self, n=-1):
                    seen["n"] = n
                    return b"A" * 80 + b"SECRET-TAIL"

            return Resp()

        with patch("tools.weather.urllib.request.urlopen", side_effect=fake_open), patch(
            "tools.weather._WEATHER_BODY_MAX", 40
        ):
            result = weather_lookup("Paris")
        self.assertEqual(seen["n"], 41)
        self.assertNotIn("SECRET-TAIL", str(result))
        self.assertIn("Could not find", result["result"])
        _GEO_CACHE.clear()
        _FORECAST_CACHE.clear()

    def test_an_empty_forecast_is_not_cached(self):
        from tools.weather import _FORECAST_CACHE, _GEO_CACHE, weather_lookup

        bodies = (
            b"{}",
            b'{"current":{}}',
            b'{"current":{"temperature_2m":null,"relative_humidity_2m":null,"weather_code":null,"wind_speed_10m":null}}',
            b'{"error":true,"reason":"no data"}',
        )
        for body in bodies:
            _GEO_CACHE.clear()
            _FORECAST_CACHE.clear()
            calls = {"n": 0}

            def fake_open(url, timeout=0, page=body):
                calls["n"] += 1

                class Resp:
                    def __enter__(self):
                        return self

                    def __exit__(self, *args):
                        return False

                    def read(self, n=-1):
                        if "geocoding" in url:
                            return b'{"results":[{"latitude":48.8,"longitude":2.3,"name":"Paris"}]}'
                        return page

                return Resp()

            with patch("tools.weather.urllib.request.urlopen", side_effect=fake_open):
                first = weather_lookup("Paris")
                after = calls["n"]
                second = weather_lookup("Paris")
            self.assertFalse(first["brief"]["ok"], body)
            self.assertIn("unavailable", first["result"])
            self.assertNotIn("clear", first["result"])
            self.assertEqual(second["result"], first["result"])
            self.assertGreater(after, 0)
            self.assertEqual(calls["n"], after + 1, body)
        _GEO_CACHE.clear()
        _FORECAST_CACHE.clear()

    def test_weather_at_uses_device_coordinates(self):
        from tools.weather import _FORECAST_CACHE, _GEO_CACHE, weather_at

        _GEO_CACHE.clear()
        _FORECAST_CACHE.clear()
        calls = {"n": 0}

        def fake_open(url, timeout=0):
            calls["n"] += 1

            class Resp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self, n=-1):
                    if "reverse-geocode" in url:
                        return b'{"city":"Seattle","locality":"Seattle"}'
                    return (
                        b'{"current":{"temperature_2m":54,"relative_humidity_2m":70,'
                        b'"weather_code":2,"wind_speed_10m":5},"current_units":'
                        b'{"temperature_2m":"F","wind_speed_10m":"km/h"}}'
                    )

            return Resp()

        with patch("tools.weather.urllib.request.urlopen", side_effect=fake_open):
            report = weather_at(47.6062, -122.3321, fahrenheit=True)
            again = weather_at(47.6062, -122.3321, fahrenheit=True)
        self.assertTrue(report["brief"]["ok"])
        self.assertEqual(report["brief"]["place"], "Seattle")
        self.assertEqual(report["brief"]["temperature"], 54)
        self.assertEqual(again["result"], report["result"])
        self.assertEqual(calls["n"], 2)
        self.assertFalse(weather_at(120, 0)["brief"]["ok"])
        _GEO_CACHE.clear()
        _FORECAST_CACHE.clear()

    def test_issue_fetch_reuses_success_only(self):
        from tools.github_issues import _ISSUE_CACHE, fetch_issue

        _ISSUE_CACHE.clear()
        calls = {"n": 0}

        class Text:
            def __init__(self, text: str) -> None:
                self.text = text
                self.i = 0

            def read(self, n: int = 8192) -> str:
                if self.i >= len(self.text):
                    return ""
                part = self.text[self.i : self.i + n]
                self.i += len(part)
                return part

            def close(self) -> None:
                return None

        class Proc:
            def __init__(self, code: int) -> None:
                self.returncode = code
                self.stdout = Text(
                    '{"title":"Bug","body":"steps","labels":[],"url":"https://example.com/i","state":"open"}'
                )
                self.stderr = Text("nope" if code else "")

            def wait(self, timeout=None):
                return self.returncode

            def kill(self) -> None:
                return None

        def popen_hidden(*args, **kwargs):
            calls["n"] += 1
            return Proc(0 if calls["n"] > 1 else 1)

        with (
            patch("tools.github_issues.shutil.which", return_value="gh"),
            patch("tools.win_subprocess.popen_hidden", side_effect=popen_hidden),
        ):
            failed = fetch_issue("owner/repo#7")
            ok = fetch_issue("owner/repo#7")
            again = fetch_issue("Owner/Repo#7")
        self.assertFalse(failed["ok"])
        self.assertTrue(ok["ok"])
        self.assertEqual(again["title"], "Bug")
        self.assertEqual(calls["n"], 2)
        _ISSUE_CACHE.clear()

    def test_issue_cache_edit_does_not_stick(self):
        from tools.github_issues import _ISSUE_CACHE, fetch_issue

        _ISSUE_CACHE.clear()
        calls = {"n": 0}

        class Text:
            def __init__(self, text: str) -> None:
                self.text = text
                self.i = 0

            def read(self, n: int = 8192) -> str:
                if self.i >= len(self.text):
                    return ""
                part = self.text[self.i : self.i + n]
                self.i += len(part)
                return part

            def close(self) -> None:
                return None

        class Proc:
            returncode = 0

            def __init__(self) -> None:
                self.stdout = Text(
                    '{"title":"Bug","body":"steps SECRET-TAIL","labels":[{"name":"bug"}],'
                    '"url":"https://example.com/i","state":"open"}'
                )
                self.stderr = Text("")

            def wait(self, timeout=None):
                return 0

            def kill(self) -> None:
                return None

        def popen_hidden(*args, **kwargs):
            calls["n"] += 1
            return Proc()

        with (
            patch("tools.github_issues.shutil.which", return_value="gh"),
            patch("tools.win_subprocess.popen_hidden", side_effect=popen_hidden),
        ):
            first = fetch_issue("owner/repo#8")
            first["body"] = "CHANGED"
            first["labels"].append("nope")
            first["ref"]["number"] = "0"
            second = fetch_issue("owner/repo#8")
        self.assertEqual(calls["n"], 1)
        self.assertIn("SECRET-TAIL", second["body"])
        self.assertEqual(second["labels"], ["bug"])
        self.assertEqual(second["ref"]["number"], "8")
        _ISSUE_CACHE.clear()

    def test_a_huge_issue_body_is_not_kept(self):
        from tools.github_issues import _GH_OUT_MAX, _ISSUE_CACHE, fetch_issue

        _ISSUE_CACHE.clear()

        class Text:
            def __init__(self, text: str) -> None:
                self.text = text
                self.i = 0

            def read(self, n: int = 8192) -> str:
                if self.i >= len(self.text):
                    return ""
                part = self.text[self.i : self.i + n]
                self.i += len(part)
                return part

            def close(self) -> None:
                return None

        class Proc:
            returncode = 0

            def __init__(self) -> None:
                self.stdout = Text('{"title":"Bug","body":"' + ("A" * 200) + 'SECRET-TAIL"}')
                self.stderr = Text("")

            def wait(self, timeout=None):
                return 0

            def kill(self) -> None:
                return None

        with (
            patch("tools.github_issues.shutil.which", return_value="gh"),
            patch("tools.win_subprocess.popen_hidden", return_value=Proc()),
            patch("tools.github_issues._GH_OUT_MAX", 40),
        ):
            result = fetch_issue("owner/repo#11")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "gh returned non-JSON")
        self.assertNotIn("SECRET-TAIL", str(result))
        self.assertEqual(_GH_OUT_MAX, 200_000)
        _ISSUE_CACHE.clear()


class PrefixCacheTests(unittest.TestCase):
    def test_stable_core_facts_ignore_retention_order(self):
        from memory.facts import stable_core_facts

        rows = [
            {"id": "b", "key": "", "text": "plays chess"},
            {"id": "a", "key": "name", "text": "Name is Ada"},
        ]
        store = type("Store", (), {})()
        store._gen = 1
        store._lock = __import__("threading").Lock()
        with (
            patch("memory.facts._store", return_value=store),
            patch("memory.facts.list_facts", return_value=list(rows)),
        ):
            ordered = stable_core_facts(limit=5)
        self.assertEqual([item["text"] for item in ordered], ["Name is Ada", "plays chess"])

    def test_stable_core_facts_skip_the_scan_until_generation_changes(self):
        import threading

        from memory.facts import stable_core_facts

        calls = {"n": 0}

        def listing(limit=40):
            calls["n"] += 1
            return [{"id": "a", "key": "name", "text": "Name is Ada"}]

        store = type("Store", (), {})()
        store._gen = 1
        store._lock = threading.Lock()
        with (
            patch("memory.facts._store", return_value=store),
            patch("memory.facts.list_facts", side_effect=listing),
        ):
            first = stable_core_facts(limit=5)
            second = stable_core_facts(limit=5)
            store._gen = 2
            third = stable_core_facts(limit=5)
            self.assertEqual(calls["n"], 2)
            second[0]["text"] = "mutated"
            self.assertEqual(stable_core_facts(limit=5)[0]["text"], "Name is Ada")
            self.assertEqual(calls["n"], 2)
        self.assertEqual(first[0]["text"], "Name is Ada")
        self.assertEqual(third[0]["text"], "Name is Ada")

    def test_user_turn_does_not_change_the_stable_prefix(self):
        from memory.prompt_assembly import assemble_turn_context

        core = [{"id": "f1", "key": "name", "text": "Name is Ada"}]
        reinforces: list[bool] = []

        def retrieve(query, *, limit=8, reinforce=True):
            reinforces.append(reinforce)
            if "chess" in (query or "").lower():
                return [{"id": "f2", "key": "", "text": "Likes chess"}]
            return []

        with (
            patch("harness.store.route_system", return_value="HARNESS-STABLE"),
            patch("memory.identity.format_identity_for_prompt", return_value="SOUL-STABLE"),
            patch("memory.user_profile_io.format_user_profile_for_prompt", return_value="PROFILE-STABLE"),
            patch("memory.facts.stable_core_facts", return_value=list(core)),
            patch("memory.facts.retrieve_facts", side_effect=retrieve),
            patch("memory.reactions.format_recent_for_prompt", return_value=""),
            patch("tools.skills.skills_for_prompt", return_value=""),
        ):
            weather = assemble_turn_context(user_message="what is the weather")
            chess = assemble_turn_context(user_message="tell me about chess")

        def stable_prefix(system: str) -> str:
            marker = "Name is Ada"
            end = system.index(marker) + len(marker)
            return system[:end]

        self.assertEqual(stable_prefix(weather.system), stable_prefix(chess.system))
        self.assertIn("HARNESS-STABLE", stable_prefix(weather.system))
        self.assertLess(weather.system.index("Name is Ada"), weather.system.index("GUI POLICY"))
        self.assertNotIn("Likes chess", weather.system)
        self.assertIn("Likes chess", chess.system)
        self.assertLess(chess.system.index("GUI POLICY"), chess.system.index("FACTS FOR THIS TURN"))
        self.assertEqual(reinforces, [False, False])

    def test_stable_prefix_clip_is_reused(self):
        from memory.prompt_assembly import _STABLE_CACHE, assemble_turn_context
        import memory.prompt_assembly as assembly

        assembly._STABLE_CACHE = None
        clips = {"n": 0}
        real = assembly.clip_to_tokens

        def counting(text, budget):
            clips["n"] += 1
            return real(text, budget)

        with (
            patch("harness.store.route_system", return_value="HARNESS-STABLE"),
            patch("memory.identity.format_identity_for_prompt", return_value="SOUL-STABLE"),
            patch("memory.user_profile_io.format_user_profile_for_prompt", return_value="PROFILE-STABLE"),
            patch("memory.facts.stable_core_facts", return_value=[{"id": "f1", "key": "name", "text": "Name is Ada"}]),
            patch("memory.facts.retrieve_facts", return_value=[]),
            patch("memory.reactions.format_recent_for_prompt", return_value=""),
            patch("tools.skills.skills_for_prompt", return_value=""),
            patch("tools.product_asks.agent_decisions_block", return_value=""),
            patch("memory.prompt_assembly.clip_to_tokens", side_effect=counting),
        ):
            first = assemble_turn_context(user_message="one")
            after_first = clips["n"]
            second = assemble_turn_context(user_message="two")
        self.assertGreater(after_first, 0)
        self.assertLess(clips["n"] - after_first, after_first)
        self.assertIn("Name is Ada", first.system)
        self.assertIn("Name is Ada", second.system)
        assembly._STABLE_CACHE = None


class CanonicalJsonTests(unittest.TestCase):
    def test_same_observation_is_the_same_bytes(self):
        from agents.swe_loop import _clip
        from canonical_json import canonical_json
        from tools.google_workspace import truncate_for_llm

        left = {"z": 1, "a": {"d": 2, "c": [3, 1]}}
        right = {"a": {"c": [3, 1], "d": 2}, "z": 1}
        text = canonical_json(left)
        self.assertEqual(text, canonical_json(right))
        self.assertEqual(text, '{"a":{"c":[3,1],"d":2},"z":1}')
        self.assertNotIn(" ", text)
        self.assertEqual(_clip(left), _clip(right))
        self.assertTrue(_clip(left).startswith('{"a":'))
        clipped = truncate_for_llm(left, 25)
        self.assertTrue(clipped.startswith('{"a":'))
        self.assertIn("…[truncated]", clipped)
        self.assertNotIn('"z"', clipped)
        huge = "A" * 200_000 + "SECRET-TAIL"
        bounded = truncate_for_llm({"body": huge}, 500)
        self.assertNotIn("SECRET-TAIL", bounded)
        self.assertLess(len(bounded), 500)
        self.assertIn("…[truncated]", bounded)
        mixed = canonical_json({1: "x", "a": "y"})
        self.assertIn("a", mixed)

    def test_catalog_args_do_not_depend_on_key_order(self):
        from agents.swe_tools import catalog_prompt

        text = catalog_prompt()
        self.assertIn('args={"path":"optional subdirectory"}', text)
        self.assertIn('args={"col":"int","line":"int","path":"string"}', text)

    def test_tool_catalog_text_is_built_once(self):
        from agents import swe_tools
        from canonical_json import canonical_json

        swe_tools._CATALOG_TEXT = None
        calls = {"n": 0}

        def wrapped(obj):
            calls["n"] += 1
            return canonical_json(obj)

        with patch("agents.swe_tools.canonical_json", side_effect=wrapped):
            first = swe_tools.catalog_prompt()
            after = calls["n"]
            second = swe_tools.catalog_prompt()
        swe_tools._CATALOG_TEXT = None
        self.assertGreater(after, 0)
        self.assertEqual(calls["n"], after)
        self.assertEqual(first, second)
        self.assertIn("goto_definition", second)


class GoogleReadTests(unittest.TestCase):
    def test_a_gmail_message_stops_at_the_body_cap(self):
        from tools import google_workspace

        seen = {"chunks": 0}

        class Response:
            status_code = 200
            is_success = True

            def iter_bytes(self):
                seen["chunks"] += 1
                yield b"A" * 80
                seen["chunks"] += 1
                yield b"SECRET-TAIL"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def stream(method, url, **kwargs):
            return Response()

        with patch.object(google_workspace, "_BODY_MAX", 40), patch.object(google_workspace.httpx, "stream", stream):
            result = google_workspace.gmail_get_message("token", "msg-1", fmt="raw")
        self.assertEqual(seen["chunks"], 1)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], 200)
        self.assertNotIn("SECRET-TAIL", str(result["body"]))

        class Small(Response):
            def iter_bytes(self):
                yield b'{"snippet":"hello"}'

        def small_stream(method, url, **kwargs):
            return Small()

        with patch.object(google_workspace.httpx, "stream", small_stream):
            parsed = google_workspace.gmail_get_message("token", "msg-2")
        self.assertEqual(parsed["body"]["snippet"], "hello")

    def test_deleting_an_event_does_not_read_a_body(self):
        from tools import google_workspace

        seen = {"chunks": 0}

        class Response:
            status_code = 204
            is_success = True

            def iter_bytes(self):
                seen["chunks"] += 1
                yield b"SECRET-TAIL"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def stream(method, url, **kwargs):
            self.assertEqual(method, "DELETE")
            return Response()

        with patch.object(google_workspace.httpx, "stream", stream):
            result = google_workspace.event_delete("token", "primary", "evt-1")
        self.assertEqual(seen["chunks"], 0)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], 204)
        self.assertEqual(result["body"], {"deleted": True})
        self.assertNotIn("SECRET-TAIL", str(result))


class ExploreCatalogTests(unittest.TestCase):
    def test_explore_prompt_sees_a_plugin_enabled_after_import(self):
        from agents.subagents import explore_system
        from plugins.store import create_plugin, remember_tools, update_plugin

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("config.data_root", return_value=root),
                patch("plugins.store.data_root", return_value=root),
                patch("config.get_workspace_root", return_value=str(root)),
            ):
                (root / "DECISIONS.md").write_text("DECISION_SENTINEL keep the tail\n", encoding="utf-8")
                before = explore_system()
                self.assertIn("goto_definition", before)
                self.assertLess(before.index("goto_definition"), before.index("DECISION_SENTINEL"))
                saved = create_plugin({"name": "Notes", "url": "http://127.0.0.1:9/mcp"})
                self.assertNotIn(saved["id"], explore_system())
                update_plugin(saved["id"], {"enabled": True})
                remember_tools(saved["id"], ["ping"])
                after = explore_system()
        self.assertIn(saved["id"], after)
        self.assertIn("ping", after)
        self.assertIn("goto_definition", after)

    def test_swe_prefix_keeps_decisions_after_the_catalog(self):
        from agents.swe_loop import swe_prompt_prefix
        from tools.product_asks import with_decisions

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "DECISIONS.md").write_text("DECISION_SENTINEL keep the tail\n", encoding="utf-8")
            with patch("config.data_root", return_value=root), patch("config.get_workspace_root", return_value=str(root)):
                text = with_decisions(swe_prompt_prefix())
        self.assertIn("goto_definition", text)
        self.assertLess(text.index("goto_definition"), text.index("DECISION_SENTINEL"))

    def test_supervisor_keeps_decisions_after_the_skill_catalog(self):
        from agents.coding_agent import coding_system
        from agents.supervisor import _supervisor_system

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "DECISIONS.md").write_text("DECISION_SENTINEL keep the tail\n", encoding="utf-8")
            with (
                patch("config.data_root", return_value=root),
                patch("config.get_workspace_root", return_value=str(root)),
                patch("tools.skills.get_workspace_root", return_value=str(root)),
            ):
                supervisor = _supervisor_system()
                coding = coding_system("write a python factorial", str(root))
        self.assertIn("code-task", supervisor)
        self.assertLess(supervisor.index("code-task"), supervisor.index("DECISION_SENTINEL"))
        self.assertIn("python", coding.lower())
        self.assertLess(coding.lower().index("python"), coding.index("DECISION_SENTINEL"))

    def test_desktop_prompt_keeps_screenshot_size_out_of_the_system_text(self):
        from agents.computer_use.vision import desktop_prompt

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "DECISIONS.md").write_text("DECISION_SENTINEL keep the tail\n", encoding="utf-8")
            with patch("config.data_root", return_value=root), patch("config.get_workspace_root", return_value=str(root)):
                small_system, small_user = desktop_prompt("open the browser", 1, None, 800, 600)
                large_system, large_user = desktop_prompt("open the browser", 2, "clicked", 1920, 1080)
        self.assertEqual(small_system, large_system)
        self.assertNotIn("1920", small_system)
        self.assertNotIn("800", small_system)
        self.assertIn("800", small_user)
        self.assertIn("1920", large_user)
        self.assertLess(small_system.index("computer-use"), small_system.index("DECISION_SENTINEL"))

    def test_explore_history_drops_old_tool_output(self):
        from agents.subagents import _trim_explore_history

        history = [{"role": "user", "content": "Explore this repo for:\nfind the parser"}]
        for i in range(5):
            history.append({"role": "assistant", "content": f"call-{i}"})
            history.append({"role": "user", "content": f"OLD-JSON-{i}"})
        trimmed = _trim_explore_history(history, ["src/parser.py"])
        blob = "\n".join(str(item["content"]) for item in trimmed)
        self.assertIn("find the parser", trimmed[0]["content"])
        self.assertIn("src/parser.py", trimmed[0]["content"])
        self.assertNotIn("OLD-JSON-0", blob)
        self.assertIn("OLD-JSON-4", blob)
        self.assertLess(len(trimmed), len(history))
        short = _trim_explore_history(history[:3], [])
        self.assertEqual(len(short), 3)

    def test_plan_keeps_only_the_latest_specialist_replies(self):
        from agents.router import _shared_finding

        snippets: list[str] = []
        for i in range(6):
            snippets.append(
                _shared_finding(f"Subagent · {i}", f"END-{i}-" + ("R" * 9000), frozenset())
            )
            del snippets[:-3]
        self.assertEqual(len(snippets), 3)
        self.assertIn("END-5-", snippets[-1])
        self.assertNotIn("END-0-", "\n".join(snippets))
        self.assertNotIn("R" * 9000, snippets[-1])
        self.assertLess(len(snippets[-1]), 8100)

    def test_google_result_drops_the_raw_body(self):
        from agents.google_workspace_agent import _store_google_result

        results: list[dict] = []
        _store_google_result(
            results,
            "gmail_get",
            {"format": "raw"},
            {"body": "A" * 200_000 + "SECRET-TAIL"},
        )
        body = results[0]["result"]["body"]
        self.assertLess(len(body), 5000)
        self.assertNotIn("SECRET-TAIL", body)
        self.assertEqual(results[0]["op"], "gmail_get")


class HistoryTailTests(unittest.TestCase):
    def test_prompt_history_keeps_the_tail_and_counts_the_prefix(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cl._CHATS_ROOT = root
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()
            lines = [json.dumps({"id": "long", "title": "Long"})]
            for i in range(10):
                lines.append(json.dumps({"role": "user", "content": f"old-{i}"}))
            lines.append(json.dumps({"role": "tool", "content": "tool-prefix"}))
            lines.append(json.dumps({"content": "missing-role"}))
            lines.append(json.dumps({"role": "", "content": "blank-role"}))
            lines.append(json.dumps({"role": "assistant", "content": "keep-me", "ts": 5}))
            lines.append(json.dumps("not-a-dict"))
            (root / "long.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            with patch("memory.chat_log.chats_dir", return_value=root):
                tail, checkpoint, offset = cl.prompt_history("long", 2)
            cl._CHATS_ROOT = None
            cl._LIST_CACHE = None
            cl._CHAT_DATA_CACHE.clear()
        self.assertIsNone(checkpoint)
        self.assertEqual([row["content"] for row in tail], ["blank-role", "keep-me"])
        self.assertEqual(tail[1]["ts"], 5)
        self.assertEqual(offset, 11)
        self.assertNotIn("old-0", " ".join(row["content"] for row in tail))

    def test_cold_prompt_history_leaves_the_middle_on_disk(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lines = [json.dumps({"id": "cold", "title": "Cold", "summary_checkpoint": {"text": "earlier", "through_count": 4}})]
            for i in range(8):
                lines.append(json.dumps({"role": "user", "content": f"old-{i}-SECRET-TAIL"}))
            lines.append(json.dumps({"role": "assistant", "content": "keep-a", "ts": 3}))
            lines.append(json.dumps({"role": "user", "content": "keep-b"}))
            (root / "cold.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            reads = {"n": 0}
            real_read = Path.read_text

            def wrapped(self, *args, **kwargs):
                if self.name == "cold.json":
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            with patch("memory.chat_log.chats_dir", return_value=root), patch.object(Path, "read_text", wrapped):
                tail, checkpoint, offset = cl.prompt_history("cold", 2)
                again, _, again_offset = cl.prompt_history("cold", 2)
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        cl._JSONL_SCAN.clear()
        self.assertEqual(reads["n"], 0)
        self.assertEqual(cached, 0)
        self.assertEqual([row["content"] for row in tail], ["keep-a", "keep-b"])
        self.assertEqual(tail[0]["ts"], 3)
        self.assertEqual(offset, 8)
        self.assertEqual(again_offset, 8)
        self.assertEqual([row["content"] for row in again], ["keep-a", "keep-b"])
        self.assertEqual(checkpoint["text"], "earlier")
        self.assertEqual(checkpoint["through_count"], 4)
        self.assertNotIn("SECRET-TAIL", " ".join(row["content"] for row in tail))

    def test_cold_prompt_history_counts_a_long_line_without_parsing_it(self):
        import json

        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            huge = b'{"role":"user","content":"' + (b"A" * 80_000) + b'SECRET-TAIL"}\n'
            body = (
                b'{"id":"wide","title":"Wide"}\n'
                + b'{"role":"user","content":"old"}\n'
                + huge
                + b'{"role":"assistant","content":"keep-a","ts":3}\n'
                + b'{"role":"user","content":"keep-b"}\n'
            )
            (root / "wide.json").write_bytes(body)
            cl._CHAT_DATA_CACHE.clear()
            cl._JSONL_SCAN.clear()
            parsed = {"n": 0}
            real_loads = json.loads

            def wrapped(text, *args, **kwargs):
                raw = text.decode("utf-8", errors="replace") if isinstance(text, (bytes, bytearray)) else str(text)
                if "SECRET-TAIL" in raw:
                    parsed["n"] += 1
                return real_loads(text, *args, **kwargs)

            with (
                patch("memory.chat_log.chats_dir", return_value=root),
                patch("memory.chat_log.json.loads", wrapped),
            ):
                tail, _checkpoint, offset = cl.prompt_history("wide", 2)
            cached = len(cl._CHAT_DATA_CACHE)
        cl._CHAT_DATA_CACHE.clear()
        cl._JSONL_SCAN.clear()
        self.assertEqual(parsed["n"], 0)
        self.assertEqual(cached, 0)
        self.assertEqual([row["content"] for row in tail], ["keep-a", "keep-b"])
        self.assertEqual(offset, 2)
        self.assertNotIn("SECRET-TAIL", " ".join(row["content"] for row in tail))

    def test_search_reads_the_recent_window_without_a_copied_log(self):
        import memory.chat_log as cl
        from memory.chat_search import search_chats

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                cl.append_chat_log("user", "notes", chat_id="hunt")
                cl.append_chat_log("user", "UNIQUE-OLD at the start", chat_id="hunt")
                for i in range(90):
                    cl.append_chat_log("user", f"filler-{i}", chat_id="hunt")
                cl.append_chat_log("assistant", "UNIQUE-NEW at the end", chat_id="hunt")
                cl._CHAT_DATA_CACHE.clear()
                found_new = search_chats("unique-new", limit=5)
                found_old = search_chats("unique-old", limit=5)
                reads = {"n": 0}
                real_read = Path.read_text

                def wrapped(self, *args, **kwargs):
                    if self.name == "hunt.json":
                        reads["n"] += 1
                    return real_read(self, *args, **kwargs)

                cl._CHAT_DATA_CACHE.clear()
                with patch.object(Path, "read_text", wrapped):
                    again = search_chats("Unique-New", limit=5)
        self.assertEqual([hit["id"] for hit in found_new], ["hunt"])
        self.assertIn("UNIQUE-NEW", found_new[0]["snippet"])
        self.assertEqual(found_old, [])
        self.assertEqual(reads["n"], 0)
        self.assertEqual([hit["id"] for hit in again], ["hunt"])

    def test_dialogue_count_advances_when_a_turn_is_appended(self):
        import memory.chat_log as cl

        cl._DIALOGUE_TOTALS.clear()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                for i in range(30):
                    cl.append_chat_log("user", f"m{i}", chat_id="count")
                _, _, offset = cl.prompt_history("count", 2)
                cl.append_chat_log("tool", "not dialogue", chat_id="count")
                _, _, after_tool = cl.prompt_history("count", 2)
                cl.append_chat_log("assistant", "done", chat_id="count")
                tail, _, after_reply = cl.prompt_history("count", 2)
        cl._DIALOGUE_TOTALS.clear()
        self.assertEqual(offset, 28)
        self.assertEqual(after_tool, 29)
        self.assertEqual(after_reply, 30)
        self.assertEqual([row["content"] for row in tail], ["not dialogue", "done"])

    def test_old_chat_maps_are_dropped_and_the_count_is_rebuilt(self):
        import memory.chat_log as cl

        cl._DIALOGUE_TOTALS.clear()
        cl._JSONL_PATHS.clear()
        for i in range(cl._DIALOGUE_MAX + 5):
            cl._remember_dialogue(f"chat-{i}", (1, 1))
            cl._remember_jsonl(f"chat-{i}")
        self.assertEqual(len(cl._DIALOGUE_TOTALS), cl._DIALOGUE_MAX)
        self.assertEqual(len(cl._JSONL_PATHS), cl._JSONL_MAX)
        self.assertNotIn("chat-0", cl._DIALOGUE_TOTALS)
        self.assertNotIn("chat-0", cl._JSONL_PATHS)
        newest = f"chat-{cl._DIALOGUE_MAX + 4}"
        self.assertIn(newest, cl._DIALOGUE_TOTALS)
        self.assertIn(newest, cl._JSONL_PATHS)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                for i in range(5):
                    cl.append_chat_log("user", f"m{i}", chat_id="recount")
                cl._DIALOGUE_TOTALS.clear()
                _, _, offset = cl.prompt_history("recount", 2)
        self.assertEqual(offset, 3)
        cl._DIALOGUE_TOTALS.clear()
        cl._JSONL_PATHS.clear()

    def test_stored_messages_are_not_the_cached_rows(self):
        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                cl.append_chat_log("user", "keep this", chat_id="safe", files=["note.txt"])
                shown = cl.stored_messages("safe")
                shown[0]["content"] = "changed"
                shown[0]["files"].append("SECRET-TAIL")
                recent = cl.recent_stored_messages("safe", 10)
                recent[0]["content"] = "also changed"
                again = cl.stored_messages("safe")
        self.assertEqual(again[0]["content"], "keep this")
        self.assertEqual(again[0]["files"], ["note.txt"])

    def test_model_history_clips_a_huge_message(self):
        import memory.chat_log as cl

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.chat_log.chats_dir", return_value=root):
                cl.append_chat_log("user", "A" * 20000 + "SECRET-TAIL", chat_id="huge")
                tail, _, _offset = cl.prompt_history("huge", 2)
                recent = cl.recent_chat_turns("huge", 4)
                stored = cl.stored_messages("huge")
                opened = cl.read_chat_log("huge")
        self.assertLessEqual(len(tail[0]["content"]), cl._HISTORY_CHARS)
        self.assertNotIn("SECRET-TAIL", tail[0]["content"])
        self.assertNotIn("SECRET-TAIL", recent[0]["content"])
        self.assertIn("SECRET-TAIL", stored[0]["content"])
        self.assertIn("SECRET-TAIL", opened[0]["content"])
        self.assertEqual(len(opened[0]["content"]), 20000 + len("SECRET-TAIL"))

    def test_tool_text_drops_secrets_before_it_is_kept(self):
        import json

        from canonical_json import canonical_json
        from observability.redact import redact_for_model
        from tools.github_issues import _ISSUE_CACHE, fetch_issue
        from tools.web_search import _SEARCH_CACHE, search_web

        _SEARCH_CACHE.clear()
        secret = "sk-" + ("a" * 20)

        def fetch(query: str, n_results: int):
            return [{"title": "T", "href": "https://example.com/a?token=supersecret", "body": secret}]

        with patch("tools.web_search._fetch_hits", side_effect=fetch):
            text = search_web("secret probe")
            again = search_web("secret probe")
        self.assertEqual(text, again)
        self.assertNotIn("supersecret", text)
        self.assertNotIn(secret, text)
        self.assertIn("token=***", text)
        _SEARCH_CACHE.clear()

        _ISSUE_CACHE.clear()
        stdout_text = json.dumps(
            {
                "title": "Bug",
                "body": f"see {secret}",
                "labels": [],
                "url": "https://example.com/i?api_key=abcdef",
                "state": "open",
            }
        )

        class Text:
            def __init__(self, text: str) -> None:
                self.text = text
                self.i = 0

            def read(self, n: int = 8192) -> str:
                if self.i >= len(self.text):
                    return ""
                part = self.text[self.i : self.i + n]
                self.i += len(part)
                return part

            def close(self) -> None:
                return None

        class Proc:
            returncode = 0

            def __init__(self) -> None:
                self.stdout = Text(stdout_text)
                self.stderr = Text("")

            def wait(self, timeout=None):
                return 0

            def kill(self) -> None:
                return None

        with (
            patch("tools.github_issues.shutil.which", return_value="gh"),
            patch("tools.win_subprocess.popen_hidden", return_value=Proc()),
        ):
            issue = fetch_issue("owner/repo#9")
        self.assertEqual(issue["title"], "Bug")
        self.assertNotIn(secret, issue["body"])
        self.assertNotIn("abcdef", issue["url"])
        self.assertIn("api_key=***", issue["url"])
        _ISSUE_CACHE.clear()

        shell = redact_for_model(canonical_json({"stdout": secret, "returncode": 0}), 8000)
        self.assertNotIn(secret, shell)
        self.assertIn("returncode", shell)

    def test_redact_scans_only_the_kept_window(self):
        from observability.redact import _redact_window, redact_text

        secret = "sk-" + ("b" * 20)
        raw = "api_key=supersecretvalue " + secret + ("C" * 20000) + "SECRET-TAIL"
        window = _redact_window(raw, 200)
        self.assertLess(len(window), 500)
        self.assertNotIn("SECRET-TAIL", window)
        text = redact_text(raw, max_len=200)
        self.assertIn("api_key=***", text)
        self.assertNotIn("supersecretvalue", text)
        self.assertNotIn(secret, text)
        self.assertNotIn("SECRET-TAIL", text)
        self.assertLessEqual(len(text), 200)


class ConfigSnapshotTests(unittest.TestCase):
    def test_repeated_reads_share_the_snapshot(self):
        from config import _invalidate_config_cache, _merged_config, get_folder_grants

        _invalidate_config_cache()
        first = _merged_config()
        second = _merged_config()
        self.assertIs(first, second)
        grants = get_folder_grants()
        if grants:
            grants[0]["path"] = "mutated-by-test"
            self.assertNotEqual(get_folder_grants()[0].get("path"), "mutated-by-test")

    def test_same_second_config_edit_is_visible(self):
        import os

        import config

        config._invalidate_config_cache()
        try:
            with tempfile.TemporaryDirectory() as td:
                path = Path(td) / "prometheus-config.yaml"
                path.write_text("run_mode: ask\n", encoding="utf-8")
                with patch("config._yaml_to_load", return_value=path):
                    first = config._merged_config()
                    self.assertEqual(first.get("run_mode"), "ask")
                    stamp = path.stat().st_mtime_ns
                    path.write_text("run_mode: agent\nextra: 1\n", encoding="utf-8")
                    os.utime(path, ns=(stamp, stamp))
                    second = config._merged_config()
                    self.assertEqual(second.get("run_mode"), "agent")
                    self.assertIsNot(first, second)
                    limits = config.get_spend_limits()
                    again = config.get_spend_limits()
                    self.assertEqual(limits, again)
                    self.assertIsNot(limits, again)
        finally:
            config._invalidate_config_cache()

    def test_data_root_is_created_once_per_directory(self):
        import os

        import config

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        config._DATA_ROOT_RESOLVED = None
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            os.environ["PROMETHEUS_DATA_DIR"] = first_dir
            try:
                first = config.data_root()
                mkdirs = {"n": 0}
                real_mkdir = Path.mkdir

                def wrapped(self, *args, **kwargs):
                    mkdirs["n"] += 1
                    return real_mkdir(self, *args, **kwargs)

                with patch.object(Path, "mkdir", wrapped):
                    second = config.data_root()
                os.environ["PROMETHEUS_DATA_DIR"] = second_dir
                third = config.data_root()
                self.assertEqual(third, Path(second_dir))
                self.assertTrue(third.is_dir())
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous
                config._DATA_ROOT_RESOLVED = None
        self.assertEqual(first, Path(first_dir))
        self.assertEqual(second, Path(first_dir))
        self.assertEqual(mkdirs["n"], 0)


class KeyStoreCacheTests(unittest.TestCase):
    def test_key_file_is_read_once_until_it_changes(self):
        import os

        import config
        from auth import key_store

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        config._DATA_ROOT_RESOLVED = None
        key_store._KEY_CACHE = None
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["PROMETHEUS_DATA_DIR"] = tmp
            try:
                reads = {"n": 0}
                real_open = Path.open

                def wrapped(self, *args, **kwargs):
                    mode = args[0] if args else kwargs.get("mode", "r")
                    if self.name == "llm-keys.json" and "w" not in str(mode) and "a" not in str(mode):
                        reads["n"] += 1
                    return real_open(self, *args, **kwargs)

                with patch.object(Path, "open", wrapped):
                    key_store.set_keys(openai="sk-one")
                    self.assertEqual(key_store.get_key("OPENAI_API_KEY"), "sk-one")
                    after_first = reads["n"]
                    self.assertEqual(key_store.get_key("OPENAI_API_KEY"), "sk-one")
                    self.assertEqual(key_store.get_key("XAI_API_KEY"), "")
                    after_second = reads["n"]
                    key_store.set_keys(openai="sk-two-longer")
                    updated = key_store.get_key("OPENAI_API_KEY")
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous
                config._DATA_ROOT_RESOLVED = None
                key_store._KEY_CACHE = None
        self.assertEqual(after_first, 1)
        self.assertEqual(after_second, after_first)
        self.assertEqual(updated, "sk-two-longer")
        self.assertEqual(reads["n"], 2)

    def test_a_huge_key_file_is_not_loaded(self):
        import os

        import config
        from auth import key_store

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        config._DATA_ROOT_RESOLVED = None
        key_store._KEY_CACHE = None
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "llm-keys.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        saved_key = os.environ.get("OPENAI_API_KEY")
        os.environ["OPENAI_API_KEY"] = ""
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["PROMETHEUS_DATA_DIR"] = tmp
                config._DATA_ROOT_RESOLVED = None
                folder = Path(tmp) / "secrets"
                folder.mkdir()
                path = folder / "llm-keys.json"
                path.write_text('{"OPENAI_API_KEY":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}', encoding="utf-8")
                with patch("auth.key_store._KEY_FILE_MAX", 40), patch.object(Path, "open", wrapped):
                    got = key_store.get_key("OPENAI_API_KEY")
            self.assertEqual(got, "")
            self.assertEqual(reads, [])
            self.assertNotIn("SECRET-TAIL", got)
        finally:
            if previous is None:
                os.environ.pop("PROMETHEUS_DATA_DIR", None)
            else:
                os.environ["PROMETHEUS_DATA_DIR"] = previous
            if saved_key is None:
                os.environ.pop("OPENAI_API_KEY", None)
            else:
                os.environ["OPENAI_API_KEY"] = saved_key
            config._DATA_ROOT_RESOLVED = None
            key_store._KEY_CACHE = None

    def test_set_keys_does_not_replace_an_oversized_file(self):
        import os

        import config
        from auth import key_store

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        config._DATA_ROOT_RESOLVED = None
        key_store._KEY_CACHE = None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["PROMETHEUS_DATA_DIR"] = tmp
                config._DATA_ROOT_RESOLVED = None
                folder = Path(tmp) / "secrets"
                folder.mkdir()
                path = folder / "llm-keys.json"
                path.write_text('{"OPENAI_API_KEY":"KEEP' + ("A" * 80) + 'MARKER"}', encoding="utf-8")
                before = path.read_bytes()
                with patch("auth.key_store._KEY_FILE_MAX", 40):
                    key_store.set_keys(xai="replacement-value")
                self.assertEqual(path.read_bytes(), before)
        finally:
            if previous is None:
                os.environ.pop("PROMETHEUS_DATA_DIR", None)
            else:
                os.environ["PROMETHEUS_DATA_DIR"] = previous
            config._DATA_ROOT_RESOLVED = None
            key_store._KEY_CACHE = None

    def test_set_keys_does_not_replace_a_corrupt_file(self):
        import os

        import config
        from auth import key_store

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        config._DATA_ROOT_RESOLVED = None
        key_store._KEY_CACHE = None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["PROMETHEUS_DATA_DIR"] = tmp
                config._DATA_ROOT_RESOLVED = None
                folder = Path(tmp) / "secrets"
                folder.mkdir()
                path = folder / "llm-keys.json"
                original = b'{"OPENAI_API_KEY":"sk-keep"}TRAILING'
                path.write_bytes(original)
                saved = key_store.set_keys(xai="replacement-value")
                self.assertFalse(saved)
                self.assertEqual(path.read_bytes(), original)
        finally:
            if previous is None:
                os.environ.pop("PROMETHEUS_DATA_DIR", None)
            else:
                os.environ["PROMETHEUS_DATA_DIR"] = previous
            config._DATA_ROOT_RESOLVED = None
            key_store._KEY_CACHE = None


class ProjectRulesCacheTests(unittest.TestCase):
    def test_rules_reread_only_after_a_file_changes_and_skip_decisions(self):
        from tools.project_rules import _RULES_CACHE, load_project_rules

        _RULES_CACHE.clear()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agents = root / "AGENTS.md"
            agents.write_text("Follow the repo rules.\n", encoding="utf-8")
            (root / "DECISIONS.md").write_text("DECISION_SENTINEL do not put this in the stable prefix\n", encoding="utf-8")
            reads = {"n": 0}
            real_open = Path.open

            def wrapped(self, *args, **kwargs):
                mode = args[0] if args else kwargs.get("mode", "r")
                if self.name == "AGENTS.md" and "w" not in str(mode) and "a" not in str(mode):
                    reads["n"] += 1
                return real_open(self, *args, **kwargs)

            with patch.object(Path, "open", wrapped):
                first = load_project_rules(workspace_root=str(root))
                after_first = reads["n"]
                second = load_project_rules(workspace_root=str(root))
                after_second = reads["n"]
                agents.write_text("Follow the repo rules.\nAnd this longer line.\n", encoding="utf-8")
                third = load_project_rules(workspace_root=str(root))
        _RULES_CACHE.clear()
        self.assertIn("Follow the repo rules.", first)
        self.assertNotIn("DECISION_SENTINEL", first)
        self.assertNotIn("DECISIONS.md", first)
        self.assertEqual(after_first, 1)
        self.assertEqual(after_second, after_first)
        self.assertEqual(second, first)
        self.assertIn("longer line", third)
        self.assertEqual(reads["n"], 2)

    def test_a_long_rules_file_stops_before_the_tail(self):
        from tools.project_rules import _RULES_CACHE, load_project_rules

        _RULES_CACHE.clear()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AGENTS.md").write_text("KEEP\n" + ("A" * 2000) + "SECRET-TAIL\n", encoding="utf-8")
            text = load_project_rules(max_chars=400, workspace_root=str(root))
        _RULES_CACHE.clear()
        self.assertIn("KEEP", text)
        self.assertIn("AGENTS.md", text)
        self.assertNotIn("SECRET-TAIL", text)
        self.assertLess(len(text), 500)


class CheckpointListTests(unittest.TestCase):
    def test_checkpoint_poll_does_not_reread_payloads(self):
        import json

        import agents.run_control as rc

        rc._CP_LIST_CACHE = None
        rc._CP_WRITES.clear()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "checkpoints" / "run1"
            folder.mkdir(parents=True)
            older = folder / "cp_old.json"
            newer = folder / "cp_new.json"
            older.write_text(
                json.dumps(
                    {
                        "id": "cp_old",
                        "run_id": "run1",
                        "kind": "overlay_turn",
                        "summary": "old",
                        "created_at": 1,
                        "payload": {"body": "x" * 4000},
                    }
                ),
                encoding="utf-8",
            )
            newer.write_text(
                json.dumps(
                    {
                        "id": "cp_new",
                        "run_id": "run1",
                        "kind": "overlay_turn",
                        "summary": "new",
                        "created_at": 2,
                        "payload": {"body": "y" * 4000},
                    }
                ),
                encoding="utf-8",
            )
            os_utime = __import__("os").utime
            os_utime(older, (1, 1))
            os_utime(newer, (2, 2))
            reads = {"n": 0}
            stats = {"n": 0}
            globs = {"n": 0}
            real_read = Path.read_text
            real_stat = Path.stat
            real_glob = Path.glob

            def wrapped_read(self, *args, **kwargs):
                if self.name.startswith("cp_"):
                    reads["n"] += 1
                return real_read(self, *args, **kwargs)

            def wrapped_stat(self, *args, **kwargs):
                if self.name.startswith("cp_"):
                    stats["n"] += 1
                return real_stat(self, *args, **kwargs)

            def wrapped_glob(self, pattern):
                if pattern == "cp_*.json":
                    globs["n"] += 1
                return real_glob(self, pattern)

            with (
                patch("agents.run_control.chats_dir", return_value=root),
                patch.object(Path, "read_text", wrapped_read),
                patch.object(Path, "stat", wrapped_stat),
                patch.object(Path, "glob", wrapped_glob),
            ):
                first = rc.list_checkpoints()
                second = rc.list_checkpoints()
                self.assertEqual(reads["n"], 2)
                self.assertEqual(stats["n"], 2)
                self.assertEqual(globs["n"], 1)
                second[0]["summary"] = "mutated"
                third = rc.list_checkpoints()
                self.assertEqual(reads["n"], 2)
                self.assertEqual(stats["n"], 2)
                self.assertEqual(globs["n"], 1)
                same_mtime = folder.stat().st_mtime_ns
                (folder / "cp_third.json").write_text(
                    json.dumps(
                        {
                            "id": "cp_third",
                            "run_id": "run1",
                            "kind": "overlay_turn",
                            "summary": "third",
                            "created_at": 3,
                        }
                    ),
                    encoding="utf-8",
                )
                os_utime(folder, ns=(same_mtime, same_mtime))
                hidden = rc.list_checkpoints()
                self.assertEqual(globs["n"], 1)
                rc._CP_WRITES["run1"] = 1
                fourth = rc.list_checkpoints()
                self.assertEqual(globs["n"], 2)
        self.assertEqual([row["id"] for row in first], ["cp_new", "cp_old"])
        self.assertNotIn("payload", first[0])
        self.assertEqual(third[0]["summary"], "new")
        self.assertNotIn("cp_third", [row["id"] for row in hidden])
        self.assertIn("cp_third", [row["id"] for row in fourth])
        rc._CP_LIST_CACHE = None
        rc._CP_WRITES.clear()

    def test_a_large_checkpoint_payload_is_not_listed(self):
        import json

        from agents import run_control as rc

        rc._CP_LIST_CACHE = None
        rc._CP_WRITES.clear()
        seen = {"n": 0}
        real_open = Path.open

        class _Cap:
            def __init__(self, raw):
                self.raw = raw

            def read(self, n=-1):
                data = self.raw.read(n)
                seen["n"] = max(seen["n"], len(data))
                return data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.raw.close()
                return False

        def wrapped(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.name.startswith("cp_"):
                return _Cap(raw)
            return raw

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "checkpoints" / "run1"
            folder.mkdir(parents=True)
            (folder / "cp_big.json").write_text(
                json.dumps(
                    {
                        "id": "cp_big",
                        "run_id": "run1",
                        "kind": "workspace_write",
                        "summary": "KEEP",
                        "created_at": 1,
                        "payload": {"before": "SECRET-TAIL" + ("A" * 20_000)},
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            with (
                patch("agents.run_control.chats_dir", return_value=root),
                patch("agents.run_control._CP_HEAD", 400),
                patch.object(Path, "open", wrapped),
            ):
                rows = rc.list_checkpoints()
        rc._CP_LIST_CACHE = None
        self.assertEqual(rows[0]["summary"], "KEEP")
        self.assertEqual(rows[0]["id"], "cp_big")
        self.assertNotIn("payload", rows[0])
        self.assertNotIn("SECRET-TAIL", str(rows))
        self.assertLessEqual(seen["n"], 400)


class AgentStateCacheTests(unittest.TestCase):
    def test_missing_state_is_remembered_without_a_directory(self):
        import agents.agent_state as st

        st._STATE_MEM.clear()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reads = {"n": 0}
            real_open = Path.open

            def wrapped(self, *args, **kwargs):
                mode = args[0] if args else kwargs.get("mode", "r")
                if self.parent.name == "agent-state" and "w" not in str(mode) and "a" not in str(mode):
                    reads["n"] += 1
                return real_open(self, *args, **kwargs)

            with (
                patch("agents.agent_state.chats_dir", return_value=root),
                patch.object(Path, "open", wrapped),
            ):
                first = st.load_state("chat-a")
                second = st.load_state("chat-a")
                self.assertFalse((root / "agent-state").exists())
                self.assertEqual(reads["n"], 0)
                self.assertEqual(first["chat_id"], "chat-a")
                self.assertEqual(second["status"], "idle")
                st.save_state({"chat_id": "chat-b", "goal": "keep"})
                st._STATE_MEM.clear()
                loaded = st.load_state("chat-b")
                again = st.load_state("chat-b")
            self.assertTrue((root / "agent-state").is_dir())
            self.assertEqual(reads["n"], 1)
            self.assertEqual(loaded["goal"], "keep")
            self.assertEqual(again["goal"], "keep")
            again["goal"] = "mutated"
            again["plan"] = [{"goal": "nope"}]
            third = st.load_state("chat-b")
            self.assertEqual(third["goal"], "keep")
            self.assertEqual(third["plan"], [])
        st._STATE_MEM.clear()

    def test_editing_a_plan_step_does_not_change_the_cache(self):
        import agents.agent_state as st

        st._STATE_MEM.clear()
        with tempfile.TemporaryDirectory() as td:
            with patch("agents.agent_state.chats_dir", return_value=Path(td)):
                st.save_state({"chat_id": "chat-c", "plan": [{"goal": "keep", "depends_on": [1]}]})
                loaded = st.load_state("chat-c")
                loaded["plan"][0]["goal"] = "changed"
                loaded["plan"][0]["depends_on"].append(9)
                fresh = st.load_state("chat-c")
        self.assertEqual(fresh["plan"][0]["goal"], "keep")
        self.assertEqual(fresh["plan"][0]["depends_on"], [1])
        st._STATE_MEM.clear()

    def test_a_huge_agent_state_is_not_loaded(self):
        import agents.agent_state as st

        st._STATE_MEM.clear()
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name.endswith(".json") and self.parent.name == "agent-state" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "agent-state"
            folder.mkdir()
            path = folder / "chat-big.json"
            path.write_text(
                '{"chat_id":"chat-big","goal":"KEEP' + ("A" * 80) + 'SECRET-TAIL","plan":[]}',
                encoding="utf-8",
            )
            before = path.read_bytes()
            with (
                patch("agents.agent_state.chats_dir", return_value=root),
                patch("agents.agent_state._STATE_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                loaded = st.load_state("chat-big")
                st.save_state({"chat_id": "chat-big", "goal": "replaced"})
            self.assertEqual(loaded.get("goal"), "")
            self.assertEqual(reads, [])
            self.assertEqual(path.read_bytes(), before)
            self.assertNotIn("SECRET-TAIL", str(loaded))
        st._STATE_MEM.clear()

    def test_a_corrupt_agent_state_is_not_replaced(self):
        import agents.agent_state as st

        st._STATE_MEM.clear()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "agent-state"
            folder.mkdir()
            path = folder / "chat-keep.json"
            original = b'{"chat_id":"chat-keep","goal":"keep me"}TRAILING'
            path.write_bytes(original)
            with patch("agents.agent_state.chats_dir", return_value=root):
                loaded = st.load_state("chat-keep")
                st.save_state({"chat_id": "chat-keep", "goal": "replaced"})
            self.assertEqual(loaded.get("goal"), "")
            self.assertEqual(path.read_bytes(), original)
        st._STATE_MEM.clear()


class ObservabilityDirTests(unittest.TestCase):
    def test_observability_dirs_are_created_once_per_data_root(self):
        import observability.config as obs

        obs._DIRS_READY = None
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            with patch("config.data_root", return_value=Path(first_dir)):
                obs.ensure_dirs()
                mkdirs = {"n": 0}
                real_mkdir = Path.mkdir

                def wrapped(self, *args, **kwargs):
                    mkdirs["n"] += 1
                    return real_mkdir(self, *args, **kwargs)

                with patch.object(Path, "mkdir", wrapped):
                    obs.ensure_dirs()
                    obs.ensure_dirs()
                self.assertEqual(mkdirs["n"], 0)
                self.assertTrue((Path(first_dir) / "prometheus-observability" / "traces").is_dir())
            with patch("config.data_root", return_value=Path(second_dir)):
                obs.ensure_dirs()
                self.assertTrue((Path(second_dir) / "prometheus-observability" / "logs").is_dir())
        obs._DIRS_READY = None

    def test_harness_folders_are_created_once_per_data_root(self):
        from harness.store import ensure_shared
        import harness.store as harness_store

        harness_store._SHARED_READY = None
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            with patch("config.data_root", return_value=Path(first_dir)):
                ensure_shared()
                mkdirs = {"n": 0}
                real_mkdir = Path.mkdir

                def wrapped(self, *args, **kwargs):
                    mkdirs["n"] += 1
                    return real_mkdir(self, *args, **kwargs)

                with patch.object(Path, "mkdir", wrapped):
                    ensure_shared()
                self.assertEqual(mkdirs["n"], 0)
                self.assertTrue((Path(first_dir) / "harness" / "system").is_dir())
                self.assertTrue((Path(first_dir) / "harness" / "guardrails.md").is_file())
            with patch("config.data_root", return_value=Path(second_dir)):
                ensure_shared()
                self.assertTrue((Path(second_dir) / "harness" / "hooks").is_dir())
        harness_store._SHARED_READY = None


class ReactionPathTests(unittest.TestCase):
    def test_rating_lookup_does_not_create_the_observability_dir(self):
        from memory import reactions

        reactions._CACHE = None
        reactions._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch("memory.reactions.data_root", return_value=root):
                self.assertEqual(reactions.format_recent_for_prompt(), "")
                self.assertFalse((root / "prometheus-observability").exists())
                saved = reactions.add_reaction("c1", "up", excerpt="nice answer")
                text = reactions.format_recent_for_prompt()
                self.assertTrue(saved["ok"])
                self.assertIn("helpful", text)
                self.assertIn("nice answer", text)
                self.assertTrue((root / "prometheus-observability" / "reactions.jsonl").is_file())
        reactions._CACHE = None
        reactions._CACHE_STAMP = None

    def test_rating_lookup_keeps_the_newest_lines(self):
        import json

        from memory import reactions

        reactions._CACHE = None
        reactions._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "prometheus-observability" / "reactions.jsonl"
            path.parent.mkdir(parents=True)
            lines = [
                json.dumps({"chat_id": "c1", "vote": "up", "excerpt": f"old-{i}"})
                for i in range(reactions._CACHE_MAX + 20)
            ]
            lines[0] = json.dumps({"chat_id": "c1", "vote": "down", "excerpt": "OLD-PREFIX"})
            lines[-1] = json.dumps({"chat_id": "c1", "vote": "up", "excerpt": "LATEST-MARK"})
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            with patch("memory.reactions.data_root", return_value=root):
                text = reactions.format_recent_for_prompt()
                votes = reactions.votes_for_chat("c1")
                again = reactions.format_recent_for_prompt()
        self.assertIn("LATEST-MARK", text)
        self.assertNotIn("OLD-PREFIX", text)
        self.assertEqual(text, again)
        self.assertEqual(votes.get("LATEST-MARK"), "up")
        self.assertNotIn("OLD-PREFIX", votes)
        reactions._CACHE = None
        reactions._CACHE_STAMP = None


class GoogleStatusCacheTests(unittest.TestCase):
    def test_google_status_does_not_reread_or_rewrite_the_token_file(self):
        import os

        from auth import google_oauth as go

        go._STORE_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "store.json"
            with patch.dict(os.environ, {"GOOGLE_OAUTH_STORE_PATH": str(path)}):
                now = go._now()
                data = go._empty_store()
                data["sessions"]["s1"] = {"sub": "sub1", "created_at": now, "last_used": now}
                data["users"]["sub1"] = {
                    "sub": "sub1",
                    "email": "ada@example.com",
                    "name": "Ada",
                    "tokens": {"access_token": "tok"},
                }
                go._save_store(data)
                go._STORE_CACHE = None
                reads = {"n": 0}
                writes = {"n": 0}
                real_open = Path.open
                real_write = Path.write_text

                def counting_read(self, *args, **kwargs):
                    mode = args[0] if args else kwargs.get("mode", "r")
                    if self.name == "store.json" and "w" not in str(mode) and "a" not in str(mode):
                        reads["n"] += 1
                    return real_open(self, *args, **kwargs)

                def counting_write(self, *args, **kwargs):
                    if self.name == "store.json" or self.name.endswith(".tmp"):
                        writes["n"] += 1
                    return real_write(self, *args, **kwargs)

                with patch.object(Path, "open", counting_read), patch.object(Path, "write_text", counting_write):
                    first = go.google_status_by_session("s1")
                    first["user"]["name"] = "changed"
                    after_reads = reads["n"]
                    after_writes = writes["n"]
                    second = go.google_status_by_session("s1")
        go._STORE_CACHE = None
        self.assertTrue(first["connected"])
        self.assertEqual(after_reads, 1)
        self.assertEqual(after_writes, 0)
        self.assertEqual(reads["n"], after_reads)
        self.assertEqual(writes["n"], after_writes)
        self.assertEqual(second["user"]["name"], "Ada")
        self.assertEqual(second["user"]["email"], "ada@example.com")

    def test_a_huge_oauth_store_is_not_loaded(self):
        import os

        from auth import google_oauth as go

        go._STORE_CACHE = None
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "store.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "store.json"
            path.write_text('{"users":{"sub":{"email":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}}}', encoding="utf-8")
            before = path.read_bytes()
            with (
                patch.dict(os.environ, {"GOOGLE_OAUTH_STORE_PATH": str(path)}),
                patch("auth.google_oauth._OAUTH_FILE_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                status = go.google_status_by_session("s1")
            self.assertFalse(status.get("connected"))
            self.assertEqual(reads, [])
            self.assertEqual(path.read_bytes(), before)
            self.assertNotIn("SECRET-TAIL", str(status))
        go._STORE_CACHE = None

    def test_a_corrupt_oauth_store_is_not_replaced(self):
        import os

        from auth import google_oauth as go

        go._STORE_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "store.json"
            original = b'{"sessions":{"s1":{"sub":"keep"}}}TRAILING'
            path.write_bytes(original)
            with patch.dict(os.environ, {"GOOGLE_OAUTH_STORE_PATH": str(path)}):
                saved = go._save_store(go._empty_store())
            self.assertFalse(saved)
            self.assertEqual(path.read_bytes(), original)
        go._STORE_CACHE = None


class TreeStampTests(unittest.TestCase):
    def test_tree_stamp_skips_heavy_dirs_and_stays_stable(self):
        from tools.workspace_io import tree_stamp

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.txt").write_text("1", encoding="utf-8")
            nested = root / "src"
            nested.mkdir()
            (nested / "b.txt").write_text("2", encoding="utf-8")
            skipped = root / "node_modules"
            skipped.mkdir()
            (skipped / "pkg.js").write_text("x", encoding="utf-8")
            with patch("tools.workspace_io._root", return_value=root):
                first = tree_stamp()
                second = tree_stamp()
                self.assertEqual(first["stamp"], second["stamp"])
                self.assertEqual(first["count"], 3)
                # Length must change: Windows can keep mtime_ns on a same-size rewrite.
                (nested / "b.txt").write_text("changed", encoding="utf-8")
                third = tree_stamp()
            self.assertNotEqual(first["stamp"], third["stamp"])
            self.assertTrue(third["ok"])


class HotPathCacheTests(unittest.TestCase):
    def test_decision_log_reads_a_tail_once(self):
        from tools.product_asks import _DECISIONS_CACHE, load_decisions

        _DECISIONS_CACHE.clear()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "DECISIONS.md"
            path.write_text("START_SENTINEL\n" + ("old decision\n" * 4000) + "END_SENTINEL\n", encoding="utf-8")
            opens = {"n": 0}
            real_open = Path.open

            def wrapped(self, mode="r", *args, **kwargs):
                if self.name == "DECISIONS.md" and "b" in str(mode):
                    opens["n"] += 1
                return real_open(self, mode, *args, **kwargs)

            with patch.object(Path, "open", wrapped):
                first = load_decisions(root)
                second = load_decisions(root)
        self.assertEqual(opens["n"], 1)
        self.assertEqual(first, second)
        self.assertIn("END_SENTINEL", first)
        self.assertNotIn("START_SENTINEL", first)
        self.assertTrue(first.startswith("DECISIONS"))
        _DECISIONS_CACHE.clear()

    def test_harness_file_is_reread_only_after_it_changes(self):
        import os

        from harness.store import _TEXT_CACHE, route_system

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["PROMETHEUS_DATA_DIR"] = tmp
            try:
                _TEXT_CACHE.clear()
                system = Path(tmp) / "harness" / "system"
                system.mkdir(parents=True)
                target = system / "prometheus.md"
                target.write_text("HARNESS_ONE\n", encoding="utf-8")
                (Path(tmp) / "DECISIONS.md").write_text("decide the tail\n", encoding="utf-8")
                reads = {"n": 0}
                real_open = Path.open

                def wrapped(self, mode="r", *args, **kwargs):
                    text_mode = mode if isinstance(mode, str) else "r"
                    if (
                        self.name == "prometheus.md"
                        and "r" in text_mode
                        and "w" not in text_mode
                        and "a" not in text_mode
                    ):
                        reads["n"] += 1
                    return real_open(self, mode, *args, **kwargs)

                with (
                    patch.object(Path, "open", wrapped),
                    patch("config.get_workspace_root", return_value=tmp),
                ):
                    first = route_system("prometheus", "FALLBACK")
                    second = route_system("prometheus", "FALLBACK")
                    self.assertEqual(reads["n"], 1)
                    target.write_text("HARNESS_TWO extra\n", encoding="utf-8")
                    third = route_system("prometheus", "FALLBACK")
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous
        self.assertIn("HARNESS_ONE", first)
        self.assertIn("HARNESS_ONE", second)
        self.assertIn("HARNESS_TWO", third)
        self.assertNotIn("HARNESS_ONE", third)
        self.assertLess(first.index("GUARDRAILS"), first.index("DECISIONS"))
        self.assertIn("decide the tail", first)
        self.assertEqual(reads["n"], 2)
        _TEXT_CACHE.clear()

    def test_skill_catalog_is_reread_only_after_a_file_changes(self):
        import os

        from harness import store as harness_store
        from tools.skills import discover_skills
        import tools.skills as skills_mod

        previous = os.environ.get("PROMETHEUS_DATA_DIR")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["PROMETHEUS_DATA_DIR"] = tmp
            try:
                harness_store._SKILL_LISTS.clear()
                skills_mod._APP_CACHE = None
                skill_dir = Path(tmp) / "harness" / "skills" / "demo"
                skill_dir.mkdir(parents=True)
                target = skill_dir / "SKILL.md"
                target.write_text("---\nname: demo\ndescription: one\n---\nBODY_ONE\n", encoding="utf-8")
                app_root = Path(tmp) / "app-skills"
                (app_root / "extra").mkdir(parents=True)
                (app_root / "extra" / "SKILL.md").write_text(
                    "---\nname: extra\ndescription: app\n---\nAPP_BODY\n",
                    encoding="utf-8",
                )
                reads = {"n": 0}
                real_open = Path.open

                def wrapped(self, *args, **kwargs):
                    mode = args[0] if args else kwargs.get("mode", "r")
                    if self.name == "SKILL.md" and "w" not in str(mode) and "a" not in str(mode):
                        reads["n"] += 1
                    return real_open(self, *args, **kwargs)

                with (
                    patch.object(Path, "open", wrapped),
                    patch("tools.skills._app_skill_dir", return_value=app_root),
                    patch("tools.skills.get_workspace_root", return_value=""),
                ):
                    first = discover_skills()
                    after_first = reads["n"]
                    second = discover_skills()
                    after_second = reads["n"]
                    target.write_text(
                        "---\nname: demo\ndescription: one\n---\nBODY_TWO_LONGER\n",
                        encoding="utf-8",
                    )
                    third = discover_skills()
            finally:
                if previous is None:
                    os.environ.pop("PROMETHEUS_DATA_DIR", None)
                else:
                    os.environ["PROMETHEUS_DATA_DIR"] = previous
                skills_mod._APP_CACHE = None
                harness_store._SKILL_LISTS.clear()
        self.assertEqual(after_first, 2)
        self.assertEqual(after_second, after_first)
        self.assertEqual({item["name"] for item in first}, {"demo", "extra"})
        self.assertEqual({item["name"] for item in second}, {"demo", "extra"})
        demo = next(item for item in third if item["name"] == "demo")
        self.assertIn("BODY_TWO_LONGER", demo["body"])
        self.assertEqual(reads["n"], 3)

    def test_workspace_skills_reread_only_after_a_file_changes(self):
        from tools.skills import discover_skills
        import tools.skills as skills_mod

        skills_mod._SKILL_CACHE.clear()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / ".agents" / "skills" / "demo"
            skill.mkdir(parents=True)
            target = skill / "SKILL.md"
            target.write_text("---\nname: demo\ndescription: one\n---\nBODY_ONE\n", encoding="utf-8")
            reads = {"n": 0}
            real_open = Path.open

            def wrapped(self, *args, **kwargs):
                mode = args[0] if args else kwargs.get("mode", "r")
                if self.name == "SKILL.md" and self.parent.name == "demo" and "w" not in str(mode) and "a" not in str(mode):
                    reads["n"] += 1
                return real_open(self, *args, **kwargs)

            with patch.object(Path, "open", wrapped):
                first = discover_skills(str(root))
                after_first = reads["n"]
                second = discover_skills(str(root))
                after_second = reads["n"]
                target.write_text(
                    "---\nname: demo\ndescription: one\n---\nBODY_TWO_LONGER\n",
                    encoding="utf-8",
                )
                third = discover_skills(str(root))
        skills_mod._SKILL_CACHE.clear()
        demo = next(item for item in first if item["name"] == "demo")
        self.assertEqual(demo["body"], "BODY_ONE")
        self.assertEqual(after_first, 1)
        self.assertEqual(after_second, 1)
        self.assertEqual(next(item for item in second if item["name"] == "demo")["body"], "BODY_ONE")
        self.assertIn("BODY_TWO_LONGER", next(item for item in third if item["name"] == "demo")["body"])
        self.assertEqual(reads["n"], 2)

    def test_a_long_skill_body_stops_before_the_tail(self):
        from tools.skills import _SKILL_FILE_MAX, discover_skills
        import tools.skills as skills_mod

        skills_mod._SKILL_CACHE.clear()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / ".agents" / "skills" / "demo"
            skill.mkdir(parents=True)
            body = "KEEP\n" + ("A" * (_SKILL_FILE_MAX + 500)) + "SECRET-TAIL\n"
            (skill / "SKILL.md").write_text(
                "---\nname: demo\ndescription: one\n---\n" + body,
                encoding="utf-8",
            )
            found = discover_skills(str(root))
        skills_mod._SKILL_CACHE.clear()
        demo = next(item for item in found if item["name"] == "demo")
        self.assertIn("KEEP", demo["body"])
        self.assertNotIn("SECRET-TAIL", demo["body"])
        self.assertLessEqual(len(demo["body"]), _SKILL_FILE_MAX)

    def test_decisions_follow_the_stable_prefix(self):
        from memory.prompt_assembly import assemble_turn_context

        core = [{"id": "f1", "key": "name", "text": "Name is Ada"}]
        with (
            patch("harness.store.route_system", return_value="HARNESS-STABLE"),
            patch("memory.identity.format_identity_for_prompt", return_value="SOUL-STABLE"),
            patch("memory.user_profile_io.format_user_profile_for_prompt", return_value="PROFILE-STABLE"),
            patch("memory.facts.stable_core_facts", return_value=list(core)),
            patch("memory.facts.retrieve_facts", return_value=[]),
            patch("memory.reactions.format_recent_for_prompt", return_value=""),
            patch("tools.skills.skills_for_prompt", return_value=""),
            patch("tools.product_asks.agent_decisions_block", return_value="DECISIONS (append-only; newer lines win):\n\nuse the tail"),
        ):
            pack = assemble_turn_context(user_message="hello")
        system = pack.system
        self.assertLess(system.index("Name is Ada"), system.index("DECISIONS"))
        self.assertLess(system.index("DECISIONS"), system.index("GUI POLICY"))
        self.assertNotIn("use the tail", system[: system.index("Name is Ada")])

    def test_strength_overlay_stays_in_memory_until_the_file_changes(self):
        from memory.store import _STRENGTH_CACHE, _read_strength_file, _write_strength_file

        with tempfile.TemporaryDirectory() as td:
            items = Path(td) / "items.jsonl"
            with patch("memory.store._items_path", return_value=items):
                _STRENGTH_CACHE.clear()
                _write_strength_file({"a": {"strength": 2.0, "last_used": 1.0, "uses": 3}})
                reads = {"n": 0}
                real_open = Path.open

                def wrapped(self, mode="r", *args, **kwargs):
                    text_mode = mode if isinstance(mode, str) else "r"
                    if (
                        self.name == "strength.json"
                        and "r" in text_mode
                        and "w" not in text_mode
                        and "a" not in text_mode
                    ):
                        reads["n"] += 1
                    return real_open(self, mode, *args, **kwargs)

                with patch.object(Path, "open", wrapped):
                    first = _read_strength_file()
                    second = _read_strength_file()
                    self.assertEqual(reads["n"], 0)
                    first["a"]["uses"] = 99
                    self.assertEqual(_read_strength_file()["a"]["uses"], 3)
                    items.with_name("strength.json").write_text(
                        '{"a":{"strength":9,"last_used":1,"uses":1}}',
                        encoding="utf-8",
                    )
                    changed = _read_strength_file()
                    self.assertEqual(reads["n"], 1)
                self.assertEqual(second["a"]["strength"], 2.0)
                self.assertEqual(changed["a"]["strength"], 9)
            _STRENGTH_CACHE.clear()


class TaskListCacheTests(unittest.TestCase):
    def test_editing_a_task_step_does_not_change_the_cache(self):
        from agents import tasks

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("agents.tasks.data_root", return_value=root),
                patch("agents.tasks.chats_dir", return_value=root / "chats"),
            ):
                tasks.create_task(
                    title="Keep",
                    goal="watch",
                    plan=[{"goal": "keep", "depends_on": [1]}],
                )
                listed = tasks.list_tasks()
                listed[0]["plan"][0]["goal"] = "CHANGED"
                listed[0]["plan"][0]["depends_on"].append(9)
                again = tasks.list_tasks()
        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        self.assertEqual(again[0]["plan"][0]["goal"], "keep")
        self.assertEqual(again[0]["plan"][0]["depends_on"], [1])

    def test_a_finished_step_does_not_revive_a_cancelled_task(self):
        from agents import tasks

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("agents.tasks.data_root", return_value=root),
                patch("agents.tasks.chats_dir", return_value=root / "chats"),
            ):
                created = tasks.create_task(
                    chat_id="c1",
                    run_id="run-1",
                    title="build",
                    goal="edit the file",
                    plan=[{"status": "active", "agent": "coding", "goal": "edit"}],
                )
                tasks.update_task(created["id"], status="cancelled")
                tasks.sync_from_agent_state(
                    {
                        "run_id": "run-1",
                        "chat_id": "c1",
                        "plan": [{"status": "complete", "agent": "coding", "goal": "edit"}],
                    }
                )
                saved = tasks.get_task(created["id"])
        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        self.assertEqual(saved["status"], "cancelled")

    def test_a_huge_task_file_is_not_loaded(self):
        from agents import tasks

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "tasks.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "tasks.json"
            path.write_text(
                '{"tasks":[{"id":"tsk_1","title":"KEEP' + ("A" * 80) + 'SECRET-TAIL","status":"active","plan":[]}]}',
                encoding="utf-8",
            )
            before = path.read_bytes()
            with (
                patch("agents.tasks.data_root", return_value=root),
                patch("agents.tasks.chats_dir", return_value=root / "chats"),
                patch("agents.tasks._TASKS_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                listed = tasks.list_tasks()
                created = tasks.create_task(title="new", goal="new")
            self.assertEqual(listed, [])
            self.assertEqual(created.get("error"), "The task file is too large.")
            self.assertEqual(reads, [])
            self.assertEqual(path.read_bytes(), before)
            self.assertNotIn("SECRET-TAIL", str(listed) + str(created))
        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None

    def test_a_corrupt_task_file_is_not_replaced(self):
        from agents import tasks

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "tasks.json"
            path.write_text('{"tasks":[{"id":"tsk_keep","title":"KEEP"', encoding="utf-8")
            before = path.read_bytes()
            with (
                patch("agents.tasks.data_root", return_value=root),
                patch("agents.tasks.chats_dir", return_value=root / "chats"),
            ):
                created = tasks.create_task(title="new", goal="new")
                listed = tasks.list_tasks()
            self.assertEqual(created.get("id"), "")
            self.assertIn("could not be read", created.get("error") or "")
            self.assertEqual(listed, [])
            self.assertEqual(path.read_bytes(), before)
            self.assertIn("tsk_keep", before.decode("utf-8"))
        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None

    def test_task_poll_does_not_recreate_the_directory(self):
        import json

        from agents import tasks

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("agents.tasks.data_root", return_value=root),
                patch("agents.tasks.chats_dir", return_value=root / "chats"),
            ):
                created = tasks.create_task(title="Keep the build green", goal="watch the build")
                mkdirs = {"n": 0}
                real_mkdir = Path.mkdir

                def wrapped(self, *args, **kwargs):
                    mkdirs["n"] += 1
                    return real_mkdir(self, *args, **kwargs)

                with patch.object(Path, "mkdir", wrapped):
                    first = tasks.list_tasks()
                    second = tasks.list_tasks()
                first[0]["title"] = "changed by the caller"
                first[0]["plan"].append({"goal": "nope"})
                untouched = tasks.list_tasks()
                path = root / "memory" / "tasks.json"
                path.write_text(
                    json.dumps(
                        {
                            "tasks": [
                                {
                                    "id": "tsk_replaced",
                                    "title": "replaced task title",
                                    "status": "active",
                                    "chat_id": "",
                                    "plan": [],
                                }
                            ]
                        }
                    ),
                    encoding="utf-8",
                )
                replaced = tasks.list_tasks()
        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        self.assertEqual(created["title"], "Keep the build green")
        self.assertEqual(mkdirs["n"], 0)
        self.assertEqual(second[0]["title"], "Keep the build green")
        self.assertEqual(untouched[0]["title"], "Keep the build green")
        self.assertEqual(untouched[0]["plan"], [])
        self.assertEqual(replaced[0]["title"], "replaced task title")

    def test_listing_tasks_does_not_create_the_memory_dir(self):
        import json

        from agents import tasks

        tasks._PATH = None
        tasks._CACHE = None
        tasks._CACHE_STAMP = None
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                with (
                    patch("agents.tasks.data_root", return_value=root),
                    patch("agents.tasks.chats_dir", return_value=root / "chats"),
                ):
                    self.assertEqual(tasks.list_tasks(), [])
                    self.assertFalse((root / "memory").exists())
                    legacy = root / "chats" / "tasks.json"
                    legacy.parent.mkdir()
                    legacy.write_text(
                        json.dumps(
                            {
                                "tasks": [
                                    {
                                        "id": "tsk_old",
                                        "title": "Old task",
                                        "status": "active",
                                        "chat_id": "",
                                        "plan": [],
                                    }
                                ]
                            }
                        ),
                        encoding="utf-8",
                    )
                    tasks._CACHE = None
                    tasks._CACHE_STAMP = None
                    listed = tasks.list_tasks()
                    self.assertEqual(listed[0]["title"], "Old task")
                    self.assertFalse((root / "memory" / "tasks.json").exists())
                    tasks.create_task(title="New task", goal="continue")
                    saved = json.loads((root / "memory" / "tasks.json").read_text(encoding="utf-8"))
                    titles = [row["title"] for row in saved["tasks"]]
                    self.assertIn("Old task", titles)
                    self.assertIn("New task", titles)
        finally:
            tasks._PATH = None
            tasks._CACHE = None
            tasks._CACHE_STAMP = None


class BookmarkCacheTests(unittest.TestCase):
    def test_bookmarks_are_read_once_until_the_file_changes(self):
        import json

        from memory import bookmarks

        bookmarks._PATH = None
        bookmarks._CACHE = None
        bookmarks._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("memory.bookmarks.data_root", return_value=root),
                patch("memory.bookmarks.chats_dir", return_value=root / "chats"),
            ):
                saved = bookmarks.add_bookmark("c1", "pin this reply", title="Pin")
                bookmarks._CACHE = None
                bookmarks._CACHE_STAMP = None
                reads = {"n": 0}
                real_open = Path.open

                def wrapped(self, *args, **kwargs):
                    mode = args[0] if args else kwargs.get("mode", "r")
                    if self.name == "bookmarks.json" and "w" not in str(mode) and "a" not in str(mode):
                        reads["n"] += 1
                    return real_open(self, *args, **kwargs)

                with patch.object(Path, "open", wrapped):
                    first = bookmarks.list_bookmarks()
                    after_first = reads["n"]
                    first[0]["title"] = "mutated"
                    second = bookmarks.list_bookmarks()
                    after_second = reads["n"]
                    (root / "memory" / "bookmarks.json").write_text(
                        json.dumps(
                            [
                                {
                                    "id": "b2",
                                    "chat_id": "c1",
                                    "title": "replaced pin",
                                    "content": "other",
                                    "created_at": 1,
                                }
                            ]
                        ),
                        encoding="utf-8",
                    )
                    third = bookmarks.list_bookmarks()
                    self.assertTrue(bookmarks.remove_bookmark("b2"))
                    self.assertEqual(bookmarks.list_bookmarks(), [])
        bookmarks._PATH = None
        bookmarks._CACHE = None
        bookmarks._CACHE_STAMP = None
        self.assertEqual(saved["title"], "Pin")
        self.assertEqual(after_first, 1)
        self.assertEqual(after_second, after_first)
        self.assertEqual(second[0]["title"], "Pin")
        self.assertEqual(third[0]["title"], "replaced pin")
        self.assertEqual(reads["n"], 2)

    def test_a_huge_bookmark_file_is_not_loaded(self):
        from memory import bookmarks

        bookmarks._PATH = None
        bookmarks._CACHE = None
        bookmarks._CACHE_STAMP = None
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "bookmarks.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "bookmarks.json"
            path.write_text(
                '[{"id":"b1","chat_id":"c1","title":"KEEP","content":"' + ("A" * 80) + 'SECRET-TAIL"}]',
                encoding="utf-8",
            )
            before = path.read_bytes()
            with (
                patch("memory.bookmarks.data_root", return_value=root),
                patch("memory.bookmarks.chats_dir", return_value=root / "chats"),
                patch("memory.bookmarks._BOOKMARKS_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                listed = bookmarks.list_bookmarks()
                added = bookmarks.add_bookmark("c1", "new pin")
            self.assertEqual(listed, [])
            self.assertEqual(added.get("error"), "The bookmark file is too large.")
            self.assertEqual(reads, [])
            self.assertEqual(path.read_bytes(), before)
            self.assertNotIn("SECRET-TAIL", str(listed) + str(added))
        bookmarks._PATH = None
        bookmarks._CACHE = None
        bookmarks._CACHE_STAMP = None

    def test_a_corrupt_bookmark_file_is_not_replaced(self):
        from memory import bookmarks

        bookmarks._PATH = None
        bookmarks._CACHE = None
        bookmarks._CACHE_STAMP = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "bookmarks.json"
            original = b'[{"id":"b1","title":"keep me"}]TRAILING'
            path.write_bytes(original)
            with (
                patch("memory.bookmarks.data_root", return_value=root),
                patch("memory.bookmarks.chats_dir", return_value=root / "chats"),
            ):
                added = bookmarks.add_bookmark("c1", "new pin")
            self.assertEqual(added.get("error"), "The bookmark file could not be read.")
            self.assertEqual(path.read_bytes(), original)
        bookmarks._PATH = None
        bookmarks._CACHE = None
        bookmarks._CACHE_STAMP = None


class ShellContextTests(unittest.TestCase):
    def test_old_command_json_leaves_the_prompt(self):
        from agents.shell_agent import _trim_shell_context

        messages: list[dict] = [
            {"role": "system", "content": "rules"},
            {"role": "user", "content": "Task:\nlist the files"},
        ]
        transcript: list[str] = []
        for i in range(6):
            transcript.append(f"- `$ echo {i}` → exit 0\n  stdout:\n```\nOLD-BODY-{i}\n```")
            messages.append({"role": "assistant", "content": f'{{"command":"echo {i}"}}'})
            messages.append({"role": "user", "content": f"Command result (JSON):\nOLD-JSON-{i}"})
        trimmed = _trim_shell_context(messages, transcript)
        self.assertEqual(trimmed[0]["content"], "rules")
        self.assertIn("Task:\nlist the files", trimmed[1]["content"])
        self.assertIn("echo 0", trimmed[1]["content"])
        self.assertNotIn("OLD-BODY-0", trimmed[1]["content"])
        blob = "\n".join(str(m["content"]) for m in trimmed)
        self.assertNotIn("OLD-JSON-0", blob)
        self.assertIn("OLD-JSON-5", blob)
        self.assertEqual(trimmed[-1]["content"], "Command result (JSON):\nOLD-JSON-5")
        self.assertLess(len(trimmed), len(messages))
        short = _trim_shell_context(messages[:4], transcript[:1])
        self.assertEqual(len(short), 4)


class ProfilePromptTests(unittest.TestCase):
    def test_profile_prompt_is_reused_until_the_file_changes(self):
        import json

        from memory import user_profile_io as profile

        profile._PROFILE_CACHE = None
        profile._PROFILE_STAMP = None
        profile._FORMAT_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("memory.user_profile_io.data_root", return_value=root),
                patch("memory.user_profile_io._LEGACY_PROFILE_PATH", root / "missing-legacy.json"),
            ):
                first = profile.format_user_profile_for_prompt()
                self.assertEqual(first, "")
                self.assertFalse((root / "memory").exists())
                reads = {"n": 0}
                original = Path.read_text

                def wrapped(self, *args, **kwargs):
                    if self.name == "user_profile.json":
                        reads["n"] += 1
                    return original(self, *args, **kwargs)

                with patch.object(Path, "read_text", wrapped):
                    second = profile.format_user_profile_for_prompt()
                self.assertEqual(second, "")
                self.assertEqual(reads["n"], 0)
                profile.write_user_profile({"identity": {"name": "Ada"}})
                self.assertTrue((root / "memory" / "user_profile.json").is_file())
                named = profile.format_user_profile_for_prompt()
                self.assertIn("name=Ada", named)
                path = root / "memory" / "user_profile.json"
                raw = json.loads(path.read_text(encoding="utf-8"))
                raw["identity"]["name"] = "Grace Hopper"
                path.write_text(json.dumps(raw) + "\n\n", encoding="utf-8")
                updated = profile.format_user_profile_for_prompt()
                self.assertIn("Grace Hopper", updated)
                self.assertNotIn("name=Ada", updated)
        profile._PROFILE_CACHE = None
        profile._PROFILE_STAMP = None
        profile._FORMAT_CACHE = None

    def test_a_huge_profile_file_is_not_loaded(self):
        from memory import user_profile_io as profile

        profile._PROFILE_CACHE = None
        profile._PROFILE_STAMP = None
        profile._FORMAT_CACHE = None
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "user_profile.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "user_profile.json"
            path.write_text(
                '{"identity":{"name":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}}',
                encoding="utf-8",
            )
            before = path.read_bytes()
            with (
                patch("memory.user_profile_io.data_root", return_value=root),
                patch("memory.user_profile_io._LEGACY_PROFILE_PATH", root / "missing-legacy.json"),
                patch("memory.user_profile_io._PROFILE_FILE_MAX", 40),
                patch.object(Path, "open", wrapped),
            ):
                text = profile.format_user_profile_for_prompt()
                profile.write_user_profile({"identity": {"name": "Ada"}})
            after = path.read_bytes()
        profile._PROFILE_CACHE = None
        profile._PROFILE_STAMP = None
        profile._FORMAT_CACHE = None
        self.assertEqual(text, "")
        self.assertEqual(reads, [])
        self.assertEqual(after, before)
        self.assertNotIn("SECRET-TAIL", text)

    def test_a_corrupt_profile_is_not_replaced(self):
        from memory import user_profile_io as profile

        profile._PROFILE_CACHE = None
        profile._PROFILE_STAMP = None
        profile._FORMAT_CACHE = None
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "memory").mkdir()
            path = root / "memory" / "user_profile.json"
            path.write_text('{"identity":{"name":"Ada"}} trailing\n', encoding="utf-8")
            before = path.read_bytes()
            with (
                patch("memory.user_profile_io.data_root", return_value=root),
                patch("memory.user_profile_io._LEGACY_PROFILE_PATH", root / "missing-legacy.json"),
            ):
                profile.write_user_profile({"identity": {"name": "Grace"}})
            self.assertEqual(path.read_bytes(), before)
        profile._PROFILE_CACHE = None
        profile._PROFILE_STAMP = None
        profile._FORMAT_CACHE = None

    def test_a_huge_legacy_profile_is_not_copied(self):
        from memory import user_profile_io as profile

        profile._PROFILE_CACHE = None
        profile._PROFILE_STAMP = None
        profile._FORMAT_CACHE = None
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "old-profile.json" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                legacy = root / "old-profile.json"
                legacy.write_text('{"identity":{"name":"Ada"}}', encoding="utf-8")
                with (
                    patch("memory.user_profile_io.data_root", return_value=root),
                    patch("memory.user_profile_io._LEGACY_PROFILE_PATH", legacy),
                ):
                    copied = profile._profile_path(create=True)
                    self.assertEqual(copied, root / "memory" / "user_profile.json")
                    self.assertIn("Ada", copied.read_text(encoding="utf-8"))
                    copied.unlink()
                    legacy.write_text(
                        '{"identity":{"name":"KEEP' + ("A" * 80) + 'SECRET-TAIL"}}',
                        encoding="utf-8",
                    )
                    before = legacy.read_bytes()
                    with (
                        patch("memory.user_profile_io._PROFILE_FILE_MAX", 40),
                        patch.object(Path, "open", wrapped),
                    ):
                        found = profile._profile_path(create=True)
                    after = legacy.read_bytes()
                    self.assertFalse((root / "memory" / "user_profile.json").exists())
            self.assertEqual(found, legacy)
            self.assertEqual(reads, [])
            self.assertEqual(after, before)
            self.assertNotIn("SECRET-TAIL", str(found))
        finally:
            profile._PROFILE_CACHE = None
            profile._PROFILE_STAMP = None
            profile._FORMAT_CACHE = None


class ShellSessionBoundTests(unittest.TestCase):
    def test_old_shell_sessions_are_stopped(self):
        from tools import shell_runner

        class Proc:
            def __init__(self, code):
                self.code = code
                self.killed = False
                self.stdin = None
                self.stdout = None
                self.stderr = None

            def poll(self):
                return self.code

            def kill(self):
                self.killed = True

            def wait(self, timeout=0):
                return self.code

        class Session:
            def __init__(self, code):
                self.proc = Proc(code)
                self.shell = "powershell"

        shell_runner._SESSIONS.clear()
        try:
            sessions = [Session(0 if i == 0 else None) for i in range(5)]
            for i, session in enumerate(sessions):
                shell_runner._SESSIONS[f"s{i}"] = session
            shell_runner._make_room()
            self.assertNotIn("s0", shell_runner._SESSIONS)
            self.assertNotIn("s1", shell_runner._SESSIONS)
            self.assertIn("s4", shell_runner._SESSIONS)
            self.assertEqual(len(shell_runner._SESSIONS), shell_runner._SESSION_MAX - 1)
            self.assertTrue(sessions[0].proc.killed)
            self.assertTrue(sessions[1].proc.killed)
            self.assertFalse(sessions[4].proc.killed)
        finally:
            shell_runner._SESSIONS.clear()

    def test_a_long_command_keeps_only_the_output_cap(self):
        from tools.shell_runner import run_shell_command

        with patch.dict(
            "os.environ",
            {"PROMETHEUS_SHELL_MAX_OUTPUT": "40", "PROMETHEUS_SHELL": "powershell"},
        ):
            short = run_shell_command("Write-Output 'hello-shell'")
            long = run_shell_command("Write-Output ('A' * 300 + 'SECRET-TAIL')")
        self.assertTrue(short["ok"], short)
        self.assertIn("hello-shell", short["stdout"])
        self.assertNotIn("[truncated]", short["stdout"])
        self.assertTrue(long["ok"], long)
        self.assertIn("[truncated]", long["stdout"])
        self.assertNotIn("SECRET-TAIL", long["stdout"])
        self.assertLessEqual(len(long["stdout"]), 40)

    def test_a_timed_out_shell_runs_under_a_job(self):
        from tools.shell_runner import run_shell_command

        with patch.dict(
            "os.environ",
            {"PROMETHEUS_SHELL_TIMEOUT": "1", "PROMETHEUS_SHELL": "powershell"},
        ):
            result = run_shell_command("Start-Sleep -Seconds 30")
        self.assertFalse(result.get("ok"), result)
        self.assertIn("timeout", (result.get("error") or "").lower())
        self.assertEqual(result.get("containment"), "job")

    def test_a_shell_session_line_stops_before_the_tail(self):
        import io
        import threading

        from tools.shell_runner import _ShellSession

        class Proc:
            stdout = io.BytesIO(b"A" * 8000 + b"SECRET-TAIL\nshort line\n")

        session = _ShellSession.__new__(_ShellSession)
        session.proc = Proc()
        session.shell = "powershell"
        session.lines = []
        session._lock = threading.Lock()
        session._read()
        self.assertEqual(len(session.lines), 2)
        self.assertLessEqual(len(session.lines[0]), _ShellSession._LINE_MAX + 2)
        self.assertNotIn("SECRET-TAIL", session.lines[0])
        self.assertIn("…", session.lines[0])
        self.assertEqual(session.lines[1], "short line\n")


class FinishedRunTests(unittest.TestCase):
    def test_editing_a_run_checkpoint_does_not_stick(self):
        from agents import run_control

        saved = dict(run_control._RUNS)
        run_control._RUNS.clear()
        with tempfile.TemporaryDirectory() as td:
            with patch("agents.run_control.chats_dir", return_value=Path(td)):
                try:
                    rec = run_control.start_run(chat_id="c")
                    saved_cp = run_control.record_checkpoint(
                        rec["run_id"], kind="note", summary="keep", payload={"n": 1}
                    )
                    self.assertTrue(saved_cp)
                    first = run_control.get_run(rec["run_id"])
                    first["checkpoints"][0]["summary"] = "SECRET-TAIL"
                    second = run_control.get_run(rec["run_id"])
                finally:
                    run_control._RUNS.clear()
                    run_control._RUNS.update(saved)
        self.assertEqual(second["checkpoints"][0]["summary"], "keep")
        self.assertNotIn("SECRET-TAIL", str(second))

    def test_finished_runs_keep_only_the_newest(self):
        from agents import run_control

        saved = dict(run_control._RUNS)
        run_control._RUNS.clear()
        try:
            live = run_control.start_run(chat_id="live")
            ids = []
            for i in range(12):
                rec = run_control.start_run(chat_id=f"c{i}")
                run_control.finish_run(rec["run_id"], "complete")
                ids.append(rec["run_id"])
            self.assertIsNone(run_control.get_run(ids[0]))
            self.assertEqual(run_control.get_run(ids[-1])["status"], "complete")
            self.assertEqual(run_control.get_run(live["run_id"])["status"], "running")
            finished = [rec for rec in run_control._RUNS.values() if rec.get("status") != "running"]
            self.assertEqual(len(finished), 8)
        finally:
            run_control._RUNS.clear()
            run_control._RUNS.update(saved)


class ChatShellTests(unittest.TestCase):
    def test_chat_shells_are_capped_and_a_dead_one_restarts(self):
        from tools import slash_runtime as slash

        slash._CHAT_SHELL.clear()
        started = {"n": 0}
        stopped: list[str] = []

        def start():
            started["n"] += 1
            return {"ok": True, "id": f"s{started['n']}", "shell": "powershell"}

        def write(session_id, command):
            if session_id == "gone":
                return {"ok": False, "error": "unknown shell session"}
            return {"ok": True, "output": "kept"}

        def stop(session_id):
            stopped.append(session_id)
            return {"ok": True, "id": session_id}

        try:
            with (
                patch("tools.shell_runner.start_shell_session", start),
                patch("tools.shell_runner.write_shell_session", write),
                patch("tools.shell_runner.stop_shell_session", stop),
            ):
                for i in range(slash._CHAT_SHELL_MAX + 1):
                    opened = slash.run_slash("shell", "start", chat_id=f"c{i}")
                    self.assertTrue(opened.get("ok"))
                self.assertEqual(len(slash._CHAT_SHELL), slash._CHAT_SHELL_MAX)
                self.assertNotIn("c0", slash._CHAT_SHELL)
                self.assertIn("s1", stopped)
                slash._CHAT_SHELL.clear()
                slash._CHAT_SHELL["c-dead"] = "gone"
                sent = slash.run_slash("shell", "Write-Output hi", chat_id="c-dead")
            self.assertTrue(sent.get("ok"))
            self.assertIn("kept", sent.get("markdown") or "")
            self.assertNotEqual(slash._CHAT_SHELL.get("c-dead"), "gone")
        finally:
            slash._CHAT_SHELL.clear()


class IdentityPromptTests(unittest.TestCase):
    def test_identity_prompt_is_reused_until_a_file_changes(self):
        from memory import identity

        identity._CACHE = None
        identity._CACHE_KEY = None
        identity._FORMAT_CACHE = None
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                with patch("memory.identity.data_root", return_value=root):
                    first = identity.format_identity_for_prompt()
                    self.assertIn("SOUL", first)
                    reads = {"n": 0}
                    original = Path.read_text

                    def wrapped(self, *args, **kwargs):
                        if self.suffix == ".md" and self.parent.name == "identity":
                            reads["n"] += 1
                        return original(self, *args, **kwargs)

                    with patch.object(Path, "read_text", wrapped):
                        second = identity.format_identity_for_prompt()
                    self.assertEqual(second, first)
                    self.assertEqual(reads["n"], 0)
                    identity.write_identity(user="# USER\n\n- Name: Ada Lovelace\n")
                    updated = identity.format_identity_for_prompt()
                    self.assertIn("Ada Lovelace", updated)
                    self.assertNotEqual(updated, first)
        finally:
            identity._CACHE = None
            identity._CACHE_KEY = None
            identity._FORMAT_CACHE = None

    def test_a_long_identity_file_stops_before_the_tail(self):
        from memory import identity

        identity._CACHE = None
        identity._CACHE_KEY = None
        identity._FORMAT_CACHE = None
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                with patch("memory.identity.data_root", return_value=root):
                    identity.write_identity(soul="KEEP\n" + ("A" * 2000) + "SECRET-TAIL\n")
                    identity._FORMAT_CACHE = None
                    text = identity.format_identity_for_prompt(max_chars=200)
        finally:
            identity._CACHE = None
            identity._CACHE_KEY = None
            identity._FORMAT_CACHE = None
        self.assertIn("KEEP", text)
        self.assertNotIn("SECRET-TAIL", text)
        self.assertLessEqual(len(text), 200)

    def test_a_huge_identity_file_is_not_loaded(self):
        from memory import identity

        identity._CACHE = None
        identity._CACHE_KEY = None
        identity._FORMAT_CACHE = None
        reads: list[str] = []
        real_open = Path.open

        def wrapped(self, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if self.name == "SOUL.md" and "w" not in str(mode) and "a" not in str(mode):
                reads.append(self.name)
            return real_open(self, *args, **kwargs)

        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                folder = root / "identity"
                folder.mkdir()
                soul = folder / "SOUL.md"
                soul.write_text("KEEP" + ("A" * 80) + "SECRET-TAIL\n", encoding="utf-8")
                before = soul.read_bytes()
                with (
                    patch("memory.identity.data_root", return_value=root),
                    patch("memory.identity._IDENTITY_FILE_MAX", 40),
                    patch.object(Path, "open", wrapped),
                ):
                    loaded = identity.read_identity()
                    shown = identity.format_identity_for_prompt()
                    identity.write_identity(soul="Ada")
                after = soul.read_bytes()
            self.assertNotIn("SECRET-TAIL", loaded["soul"])
            self.assertNotIn("KEEP", loaded["soul"])
            self.assertNotIn("SECRET-TAIL", shown)
            self.assertNotIn("KEEP", shown)
            self.assertEqual(reads, [])
            self.assertEqual(after, before)
        finally:
            identity._CACHE = None
            identity._CACHE_KEY = None
            identity._FORMAT_CACHE = None


class BookmarkPathTests(unittest.TestCase):
    def test_listing_bookmarks_does_not_create_the_memory_dir(self):
        import json

        from memory import bookmarks

        bookmarks._PATH = None
        bookmarks._CACHE = None
        bookmarks._CACHE_STAMP = None
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                with (
                    patch("memory.bookmarks.data_root", return_value=root),
                    patch("memory.bookmarks.chats_dir", return_value=root / "chats"),
                ):
                    self.assertEqual(bookmarks.list_bookmarks(), [])
                    self.assertFalse((root / "memory").exists())
                    legacy = root / "chats" / "bookmarks.json"
                    legacy.parent.mkdir()
                    legacy.write_text(
                        json.dumps(
                            [{"id": "b1", "chat_id": "c1", "title": "Old pin", "content": "x"}]
                        ),
                        encoding="utf-8",
                    )
                    bookmarks._CACHE = None
                    bookmarks._CACHE_STAMP = None
                    listed = bookmarks.list_bookmarks()
                    self.assertEqual(listed[0]["title"], "Old pin")
                    self.assertFalse((root / "memory" / "bookmarks.json").exists())
                    bookmarks.add_bookmark("c1", "new pin", title="New pin")
                    saved = json.loads((root / "memory" / "bookmarks.json").read_text(encoding="utf-8"))
                    titles = [row["title"] for row in saved]
                    self.assertIn("Old pin", titles)
                    self.assertIn("New pin", titles)
        finally:
            bookmarks._PATH = None
            bookmarks._CACHE = None
            bookmarks._CACHE_STAMP = None


class GoogleRefreshLockTests(unittest.TestCase):
    def test_refresh_locks_keep_the_newest_accounts(self):
        from collections import OrderedDict

        from auth import google_oauth as go

        saved = OrderedDict(go._REFRESH_LOCKS)
        go._REFRESH_LOCKS.clear()
        try:
            first = go._refresh_lock_for("user-0")
            first.acquire()
            try:
                locks = [go._refresh_lock_for(f"user-{i}") for i in range(1, go._REFRESH_LOCK_MAX + 3)]
                self.assertLessEqual(len(go._REFRESH_LOCKS), go._REFRESH_LOCK_MAX + 1)
                self.assertIn("user-0", go._REFRESH_LOCKS)
                self.assertIs(go._refresh_lock_for("user-0"), first)
                self.assertNotIn("user-1", go._REFRESH_LOCKS)
                self.assertIs(go._refresh_lock_for(f"user-{go._REFRESH_LOCK_MAX + 2}"), locks[-1])
            finally:
                first.release()
        finally:
            go._REFRESH_LOCKS.clear()
            go._REFRESH_LOCKS.update(saved)


class WebsocketStepTests(unittest.TestCase):
    def test_websocket_step_is_only_the_screenshot(self):
        from main import _ws_step_payload

        self.assertIsNone(_ws_step_payload(3, None, "chat", "run"))
        self.assertIsNone(_ws_step_payload(3, "", "chat", "run"))
        payload = _ws_step_payload(4, "abc", "chat", "run")
        self.assertEqual(payload, {"step": 4, "screenshot": "abc", "chat_id": "chat", "run_id": "run"})
        self.assertNotIn("thought", payload)
        self.assertNotIn("result", payload)


if __name__ == "__main__":
    unittest.main()
