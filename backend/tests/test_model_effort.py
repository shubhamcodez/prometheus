"""Thinking-effort and fast-tier options match the provider APIs."""
import unittest

from agents.models.effort import capability, generation_kwargs, normalize_effort


class ModelEffortTests(unittest.TestCase):
    def test_openai_efforts_and_fast(self):
        cap = capability("openai")
        self.assertEqual([e["id"] for e in cap["efforts"]], ["none", "low", "medium", "high", "xhigh"])
        self.assertEqual(cap["default"], "none")
        self.assertEqual(cap["context_tokens"], 1_050_000)
        self.assertTrue(cap["fast"])
        self.assertEqual(
            generation_kwargs("openai", effort="high", fast=True),
            {"reasoning_effort": "high", "service_tier": "fast"},
        )

    def test_xai_rejects_none_and_has_no_public_fast(self):
        cap = capability("xai")
        self.assertEqual([e["id"] for e in cap["efforts"]], ["low", "medium", "high", "xhigh"])
        self.assertEqual(cap["default"], "high")
        self.assertEqual(cap["context_tokens"], 500_000)
        self.assertFalse(cap["fast"])
        self.assertEqual(normalize_effort("xai", "none"), "high")
        self.assertEqual(
            generation_kwargs("xai", effort="low", fast=True),
            {"reasoning_effort": "low"},
        )

    def test_anthropic_effort_is_output_config(self):
        cap = capability("anthropic")
        self.assertEqual(cap["model"], "claude-opus-5-5")
        self.assertEqual(cap["context_tokens"], 1_000_000)
        self.assertEqual(cap["default"], "medium")
        self.assertEqual([e["id"] for e in cap["efforts"]], ["low", "medium", "high", "xhigh", "max"])
        self.assertFalse(cap["fast"])
        self.assertEqual(normalize_effort("claude", "none"), "medium")
        self.assertEqual(
            generation_kwargs("anthropic", effort="high", fast=True),
            {"output_config": {"effort": "high"}},
        )

    def test_openai_compatible_providers(self):
        deep = capability("deepseek")
        self.assertEqual(deep["model"], "deepseek-flash")
        self.assertEqual(deep["context_tokens"], 1_048_576)
        self.assertEqual([e["id"] for e in deep["efforts"]], ["none", "low", "high", "max"])
        self.assertEqual(deep["default"], "high")
        self.assertEqual(generation_kwargs("deepseek", effort="none", fast=True), {"reasoning_effort": "none"})

        glm = capability("zai")
        self.assertEqual(glm["provider"], "glm")
        self.assertEqual(glm["model"], "glm-5.3")
        self.assertEqual(glm["context_tokens"], 1_000_000)
        self.assertEqual(glm["default"], "max")
        self.assertEqual(
            generation_kwargs("glm", effort="low", fast=False),
            {"reasoning_effort": "low", "extra_body": {"thinking": {"type": "enabled"}}},
        )

        kimi = capability("moonshot")
        self.assertEqual(kimi["model"], "kimi-k3.1-pro")
        self.assertEqual(kimi["context_tokens"], 1_048_576)
        self.assertEqual(generation_kwargs("kimi", effort="high", fast=True), {"reasoning_effort": "high"})

    def test_local_has_neither(self):
        cap = capability("local")
        self.assertEqual(cap["efforts"], [])
        self.assertFalse(cap["fast"])
        self.assertEqual(generation_kwargs("local", effort="high", fast=True), {})
        from agents.hardware import inference_budget

        window = cap["context_tokens"]
        plan = inference_budget(allow_probe=False)
        if isinstance(plan, dict) and plan.get("reliable") is True:
            cap_tokens = int(plan.get("context_tokens") or 0)
            if cap_tokens >= 512:
                self.assertLessEqual(window, cap_tokens)
                self.assertGreater(window, 0)
                return
        self.assertGreater(window, 2048)


if __name__ == "__main__":
    unittest.main()
