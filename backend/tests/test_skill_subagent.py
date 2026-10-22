"""Orchestrator subagents load SKILL.md instead of becoming standing agents."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path


class SkillSubagentTests(unittest.TestCase):
    def test_named_skill_is_in_the_brief(self):
        from agents.skill_subagent import brief_for_subagent, read_skill

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / ".agents" / "skills" / "brew"
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(
                "---\nname: brew\ndescription: Make tea on the stove\n---\nBoil water.\n",
                encoding="utf-8",
            )
            text, names = brief_for_subagent("make tea", "brew", tmp)
            self.assertIn("Boil water.", text)
            self.assertEqual(names, ["brew"])
            loaded = read_skill("brew", tmp)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["name"], "brew")

    def test_unknown_skill_leaves_the_goal(self):
        from agents.skill_subagent import brief_for_subagent

        with tempfile.TemporaryDirectory() as tmp:
            text, names = brief_for_subagent("say hello", "missing", tmp)
            self.assertTrue(text.startswith("say hello"))
            self.assertEqual(names, [])

    def test_skill_step_does_not_need_a_named_runtime(self):
        from agents.supervisor import _sanitize_plan_entry

        step = _sanitize_plan_entry(None, "write the recap", "write the recap", skill="handoff")
        self.assertIsNotNone(step)
        self.assertEqual(step["skill"], "handoff")
        self.assertNotIn("tool", step)
        self.assertNotIn("agent", step)

    def test_named_skill_runs_the_tool_that_skill_declares(self):
        from unittest.mock import patch

        from agents.skill_subagent import run_subagent

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / ".agents" / "skills" / "code-task"
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(
                "---\nname: code-task\ndescription: Edit the repo\ntools: coding\n---\nPatch the file.\n",
                encoding="utf-8",
            )
            with patch("agents.coding_agent.run_coding_agent", return_value=("patched", {"ok": True})) as coding:
                reply, tool = run_subagent(
                    "fix the failing test",
                    "code-task",
                    api_key="k",
                    provider="openai",
                    workspace_root=tmp,
                )
        self.assertEqual(reply, "patched")
        self.assertEqual(tool, {"ok": True})
        coding.assert_called_once()
        self.assertIn("Patch the file.", coding.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
