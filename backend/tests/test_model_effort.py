"""Thinking-effort and fast-tier options match the provider APIs."""
import unittest

from agents.models.effort import capability, generation_kwargs, normalize_effort


class ModelEffortTests(unittest.TestCase):
    def test_openai_efforts_and_fast(self):
        cap = capability("openai")
        self.assertEqual([e["id"] for e in cap["efforts"]], ["none", "low", "medium", "high", "xhigh"])
        self.assertEqual(cap["default"], "none")
        self.assertTrue(cap["fast"])
        self.assertEqual(
            generation_kwargs("openai", effort="high", fast=True),
            {"reasoning_effort": "high", "service_tier": "fast"},
        )

    def test_xai_rejects_none_and_has_no_public_fast(self):
        cap = capability("xai")
        self.assertEqual([e["id"] for e in cap["efforts"]], ["low", "medium", "high", "xhigh"])
        self.assertEqual(cap["default"], "high")
        self.assertFalse(cap["fast"])
        self.assertEqual(normalize_effort("xai", "none"), "high")
        self.assertEqual(
            generation_kwargs("xai", effort="low", fast=True),
            {"reasoning_effort": "low"},
        )

    def test_local_has_neither(self):
        cap = capability("local")
        self.assertEqual(cap["efforts"], [])
        self.assertFalse(cap["fast"])
        self.assertEqual(generation_kwargs("local", effort="high", fast=True), {})


if __name__ == "__main__":
    unittest.main()
