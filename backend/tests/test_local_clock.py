"""The date comes from this machine. A shell narration is not a result."""
from __future__ import annotations

import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from agents.local_clock import asks_for_clock, clock_reply, format_local_clock
from agents.supervisor import compute_supervisor_decision


class LocalClockTests(unittest.TestCase):
    def test_format_uses_the_given_moment(self):
        moment = datetime(2026, 11, 2, 14, 38, tzinfo=ZoneInfo("America/Los_Angeles"))
        line = format_local_clock(moment)
        self.assertIn("Monday, November 2, 2026", line)
        self.assertIn("2:38 PM", line)
        self.assertIn("2026-11-02T14:38:00-08:00", line)

    def test_date_question_is_a_clock_question(self):
        self.assertTrue(asks_for_clock("What date is today?"))
        self.assertTrue(asks_for_clock("Paste the raw date output. Stop saying you'll run it."))
        self.assertIsNotNone(clock_reply("What time is it?", now=datetime(2026, 11, 2, 14, 38)))

    def test_schedule_and_calendar_are_not_the_clock(self):
        self.assertFalse(asks_for_clock("remind me at 5pm"))
        self.assertFalse(asks_for_clock("add a meeting tomorrow at 3"))
        self.assertFalse(asks_for_clock("what time is the meeting"))

    def test_short_follow_up_stays_on_the_clock_only_after_a_date_question(self):
        prior = [{"role": "user", "content": "What date is today?"}]
        self.assertTrue(asks_for_clock("now", prior))
        self.assertTrue(asks_for_clock("Can you use a tool and tell me?", prior))
        self.assertTrue(asks_for_clock("We are on agent mode", prior))
        self.assertFalse(asks_for_clock("now", [{"role": "user", "content": "play chess"}]))

    def test_supervisor_answers_the_date_in_chat(self):
        date = compute_supervisor_decision("k", "xai", "What date is today?")
        self.assertFalse(date["run_agent"])
        self.assertEqual(date["agents"], [])

        follow = "You said that again. Paste the raw date line, nothing else."
        again = compute_supervisor_decision("k", "xai", follow)
        self.assertFalse(again["run_agent"])

        specs = compute_supervisor_decision("k", "xai", "What's the specs on my computer?")
        self.assertFalse(specs["run_agent"])

        chess = compute_supervisor_decision(
            "k",
            "xai",
            "I have chess.com open, start playing and win the game for me",
        )
        self.assertTrue(chess["run_agent"])
        self.assertEqual(chess["agent"], "desktop")

    def test_clock_line_is_not_part_of_the_stable_prefix(self):
        from memory.prompt_assembly import assemble_turn_context

        with (
            patch("harness.store.route_system", return_value="HARNESS-STABLE"),
            patch("memory.identity.format_identity_for_prompt", return_value="SOUL-STABLE"),
            patch("memory.user_profile_io.format_user_profile_for_prompt", return_value=""),
            patch("memory.facts.stable_core_facts", return_value=[]),
            patch("memory.facts.retrieve_facts", return_value=[]),
            patch("memory.reactions.format_recent_for_prompt", return_value=""),
            patch("tools.skills.skills_for_prompt", return_value=""),
            patch("tools.product_asks.agent_decisions_block", return_value=""),
        ):
            first = assemble_turn_context(user_message="one")
            second = assemble_turn_context(user_message="two")
        self.assertIn("LOCAL CLOCK", first.system)
        self.assertLess(first.system.index("HARNESS-STABLE"), first.system.index("LOCAL CLOCK"))
        stable_end = first.system.index("LOCAL CLOCK")
        self.assertEqual(first.system[:stable_end], second.system[:stable_end])


