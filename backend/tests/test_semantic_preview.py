"""Chunk catalog preview: head truncate vs semantic word pick."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class SemanticPreviewTests(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("PROMETHEUS_CHUNK_PREVIEW", None)

    def test_semantic_words_prefer_content_over_filler_head(self):
        from tools.artifact_store import make_preview, semantic_preview_words

        body = ("y" * 80) + "\nrelease code VERDICT-82 expected rate 0.0825\n" + ("y" * 40)
        words = semantic_preview_words(body, max_words=40)
        # Topic words stay; opaque needles must not leak into the preview.
        self.assertIn("release", words.lower())
        self.assertIn("code", words.lower())
        self.assertNotIn("VERDICT-82", words)
        self.assertNotIn("0.0825", words)
        self.assertNotIn("yyyyyyyy", words)
        head = make_preview(body, mode="head", max_chars=72)
        self.assertTrue(head.startswith("y"))
        semantic = make_preview(body, mode="semantic_words", max_words=40)
        self.assertNotIn("VERDICT-82", semantic)
        self.assertNotIn("0.0825", semantic)

    def test_prompt_handle_honors_preview_mode_flag(self):
        from tools.artifact_store import prompt_handle

        # Build a body that chunks; put the needle after a long filler head.
        filler = ("ONLY-FILLER-LINE\n" * 60)
        secret = "release code VERDICT-82 expected rate 0.0825"
        document = filler + secret + "\n" + ("pad line\n" * 80)
        with tempfile.TemporaryDirectory() as td:
            with patch("tools.artifact_store.data_root", return_value=Path(td)):
                head_catalog = prompt_handle(
                    document, name="report.txt", run_id="h", preview_mode="head"
                )
                sem_catalog = prompt_handle(
                    document, name="report-sem.txt", run_id="s", preview_mode="semantic_words"
                )
        self.assertIn("Chunks:", head_catalog)
        self.assertIn("Chunks:", sem_catalog)
        self.assertNotIn("VERDICT-82", sem_catalog)
        self.assertNotIn("0.0825", sem_catalog)
        self.assertTrue(
            "release" in sem_catalog.lower() or "code" in sem_catalog.lower() or "rate" in sem_catalog.lower(),
            sem_catalog[:500],
        )

    def test_env_override_defaults_to_head(self):
        from tools.artifact_store import get_preview_mode, make_preview

        os.environ.pop("PROMETHEUS_CHUNK_PREVIEW", None)
        self.assertEqual(get_preview_mode(), "head")
        short = "hello world"
        self.assertEqual(make_preview(short, max_chars=240), "hello world")


if __name__ == "__main__":
    unittest.main()
