"""F23: custom-agent chat tool admission + honest peer delegation grants."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class AdmittedChatToolsTests(unittest.TestCase):
    def test_plain_chat_is_unrestricted(self):
        from custom_agents.capabilities import admitted_chat_tools

        self.assertIsNone(admitted_chat_tools(None))

    def test_custom_agent_admits_all_chat_families(self):
        from custom_agents.capabilities import CHAT_TOOL_FAMILIES, admitted_chat_tools

        # Specialist list must not strip chat tools (the F23 regression).
        allowed = admitted_chat_tools(["coding", "finance"])
        self.assertEqual(allowed, set(CHAT_TOOL_FAMILIES))
        self.assertIn("web_search", allowed)
        self.assertIn("weather", allowed)
        self.assertIn("python_sandbox", allowed)
        self.assertIn("workspace_read", allowed)
        self.assertIn("github_issue", allowed)
        self.assertNotIn("coding", allowed)

    def test_empty_profile_tools_still_admits_chat_families(self):
        from custom_agents.capabilities import CHAT_TOOL_FAMILIES, admitted_chat_tools

        self.assertEqual(admitted_chat_tools([]), set(CHAT_TOOL_FAMILIES))

    def test_runner_allowlist_permits_web_search_for_custom_agent(self):
        from custom_agents.capabilities import admitted_chat_tools
        from tools.runner import run_tools_for_turn

        allowed = admitted_chat_tools(["coding", "finance"])
        with patch(
            "tools.runner.web_search_tool_block",
            return_value=("WEB RESULTS", {"name": "web_search", "input": "x", "result": "ok"}),
        ):
            block, used = run_tools_for_turn(
                "search the web for prometheus",
                web_search_query="prometheus",
                allowed_tools=allowed,
            )
        self.assertIn("WEB RESULTS", block)
        self.assertEqual((used or {}).get("name"), "web_search")

    def test_legacy_specialist_allowlist_still_blocks_web_search(self):
        """Prove the pre-F23 bug mode: specialist names as chat allow-list."""
        from tools.runner import run_tools_for_turn

        with patch(
            "tools.runner.web_search_tool_block",
            return_value=("WEB RESULTS", {"name": "web_search", "input": "x", "result": "ok"}),
        ) as search:
            block, used = run_tools_for_turn(
                "search the web for prometheus",
                web_search_query="prometheus",
                allowed_tools={"coding", "finance"},
            )
        self.assertEqual(block, "")
        self.assertIsNone(used)
        search.assert_not_called()


class CapabilityIntersectionTests(unittest.TestCase):
    def test_intersection_keeps_shared_specialists_only(self):
        from custom_agents.capabilities import intersect_capabilities

        self.assertEqual(
            intersect_capabilities(["coding", "finance", "shell"], ["coding", "google"]),
            ["coding"],
        )

    def test_disjoint_grants_yield_empty(self):
        from custom_agents.capabilities import (
            format_delegation_header,
            has_specialist_grants,
            intersect_capabilities,
        )

        grants = intersect_capabilities(["coding"], ["google"])
        self.assertEqual(grants, [])
        self.assertFalse(has_specialist_grants(grants))
        header = format_delegation_header("Inbox", grants, mode="prompt_only")
        self.assertIn("prompt-only", header.lower())
        self.assertIn("not tool-executed", header.lower())

    def test_typed_header_lists_grants(self):
        from custom_agents.capabilities import format_delegation_header

        header = format_delegation_header("Coder", ["coding", "finance"], mode="typed")
        self.assertEqual(header, "Coder reports (tools: coding, finance):\n\n")


class SystemPromptAdmissionTests(unittest.TestCase):
    def test_prompt_lists_admitted_chat_tools(self):
        from custom_agents.context import build_agent_system_prompt

        text = build_agent_system_prompt(
            {"name": "Ada", "tools": ["coding", "finance"]},
            "check the build",
        )
        self.assertIsNotNone(text)
        low = (text or "").lower()
        self.assertIn("admitted chat tools", low)
        self.assertIn("web search", low)
        self.assertIn("enabled specialist tools: coding, finance", low)


class MainStreamAllowlistTests(unittest.TestCase):
    def test_admitted_chat_tools_used_when_custom_profile_present(self):
        """Streaming helper must not pass specialist names as chat allow-list."""
        from custom_agents.capabilities import CHAT_TOOL_FAMILIES, admitted_chat_tools

        profile_tools = ["coding", "finance"]
        allowed = admitted_chat_tools(profile_tools)
        self.assertEqual(allowed, set(CHAT_TOOL_FAMILIES))
        # Old bug: set(profile_tools) would exclude every chat family.
        self.assertFalse(set(profile_tools) & set(CHAT_TOOL_FAMILIES))


if __name__ == "__main__":
    unittest.main()