class HostQueryTests(unittest.TestCase):
    def test_specs_cpu_and_documents_stay_apart(self):
        import os

        from agents.host_queries import host_commands

        specs = host_commands("What's the specs on my computer?")
        self.assertEqual(len(specs), 1)
        if os.name == "nt":
            self.assertIn("Win32_ComputerSystem", specs[0])
        else:
            self.assertIn("hostname", specs[0])
        self.assertFalse(host_commands("write a specification for the API"))
        self.assertFalse(host_commands("remind me at 5pm"))
        both = host_commands("how much ram and what cpu do I have?")
        self.assertEqual(len(both), 2)

    def test_a_described_command_still_runs(self):
        from agents.shell_agent import run_shell_agent

        scripts = [
            "I'll run `Get-ComputerInfo` and report the result exactly.",
            '{"done": true, "command": "", "thought": "The command finished."}',
        ]
        ran: list[str] = []

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                text = scripts.pop(0)
                message = type("M", (), {"content": text})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        def gate(command, *, chat_id=None, execute=None):
            return execute()

        def run_command(command, timeout_sec=None, run_id=None):
            ran.append(command)
            return {"ok": True, "returncode": 0, "stdout": "Name: WORKSTATION\n", "stderr": "", "shell": "powershell"}

        with (
            patch("agents.shell_agent.get_llm_client", return_value=Mod()),
            patch("agents.shell_agent.is_shell_enabled", return_value=True),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.shell_agent.run_shell_command", side_effect=run_command),
            patch("agents.hitl.maybe_gate_shell", side_effect=gate),
        ):
            reply, tool = run_shell_agent("show the machine", api_key="k")
        self.assertEqual(ran, ["Get-ComputerInfo"])
        self.assertIn("WORKSTATION", reply)
        self.assertEqual(tool["runs"][0]["display"], "Get-ComputerInfo")
        self.assertEqual(scripts, [])


