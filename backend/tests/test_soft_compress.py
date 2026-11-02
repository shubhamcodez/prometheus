"""Soft-compress proxy (no adapters) keeps salience under a char budget."""
from __future__ import annotations

import unittest


class SoftCompressTests(unittest.TestCase):
    def test_keeps_salient_code_and_rate(self):
        from memory.soft_compress import soft_compress_text

        body = (
            "Filler about widgets and alpha notes. " * 40
            + "Release code CODE-4242 was recorded.\n"
            + "Filler about beta modules. " * 40
            + "Expected rate is 0.4242 for acceptance.\n"
            + "More filler trailing. " * 40
        )
        packed = soft_compress_text(body, max_chars=500)
        content = packed["content"]
        self.assertLessEqual(len(content), 500)
        self.assertIn("CODE-4242", content)
        self.assertIn("0.4242", content)
        self.assertTrue(str(packed.get("method") or "").startswith("soft_compress"))

    def test_passthrough_when_short(self):
        from memory.soft_compress import soft_compress_text

        packed = soft_compress_text("short CODE-1 0.1", max_chars=700)
        self.assertEqual(packed["method"], "soft_compress_passthrough")


if __name__ == "__main__":
    unittest.main()
