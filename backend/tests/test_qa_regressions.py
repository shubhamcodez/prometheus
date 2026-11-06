import unittest

from agents.supervisor import _heuristic_desktop_task


class ContinueAfterCodingTests(unittest.TestCase):
    """A short "continue" after a paused coding run stays out of desktop-control."""

    def test_coding_thread_goal_is_not_a_desktop_goal(self):
        thread = {"last_route": "coding", "last_goal": "Fix fizzbuzz in mathutils.py", "last_status": "unfinished"}
        self.assertIsNone(_heuristic_desktop_task("continue", [], thread))

    def test_word_desktop_in_history_does_not_resume_gui(self):
        turns = [{"role": "assistant", "content": "Chats are saved on this desktop app."}]
        self.assertIsNone(_heuristic_desktop_task("continue", turns, {}))

    def test_desktop_thread_still_resumes(self):
        thread = {"last_route": "desktop", "last_goal": "Play chess.com.", "last_status": "unfinished"}
        d = _heuristic_desktop_task("continue", [], thread)
        self.assertEqual(d["agent"], "desktop")


class SandboxClassTests(unittest.TestCase):
    def test_class_statement_runs_and_imports_stay_blocked(self):
        from tools import sandbox_worker

        self.assertIn("__build_class__", sandbox_worker.SAFE_BUILTINS)
        self.assertNotIn("__import__", [k for k, v in sandbox_worker.SAFE_BUILTINS.items() if v is __import__])

class PackagedSkillTests(unittest.TestCase):
    """The packaged app finds its shipped skills, and a skill-only plan step keeps its runtime."""

    def test_frozen_skill_dir_is_inside_the_bundle(self):
        import sys
        from pathlib import Path
        from unittest.mock import patch

        from tools import skills

        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "_MEIPASS", r"C:\bundle", create=True):
            self.assertEqual(skills._app_skill_dir(), Path(r"C:\bundle") / ".agents" / "skills")

    def test_skill_only_step_maps_to_its_tool_without_skill_files(self):
        from unittest.mock import patch

        from agents import supervisor

        with (
            patch("agents.skill_subagent.tool_for_skill", return_value=""),
            patch("agents.supervisor.is_shell_enabled", return_value=True),
        ):
            ent = supervisor._sanitize_plan_entry(None, "Run this Python and print the output", "run this python", skill="shell-task")
        self.assertEqual(ent.get("tool"), "shell")
        self.assertEqual(ent.get("skill"), "shell-task")

    def test_spec_ships_skill_files(self):
        from pathlib import Path

        spec = (Path(__file__).resolve().parents[1] / "prometheus-backend.spec").read_text(encoding="utf-8")
        self.assertIn(".agents", spec)
        self.assertIn("SKILL.md", spec)

class InlineSnippetRouteTests(unittest.TestCase):
    """Pasted code plus "run this" goes to the sandbox, not a repo patch (QA-15)."""

    def test_pasted_snippet_is_sandbox(self):
        from agents.coding_agent import _inline_snippet_run

        goal = (
            "Run this Python and show me the output exactly: class Account:\n"
            "    def __init__(self, b): self.b = b\na = Account(100)\nprint(a.b, __name__)"
        )
        self.assertTrue(_inline_snippet_run(goal))
        self.assertTrue(_inline_snippet_run("Execute the following:\n```python\nprint(2 + 2)\n```"))

    def test_repo_work_is_not_snippet(self):
        from agents.coding_agent import _inline_snippet_run

        self.assertFalse(_inline_snippet_run("Fix the fizzbuzz bug in mathutils.py and run the tests"))
        self.assertFalse(_inline_snippet_run("Run the tests"))
        self.assertFalse(_inline_snippet_run("Run this script: tools/build.py\nprint(1)"))


class SubagentGoalDisplayTests(unittest.TestCase):
    """A subagent reply shows the user's goal, not the appended skill brief (QA-16)."""

    def test_brief_is_stripped(self):
        from agents.skill_subagent import brief_for_subagent
        from tools.skills import display_goal

        goal = 'Run the shell command: python -c "print(6*7)"'
        brief, _ = brief_for_subagent(goal, "shell-task")
        self.assertEqual(display_goal(brief), goal)
        self.assertEqual(display_goal(goal), goal)
        self.assertNotIn("WORKSPACE SKILLS", display_goal(brief))


