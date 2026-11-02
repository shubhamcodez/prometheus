"""Query-conditioned extractive packing (post remove_chunking candidate)."""
from __future__ import annotations

import unittest


class QueryPackTests(unittest.TestCase):
    def test_packs_needle_spans_for_code_rate_query(self):
        from memory.query_pack import pack_for_query

        filler = "\n\n".join(f"Filler notes for module {i:02d} with no result." for i in range(12))
        body = (
            "Build report section naming the result code.\nCODE-4242\n\n"
            f"{filler}\n\n"
            "Validation notes include the expected rate.\n0.3141\n"
        )
        packed = pack_for_query(
            body,
            "Result code and expected rate? Reply: <code> <rate>",
            max_chars=500,
        )
        self.assertTrue(packed.get("ok"), packed)
        self.assertEqual(packed.get("method"), "query_pack")
        content = packed.get("content") or ""
        self.assertIn("CODE-4242", content)
        self.assertIn("0.3141", content)
        self.assertLessEqual(len(content), 500)
        # Should drop most filler modules.
        self.assertLess(content.count("Filler notes"), 4)

    def test_inline_when_already_short(self):
        from memory.query_pack import pack_for_query

        body = "short note with CODE-1 and 0.1"
        packed = pack_for_query(body, "code rate", max_chars=900)
        self.assertEqual(packed.get("method"), "inline")
        self.assertEqual(packed.get("content"), body)

    def test_salience_lines_prefer_codes(self):
        from memory.query_pack import salience_lines

        lines = [
            "- assistant: Ack turn 0.",
            "- assistant: Recorded release code CODE-77 for the build.",
            "- user: Turn 2: filler",
            "- assistant: Expected rate is 0.5512 for acceptance.",
        ]
        kept = salience_lines(lines, query="result code expected rate", max_lines=2, max_chars=400)
        blob = "\n".join(kept)
        self.assertIn("CODE-77", blob)
        self.assertIn("0.5512", blob)

    def test_maybe_pack_respects_pack_mode(self):
        from unittest.mock import patch

        from memory.query_pack import maybe_pack_loaded_context

        filler = "\n\n".join(
            f"Filler notes for module {i:02d} with no result and extra padding text."
            for i in range(30)
        )
        body = (
            "Build report section naming the result code.\nVERDICT-82\n\n"
            f"{filler}\n\n"
            "Validation notes include the expected rate.\n0.0825\n"
        )
        self.assertGreater(len(body), 900)
        with patch("config.get_context_pack_mode", return_value="off"):
            raw = maybe_pack_loaded_context(body, "code rate", max_chars=400)
        self.assertFalse(raw.get("packed"))
        self.assertEqual(raw.get("method"), "raw")
        with patch("config.get_context_pack_mode", return_value="query_pack"):
            packed = maybe_pack_loaded_context(body, "result code expected rate", max_chars=400)
        self.assertTrue(packed.get("packed"))
        self.assertIn("VERDICT-82", packed.get("content") or "")
        self.assertLess(len(packed.get("content") or ""), len(body))


if __name__ == "__main__":
    unittest.main()
