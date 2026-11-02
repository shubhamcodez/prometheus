"""DeepSeek, GLM, and Kimi share one OpenAI-compatible client."""
import os
import unittest
from unittest.mock import patch

from agents.models import get_llm_client
from agents.models.openai_compat import _Completions, merge_completion_kwargs


class CompatKwargsTests(unittest.TestCase):
    def test_kimi_drops_sampling(self):
        out = merge_completion_kwargs(
            {"model": "kimi-k3.1-pro", "temperature": 0.2, "top_p": 0.9, "n": 2},
            {"reasoning_effort": "high"},
            drop_sampling=True,
        )
        self.assertEqual(out, {"model": "kimi-k3.1-pro", "reasoning_effort": "high"})

    def test_caller_effort_wins(self):
        out = merge_completion_kwargs(
            {"reasoning_effort": "max"},
            {"reasoning_effort": "low"},
            drop_sampling=False,
        )
        self.assertEqual(out["reasoning_effort"], "max")

    def test_glm_thinking_merges_with_caller_body(self):
        out = merge_completion_kwargs(
            {"extra_body": {"foo": 1}},
            {"reasoning_effort": "max", "extra_body": {"thinking": {"type": "enabled"}}},
            drop_sampling=False,
        )
        self.assertEqual(out["extra_body"], {"thinking": {"type": "enabled"}, "foo": 1})


class CompatClientTests(unittest.TestCase):
    def test_aliases_share_one_client(self):
        self.assertIs(get_llm_client("zai"), get_llm_client("glm"))
        self.assertIs(get_llm_client("z.ai"), get_llm_client("glm"))
        self.assertIs(get_llm_client("moonshot"), get_llm_client("kimi"))
        self.assertEqual(get_llm_client("deepseek").base_url, "https://api.deepseek.com")
        self.assertEqual(get_llm_client("glm").base_url, "https://api.z.ai/api/paas/v4/")
        self.assertEqual(get_llm_client("kimi").base_url, "https://api.moonshot.ai/v1")
        self.assertTrue(get_llm_client("kimi").drop_sampling)
        self.assertFalse(get_llm_client("deepseek").drop_sampling)
        glm = get_llm_client("glm")
        self.assertTrue(glm.CHAT_MODEL)
        self.assertTrue(glm.VISION_MODEL)
        if not os.environ.get("GLM_CHAT_MODEL") and not os.environ.get("GLM_VISION_MODEL"):
            self.assertEqual(glm.CHAT_MODEL, "glm-5.3")
            self.assertEqual(glm.VISION_MODEL, "glm-5.3-flash")

    def test_create_applies_saved_effort(self):
        seen = {}

        class Inner:
            def create(self, **kwargs):
                seen.update(kwargs)
                return "ok"

        completions = _Completions(Inner(), "kimi", drop_sampling=True)
        with patch("config.get_model_generation", return_value={"effort": "high", "fast": False}):
            completions.create(model="kimi-k3.1-pro", temperature=0.7, messages=[])
        self.assertEqual(seen["reasoning_effort"], "high")
        self.assertNotIn("temperature", seen)
        self.assertEqual(seen["model"], "kimi-k3.1-pro")


if __name__ == "__main__":
    unittest.main()