class ReportOnlyIntentTests(unittest.TestCase):
    """Run-and-explain requests are read-only; fix requests still edit (QA-18/QA-23)."""

    def test_report_requests(self):
        from tools.coding_harness import report_only_goal

        for g in (
            "Run the project's tests and tell me which ones fail and why",
            "Run python tests/test_mathutils.py in the terminal and explain what the output means: how many tests ran, did any fail, and why.",
            "run pytest and report the failures",
        ):
            self.assertTrue(report_only_goal(g), g)

    def test_edit_requests(self):
        from tools.coding_harness import report_only_goal

        for g in (
            "Fix the fizzbuzz bug in mathutils.py and run the tests",
            "Run the tests and fix whatever fails",
            "Add a median() function and explain it",
            "What is a closure in Python?",
        ):
            self.assertFalse(report_only_goal(g), g)

    def test_harness_prefix_and_tool_output_are_ignored(self):
        from tools.coding_harness import report_only_goal

        prefixed = (
            "Coding harness:\nMentioned files. Read these, then edit the one the user asked to change.\n"
            "- mathutils.py (path)\n\nEdit only when the user asked to change something. A question is read-only."
            "\n\nUser request:\nRun the project's tests and tell me which ones fail and why"
            "\n\nThe script already ran in the terminal. Its output:\nOK"
        )
        self.assertTrue(report_only_goal(prefixed))

    def test_routing_uses_user_words_not_prefix(self):
        from agents.coding_agent import _likely_repo_edit_without_sandbox, _use_swe_loop

        g = "Compute with numpy in the sandbox: define a class Stats and print Stats([1,2]).mean()"
        self.assertFalse(_use_swe_loop(g, ".", ""))
        self.assertFalse(_likely_repo_edit_without_sandbox("Run python tests/test_x.py and explain the output"))


class HarnessPrefixDisplayTests(unittest.TestCase):
    """Headers and /recap show the user's words, not the coding-harness prompt (QA-19)."""

    PREFIXED = (
        "Coding harness:\nMentioned files. Located by filename and grep. Read these, then edit the one the user asked to change.\n"
        "- tests/test_mathutils.py (path)\n  tests/test_mathutils.py:2: from mathutils import add\n\n"
        "Edit only when the user asked to change something. A question is read-only.\n\n"
        "User request:\nRun the tests and tell me why they fail"
    )

    def test_display_goal_strips_prefix(self):
        from tools.skills import display_goal

        self.assertEqual(display_goal(self.PREFIXED), "Run the tests and tell me why they fail")

    def test_recap_public_text(self):
        from memory.chat_search import _public_text

        out = _public_text("Open goal: " + self.PREFIXED)
        self.assertNotIn("Edit only when", out)
        self.assertNotIn("from mathutils import", out)
        self.assertIn("Run the tests and tell me why they fail", out)

    def test_recap_skips_slash_commands(self):
        from memory.chat_log import _recap_from_messages

        snap = _recap_from_messages(
            [
                {"role": "user", "content": "Fix fizzbuzz"},
                {"role": "assistant", "content": "Done."},
                {"role": "user", "content": "/recap"},
            ]
        )
        self.assertEqual(snap["last_user"], "Fix fizzbuzz")
        self.assertEqual(snap["users"], 2)


class ShellOffNoteTests(unittest.TestCase):
    """With shell off, chat is told to say so instead of promising a run (QA-20)."""

    def test_note_only_when_off_and_asked(self):
        import os
        from unittest import mock

        from agents import supervisor

        ask = 'Run the shell command: python -c "print(6*7)" and tell me what it printed.'
        with mock.patch.object(supervisor, "is_shell_enabled", return_value=False):
            note = supervisor.shell_off_note(ask)
            self.assertIn("Commands on this PC", note)
            self.assertEqual(supervisor.shell_off_note("What is the capital of France?"), "")
        with mock.patch.object(supervisor, "is_shell_enabled", return_value=True):
            self.assertEqual(supervisor.shell_off_note(ask), "")


if __name__ == "__main__":
    unittest.main()

class FinanceGuardTests(unittest.TestCase):
    """QA-27 / QA-34: a planner-chosen finance step needs a market signal in the user's words."""

    def _plan(self, msg, agent="finance", skill=None):
        from agents.supervisor import _sanitize_plan_entry
        return _sanitize_plan_entry(agent, msg, msg, skill=skill)

    def test_plain_question_drops_finance(self):
        self.assertIsNone(self._plan("What is the capital of Australia, and why isn't it Sydney? Two sentences."))

    def test_pasted_sales_series_drops_finance(self):
        msg = ("Monthly sales: Jan 120, Feb 135, Mar 128, Apr 160, May 172, Jun 165. "
               "What is the trend, the average, and the biggest month-over-month change?")
        self.assertIsNone(self._plan(msg))
        self.assertIsNone(self._plan(msg, agent=None, skill="market-data"))

    def test_real_finance_prompts_keep_finance(self):
        for msg in ("Compare the P/E ratio of AAPL and MSFT",
                    "How did Nvidia shares do this year?",
                    "AAPL vs MSFT",
                    "What's the price of bitcoin?"):
            ent = self._plan(msg)
            self.assertIsNotNone(ent, msg)
            self.assertEqual(ent.get("tool"), "finance", msg)