class ShellNarrationTests(unittest.TestCase):
    def test_a_promise_to_run_date_is_not_the_answer(self):
        from agents.shell_agent import run_shell_agent

        class Mod:
            CHAT_MODEL = "fake"
            calls = 0

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                self.calls += 1
                text = "I'll run the system date command and report the result exactly."
                message = type("M", (), {"content": text})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        ran = {"n": 0}

        def boom(*_args, **_kwargs):
            ran["n"] += 1
            return {"stdout": "", "stderr": "", "returncode": 0}

        client = Mod()
        with (
            patch("agents.shell_agent.get_llm_client", return_value=client),
            patch("agents.shell_agent.is_shell_enabled", return_value=True),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.shell_agent.run_shell_command", side_effect=boom),
        ):
            reply, _tool = run_shell_agent("list the files", api_key="k")
        self.assertEqual(client.calls, 3)
        self.assertEqual(ran["n"], 0)
        self.assertIn("No command ran.", reply)
        self.assertNotIn("I'll run", reply)

    def test_a_date_goal_runs_the_shell_and_records_it(self):
        import os

        from agents.shell_agent import run_shell_agent

        def boom(*_args, **_kwargs):
            raise AssertionError("model should not be called")

        def run_command(command, timeout_sec=None, run_id=None):
            self.assertEqual(command, "Get-Date" if os.name == "nt" else "date")
            return {
                "ok": True,
                "returncode": 0,
                "stdout": "Monday, November 2, 2026 2:48:12 PM\n",
                "stderr": "",
                "shell": "powershell",
            }

        with (
            patch("agents.shell_agent.get_llm_client", side_effect=boom),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("tools.shell_runner.run_shell_command", side_effect=run_command),
        ):
            reply, tool = run_shell_agent("What date is today?", api_key="k")
        self.assertIn("Monday, November 2, 2026", reply)
        self.assertEqual(tool["name"], "shell")
        self.assertEqual(tool["input"], "Get-Date" if os.name == "nt" else "date")
        self.assertEqual(tool["runs"][0]["display"], tool["input"])
        self.assertIn("Monday, November 2, 2026", tool["runs"][0]["stdout"])

    def test_ask_mode_does_not_spawn_a_clock_command(self):
        from agents.host_queries import run_host_query
        from agents.local_clock import run_clock_shell
        from tools.shell_runner import start_shell_session, write_shell_session

        def boom(*_args, **_kwargs):
            raise AssertionError("shell should not start")

        from agents.hitl import maybe_gate_shell
        from tools.shell_runner import write_shell_session_raw

        for mode in ("ask", "plan", "architect"):
            with (
                patch("agents.execution_policy.get_run_mode", return_value=mode),
                patch("tools.shell_runner.run_shell_command", side_effect=boom),
                patch("tools.pty_host.open_pty_host", side_effect=boom),
                patch("tools.win_subprocess.popen_hidden", side_effect=boom),
            ):
                self.assertIsNone(run_host_query("What date is today?"))
                self.assertIsNone(run_host_query("what are my pc specs"))
                reply, tool = run_clock_shell()
                self.assertIn("shell", reply.lower(), mode)
                self.assertEqual(tool["result"], "blocked")
                started = start_shell_session()
                self.assertFalse(started.get("ok"), mode)
                self.assertTrue(started.get("blocked"))
                refused = write_shell_session("missing", "Get-Date")
                self.assertFalse(refused.get("ok"), mode)
                self.assertTrue(refused.get("blocked"))
                raw = write_shell_session_raw("missing", "Get-Date\n")
                self.assertFalse(raw.get("ok"), mode)
                self.assertTrue(raw.get("blocked"))
                gated = maybe_gate_shell("Get-Date", execute=boom)
                self.assertTrue(gated.get("blocked"), mode)

    def test_ask_mode_does_not_start_shell_from_slash_or_a_script(self):
        import tempfile
        from pathlib import Path

        from agents.swe_tools import dispatch
        from tools.overlay_workspace import OverlayWorkspace
        from tools.slash_runtime import run_slash

        def boom(*_args, **_kwargs):
            raise AssertionError("shell should not start")

        with (
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
            patch("tools.pty_host.open_pty_host", side_effect=boom),
            patch("tools.win_subprocess.popen_hidden", side_effect=boom),
            patch("tools.code_exec.spawn_limited", side_effect=boom),
        ):
            out = run_slash("shell", "Get-Date", chat_id="c1")
            self.assertFalse(out.get("ok"))
            self.assertIn("shell", (out.get("markdown") or "").lower())
            with tempfile.TemporaryDirectory() as td:
                result = dispatch(
                    OverlayWorkspace(td),
                    "run_file",
                    {"path": "tool.ps1"},
                    run_id="r",
                    plan=[],
                    allow_writes=True,
                )
            self.assertFalse(result.get("ok"), result)
            self.assertIn("Shell scripts", result.get("error") or "")
            self.assertFalse(Path(td).joinpath("tool.ps1").exists())

    def test_prose_then_a_real_command_runs_that_command(self):
        from agents.shell_agent import run_shell_agent

        scripts = [
            "I'll run the system date command and report the result exactly.",
            '{"done": false, "command": "Get-Date", "thought": "Read the clock."}',
            '{"done": true, "command": "", "thought": "The clock was read."}',
        ]

        class Mod:
            CHAT_MODEL = "fake"

            def _client(self, key):
                return self

            @property
            def chat(self):
                return self

            @property
            def completions(self):
                return self

            def create(self, **kwargs):
                text = scripts.pop(0)
                message = type("M", (), {"content": text})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        def gate(command, *, chat_id=None, execute=None):
            return execute()

        def run_command(command, run_id=None):
            self.assertEqual(command, "Get-Date")
            return {"stdout": "Monday, November 2, 2026\n", "stderr": "", "returncode": 0}

        with (
            patch("agents.shell_agent.get_llm_client", return_value=Mod()),
            patch("agents.shell_agent.is_shell_enabled", return_value=True),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.shell_agent.run_shell_command", side_effect=run_command),
            patch("agents.hitl.maybe_gate_shell", side_effect=gate),
        ):
            reply, _tool = run_shell_agent("list the files", api_key="k")
        self.assertIn("Monday, November 2, 2026", reply)
        self.assertEqual(_tool["runs"][0]["display"], "Get-Date")
        self.assertEqual(scripts, [])

    def test_ask_mode_does_not_start_the_shell_loop(self):
        from agents.shell_agent import run_shell_agent

        def boom(*_args, **_kwargs):
            raise AssertionError("model should not be called")

        with (
            patch("agents.shell_agent.get_llm_client", side_effect=boom),
            patch("agents.shell_agent.is_shell_enabled", return_value=True),
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
        ):
            reply, tool = run_shell_agent("list the files", api_key="k")
        self.assertIn("Ask mode", reply)
        self.assertEqual(tool.get("result"), "blocked")
