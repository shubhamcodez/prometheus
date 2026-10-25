"""Ghost completion: empty prefix, path jail, mocked model success."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch


def _fake_client(text: str, seen: dict):
    def create(**kw):
        seen.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


class InlineCompleteTests(unittest.TestCase):
    def test_empty_prefix_skips_model(self):
        from tools.inline_complete import complete_inline

        with patch("agents.models.get_llm_client", side_effect=AssertionError("no call")):
            out = complete_inline("a.py", "   ", "x")
        self.assertEqual(out, {"ok": True, "completion": ""})

    def test_dotdot_path_refused(self):
        from tools.inline_complete import complete_inline

        for p in ("../secret.py", "src/../../x.py", "..\\x.py", "/etc/passwd", "C:/x.py"):
            out = complete_inline(p, "def f(", ")")
            self.assertFalse(out["ok"], p)
            self.assertIn("error", out)

    def test_success_returns_completion(self):
        from tools.inline_complete import complete_inline

        seen: dict = {}
        mod = SimpleNamespace(CHAT_MODEL="m", _client=lambda key: _fake_client("```python\nx, y\n```", seen))
        with (
            patch("agents.models.get_llm_client", return_value=mod),
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_llm_api_key", return_value="k"),
        ):
            out = complete_inline("src/a.py", "def add(", "):\n    pass", "python")
        self.assertTrue(out["ok"])
        self.assertEqual(out["completion"], "x, y")
        self.assertIn("<CURSOR>", seen["messages"][1]["content"])
        self.assertTrue(seen.get("max_tokens") or seen.get("max_completion_tokens"))

    def test_model_error_is_soft(self):
        from tools.inline_complete import complete_inline

        def boom(key):
            raise RuntimeError("no key")

        mod = SimpleNamespace(CHAT_MODEL="m", _client=boom)
        with (
            patch("agents.models.get_llm_client", return_value=mod),
            patch("config.get_llm_provider", return_value="openai"),
            patch("config.get_llm_api_key", return_value=""),
        ):
            out = complete_inline(None, "x = ", "")
        self.assertFalse(out["ok"])


if __name__ == "__main__":
    unittest.main()
