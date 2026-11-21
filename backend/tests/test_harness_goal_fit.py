"""Local prompt fit and unverified coding completion.

Plans come from ``plan_inference_budget``. Nothing here probes hardware or
loads a model.
"""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from agents.hardware import PUBLIC_INFERENCE_BUDGET_KEYS, plan_inference_budget, public_inference_budget
from agents.run_control import finish_child, finish_run, get_run, recent_costs, register_child, start_run
from memory.prompt_assembly import _LINKED_FOLDER_TOKENS, assemble_turn_context, context_budgets_for
from memory.task_brief import brief_chars_for_provider, clamp_local_new_tokens
from memory.tokens import estimate_tokens

_NVIDIA_6 = {
    "kind": "gpu",
    "vendor": "nvidia",
    "name": "NVIDIA GeForce RTX 3060 Laptop GPU",
    "memory_gb": 6.0,
    "memory_shared": False,
    "source": "nvidia-smi",
}
_NVIDIA_24 = {
    "kind": "gpu",
    "vendor": "nvidia",
    "name": "NVIDIA GeForce RTX 4090",
    "memory_gb": 24.0,
    "memory_shared": False,
    "source": "nvidia-smi",
}


def _cuda(**kwargs):
    fields = {"runtimes": {"cuda": True}}
    fields.update(kwargs)
    return plan_inference_budget(**fields)


def _plans():
    small = _cuda(ram_gb=16, devices=[dict(_NVIDIA_6)], free_ram_gb=6)
    cpu = plan_inference_budget(ram_gb=16, devices=[], runtimes={}, free_ram_gb=6)
    high = _cuda(ram_gb=64, devices=[dict(_NVIDIA_24)], free_ram_gb=48)
    return small, cpu, high


class LocalPromptFitTests(unittest.TestCase):
    def test_small_gpu_and_cpu_histories_are_under_the_high_memory_plan(self):
        small_plan, cpu_plan, high_plan = _plans()
        self.assertEqual(small_plan["context_tokens"], 8192)
        self.assertEqual(cpu_plan["context_tokens"], 4096)
        self.assertGreaterEqual(high_plan["context_tokens"], 16384)
        small = context_budgets_for("local", small_plan)
        cpu = context_budgets_for("local", cpu_plan)
        high = context_budgets_for("local", high_plan)
        npu = context_budgets_for("npu", small_plan)
        self.assertLess(small["history_tokens"], high["history_tokens"])
        self.assertLess(cpu["history_tokens"], high["history_tokens"])
        self.assertLess(cpu["history_tokens"], small["history_tokens"])
        self.assertEqual(npu["history_tokens"], small["history_tokens"])
        self.assertLess(
            brief_chars_for_provider("local", small_plan),
            brief_chars_for_provider("local", high_plan),
        )
        self.assertLess(
            brief_chars_for_provider("local", cpu_plan),
            brief_chars_for_provider("local", high_plan),
        )
        self.assertLessEqual(brief_chars_for_provider("local", high_plan), 2500)
        self.assertGreaterEqual(brief_chars_for_provider("local", cpu_plan), 640)
        self.assertEqual(brief_chars_for_provider("openai", small_plan), 8000)
        for plan, fitted in ((small_plan, small), (cpu_plan, cpu), (high_plan, high)):
            window = int(plan["context_tokens"])
            self.assertGreater(fitted["reply_headroom_tokens"], 0)
            self.assertEqual(fitted["reply_headroom_tokens"], window // 4)
            self.assertLess(fitted["history_tokens"] + fitted["reply_headroom_tokens"], window)
            self.assertLessEqual(
                fitted["system_stable_tokens"]
                + fitted["system_dynamic_tokens"]
                + fitted["history_tokens"]
                + fitted["reply_headroom_tokens"]
                + fitted["user_turn_tokens"],
                window,
            )

    def test_a_passed_plan_does_not_load_hardware(self):
        small, _cpu, _high = _plans()

        def boom(*, allow_probe=True):
            raise AssertionError(f"hardware budget loaded allow_probe={allow_probe}")

        with patch("agents.hardware.inference_budget", side_effect=boom):
            fitted = context_budgets_for("local", small)
            chars = brief_chars_for_provider("npu", small)
            pack = assemble_turn_context(
                user_message="status?",
                provider="local",
                inference_plan=small,
                task_brief="TASK STATE (canonical brief): GOAL_NEEDLE_PARSER",
            )
        self.assertEqual(fitted["history_tokens"], pack.stats["budgets"]["history_tokens"])
        self.assertEqual(chars, brief_chars_for_provider("local", small))
        self.assertIn("GOAL_NEEDLE_PARSER", pack.system)

    def test_unreliable_or_missing_budget_keeps_the_default_history(self):
        default = context_budgets_for("openai")
        failed = plan_inference_budget(probe_ok=False, probe_error="sensor missing")
        self.assertFalse(failed["reliable"])
        self.assertEqual(failed["context_tokens"], 2048)
        self.assertEqual(context_budgets_for("local", failed)["history_tokens"], default["history_tokens"])
        self.assertEqual(brief_chars_for_provider("local", failed), 2500)
        self.assertNotIn("reply_headroom_tokens", context_budgets_for("local", failed))
        cloud = context_budgets_for("openai", failed)
        self.assertEqual(cloud["history_tokens"], default["history_tokens"])

        seen = {}

        def missing(*, allow_probe=True):
            seen["allow_probe"] = allow_probe
            if allow_probe:
                raise AssertionError("probe")
            raise RuntimeError("no hardware")

        with patch("agents.hardware.inference_budget", side_effect=missing):
            self.assertEqual(context_budgets_for("local")["history_tokens"], default["history_tokens"])
            self.assertEqual(brief_chars_for_provider("npu"), 2500)
        self.assertIn("allow_probe", seen)
        self.assertFalse(seen["allow_probe"])

        with patch("agents.hardware.inference_budget", return_value=None):
            self.assertEqual(context_budgets_for("local")["history_tokens"], default["history_tokens"])

    def test_a_small_window_keeps_the_brief_and_shrinks_dumps(self):
        _small, cpu, high = _plans()
        brief = "TASK STATE (canonical brief): GOAL_NEEDLE_PARSER\n" + "\n".join(
            f"later fact {i} " + ("pad " * 12) for i in range(30)
        )
        tool = "TOOL_DUMP_PREFIX " + ("z" * 5000) + " TOOL_DUMP_SUFFIX_NEEDLE"
        filler = "turn filler " * 30
        history = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": filler}
            for i in range(16)
        ]
        history[0] = {"role": "user", "content": filler + " HISTORY_DROPPED_NEEDLE"}
        history[-1] = {"role": "assistant", "content": "recent tail stays if it fits"}
        pack = assemble_turn_context(
            user_message="status?",
            history=history,
            tool_system=tool,
            task_brief=brief,
            task_brief_chars=8000,
            provider="local",
            inference_plan=cpu,
        )
        wide = assemble_turn_context(
            user_message="status?",
            history=history,
            tool_system=tool,
            task_brief=brief,
            provider="local",
            inference_plan=high,
        )
        self.assertIn("GOAL_NEEDLE_PARSER", pack.system)
        self.assertNotIn("TOOL_DUMP_SUFFIX_NEEDLE", pack.system)
        self.assertNotIn("HISTORY_DROPPED_NEEDLE", "\n".join(str(m.get("content") or "") for m in pack.history))
        self.assertLess(pack.system.find("GOAL_NEEDLE_PARSER"), len(pack.system))
        if "TOOL_DUMP_PREFIX" in pack.system:
            self.assertLess(pack.system.find("TOOL_DUMP_PREFIX"), pack.system.find("GOAL_NEEDLE_PARSER"))
        self.assertLessEqual(pack.stats["task_brief_chars"], cpu["context_tokens"] // 4)
        self.assertLess(pack.stats["budgets"]["history_tokens"], wide.stats["budgets"]["history_tokens"])
        self.assertLess(pack.stats["budgets"]["tool_tokens"], wide.stats["budgets"].get("tool_tokens", 900) or 900)
        hist_tokens = sum(estimate_tokens(str(m.get("content") or "")) for m in pack.history)
        used = pack.stats["system_tokens"] + hist_tokens + estimate_tokens(pack.user_message)
        self.assertLessEqual(used + pack.stats["budgets"]["reply_headroom_tokens"], cpu["context_tokens"])

        cloud = assemble_turn_context(
            user_message="status?",
            history=history,
            provider="openai",
            inference_plan=cpu,
        )
        self.assertEqual(cloud.stats["budgets"]["history_tokens"], context_budgets_for("openai")["history_tokens"])
        self.assertNotIn("reply_headroom_tokens", cloud.stats["budgets"])


class CodingFinishTests(unittest.TestCase):
    def _swe(self, *, verified: bool, verification: str, **extra) -> dict:
        payload = {
            "verified": verified,
            "executed": True,
            "attempted": True,
            "verification": verification,
            "completion": "verified" if verified else "executed",
        }
        return {
            "name": "swe_loop",
            "input": "fix parser.py",
            "result": json.dumps(payload),
            "verified": verified,
            "verification": verification,
            **extra,
        }

    def test_an_unverified_swe_result_does_not_finish_complete(self):
        rec = start_run(chat_id="fit-swe")
        done = finish_run(rec["run_id"], "complete", tool_used=self._swe(verified=False, verification="tests_failed"))
        self.assertNotEqual(done.get("status"), "complete")
        self.assertEqual(done.get("status"), "error")
        self.assertFalse(done.get("verified"))
        self.assertEqual(done.get("verification"), "tests_failed")

        prose = start_run(chat_id="fit-prose")
        text_only = finish_run(
            prose["run_id"],
            "verified-complete",
            tool_used={"name": "swe_loop", "result": "I verified the patch and all tests passed."},
        )
        self.assertNotEqual(text_only.get("status"), "complete")
        self.assertFalse(text_only.get("verified"))

        nested = start_run(chat_id="fit-nested")
        blob = finish_run(
            nested["run_id"],
            "complete",
            tool_used={
                "name": "swe",
                "result": json.dumps({"verified": False, "verification": "unverified_claim", "ok": True}),
            },
        )
        self.assertEqual(blob.get("status"), "error")
        self.assertEqual(blob.get("verification"), "unverified_claim")

        ok = start_run(chat_id="fit-ok")
        passed = finish_run(ok["run_id"], "complete", tool_used=self._swe(verified=True, verification="tests_passed"))
        self.assertEqual(passed.get("status"), "complete")
        self.assertTrue(passed.get("verified"))

    def test_a_chat_finish_without_a_coding_result_stays_complete(self):
        plain = start_run(chat_id="fit-chat")
        done = finish_run(plain["run_id"], "complete")
        self.assertEqual(done.get("status"), "complete")
        self.assertNotIn("verified", done)

        weather = start_run(chat_id="fit-weather")
        chat = finish_run(
            weather["run_id"],
            "complete",
            tool_used={"name": "weather", "input": "Seattle", "result": "I verified the forecast."},
        )
        self.assertEqual(chat.get("status"), "complete")
        self.assertNotIn("verified", chat)

    def test_cancel_still_wins_and_a_capped_run_stays_an_error_with_cost(self):
        from agents import run_control
        from agents.run_control import add_tokens

        rec = start_run(chat_id="fit-cancel")
        with run_control._LOCK:
            run_control._RUNS[rec["run_id"]]["cancel"].set()
        cancelled = finish_run(
            rec["run_id"],
            "complete",
            tool_used=self._swe(verified=False, verification="tests_failed"),
        )
        self.assertEqual(cancelled.get("status"), "cancelled")

        with (
            patch("config.get_llm_provider", return_value="openai"),
            patch("agents.models.effort.capability", return_value={"model": "gpt-5.4"}),
            patch("agents.tasks.update_task") as updated,
        ):
            capped = start_run(chat_id="fit-cap", task_id="fit-task")
            add_tokens(capped["run_id"], 1_000_000, 0)
            done = finish_run(
                capped["run_id"],
                "complete",
                tool_used=self._swe(verified=True, verification="tests_passed"),
            )
        self.assertEqual(done.get("status"), "error")
        # F18: gpt-5.4 list rate is $2.50/M in (not the legacy flat $0.50).
        self.assertEqual(done.get("usd"), 2.5)
        self.assertEqual(recent_costs()[-1]["tokens_used"], 1_000_000)
        self.assertEqual(recent_costs()[-1]["run_id"], capped["run_id"])
        self.assertEqual(updated.call_args.kwargs["cost_usd"], 2.5)

        paused = start_run(chat_id="fit-pause")
        held = finish_run(
            paused["run_id"],
            "complete",
            tool_used=self._swe(verified=False, verification="paused", ask=True),
        )
        self.assertEqual(held.get("status"), "blocked")
        self.assertNotEqual(held.get("status"), "complete")


def _child_status(run_id: str, child_id: str) -> str:
    children = (get_run(run_id) or {}).get("children") or []
    row = next(item for item in children if item.get("id") == child_id)
    return str(row.get("status") or "")


class SpecialistChildTests(CodingFinishTests):
    def test_an_unverified_swe_child_is_not_stored_complete(self):
        rec = start_run(chat_id="fit-child-swe")
        rid = rec["run_id"]
        failed = register_child(rid, name="swe", agent="coding", line="fix parser")
        self.assertEqual(
            finish_child(
                rid,
                failed,
                "complete",
                tool_used=self._swe(verified=False, verification="tests_failed"),
            ),
            "error",
        )
        self.assertEqual(_child_status(rid, failed), "error")

        prose = register_child(rid, name="swe", agent="coding", line="claim")
        self.assertNotEqual(
            finish_child(
                rid,
                prose,
                "verified-complete",
                tool_used={"name": "swe_loop", "result": "I verified the patch and all tests passed."},
            ),
            "complete",
        )
        self.assertEqual(_child_status(rid, prose), "error")

        ok_bit = register_child(rid, name="swe", agent="coding", line="ok bit")
        self.assertEqual(
            finish_child(
                rid,
                ok_bit,
                "complete",
                tool_used={
                    "name": "swe",
                    "result": json.dumps({"verified": False, "verification": "unverified_claim", "ok": True}),
                },
            ),
            "error",
        )

        passed = register_child(rid, name="swe", agent="coding", line="green")
        self.assertEqual(
            finish_child(
                rid,
                passed,
                "complete",
                tool_used=self._swe(verified=True, verification="tests_passed"),
            ),
            "complete",
        )
        self.assertEqual(_child_status(rid, passed), "complete")

    def test_blocked_approval_stays_blocked_and_other_children_do_not_change(self):
        rec = start_run(chat_id="fit-child-other")
        rid = rec["run_id"]
        waiting = register_child(rid, name="swe", agent="coding", line="approve")
        self.assertEqual(
            finish_child(
                rid,
                waiting,
                "blocked",
                tool_used=self._swe(verified=False, verification="tests_failed", pending_approval=True),
            ),
            "blocked",
        )
        self.assertNotEqual(_child_status(rid, waiting), "error")

        paused = register_child(rid, name="swe", agent="coding", line="pause")
        self.assertEqual(
            finish_child(
                rid,
                paused,
                "complete",
                tool_used=self._swe(verified=False, verification="paused", pending_approval=True),
            ),
            "blocked",
        )

        finance = register_child(rid, name="quote", agent="finance", line="AAPL")
        self.assertEqual(
            finish_child(
                rid,
                finance,
                "complete",
                tool_used={"name": "finance", "result": "AAPL 100. I verified the quote."},
            ),
            "complete",
        )
        weather = register_child(rid, name="weather", agent="chat", line="Seattle")
        self.assertEqual(
            finish_child(
                rid,
                weather,
                "complete",
                tool_used={"name": "weather", "input": "Seattle", "result": "I verified the forecast."},
            ),
            "complete",
        )
        chat = register_child(rid, name="chat", agent="chat", line="hello")
        self.assertEqual(finish_child(rid, chat, "complete"), "complete")

        from agents import run_control

        cancelled_run = start_run(chat_id="fit-child-cancel")
        cid = cancelled_run["run_id"]
        child = register_child(cid, name="swe", agent="coding", line="stop")
        with run_control._LOCK:
            run_control._RUNS[cid]["cancel"].set()
        self.assertEqual(
            finish_child(
                cid,
                child,
                "complete",
                tool_used=self._swe(verified=False, verification="tests_failed"),
            ),
            "cancelled",
        )

    def test_the_router_writes_the_child_from_the_coding_tool(self):
        import asyncio

        from agents.router import _run_agent_plan_body

        def run(tool, reply, *, runtime="coding", skill="code-task", goal="Fix parser.py"):
            rec = start_run(chat_id="")
            rid = rec["run_id"]

            def fake(goal, skill_name="", **kwargs):
                return reply, tool

            with patch("agents.skill_subagent.run_subagent", side_effect=fake):
                asyncio.run(
                    _run_agent_plan_body(
                        {
                            "message": goal,
                            "api_key": "k",
                            "provider": "openai",
                            "run_id": rid,
                            "supervisor_decision": {
                                "agents": [{"tool": runtime, "skill": skill, "goal": goal}],
                            },
                        }
                    )
                )
            children = (get_run(rid) or {}).get("children") or []
            self.assertEqual(len(children), 1)
            return children[0]["status"]

        self.assertEqual(
            run(self._swe(verified=False, verification="tests_failed"), "The tests passed."),
            "error",
        )
        self.assertEqual(
            run(self._swe(verified=True, verification="tests_passed"), "The tests passed."),
            "complete",
        )
        self.assertEqual(
            run(
                {"name": "finance", "result": "AAPL 100"},
                "AAPL is 100.",
                runtime="finance",
                skill="market-data",
                goal="Quote AAPL",
            ),
            "complete",
        )
        self.assertEqual(
            run(
                {"pending_approval": True, "result": {"ok": False, "pending_approval": True}},
                "Awaiting user confirmation",
            ),
            "blocked",
        )

    def test_a_stopped_unverified_swe_step_is_not_stored_complete(self):
        """A latched stop must not store the plan, the thread, or the task as done."""
        import asyncio
        import tempfile
        from pathlib import Path

        from agents.agent_state import begin_run
        from agents.run_control import cancel_run
        from agents.router import _run_agent_plan_body
        from agents.tasks import get_task

        success = {"complete", "completed", "finished", "success", "done"}

        def stored(reason: str, *, verified: bool = False, cancel: bool = False, phase: str = "finished") -> dict:
            import agents.tasks as tasks

            tasks._PATH = None
            tasks._CACHE = None
            tasks._CACHE_STAMP = None
            chat = f"fit-stop-{reason}-{int(verified)}-{int(cancel)}"
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                with (
                    patch("agents.tasks.data_root", return_value=root),
                    patch("agents.tasks.chats_dir", return_value=root / "chats"),
                    patch("agents.agent_state.chats_dir", return_value=root / "chats"),
                ):
                    rec = start_run(chat_id=chat)
                    rid = rec["run_id"]
                    agents = [{"tool": "coding", "skill": "code-task", "goal": "Fix pkg.py"}]
                    ast = begin_run(chat, {"goal": "Fix pkg.py"}, agents, run_id=rid)

                    def fake(goal, skill_name="", **kwargs):
                        if cancel:
                            cancel_run(rid, "user_stop")
                        payload = {
                            "verified": verified,
                            "executed": True,
                            "attempted": True,
                            "completion": "verified" if verified else "executed",
                            "verification": reason,
                            "changed": ["pkg.py"],
                            "tests": {"passed": bool(verified)},
                            "ok": True,
                            "phase": phase,
                        }
                        tool = {
                            "name": "swe_loop",
                            "input": "Fix pkg.py",
                            "result": json.dumps(payload),
                            "verified": verified,
                            "verification": reason,
                        }
                        return "The tests failed.", tool

                    with patch("agents.skill_subagent.run_subagent", side_effect=fake):
                        out = asyncio.run(
                            _run_agent_plan_body(
                                {
                                    "message": "Fix pkg.py",
                                    "api_key": "k",
                                    "provider": "openai",
                                    "run_id": rid,
                                    "chat_id": chat,
                                    "agent_state": ast,
                                    "supervisor_decision": {"agents": agents},
                                }
                            )
                        )
                    parent = finish_run(rid, "complete", tool_used=out.get("tool_used"))
                    task = get_task(ast.get("task_id") or "")
                    plan = (out.get("agent_state") or {}).get("plan") or []
                    child = ((get_run(rid) or {}).get("children") or [{}])[0]
                    return {
                        "child": child.get("status"),
                        "step": plan[0].get("status") if plan else None,
                        "thread": (out.get("agent_state") or {}).get("status"),
                        "task": None if not task else task.get("status"),
                        "run": None if not parent else parent.get("status"),
                    }

        try:
            for reason in ("tests_failed", "no_suite_clean", "unverified_edit", "unverified_claim"):
                stopped = stored(reason, cancel=True, phase="finished")
                self.assertEqual(stopped["child"], "cancelled", reason)
                self.assertEqual(stopped["run"], "cancelled", reason)
                self.assertEqual(stopped["step"], "cancelled", reason)
                self.assertEqual(stopped["task"], "cancelled", reason)
                self.assertNotIn(stopped["thread"], success, reason)
                self.assertNotIn(stopped["step"], success, reason)
                self.assertNotIn(stopped["task"], success, reason)

            failed = stored("tests_failed", cancel=False, phase="failed")
            self.assertEqual(failed["child"], "error")
            self.assertEqual(failed["step"], "error")
            self.assertEqual(failed["task"], "error")
            self.assertEqual(failed["run"], "error")
            self.assertNotIn(failed["thread"], success)

            passed = stored("tests_passed", verified=True, cancel=False, phase="finished")
            self.assertEqual(passed["child"], "complete")
            self.assertEqual(passed["step"], "complete")
            self.assertEqual(passed["task"], "complete")
            self.assertEqual(passed["run"], "complete")

            stopped_pass = stored("tests_passed", verified=True, cancel=True, phase="finished")
            self.assertEqual(stopped_pass["child"], "cancelled")
            self.assertEqual(stopped_pass["run"], "cancelled")
            self.assertEqual(stopped_pass["step"], "cancelled")
            self.assertEqual(stopped_pass["task"], "cancelled")
            self.assertNotIn(stopped_pass["thread"], success)

            paused = stored("paused", cancel=False, phase="paused")
            self.assertEqual(paused["child"], "blocked")
            self.assertEqual(paused["step"], "blocked")
            self.assertEqual(paused["task"], "blocked")
            self.assertEqual(paused["run"], "blocked")
        finally:
            import agents.tasks as tasks

            tasks._PATH = None
            tasks._CACHE = None
            tasks._CACHE_STAMP = None


class LinkedFolderFitTests(unittest.TestCase):
    def test_a_large_folder_read_stays_inside_a_4096_token_local_window(self):
        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        brief = "TASK STATE (canonical brief): GOAL_NEEDLE_PARSER"
        line = "folder fact: alpha beta gamma delta epsilon.\n"
        folder = (
            "LINKED FOLDER (read from disk on this turn).\n"
            "FOLDER_HEAD_NEEDLE\n"
            + (line * 2500)
            + "FOLDER_TAIL_NEEDLE\n"
        )
        pack = assemble_turn_context(
            user_message="what's in file 1?",
            tool_system=folder,
            task_brief=brief,
            provider="local",
            inference_plan=cpu,
        )
        hist_tokens = sum(estimate_tokens(str(item.get("content") or "")) for item in pack.history)
        fitted = pack.stats["system_tokens"] + hist_tokens + (cpu["context_tokens"] // 4) + 256
        self.assertIn("GOAL_NEEDLE_PARSER", pack.system)
        self.assertNotIn("FOLDER_TAIL_NEEDLE", pack.system)
        self.assertIn("[truncated]", pack.system)
        self.assertLessEqual(fitted, cpu["context_tokens"])
        if "FOLDER_HEAD_NEEDLE" in pack.system:
            self.assertLess(pack.system.find("FOLDER_HEAD_NEEDLE"), pack.system.find("GOAL_NEEDLE_PARSER"))

        cloud = assemble_turn_context(
            user_message="what's in file 1?",
            tool_system=folder,
            task_brief=brief,
            provider="openai",
            inference_plan=cpu,
        )
        self.assertIn("FOLDER_HEAD_NEEDLE", cloud.system)
        self.assertNotIn("FOLDER_TAIL_NEEDLE", cloud.system)
        self.assertIn("GOAL_NEEDLE_PARSER", cloud.system)
        start = cloud.system.find("LINKED FOLDER")
        brief_at = cloud.system.rfind("TASK STATE (canonical brief):")
        chunk = cloud.system[start:brief_at].strip()
        self.assertLessEqual(estimate_tokens(chunk), _LINKED_FOLDER_TOKENS)
        self.assertGreater(estimate_tokens(chunk), 2000)

        failed = plan_inference_budget(probe_ok=False, probe_error="sensor missing")
        loose = assemble_turn_context(
            user_message="what's in file 1?",
            tool_system=folder,
            task_brief=brief,
            provider="local",
            inference_plan=failed,
        )
        loose_start = loose.system.find("LINKED FOLDER")
        loose_brief = loose.system.rfind("TASK STATE (canonical brief):")
        loose_chunk = loose.system[loose_start:loose_brief].strip()
        self.assertIn("FOLDER_HEAD_NEEDLE", loose.system)
        self.assertNotIn("FOLDER_TAIL_NEEDLE", loose.system)
        self.assertLessEqual(estimate_tokens(loose_chunk), _LINKED_FOLDER_TOKENS)
        self.assertGreater(estimate_tokens(loose_chunk), 2000)


class ReplyHeadroomCapTests(unittest.TestCase):
    def test_reply_headroom_caps_local_new_tokens(self):
        small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        self.assertEqual(small["context_tokens"], 8192)
        wide = {"reliable": True, "context_tokens": 16384}
        self.assertEqual(clamp_local_new_tokens(1024, provider="local", inference_plan=cpu), 1024)
        self.assertEqual(clamp_local_new_tokens(4096, provider="local", inference_plan=cpu), 1024)
        self.assertEqual(clamp_local_new_tokens(4096, provider="npu", inference_plan=cpu), 1024)
        self.assertEqual(clamp_local_new_tokens(4096, provider="local", inference_plan=small), 2048)
        self.assertEqual(clamp_local_new_tokens(8192, provider="local", inference_plan=wide), 4096)
        self.assertEqual(clamp_local_new_tokens(128, provider="local", inference_plan=cpu), 128)
        self.assertEqual(clamp_local_new_tokens(32, provider="npu", inference_plan=cpu), 32)

    def test_unreliable_or_missing_plan_leaves_the_callers_number(self):
        failed = plan_inference_budget(probe_ok=False, probe_error="sensor missing")
        self.assertFalse(failed["reliable"])
        self.assertEqual(clamp_local_new_tokens(4096, provider="local", inference_plan=failed), 4096)
        self.assertEqual(clamp_local_new_tokens(128, provider="npu", inference_plan=failed), 128)
        tiny = {"reliable": True, "context_tokens": 256}
        self.assertEqual(clamp_local_new_tokens(1800, provider="local", inference_plan=tiny), 1800)
        self.assertEqual(clamp_local_new_tokens(1800, provider="local", inference_plan=[]), 1800)
        self.assertEqual(clamp_local_new_tokens(1800, provider="local", inference_plan="nope"), 1800)

        seen = []

        def missing(*, allow_probe=True):
            seen.append(allow_probe)
            if allow_probe:
                raise AssertionError("probe")
            raise RuntimeError("no hardware")

        with patch("agents.hardware.inference_budget", side_effect=missing):
            self.assertEqual(clamp_local_new_tokens(1800, provider="local"), 1800)
            self.assertEqual(clamp_local_new_tokens(1800, provider="npu"), 1800)
        self.assertEqual(seen, [False, False])

        with patch("agents.hardware.inference_budget", return_value=None):
            self.assertEqual(clamp_local_new_tokens(900, provider="local"), 900)

    def test_a_passed_plan_does_not_load_hardware(self):
        _small, cpu, _high = _plans()

        def boom(*, allow_probe=True):
            raise AssertionError(f"hardware budget loaded allow_probe={allow_probe}")

        with patch("agents.hardware.inference_budget", side_effect=boom):
            self.assertEqual(clamp_local_new_tokens(4096, provider="local", inference_plan=cpu), 1024)
            self.assertEqual(clamp_local_new_tokens(4096, provider="openai", inference_plan=cpu), 4096)

    def test_a_cloud_provider_is_not_capped(self):
        _small, cpu, _high = _plans()
        for provider in ("openai", "xai", "anthropic", "deepseek", "glm", "kimi"):
            self.assertEqual(
                clamp_local_new_tokens(8192, provider=provider, inference_plan=cpu),
                8192,
            )

        def boom(*, allow_probe=True):
            raise AssertionError("cloud lookup")

        with patch("agents.hardware.inference_budget", side_effect=boom):
            from agents.models import chat_completion_limit_kwargs

            self.assertEqual(
                chat_completion_limit_kwargs("openai", "gpt-4o", 4096),
                {"max_tokens": 4096},
            )
            self.assertEqual(
                chat_completion_limit_kwargs("openai", "gpt-5.4", 4096),
                {"max_completion_tokens": 4096},
            )
            self.assertEqual(clamp_local_new_tokens(4096, provider="openai"), 4096)

    def test_chat_max_tokens_for_local_and_npu_use_the_cap(self):
        small, cpu, _high = _plans()
        from agents.models import chat_completion_limit_kwargs
        from agents.models.local_client import chat_completion_limit_kwargs as local_limit
        from agents.models.npu_client import chat_completion_limit_kwargs as npu_limit

        with patch("agents.hardware.inference_budget", return_value=cpu) as budget:
            self.assertEqual(chat_completion_limit_kwargs("local", "local", 4096), {"max_tokens": 1024})
            self.assertEqual(chat_completion_limit_kwargs("local", "local", 1024), {"max_tokens": 1024})
            self.assertEqual(chat_completion_limit_kwargs("local", "local", 128), {"max_tokens": 128})
            self.assertEqual(local_limit("local", "local", 4096), {"max_tokens": 1024})
            self.assertEqual(npu_limit("npu", "phi", 4096), {"max_tokens": 1024})
            self.assertEqual(npu_limit("openai", "phi", 4096), {"max_tokens": 4096})
            for call in budget.call_args_list:
                self.assertFalse(call.kwargs.get("allow_probe", True))

        with patch("agents.hardware.inference_budget", return_value=small):
            self.assertEqual(chat_completion_limit_kwargs("npu", "phi", 4096), {"max_tokens": 2048})

        failed = plan_inference_budget(probe_ok=False, probe_error="sensor missing")
        with patch("agents.hardware.inference_budget", return_value=failed):
            self.assertEqual(chat_completion_limit_kwargs("local", "local", 4096), {"max_tokens": 4096})

    def test_llama_completions_send_the_capped_count(self):
        from types import SimpleNamespace

        from agents import local_models as lm
        from agents.llama_cpp_bin import completion_max_tokens

        _small, cpu, _high = _plans()
        failed = plan_inference_budget(probe_ok=False, probe_error="sensor missing")
        with (
            patch("agents.llama_cpp_bin.start_server", side_effect=AssertionError("start_server")),
            patch("agents.llama_cpp_bin.ensure_binary", side_effect=AssertionError("ensure_binary")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            patch("agents.hardware.inference_budget", side_effect=AssertionError("budget")),
        ):
            self.assertEqual(completion_max_tokens(4096, inference_plan=cpu), 1024)
            self.assertEqual(completion_max_tokens(1024, inference_plan=cpu), 1024)
            self.assertEqual(completion_max_tokens(128, inference_plan=cpu), 128)
            self.assertEqual(completion_max_tokens(4096, inference_plan=failed), 4096)

        class FakeLlama:
            def __init__(self):
                self.kwargs = None

            def create_chat_completion(self, **kwargs):
                self.kwargs = kwargs
                if kwargs.get("stream"):
                    return iter(
                        [{"choices": [{"delta": {"content": "ok"}}]}]
                    )
                return {"choices": [{"message": {"content": "ok"}}]}

        bucket = []

        class FakeCompletions:
            def create(self, **kwargs):
                bucket.append(kwargs)
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))])

        class FakeClient:
            def __init__(self, *args, **kwargs):
                self.chat = SimpleNamespace(completions=FakeCompletions())

        old_runtime = dict(lm._RUNTIME)
        old_job = dict(lm._JOB)
        llama = FakeLlama()
        try:
            lm._RUNTIME["llm"] = llama
            lm._RUNTIME["backend"] = "llama_cpp"
            lm._RUNTIME["model_id"] = "smol"
            with (
                patch.object(lm, "ensure_ready", side_effect=AssertionError("ensure_ready")),
                patch.object(lm, "_generation_cancelled", return_value=False),
                patch("agents.hardware.inference_budget", return_value=cpu) as budget,
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
                patch("agents.llama_cpp_bin.start_server", side_effect=AssertionError("start_server")),
            ):
                self.assertEqual("".join(lm.generate_chat([{"role": "user", "content": "hi"}], max_tokens=4096)), "ok")
                self.assertEqual(llama.kwargs["max_tokens"], 1024)
                self.assertEqual("".join(lm.generate_chat([{"role": "user", "content": "hi"}], max_tokens=128)), "ok")
                self.assertEqual(llama.kwargs["max_tokens"], 128)
                for call in budget.call_args_list:
                    self.assertIs(call.kwargs.get("allow_probe"), False)

            lm._RUNTIME["backend"] = "llama_server"
            lm._RUNTIME["llm"] = {"base_url": "http://127.0.0.1:9/v1"}
            bucket.clear()
            with (
                patch.object(lm, "ensure_ready", return_value=None),
                patch.object(lm, "_generation_cancelled", return_value=False),
                patch("agents.llama_cpp_bin.server_process_alive", return_value=True),
                patch("agents.llama_cpp_bin.wait_until_ready", return_value=True),
                patch("openai.OpenAI", FakeClient),
                patch("agents.hardware.inference_budget", return_value=cpu),
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
                patch("agents.llama_cpp_bin.start_server", side_effect=AssertionError("start_server")),
            ):
                self.assertEqual("".join(lm.generate_chat([{"role": "user", "content": "hi"}], max_tokens=4096)), "ok")
                self.assertEqual(bucket[-1]["max_tokens"], 1024)
                self.assertEqual("".join(lm.generate_chat([{"role": "user", "content": "hi"}], max_tokens=128)), "ok")
                self.assertEqual(bucket[-1]["max_tokens"], 128)
        finally:
            lm._RUNTIME.clear()
            lm._RUNTIME.update(old_runtime)
            lm._JOB.clear()
            lm._JOB.update(old_job)

    def test_npu_completion_sends_the_capped_count(self):
        from agents.models.npu_client import _Completions

        _small, cpu, _high = _plans()
        seen = {}

        def fake_completion(messages, *, max_tokens):
            seen["max_tokens"] = max_tokens
            return "ok"

        with (
            patch("agents.geniex_bin.completion_or_none", fake_completion),
            patch("agents.hardware.inference_budget", return_value=cpu),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            out = _Completions().create(messages=[{"role": "user", "content": "hi"}], max_tokens=4096)
            self.assertEqual(seen["max_tokens"], 1024)
            self.assertEqual(out.choices[0].message.content, "ok")
            _Completions().create(messages=[{"role": "user", "content": "hi"}], max_tokens=128)
            self.assertEqual(seen["max_tokens"], 128)

        failed = plan_inference_budget(probe_ok=False, probe_error="sensor missing")
        with patch("agents.geniex_bin.completion_or_none", fake_completion), patch(
            "agents.hardware.inference_budget", return_value=failed
        ):
            _Completions().create(messages=[{"role": "user", "content": "hi"}], max_tokens=3000)
            self.assertEqual(seen["max_tokens"], 3000)


class RuntimeBudgetSurfaceTests(unittest.TestCase):
    def test_runtime_payloads_include_the_budget_fields(self):
        import asyncio

        _small, cpu, _high = _plans()
        failed = plan_inference_budget(probe_ok=False, probe_error="sensor missing")
        with patch("agents.hardware.inference_budget", return_value=cpu) as budget:
            fields = public_inference_budget()
            for call in budget.call_args_list:
                self.assertIs(call.kwargs.get("allow_probe"), False)
        self.assertEqual(list(fields), list(PUBLIC_INFERENCE_BUDGET_KEYS))
        for key in PUBLIC_INFERENCE_BUDGET_KEYS:
            self.assertEqual(fields[key], cpu[key])
        self.assertEqual(fields["device"], "cpu")
        self.assertNotIn("tokens/sec", str(fields["notes"]).lower())
        self.assertNotRegex(str(fields["notes"]), r"GPU is active|GPU in use")

        from agents import local_models as lm

        old_runtime = dict(lm._RUNTIME)
        try:
            lm._RUNTIME["llm"] = None
            lm._RUNTIME["backend"] = None
            lm._RUNTIME.pop("inference_budget", None)
            with (
                patch.object(lm, "llama_server_available", return_value=False),
                patch("agents.hardware.inference_budget", return_value=failed) as budget,
            ):
                status = lm.runtime_status()
                for call in budget.call_args_list:
                    self.assertIs(call.kwargs.get("allow_probe"), False)
        finally:
            lm._RUNTIME.clear()
            lm._RUNTIME.update(old_runtime)
        carried = status["inference_budget"]
        for key in PUBLIC_INFERENCE_BUDGET_KEYS:
            self.assertEqual(carried[key], failed[key])
        self.assertEqual(carried["device"], "cpu")
        self.assertFalse(carried["reliable"])
        self.assertIn("no GPU offload", carried["notes"])
        self.assertNotRegex(carried["notes"], r"GPU is active|GPU in use|tokens/sec")

        from main import api_get_runtime

        with (
            patch("agents.hardware.hardware_snapshot", return_value={"probe": "ready", "system_ram_gb": 16}),
            patch("agents.hardware.inference_budget", return_value=cpu),
        ):
            payload = asyncio.run(api_get_runtime())
        shown = payload["inference_budget"]
        for key in PUBLIC_INFERENCE_BUDGET_KEYS:
            self.assertEqual(shown[key], cpu[key])
        self.assertEqual(shown["device"], "cpu")
        line = (
            f"{shown['device']} · context cap {shown['context_tokens']} · "
            f"{shown['max_concurrent_local_slots']} slot · {shown['notes']}"
        )
        self.assertTrue(line.startswith("cpu · context cap "))
        self.assertNotRegex(line, r"GPU is active|GPU in use|tokens/sec")


def _oversized_swe_history() -> list[dict]:
    """A short canonical brief, a long task body, and three large tool results."""
    brief = "TASK STATE (canonical brief): GOAL_NEEDLE_SWE\nGoal: keep the parser."
    first = brief + "\n\n" + ("G" * 15000)
    older_a = "Tool result for read_file:\nOLDER_TOOL_MARKER_A\n" + ("A" * 12000)
    older_b = "Tool result for grep:\nOLDER_TOOL_MARKER_B\n" + ("B" * 12000)
    latest = (
        "Tool result for read_file:\nLATEST_TOOL_MARKER\n"
        + ("C" * 5000)
        + "\nLATEST_TAIL_MARKER"
    )
    return [
        {"role": "user", "content": first},
        {"role": "assistant", "content": '{"tool":"read_file","args":{"path":"a.py"}}'},
        {"role": "user", "content": older_a},
        {"role": "assistant", "content": '{"tool":"grep","args":{"pattern":"needle"}}'},
        {"role": "user", "content": older_b},
        {"role": "assistant", "content": '{"tool":"read_file","args":{"path":"b.py"}}'},
        {"role": "user", "content": latest},
    ]


def _swe_blob(messages: list[dict]) -> str:
    return "\n".join(str(item.get("content") or "") for item in messages)


def _swe_tokens(messages: list[dict]) -> int:
    return sum(estimate_tokens(str(item.get("content") or "")) for item in messages)


class SweHistoryFitTests(unittest.TestCase):
    def test_a_4096_local_plan_drops_older_tool_results_and_keeps_the_brief(self):
        from agents.swe_loop import _CRITIC_RETRIES, _INLINE_RESULT, _MAX_STEPS, fit_swe_messages

        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        self.assertGreaterEqual(_MAX_STEPS, 36)
        self.assertGreaterEqual(_CRITIC_RETRIES, 2)
        self.assertGreaterEqual(_INLINE_RESULT, 12_000)
        messages = _oversized_swe_history()
        snapshot = [dict(item) for item in messages]
        window = 4096
        headroom = window // 4

        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            fitted = fit_swe_messages(messages, provider="local", inference_plan=cpu)
            npu = fit_swe_messages(messages, provider="npu", inference_plan=cpu)
        self.assertEqual(messages, snapshot)
        blob = _swe_blob(fitted)
        self.assertIn("GOAL_NEEDLE_SWE", blob)
        self.assertIn("LATEST_TOOL_MARKER", blob)
        self.assertIn("LATEST_TAIL_MARKER", blob)
        self.assertNotIn("OLDER_TOOL_MARKER_A", blob)
        self.assertNotIn("OLDER_TOOL_MARKER_B", blob)
        self.assertIn("[truncated]", blob)
        self.assertLessEqual(_swe_tokens(fitted) + headroom, window)
        self.assertLess(_swe_tokens(fitted), _swe_tokens(messages))
        self.assertEqual(_swe_blob(npu), blob)
        self.assertTrue(all("verified" not in item for item in fitted))

        short = [{"role": "user", "content": "TASK STATE (canonical brief): GOAL_NEEDLE_SWE"}]
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            self.assertIs(fit_swe_messages(short, provider="local", inference_plan=cpu), short)

        system = "S" * 5400
        self.assertEqual(estimate_tokens(system), 1800)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            fat = fit_swe_messages(messages, provider="Local", system=system, inference_plan=cpu)
        fat_blob = _swe_blob(fat)
        self.assertIn("GOAL_NEEDLE_SWE", fat_blob)
        self.assertIn("LATEST_TOOL_MARKER", fat_blob)
        self.assertNotIn("LATEST_TAIL_MARKER", fat_blob)
        self.assertNotIn("OLDER_TOOL_MARKER_A", fat_blob)
        self.assertNotIn("OLDER_TOOL_MARKER_B", fat_blob)
        self.assertIn("[truncated]", fat_blob)
        self.assertLessEqual(estimate_tokens(system) + _swe_tokens(fat) + headroom, window)

        # A system that already uses the window still keeps the brief and the latest marker.
        huge = "H" * 12000
        self.assertGreater(estimate_tokens(huge) + headroom, window)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            over = fit_swe_messages(messages, provider="local", system=huge, inference_plan=cpu)
        over_blob = _swe_blob(over)
        self.assertIn("GOAL_NEEDLE_SWE", over_blob)
        self.assertIn("LATEST_TOOL_MARKER", over_blob)
        self.assertNotIn("OLDER_TOOL_MARKER_A", over_blob)
        self.assertNotIn("OLDER_TOOL_MARKER_B", over_blob)
        self.assertIn("[truncated]", over_blob)

    def test_openai_history_is_not_clipped(self):
        from agents.swe_loop import fit_swe_messages

        _small, cpu, _high = _plans()
        messages = _oversized_swe_history()
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            same = fit_swe_messages(messages, provider="openai", system="S" * 5400, inference_plan=cpu)
        self.assertIs(same, messages)
        self.assertIn("OLDER_TOOL_MARKER_A", _swe_blob(same))
        self.assertIn("OLDER_TOOL_MARKER_B", _swe_blob(same))
        self.assertNotIn("[truncated]", _swe_blob(same))

    def test_an_unreliable_or_failed_plan_does_not_clip(self):
        from agents.swe_loop import fit_swe_messages

        messages = _oversized_swe_history()
        failed = plan_inference_budget(probe_ok=False, probe_error="sensor missing")
        self.assertFalse(failed["reliable"])
        self.assertEqual(failed["context_tokens"], 2048)
        self.assertIs(fit_swe_messages(messages, provider="local", inference_plan=failed), messages)
        self.assertIs(
            fit_swe_messages(
                messages,
                provider="npu",
                inference_plan={"reliable": True, "context_tokens": 256},
            ),
            messages,
        )
        self.assertIs(fit_swe_messages(messages, provider="local", inference_plan="nope"), messages)
        with patch("agents.hardware.inference_budget", side_effect=RuntimeError("sensor")):
            self.assertIs(fit_swe_messages(messages, provider="local"), messages)
        self.assertIn("OLDER_TOOL_MARKER_A", _swe_blob(messages))

        _small, cpu, _high = _plans()
        seen: list[bool] = []

        def budget(*, allow_probe=True):
            seen.append(bool(allow_probe))
            return cpu

        with patch("agents.hardware.inference_budget", side_effect=budget):
            fitted = fit_swe_messages(messages, provider="npu")
        self.assertEqual(seen, [False])
        self.assertNotIn("OLDER_TOOL_MARKER_A", _swe_blob(fitted))
        self.assertIn("GOAL_NEEDLE_SWE", _swe_blob(fitted))

    def test_the_swe_loop_fits_local_history_before_the_model_call(self):
        import json
        import shutil
        import tempfile
        from contextlib import ExitStack
        from pathlib import Path

        from agents.execution_policy import harness_write_scope
        from agents.swe_loop import fit_swe_messages, run_swe_loop

        root = Path(tempfile.mkdtemp(prefix="prom-swe-fit-"))
        seen: dict = {}
        probes: list[bool] = []
        real = fit_swe_messages

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        def spy(messages, **kwargs):
            seen["provider"] = kwargs.get("provider")
            seen["system"] = kwargs.get("system") or ""
            seen["messages"] = messages
            return real(messages, **kwargs)

        def fake_llm(*args, **_kwargs):
            seen["llm_messages"] = args[3] if len(args) > 3 else None
            system = args[2] if len(args) > 2 else ""
            if "strict code critic" in str(system):
                return '{"score": 1.0, "passed": true, "issues": [], "retry_instructions": ""}'
            return json.dumps({"tool": "finish", "args": {"summary": "Implemented the feature."}})

        try:
            (root / "pkg.py").write_text("value = 1\n", encoding="utf-8")
            with ExitStack() as stack:
                stack.enter_context(harness_write_scope(True))
                stack.enter_context(patch("agents.subagents.run_explore", return_value={"files": [], "summary": ""}))
                stack.enter_context(patch("tools.github_issues.fetch_issue", return_value={"ok": False}))
                stack.enter_context(patch("agents.swe_loop.syntax_check_python", return_value={"ok": True}))
                stack.enter_context(
                    patch("agents.swe_loop.lsp_check_python", return_value={"ok": True, "diagnostics": []})
                )
                stack.enter_context(patch("tools.office_check.office_finish_block", return_value=None))
                stack.enter_context(patch("tools.office_check.office_changed_reports", return_value=[]))
                stack.enter_context(patch("agents.run_control.current_chat_id", return_value=""))
                stack.enter_context(patch("agents.hardware.inference_budget", side_effect=budget))
                stack.enter_context(patch("agents.local_models.load_model", side_effect=AssertionError("load_model")))
                stack.enter_context(patch("agents.swe_loop.fit_swe_messages", side_effect=spy))
                stack.enter_context(patch("agents.swe_loop._llm_json", side_effect=fake_llm))
                stack.enter_context(
                    patch(
                        "agents.swe_loop.critic_evaluate",
                        return_value={"passed": True, "score": 1, "issues": [], "retry_instructions": ""},
                    )
                )
                _reply, tool = run_swe_loop(
                    "add a helper in pkg.py",
                    str(root),
                    api_key="test",
                    provider="local",
                    apply_writes=False,
                    max_steps=2,
                )
            self.assertEqual(seen.get("provider"), "local")
            self.assertGreater(len(seen.get("system") or ""), 500)
            self.assertIs(seen.get("llm_messages"), seen.get("messages"))
            self.assertTrue(probes)
            self.assertTrue(all(flag is False for flag in probes))
            self.assertFalse(tool.get("verified"))
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_compaction_keeps_a_brief_the_task_line_does_not_carry(self):
        from agents.swe_loop import swe_history_compact

        first = (
            "TASK STATE (canonical brief): GOAL_NEEDLE_SWE\n"
            "- Pending: keep the brief\n\n"
            "Coding-benchmark task (not a real production system):\n"
            "fix parser.py"
        )
        text = swe_history_compact(first, "fix parser.py", "[]", "parser.py")
        self.assertIn("GOAL_NEEDLE_SWE", text)
        self.assertIn("keep the brief", text)
        self.assertIn("fix parser.py", text)
        self.assertIn("parser.py", text)
        self.assertLess(text.find("GOAL_NEEDLE_SWE"), text.find("Earlier steps compacted"))

        plain = swe_history_compact("Coding-benchmark task\nfix parser.py", "fix parser.py", "[]", "")
        self.assertNotIn("TASK STATE", plain)

    def test_a_negative_budget_keeps_the_assertion_line(self):
        """Section 64 shape: budget -365, and the assertion is past the 96-token head.

        The goal stays in the 160-token task head. A tool result with no
        AssertionError stays a head clip. The budget formula is the same one.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _minimum_swe_history,
            _suite_failure_message,
            fit_swe_messages,
        )

        goal = "Fix policy.py and gate.py so tests/test_pair.py passes"
        likely = "tests/test_pair.py, policy.py, gate.py"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\n"
            + f"Start at these files: {likely}\n"
            + "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file (run_tests path=tests/test_x.py). "
            "You have 2 model turns; patch by the halfway point. "
            "First tool call now."
        )
        summary = "\n".join(
            [
                "F",
                "=" * 70,
                "FAIL: test_limit_and_gate_agree (tests.test_pair.PairTests.test_limit_and_gate_agree)",
                "-" * 70,
                "Traceback (most recent call last):",
                '  File "tests/test_pair.py", line 8, in test_limit_and_gate_agree',
                "    self.assertEqual(LIMIT, 5)",
                "    " + "~" * 26,
                "AssertionError: 2 != 5",
                "",
                "-" * 70,
                "Ran 1 test in 0.000s",
                "",
                "FAILED (failures=1)",
                "Ran 1 tests; failures=1 errors=0",
            ]
        )
        raw = _suite_failure_message({"passed": False, "summary": summary})
        self.assertIn("AssertionError: 2 != 5", raw)
        self.assertIn("FAIL: test_limit_and_gate_agree", raw)
        self.assertEqual(estimate_tokens(raw), 243)
        head = _clip_swe_head(raw, 96)
        self.assertNotIn("AssertionError", head)
        self.assertIn("FAIL: test_limit_and_gate_agree", head)
        self.assertTrue(head.rstrip().endswith("[truncated]"))
        self.assertEqual(estimate_tokens(head), 96)
        self.assertEqual(estimate_tokens(first), 142)
        self.assertLessEqual(estimate_tokens(first), 160)

        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": "REFUSED_FINISH_MARKER"},
            {"role": "user", "content": "Tool result for apply_patch:\nOLDER_PATCH_MARKER\n" + ("p" * 400)},
            {"role": "assistant", "content": '{"tool":"finish","args":{"summary":"done"}}'},
            {"role": "user", "content": raw},
        ]
        snapshot = [dict(item) for item in messages]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}

        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
            npu = fit_swe_messages(messages, provider="npu", system=system, inference_plan=plan)
            cloud = fit_swe_messages(messages, provider="openai", system=system, inference_plan=plan)
        self.assertEqual(messages, snapshot)
        self.assertIs(cloud, messages)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(
            "\n".join(str(item.get("content") or "") for item in npu),
            "\n".join(str(item.get("content") or "") for item in fitted),
        )
        self.assertEqual(len(fitted), 2)
        self.assertEqual(fitted[0]["content"], first)
        self.assertIn(goal, fitted[0]["content"].splitlines())
        self.assertIn(f"Start at these files: {likely}", fitted[0]["content"])
        self.assertLessEqual(estimate_tokens(fitted[0]["content"]), 160)
        tool = fitted[1]["content"]
        self.assertIn("AssertionError: 2 != 5", tool)
        self.assertLess(tool.find("AssertionError"), tool.rfind("[truncated]"))
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertEqual(estimate_tokens(tool), 21)
        self.assertEqual(estimate_tokens(fitted[0]["content"]) + estimate_tokens(tool), 163)
        self.assertNotEqual(tool, head)
        blob = "\n".join(str(item.get("content") or "") for item in fitted)
        self.assertNotIn("REFUSED_FINISH_MARKER", blob)
        self.assertNotIn("OLDER_PATCH_MARKER", blob)
        self.assertNotIn("verified", blob)

        long_first = first + "\n" + ("pad " * 300)
        self.assertGreater(estimate_tokens(long_first), 160)
        long_messages = [{**messages[0], "content": long_first}, *messages[1:]]
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            long_fitted = fit_swe_messages(
                long_messages, provider="local", system=system, inference_plan=plan
            )
        self.assertLessEqual(estimate_tokens(long_fitted[0]["content"]), 160)
        self.assertIn(goal, long_fitted[0]["content"])
        self.assertIn("AssertionError: 2 != 5", long_fitted[1]["content"])
        self.assertEqual(estimate_tokens(long_fitted[1]["content"]), 21)
        self.assertLess(estimate_tokens(long_fitted[1]["content"]), 96)

        plain = "Tool result for run_tests:\n" + ("banner line\n" * 40)
        self.assertNotIn("AssertionError", plain)
        self.assertGreater(estimate_tokens(plain), 96)
        plain_messages = [
            {"role": "user", "content": first},
            {"role": "user", "content": plain},
        ]
        plain_tool = _minimum_swe_history(plain_messages)[1]["content"]
        self.assertEqual(plain_tool, _clip_swe_head(plain, 21))
        self.assertEqual(estimate_tokens(plain_tool), 21)
        self.assertLess(estimate_tokens(plain_tool), 96)
        self.assertTrue(plain_tool.rstrip().endswith("[truncated]"))
        self.assertEqual(_minimum_swe_history(plain_messages)[0]["content"], first)

        early = "Tool result for run_tests:\nAssertionError: 2 != 5\n" + ("x" * 2000)
        self.assertIn("AssertionError", _clip_swe_head(early, 96))
        early_head = _clip_swe_head(early, 21)
        self.assertIn("AssertionError: 2 != 5", early_head)
        early_tool = _minimum_swe_history(
            [{"role": "user", "content": first}, {"role": "user", "content": early}]
        )[1]["content"]
        self.assertEqual(early_tool, early_head)

        wide = (
            "Tool result for run_tests:\n"
            + ("=" * 600)
            + "\nFAIL: test_buried\n"
            + "AssertionError: 9 != 1\n"
        )
        self.assertNotIn("AssertionError", _clip_swe_head(wide, 96))
        wide_tool = _minimum_swe_history(
            [{"role": "user", "content": first}, {"role": "user", "content": wide}]
        )[1]["content"]
        self.assertIn("AssertionError: 9 != 1", wide_tool)
        self.assertIn("Tool result for run_tests:", wide_tool)
        self.assertNotIn("=" * 80, wide_tool)
        self.assertEqual(estimate_tokens(wide_tool), 21)
        self.assertTrue(wide_tool.rstrip().endswith("[truncated]"))
        self.assertEqual(
            _minimum_swe_history(
                [{"role": "user", "content": first}, {"role": "user", "content": wide}]
            )[0]["content"],
            first,
        )

        long_line = ("pad " * 200) + "AssertionError: 4 != 7"
        buried = "Tool result for run_tests:\n" + long_line
        self.assertNotIn("AssertionError", _clip_swe_head(buried, 96))
        buried_tool = _minimum_swe_history(
            [{"role": "user", "content": first}, {"role": "user", "content": buried}]
        )[1]["content"]
        self.assertIn("AssertionError: 4 != 7", buried_tool)
        self.assertIn("Tool result for run_tests:", buried_tool)
        self.assertEqual(estimate_tokens(buried_tool), 21)
        self.assertTrue(buried_tool.rstrip().endswith("[truncated]"))

    def test_a_failed_run_keeps_the_assertion_and_the_filename(self):
        """The next step keeps AssertionError: 2 != 5 and policy.py when both fit.

        The in-loop run_tests message is canonical JSON. The assertion and the
        filename sit on that one line, and the filename is before the
        assertion. The window-full tool budget is 21 tokens. The pair with
        the cut marker is 15 tokens, so both fit. A long line with no .py
        name still head-clips from AssertionError.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        summary = "\n".join(
            [
                "F",
                "=" * 70,
                "FAIL: test_limit (tests.test_policy.PolicyTests.test_limit)",
                "-" * 70,
                "Traceback (most recent call last):",
                '  File "tests/test_policy.py", line 6, in test_limit',
                "    self.assertEqual(LIMIT, 5)",
                '  File "policy.py", line 1, in <module>',
                "    LIMIT = 2",
                "AssertionError: 2 != 5",
                "",
                "-" * 70,
                "Ran 1 test in 0.000s",
                "",
                "FAILED (failures=1)",
                "Ran 1 tests; failures=1 errors=0",
            ]
        )
        result = {
            "ok": False,
            "syntax": {"ok": True, "checked": 1, "errors": []},
            "lsp": {"ok": True, "engine": "off", "diagnostics": [], "checked": 1},
            "tests": {
                "ok": False,
                "passed": False,
                "returncode": 1,
                "command": "python -m unittest",
                "stdout": summary,
                "stderr": "",
                "summary": summary,
            },
        }
        observation = "Tool result for run_tests:\n" + canonical_json(result)
        pair = "policy.py\nAssertionError: 2 != 5\n[truncated]"
        self.assertIn("AssertionError: 2 != 5", observation)
        self.assertIn("policy.py", observation)
        self.assertLess(observation.find("policy.py"), observation.find("AssertionError: 2 != 5"))
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertEqual(estimate_tokens("AssertionError: 2 != 5"), 8)
        self.assertEqual(estimate_tokens("policy.py"), 3)
        self.assertEqual(estimate_tokens(pair), 15)
        self.assertLessEqual(estimate_tokens(pair), 21)
        file_line = '  File "policy.py", line 1, in <module>\nAssertionError: 2 != 5\n[truncated]'
        self.assertEqual(estimate_tokens(file_line), 25)
        self.assertGreater(estimate_tokens(file_line), 21)

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn("policy.py", first)
        self.assertNotIn("AssertionError", first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"run_tests","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn("policy.py", fitted[0]["content"])
        tool = fitted[1]["content"]
        self.assertEqual(tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(tool, pair)
        self.assertEqual(estimate_tokens(tool), 15)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertIn("AssertionError: 2 != 5", tool)
        self.assertIn("policy.py", tool)
        self.assertLess(tool.find("policy.py"), tool.find("AssertionError: 2 != 5"))
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertNotIn("verified", tool)
        self.assertNotIn("Tool result for run_tests:", tool)
        joined = "\n".join(item["content"] for item in fitted)
        self.assertIn("AssertionError: 2 != 5", joined)
        self.assertIn("policy.py", joined)

        wide_text = (
            "Tool result for run_tests:\npolicy.py\nAssertionError: 2 != 5\n[truncated]"
        )
        self.assertEqual(estimate_tokens(wide_text), 24)
        self.assertLessEqual(estimate_tokens(wide_text), 96)
        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, wide_text)
        self.assertEqual(estimate_tokens(wide), 24)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertIn("AssertionError: 2 != 5", wide)
        self.assertIn("policy.py", wide)
        self.assertTrue(wide.rstrip().endswith("[truncated]"))

        long = "Tool result for run_tests:\n" + ("pad " * 30) + "AssertionError: 2 != 5" + (" tail" * 40)
        self.assertNotIn(".py", long)
        self.assertNotIn("AssertionError", _clip_swe_head(long, 21))
        tail = long[long.find("AssertionError") :]
        self.assertGreater(estimate_tokens(tail + "\n[truncated]"), 21)
        kept = _clip_swe_minimum_tool(long, 21)
        self.assertEqual(kept, _clip_swe_head(tail, 21))
        self.assertIn("AssertionError: 2 != 5", kept)
        self.assertNotIn(".py", kept)
        self.assertLessEqual(estimate_tokens(kept), 21)

    def test_a_failed_run_keeps_the_assertion_and_the_js_filename(self):
        """The next step keeps AssertionError: 2 != 5 and policy.js when both fit.

        The in-loop run_tests message is canonical JSON. policy.js and the
        assertion sit on that one line. tests/test_policy.py is earlier on
        the same line. The window-full tool budget is 21 tokens. policy.js
        with the assertion and the cut marker is 15 tokens, so that pair
        fits. A longer source name that does not fit stays out, including
        a cut stem.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        def observation_for(impl: str) -> str:
            summary = "\n".join(
                [
                    "F",
                    "=" * 70,
                    "FAIL: test_limit (tests.test_policy.PolicyTests.test_limit)",
                    "-" * 70,
                    "Traceback (most recent call last):",
                    '  File "tests/test_policy.py", line 6, in test_limit',
                    "    self.assertEqual(LIMIT, 5)",
                    f'  File "{impl}", line 1, in <module>',
                    "    LIMIT = 2",
                    "AssertionError: 2 != 5",
                    "",
                    "-" * 70,
                    "Ran 1 test in 0.000s",
                    "",
                    "FAILED (failures=1)",
                    "Ran 1 tests; failures=1 errors=0",
                ]
            )
            result = {
                "ok": False,
                "syntax": {"ok": True, "checked": 1, "errors": []},
                "lsp": {"ok": True, "engine": "off", "diagnostics": [], "checked": 1},
                "tests": {
                    "ok": False,
                    "passed": False,
                    "returncode": 1,
                    "command": "python -m unittest",
                    "stdout": summary,
                    "stderr": "",
                    "summary": summary,
                },
            }
            return "Tool result for run_tests:\n" + canonical_json(result)

        observation = observation_for("policy.js")
        pair = "policy.js\nAssertionError: 2 != 5\n[truncated]"
        self.assertIn("AssertionError: 2 != 5", observation)
        self.assertIn("policy.js", observation)
        self.assertIn("test_policy.py", observation)
        self.assertLess(observation.find("test_policy.py"), observation.find("policy.js"))
        self.assertLess(observation.find("policy.js"), observation.find("AssertionError: 2 != 5"))
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertEqual(estimate_tokens("AssertionError: 2 != 5"), 8)
        self.assertEqual(estimate_tokens("policy.js"), 3)
        self.assertEqual(estimate_tokens("test_policy.py"), 5)
        self.assertEqual(estimate_tokens(pair), 15)
        self.assertLessEqual(estimate_tokens(pair), 21)
        earlier = "test_policy.py\nAssertionError: 2 != 5\n[truncated]"
        self.assertEqual(estimate_tokens(earlier), 17)
        self.assertLessEqual(estimate_tokens(earlier), 21)
        file_line = '  File "policy.js", line 1, in <module>\nAssertionError: 2 != 5\n[truncated]'
        self.assertEqual(estimate_tokens(file_line), 25)
        self.assertGreater(estimate_tokens(file_line), 21)

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn("policy.js", first)
        self.assertNotIn("AssertionError", first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"run_tests","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn("policy.js", fitted[0]["content"])
        tool = fitted[1]["content"]
        self.assertEqual(tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(tool, pair)
        self.assertEqual(estimate_tokens(tool), 15)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines()[0], "policy.js")
        self.assertIn("AssertionError: 2 != 5", tool)
        self.assertLess(tool.find("policy.js"), tool.find("AssertionError: 2 != 5"))
        self.assertNotIn("test_policy.py", tool)
        self.assertNotIn("line 1", tool)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertNotIn("verified", tool)
        self.assertNotIn("CloseHandle", tool)
        self.assertNotIn("Tool result for run_tests:", tool)
        joined = "\n".join(item["content"] for item in fitted)
        self.assertIn("AssertionError: 2 != 5", joined)
        self.assertIn("policy.js", joined)

        wide_text = "Tool result for run_tests:\npolicy.js\nAssertionError: 2 != 5\n[truncated]"
        self.assertEqual(estimate_tokens(wide_text), 24)
        self.assertLessEqual(estimate_tokens(wide_text), 96)
        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, wide_text)
        self.assertEqual(estimate_tokens(wide), 24)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertEqual(wide.count("[truncated]"), 1)

        ts_observation = observation_for("policy.ts")
        ts_pair = "policy.ts\nAssertionError: 2 != 5\n[truncated]"
        self.assertEqual(estimate_tokens("policy.ts"), 3)
        self.assertEqual(estimate_tokens(ts_pair), 15)
        self.assertLessEqual(estimate_tokens(ts_pair), 21)
        self.assertLess(ts_observation.find("policy.ts"), ts_observation.find("AssertionError: 2 != 5"))
        ts_tool = _clip_swe_minimum_tool(ts_observation, 21)
        self.assertEqual(ts_tool, ts_pair)
        self.assertEqual(estimate_tokens(ts_tool), 15)
        self.assertNotIn("test_policy.py", ts_tool)
        self.assertEqual(ts_tool.count("[truncated]"), 1)

        long_name = "policy" + ("x" * 40) + ".js"
        long_pair = long_name + "\nAssertionError: 2 != 5\n[truncated]"
        self.assertGreater(estimate_tokens(long_pair), 21)
        long = (
            "Tool result for run_tests:\n"
            + ("pad " * 30)
            + long_name
            + " AssertionError: 2 != 5"
            + (" tail" * 40)
        )
        self.assertNotIn("AssertionError", _clip_swe_head(long, 21))
        tail = long[long.find("AssertionError") :]
        self.assertGreater(estimate_tokens(tail + "\n[truncated]"), 21)
        overflow = _clip_swe_minimum_tool(long, 21)
        self.assertEqual(overflow, _clip_swe_head(tail, 21))
        self.assertIn("AssertionError: 2 != 5", overflow)
        self.assertNotIn(long_name, overflow)
        self.assertNotIn("policy.", overflow)
        self.assertNotIn("policyx", overflow)
        self.assertLessEqual(estimate_tokens(overflow), 21)
        self.assertEqual(overflow.count("[truncated]"), 1)

    def test_a_failed_run_keeps_the_assertion_and_the_preceding_path(self):
        """The next step keeps src/policy.py when that path is the preceding line.

        The assertion line is only AssertionError: 2 != 5. src/policy.py plus
        that assertion plus the cut marker is 16 tokens, inside 21. The tool
        header plus the path is 25 tokens, so the header stays out. A nearer
        same-line name that is a different file does not replace the path, and
        two filenames are not kept when together they exceed 21. A same-line
        policy.py stays. A path that does not fit is not cut down.
        """
        from agents.swe_loop import (
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )

        pair = "src/policy.py\nAssertionError: 2 != 5\n[truncated]"
        self.assertEqual(estimate_tokens("src/policy.py"), 5)
        self.assertEqual(estimate_tokens("AssertionError: 2 != 5"), 8)
        self.assertEqual(estimate_tokens(pair), 16)
        self.assertEqual(len(pair), 48)
        self.assertLessEqual(estimate_tokens(pair), 21)
        header_pair = "Tool result for run_tests:\n" + pair
        self.assertEqual(estimate_tokens(header_pair), 25)
        self.assertGreater(estimate_tokens(header_pair), 21)
        file_line = '  File "src/policy.py", line 1, in <module>\nAssertionError: 2 != 5\n[truncated]'
        self.assertEqual(estimate_tokens(file_line), 26)
        self.assertGreater(estimate_tokens(file_line), 21)
        both = "src/policy.py\ntest_policy.py\nAssertionError: 2 != 5\n[truncated]"
        self.assertEqual(estimate_tokens(both), 21)
        longer_both = "src/policy.py\ntest_policy_js.py\nAssertionError: 2 != 5\n[truncated]"
        self.assertEqual(estimate_tokens("test_policy_js.py\nAssertionError: 2 != 5\n[truncated]"), 18)
        self.assertEqual(estimate_tokens(longer_both), 22)
        self.assertGreater(estimate_tokens(longer_both), 21)

        observation = "\n".join(
            [
                "Tool result for run_tests:",
                "F",
                "=" * 70,
                "FAIL: test_limit (tests.test_policy.PolicyTests.test_limit)",
                "-" * 70,
                "Traceback (most recent call last):",
                '  File "tests/test_policy.py", line 6, in test_limit',
                "    self.assertEqual(LIMIT, 5)",
                "src/policy.py",
                "AssertionError: 2 != 5",
                "",
                "-" * 70,
                "Ran 1 test in 0.000s",
                "FAILED (failures=1)",
            ]
        )
        self.assertEqual(observation.splitlines()[observation.splitlines().index("AssertionError: 2 != 5") - 1], "src/policy.py")
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertNotIn("AssertionError", observation.splitlines()[0])

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn("src/policy.py", first)
        self.assertNotIn("AssertionError", first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"run_tests","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn("src/policy.py", fitted[0]["content"])
        tool = fitted[1]["content"]
        self.assertEqual(tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(tool, pair)
        self.assertEqual(estimate_tokens(tool), 16)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines(), ["src/policy.py", "AssertionError: 2 != 5", "[truncated]"])
        self.assertLess(tool.find("src/policy.py"), tool.find("AssertionError: 2 != 5"))
        self.assertNotIn("test_policy.py", tool)
        self.assertNotIn("Tool result for run_tests:", tool)
        self.assertNotIn("verified", tool)
        self.assertNotIn("CloseHandle", tool)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))

        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, header_pair)
        self.assertEqual(estimate_tokens(wide), 25)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertEqual(wide.count("[truncated]"), 1)
        self.assertIn("src/policy.py", wide.splitlines())

        file_observation = "\n".join(
            [
                "Tool result for run_tests:",
                "F",
                "=" * 70,
                '  File "src/policy.py", line 1, in <module>',
                "AssertionError: 2 != 5",
                "FAILED (failures=1)",
            ]
        )
        file_tool = _clip_swe_minimum_tool(file_observation, 21)
        self.assertEqual(file_tool, pair)
        self.assertNotIn("line 1", file_tool)
        self.assertNotEqual(file_tool.splitlines()[0], "policy.py")
        self.assertEqual(file_tool.count("[truncated]"), 1)

        def long_line(name: str) -> str:
            return (
                "Tool result for run_tests:\n"
                "src/policy.py\n"
                + ("pad " * 30)
                + name
                + " AssertionError: 2 != 5\\n"
                + ("x" * 80)
            )

        different = _clip_swe_minimum_tool(long_line("test_policy.py"), 21)
        self.assertEqual(different, pair)
        self.assertNotIn("test_policy.py", different)
        self.assertEqual(different.count("[truncated]"), 1)
        self.assertLessEqual(estimate_tokens(different), 21)

        longer = _clip_swe_minimum_tool(long_line("test_policy_js.py"), 21)
        self.assertEqual(longer, pair)
        self.assertNotIn("test_policy_js.py", longer)
        self.assertEqual(longer.splitlines().count("src/policy.py"), 1)
        self.assertLessEqual(estimate_tokens(longer), 21)

        same = _clip_swe_minimum_tool(long_line("policy.py"), 21)
        self.assertEqual(same, "policy.py\nAssertionError: 2 != 5\n[truncated]")
        self.assertNotIn("src/policy.py", same)
        self.assertEqual(estimate_tokens(same), 15)
        self.assertEqual(same.count("[truncated]"), 1)

        overflow_path = "src/" + ("p" * 40) + ".py"
        overflow_pair = overflow_path + "\nAssertionError: 2 != 5\n[truncated]"
        self.assertGreater(estimate_tokens(overflow_pair), 21)
        overflow_text = "\n".join(
            [
                "Tool result for run_tests:",
                "F",
                overflow_path,
                "AssertionError: 2 != 5",
                "FAILED (failures=1)",
            ]
        )
        overflow = _clip_swe_minimum_tool(overflow_text, 21)
        self.assertNotIn(overflow_path, overflow)
        self.assertNotIn("src/p", overflow)
        self.assertNotIn("src/policy.", overflow)
        self.assertIn("AssertionError: 2 != 5", overflow)
        self.assertLessEqual(estimate_tokens(overflow), 21)
        self.assertEqual(overflow.count("[truncated]"), 1)
        self.assertTrue(all(not line.endswith(".") for line in overflow.splitlines()))

    def test_a_failed_apply_patch_keeps_the_short_error(self):
        """The next step keeps a short apply_patch error when that whole line fits.

        The in-loop message is ``Tool result for apply_patch:`` plus canonical
        JSON plus the patch-failed follow-up. The error is
        ``patch failed: policy.py context mismatch``. That line plus the cut
        marker is 18 tokens and 52 characters, inside 21. The tool header plus
        that pair is 27 tokens, so the header stays out. The 21-token head is
        the context prefix and drops the error. A real error that does not fit
        stays that head. A 96-token head that already contains the error stays
        the head.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        reason = "patch failed: policy.py context mismatch"
        pair = reason + "\n[truncated]"
        self.assertEqual(estimate_tokens(reason), 14)
        self.assertEqual(estimate_tokens(pair), 18)
        self.assertEqual(len(pair), 52)
        self.assertLessEqual(estimate_tokens(pair), 21)
        header_pair = "Tool result for apply_patch:\n" + pair
        self.assertEqual(estimate_tokens(header_pair), 27)
        self.assertGreater(estimate_tokens(header_pair), 21)
        follow = (
            "Patch failed. read_file that path and copy a unique block from the tool result. "
            "Do not invent a function name that was not in the file."
        )
        self.assertEqual(estimate_tokens(follow), 45)
        self.assertEqual(estimate_tokens(follow + "\n[truncated]"), 49)
        self.assertGreater(estimate_tokens(follow + "\n[truncated]"), 21)
        context = "\n".join(["def limit():", "    return 2", "LIMIT = 2"])
        result = {
            "ok": False,
            "error": reason,
            "path": "policy.py",
            "context": context,
            "hint": "copy this block without line numbers:\n" + context,
        }
        observation = "Tool result for apply_patch:\n" + canonical_json(result) + "\n" + follow
        before = 'Tool result for apply_patch:\n{"context":"def limit(\n[truncated]'
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertIn(reason, observation)
        self.assertLess(observation.find("context"), observation.find(reason))
        self.assertEqual(_clip_swe_head(observation, 21), before)
        self.assertEqual(estimate_tokens(before), 21)
        self.assertNotIn(reason, before)
        self.assertNotIn("context mismatch", before)

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn(reason, first)
        self.assertNotIn("AssertionError", first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"apply_patch","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn(reason, fitted[0]["content"])
        limit_line = "LIMIT = 2"
        limit_pair = limit_line + "\n" + pair
        self.assertEqual(estimate_tokens(limit_pair), 21)
        self.assertEqual(len(limit_pair), 62)
        self.assertLessEqual(estimate_tokens(limit_pair), 21)
        self.assertGreater(estimate_tokens("def limit():\n" + pair), 21)
        self.assertGreater(estimate_tokens("    return 2\n" + pair), 21)
        tool = fitted[1]["content"]
        self.assertEqual(tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(tool, limit_pair)
        self.assertEqual(estimate_tokens(tool), 21)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(len(tool), 62)
        self.assertEqual(tool.splitlines(), [limit_line, reason, "[truncated]"])
        self.assertEqual(tool.splitlines()[1].split(" "), ["patch", "failed:", "policy.py", "context", "mismatch"])
        self.assertNotIn("    return ", tool)
        self.assertEqual(tool.count("policy.py"), 1)
        self.assertNotIn("policy.", tool.replace("policy.py", ""))
        self.assertNotIn("src/policy.py", tool)
        self.assertNotIn("Tool result for apply_patch:", tool)
        self.assertNotIn(follow, tool)
        self.assertNotIn('{"context"', tool)
        self.assertNotIn("def limit(", tool)
        self.assertNotIn("verified", tool)
        self.assertNotIn("CloseHandle", tool)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))

        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, _clip_swe_head(observation, 96))
        self.assertIn(reason, wide)
        self.assertEqual(estimate_tokens(wide), 96)
        self.assertEqual(wide.count("[truncated]"), 1)

        buried_context = "\n".join(f"line {i} = {i}" for i in range(40))
        buried = (
            "Tool result for apply_patch:\n"
            + canonical_json(
                {
                    "ok": False,
                    "error": reason,
                    "path": "policy.py",
                    "context": buried_context,
                    "hint": "copy this block without line numbers:\n" + buried_context,
                }
            )
            + "\n"
            + follow
        )
        self.assertGreater(estimate_tokens(buried), 96)
        self.assertNotIn(reason, _clip_swe_head(buried, 21))
        self.assertNotIn(reason, _clip_swe_head(buried, 96))
        self.assertEqual(_clip_swe_minimum_tool(buried, 21), pair)
        buried_wide = _clip_swe_minimum_tool(buried, 96)
        self.assertEqual(buried_wide, header_pair)
        self.assertEqual(estimate_tokens(buried_wide), 27)
        self.assertLessEqual(estimate_tokens(buried_wide), 96)
        self.assertEqual(
            buried_wide.splitlines(),
            ["Tool result for apply_patch:", reason, "[truncated]"],
        )
        self.assertEqual(buried_wide.count("[truncated]"), 1)
        self.assertEqual(buried_wide.count("policy.py"), 1)

        long_reason = "old_string not found. Copy the exact text from read_file (without line-number prefixes)."
        long_pair = long_reason + "\n[truncated]"
        self.assertEqual(estimate_tokens(long_pair), 34)
        self.assertGreater(estimate_tokens(long_pair), 21)
        long_obs = (
            "Tool result for apply_patch:\n"
            + canonical_json(
                {
                    "ok": False,
                    "error": long_reason,
                    "path": "policy.py",
                    "context": context,
                    "hint": "copy this block without line numbers:\n" + context,
                }
            )
            + "\n"
            + follow
        )
        long_head = _clip_swe_head(long_obs, 21)
        long_tool = _clip_swe_minimum_tool(long_obs, 21)
        self.assertEqual(long_tool, long_head)
        self.assertEqual(long_tool, before)
        self.assertNotIn(long_reason, long_tool)
        self.assertLessEqual(estimate_tokens(long_tool), 21)
        self.assertTrue(all(not long_reason.startswith(line) for line in long_tool.splitlines()))

        short_real = "old and new are required."
        short_pair = short_real + "\n[truncated]"
        short_line = "def limit():\n" + short_pair
        indented_short = "def limit():\n    return 2\n" + short_pair
        self.assertEqual(estimate_tokens(short_pair), 13)
        self.assertLessEqual(estimate_tokens(short_pair), 21)
        self.assertEqual(estimate_tokens(short_line), 17)
        self.assertLessEqual(estimate_tokens(short_line), 21)
        self.assertEqual(estimate_tokens(indented_short), 21)
        self.assertEqual(len(indented_short), 63)
        self.assertLessEqual(estimate_tokens(indented_short), 21)
        self.assertEqual(estimate_tokens("def limit():\n    return 2\nLIMIT = 2\n" + short_pair), 25)
        self.assertGreater(estimate_tokens("def limit():\n    return 2\nLIMIT = 2\n" + short_pair), 21)
        self.assertEqual(estimate_tokens("Tool result for apply_patch:\n" + short_pair), 22)
        self.assertGreater(estimate_tokens("Tool result for apply_patch:\n" + short_pair), 21)
        self.assertEqual(estimate_tokens("Tool result for apply_patch:\n" + short_line), 27)
        self.assertGreater(estimate_tokens("Tool result for apply_patch:\n" + short_line), 21)
        short_obs = (
            "Tool result for apply_patch:\n"
            + canonical_json({"ok": False, "error": short_real, "path": "policy.py", "context": context})
            + "\n"
            + follow
        )
        self.assertNotIn(short_real, _clip_swe_head(short_obs, 21))
        short_tool = _clip_swe_minimum_tool(short_obs, 21)
        self.assertEqual(short_tool, indented_short)
        self.assertEqual(estimate_tokens(short_tool), 21)
        self.assertEqual(len(short_tool), 63)
        self.assertEqual(short_tool.splitlines(), ["def limit():", "    return 2", short_real, "[truncated]"])
        self.assertEqual(len(short_tool.splitlines()[1]) - len(short_tool.splitlines()[1].lstrip(" ")), 4)
        self.assertNotIn("Tool result for apply_patch:", short_tool)
        self.assertNotIn("LIMIT = 2", short_tool)
        self.assertLessEqual(estimate_tokens(short_tool), 21)
        self.assertEqual(short_tool.count("[truncated]"), 1)
        self.assertFalse(any(row == "def" or row.endswith("limi") for row in short_tool.splitlines()))

    def test_a_failed_apply_patch_keeps_the_short_mismatched_line(self):
        """A 96-token clip keeps one short function line with the apply_patch error.

        ``def limit():`` plus the tool header, the error, and ``[truncated]``
        is 32 tokens, inside 96. That line plus the error and the marker is
        22 tokens, over 21, so the 21-token clip stays the 18-token error and
        the header stays out. The trailing four-space ``return 1`` through
        ``return 39`` keep ``return 1`` through ``return 14`` (94 tokens).
        ``return 15`` stays out whole. The line is not cut. A function line
        that does not fit stays out whole. Numbered filler lines are not the line.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        reason = "patch failed: policy.py context mismatch"
        mismatched = "def limit():"
        pair = reason + "\n[truncated]"
        header = "Tool result for apply_patch:"
        header_pair = header + "\n" + pair
        kept = header + "\n" + mismatched + "\n" + pair
        line_pair = mismatched + "\n" + pair
        self.assertEqual(estimate_tokens(pair), 18)
        self.assertEqual(len(pair), 52)
        self.assertLessEqual(estimate_tokens(pair), 21)
        self.assertEqual(estimate_tokens(header_pair), 27)
        self.assertEqual(estimate_tokens(line_pair), 22)
        self.assertGreater(estimate_tokens(line_pair), 21)
        self.assertEqual(estimate_tokens(kept), 32)
        self.assertEqual(len(kept), 94)
        self.assertLessEqual(estimate_tokens(kept), 96)
        self.assertGreater(estimate_tokens(kept), 27)

        follow = (
            "Patch failed. read_file that path and copy a unique block from the tool result. "
            "Do not invent a function name that was not in the file."
        )
        self.assertEqual(estimate_tokens(follow + "\n[truncated]"), 49)
        self.assertGreater(estimate_tokens(follow + "\n[truncated]"), 21)

        def observation_for(first: str) -> str:
            context = "\n".join([first, *[f"    return {i}" for i in range(1, 40)]])
            result = {
                "ok": False,
                "error": reason,
                "path": "policy.py",
                "context": context,
                "hint": "copy this block without line numbers:\n" + context,
            }
            return "Tool result for apply_patch:\n" + canonical_json(result) + "\n" + follow

        observation = observation_for(mismatched)
        self.assertNotIn("line 0 = 0", observation)
        self.assertNotIn("line 0 = 0", kept)
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertIn(mismatched, observation)
        self.assertIn(reason, observation)
        self.assertLess(observation.find(mismatched), observation.find(reason))
        head96 = _clip_swe_head(observation, 96)
        self.assertNotIn(reason, head96)
        self.assertEqual(estimate_tokens(head96), 96)
        self.assertNotIn(reason, _clip_swe_head(observation, 21))

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn(reason, first)
        self.assertNotIn(mismatched, first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"apply_patch","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn(reason, fitted[0]["content"])
        self.assertNotIn(mismatched, fitted[0]["content"])
        tool = fitted[1]["content"]
        self.assertEqual(tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(tool, pair)
        self.assertEqual(estimate_tokens(tool), 18)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines(), [reason, "[truncated]"])
        self.assertNotIn(header, tool)
        self.assertNotIn(mismatched, tool)
        self.assertNotIn("def limit(", tool)
        self.assertNotIn("line 0 = 0", tool)
        self.assertNotIn(follow, tool)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertFalse(any(row == "lin" or row.endswith("lin") for row in tool.splitlines()))

        prefix = [f"    return {i}" for i in range(1, 15)]
        prefix_kept = "\n".join([header, mismatched, *prefix, reason, "[truncated]"])
        omitted = "    return 15"
        self.assertEqual(estimate_tokens(prefix_kept), 94)
        self.assertEqual(len(prefix_kept), 281)
        self.assertLessEqual(estimate_tokens(prefix_kept), 96)
        self.assertEqual(
            estimate_tokens("\n".join([header, mismatched, *prefix, omitted, reason, "[truncated]"])),
            99,
        )
        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, prefix_kept)
        self.assertEqual(estimate_tokens(wide), 94)
        self.assertEqual(len(wide), 281)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertNotEqual(wide, head96)
        self.assertNotEqual(wide, header_pair)
        self.assertNotEqual(wide, kept)
        self.assertEqual(wide.splitlines(), [header, mismatched, *prefix, reason, "[truncated]"])
        self.assertEqual(wide.count(mismatched), 1)
        self.assertEqual(wide.splitlines().count("    return 1"), 1)
        self.assertNotIn(omitted, wide.splitlines())
        self.assertNotIn("    return 39", wide.splitlines())
        self.assertEqual(wide.count("policy.py"), 1)
        self.assertEqual(wide.count("[truncated]"), 1)
        self.assertTrue(wide.rstrip().endswith("[truncated]"))
        self.assertNotIn("def limit(", wide.replace(mismatched, ""))
        self.assertNotIn("line 0 = 0", wide)
        self.assertNotIn(follow, wide)
        self.assertNotIn('{"context"', wide)
        self.assertNotIn("verified", wide)
        self.assertNotIn("CloseHandle", wide)
        self.assertFalse(any(row == "lin" or row.endswith("lin") for row in wide.splitlines()))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in wide.splitlines()))

        long_line = mismatched + ("x" * 200)
        long_kept = header + "\n" + long_line + "\n" + pair
        self.assertGreater(estimate_tokens(long_kept), 96)
        long_observation = observation_for(long_line)
        self.assertNotIn(reason, _clip_swe_head(long_observation, 96))
        long_tool = _clip_swe_minimum_tool(long_observation, 21)
        self.assertEqual(long_tool, pair)
        self.assertNotIn(long_line, long_tool)
        self.assertFalse(any(row.startswith("def ") for row in long_tool.splitlines()))
        long_wide = _clip_swe_minimum_tool(long_observation, 96)
        self.assertEqual(long_wide, header_pair)
        self.assertEqual(estimate_tokens(long_wide), 27)
        self.assertLessEqual(estimate_tokens(long_wide), 96)
        self.assertNotIn(long_line, long_wide)
        self.assertNotIn("xxxx", long_wide)
        self.assertFalse(any(row.startswith("def ") for row in long_wide.splitlines()))
        self.assertEqual(long_wide.count("[truncated]"), 1)
        self.assertFalse(any(row == "lin" or row.endswith("lin") for row in long_wide.splitlines()))

    def test_a_failed_apply_patch_keeps_a_short_line_that_is_not_a_def(self):
        """A 96-token clip keeps a short mismatched line that does not start with def.

        ``return 2`` plus the tool header, the error, and ``[truncated]`` is
        30 tokens, inside 96. That line plus the error and the marker is 21
        tokens, so the 21-token clip keeps that whole line and leaves the
        header out. The trailing four-space ``return 1`` through ``return 39``
        keep ``return 1`` through ``return 14`` (93 tokens). ``return 15``
        stays out whole. The line is not cut. Numbered filler such as
        ``line 0 = 0`` is not the line. A line that does not fit stays out
        whole.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        reason = "patch failed: policy.py context mismatch"
        mismatched = "return 2"
        pair = reason + "\n[truncated]"
        header = "Tool result for apply_patch:"
        header_pair = header + "\n" + pair
        kept = header + "\n" + mismatched + "\n" + pair
        line_pair = mismatched + "\n" + pair
        self.assertEqual(estimate_tokens(pair), 18)
        self.assertEqual(len(pair), 52)
        self.assertLessEqual(estimate_tokens(pair), 21)
        self.assertEqual(estimate_tokens(header_pair), 27)
        self.assertEqual(estimate_tokens(line_pair), 21)
        self.assertLessEqual(estimate_tokens(line_pair), 21)
        self.assertEqual(estimate_tokens(kept), 30)
        self.assertEqual(len(kept), 90)
        self.assertLessEqual(estimate_tokens(kept), 96)
        self.assertGreater(estimate_tokens(kept), 21)
        self.assertNotEqual(mismatched, "def limit():")
        self.assertFalse(mismatched.startswith("def "))

        follow = (
            "Patch failed. read_file that path and copy a unique block from the tool result. "
            "Do not invent a function name that was not in the file."
        )
        self.assertEqual(estimate_tokens(follow + "\n[truncated]"), 49)
        self.assertGreater(estimate_tokens(follow + "\n[truncated]"), 21)

        def observation_for(first: str) -> str:
            context = "\n".join([first, *[f"    return {i}" for i in range(1, 40)]])
            result = {
                "ok": False,
                "error": reason,
                "path": "policy.py",
                "context": context,
                "hint": "copy this block without line numbers:\n" + context,
            }
            return "Tool result for apply_patch:\n" + canonical_json(result) + "\n" + follow

        observation = observation_for(mismatched)
        self.assertNotIn("def ", observation)
        self.assertNotIn("line 0 = 0", observation)
        self.assertNotIn("line 0 = 0", kept)
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertIn(mismatched, observation)
        self.assertIn(reason, observation)
        self.assertLess(observation.find(mismatched), observation.find(reason))
        head96 = _clip_swe_head(observation, 96)
        self.assertNotIn(reason, head96)
        self.assertEqual(estimate_tokens(head96), 96)
        self.assertTrue(head96.rstrip().endswith("[truncated]"))
        self.assertTrue(any(row.endswith("retur") for row in head96.splitlines()))
        self.assertNotIn(reason, _clip_swe_head(observation, 21))

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn(reason, first)
        self.assertNotIn(mismatched, first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"apply_patch","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn(reason, fitted[0]["content"])
        self.assertNotIn(mismatched, fitted[0]["content"])
        tool = fitted[1]["content"]
        self.assertEqual(tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(tool, line_pair)
        self.assertNotEqual(tool, pair)
        self.assertEqual(estimate_tokens(tool), 21)
        self.assertEqual(len(tool), 61)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines(), [mismatched, reason, "[truncated]"])
        self.assertNotIn(header, tool)
        self.assertEqual(tool.count(mismatched), 1)
        self.assertNotIn("    return ", tool)
        self.assertNotIn("line 0 = 0", tool)
        self.assertNotIn(follow, tool)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in tool.splitlines()))

        prefix = [f"    return {i}" for i in range(1, 15)]
        prefix_kept = "\n".join([header, mismatched, *prefix, reason, "[truncated]"])
        omitted = "    return 15"
        self.assertEqual(estimate_tokens(prefix_kept), 93)
        self.assertEqual(len(prefix_kept), 277)
        self.assertLessEqual(estimate_tokens(prefix_kept), 96)
        self.assertEqual(
            estimate_tokens("\n".join([header, mismatched, *prefix, omitted, reason, "[truncated]"])),
            97,
        )
        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, prefix_kept)
        self.assertEqual(estimate_tokens(wide), 93)
        self.assertEqual(len(wide), 277)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertNotEqual(wide, head96)
        self.assertNotEqual(wide, header_pair)
        self.assertNotEqual(wide, kept)
        self.assertEqual(wide.splitlines(), [header, mismatched, *prefix, reason, "[truncated]"])
        self.assertEqual(wide.splitlines().count(mismatched), 1)
        self.assertEqual(wide.splitlines().count("    return 2"), 1)
        self.assertEqual(wide.splitlines().count("    return 1"), 1)
        self.assertNotIn(omitted, wide.splitlines())
        self.assertNotIn("    return 39", wide.splitlines())
        self.assertEqual(wide.count("policy.py"), 1)
        self.assertEqual(wide.count("[truncated]"), 1)
        self.assertTrue(wide.rstrip().endswith("[truncated]"))
        self.assertNotIn("line 0 = 0", wide)
        self.assertNotIn("retur\n", wide)
        self.assertNotIn(follow, wide)
        self.assertNotIn('{"context"', wide)
        self.assertNotIn("verified", wide)
        self.assertNotIn("CloseHandle", wide)
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in wide.splitlines()))

        long_line = mismatched + ("x" * 200)
        long_kept = header + "\n" + long_line + "\n" + pair
        self.assertGreater(estimate_tokens(long_kept), 96)
        long_observation = observation_for(long_line)
        self.assertNotIn(reason, _clip_swe_head(long_observation, 96))
        long_tool = _clip_swe_minimum_tool(long_observation, 21)
        self.assertEqual(long_tool, pair)
        self.assertNotIn(long_line, long_tool)
        self.assertNotIn("xxxx", long_tool)
        self.assertFalse(any(row.startswith("return") for row in long_tool.splitlines()))
        long_wide = _clip_swe_minimum_tool(long_observation, 96)
        self.assertEqual(long_wide, header_pair)
        self.assertEqual(estimate_tokens(long_wide), 27)
        self.assertLessEqual(estimate_tokens(long_wide), 96)
        self.assertNotIn(long_line, long_wide)
        self.assertNotIn("xxxx", long_wide)
        self.assertNotIn(mismatched, long_wide)
        self.assertFalse(any(row.startswith("return") for row in long_wide.splitlines()))
        self.assertEqual(long_wide.count("[truncated]"), 1)
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in long_wide.splitlines()))

        filler_context = "\n".join(f"line {i} = {i}" for i in range(40))
        filler = (
            "Tool result for apply_patch:\n"
            + canonical_json(
                {
                    "ok": False,
                    "error": reason,
                    "path": "policy.py",
                    "context": filler_context,
                    "hint": "copy this block without line numbers:\n" + filler_context,
                }
            )
            + "\n"
            + follow
        )
        self.assertGreater(estimate_tokens(filler), 96)
        filler_wide = _clip_swe_minimum_tool(filler, 96)
        self.assertEqual(filler_wide, header_pair)
        self.assertNotIn("line 0 = 0", filler_wide)
        self.assertNotIn("lin", filler_wide)
        self.assertEqual(estimate_tokens(filler_wide), 27)
        self.assertEqual(_clip_swe_minimum_tool(filler, 21), pair)

    def test_a_failed_apply_patch_keeps_return_2_inside_21_tokens(self):
        """A 21-token clip keeps ``return 2`` when that whole line fits.

        ``return 2`` plus the error plus ``[truncated]`` is 21 tokens. The
        header stays out of that clip. ``def limit():`` plus the same error
        is 22 tokens, so that line stays out of the 21-token clip and the
        header stays out there too. With the trailing four-space ``return``
        run, the 96-token clips are 93 tokens for ``return 2`` and 94 tokens
        for ``def limit():``, through ``return 14``. ``return 15`` stays out
        whole. The line is not cut. Numbered filler is not the line. A line
        that does not fit stays out whole.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        reason = "patch failed: policy.py context mismatch"
        mismatched = "return 2"
        defined = "def limit():"
        pair = reason + "\n[truncated]"
        line_pair = mismatched + "\n" + pair
        defined_pair = defined + "\n" + pair
        header = "Tool result for apply_patch:"
        header_pair = header + "\n" + pair
        kept = header + "\n" + mismatched + "\n" + pair
        defined_kept = header + "\n" + defined + "\n" + pair
        self.assertEqual(estimate_tokens(pair), 18)
        self.assertEqual(len(pair), 52)
        self.assertEqual(estimate_tokens(line_pair), 21)
        self.assertEqual(len(line_pair), 61)
        self.assertLessEqual(estimate_tokens(line_pair), 21)
        self.assertEqual(estimate_tokens(defined_pair), 22)
        self.assertGreater(estimate_tokens(defined_pair), 21)
        self.assertEqual(estimate_tokens(header_pair), 27)
        self.assertGreater(estimate_tokens(header_pair), 21)
        self.assertEqual(estimate_tokens(kept), 30)
        self.assertEqual(len(kept), 90)
        self.assertLessEqual(estimate_tokens(kept), 96)
        self.assertEqual(estimate_tokens(defined_kept), 32)
        self.assertEqual(len(defined_kept), 94)
        self.assertLessEqual(estimate_tokens(defined_kept), 96)
        self.assertNotEqual(mismatched, defined)
        self.assertFalse(mismatched.startswith("def "))

        follow = (
            "Patch failed. read_file that path and copy a unique block from the tool result. "
            "Do not invent a function name that was not in the file."
        )
        self.assertEqual(estimate_tokens(follow + "\n[truncated]"), 49)
        self.assertGreater(estimate_tokens(follow + "\n[truncated]"), 21)

        def observation_for(first: str) -> str:
            context = "\n".join([first, *[f"    return {i}" for i in range(1, 40)]])
            result = {
                "ok": False,
                "error": reason,
                "path": "policy.py",
                "context": context,
                "hint": "copy this block without line numbers:\n" + context,
            }
            return "Tool result for apply_patch:\n" + canonical_json(result) + "\n" + follow

        observation = observation_for(mismatched)
        defined_observation = observation_for(defined)
        self.assertNotIn("line 0 = 0", observation)
        self.assertNotIn("def ", observation)
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertGreater(estimate_tokens(defined_observation), 96)
        self.assertIn(mismatched, observation)
        self.assertIn(defined, defined_observation)
        self.assertLess(observation.find(mismatched), observation.find(reason))
        self.assertNotIn(reason, _clip_swe_head(observation, 96))
        self.assertNotIn(reason, _clip_swe_head(observation, 21))
        self.assertNotIn(reason, _clip_swe_head(defined_observation, 96))
        self.assertNotIn(reason, _clip_swe_head(defined_observation, 21))

        prefix = [f"    return {i}" for i in range(1, 15)]
        prefix_kept = "\n".join([header, mismatched, *prefix, reason, "[truncated]"])
        defined_prefix_kept = "\n".join([header, defined, *prefix, reason, "[truncated]"])
        omitted = "    return 15"
        self.assertEqual(estimate_tokens(prefix_kept), 93)
        self.assertEqual(len(prefix_kept), 277)
        self.assertEqual(estimate_tokens(defined_prefix_kept), 94)
        self.assertEqual(len(defined_prefix_kept), 281)
        self.assertLessEqual(estimate_tokens(defined_prefix_kept), 96)
        self.assertGreater(
            estimate_tokens("\n".join([header, defined, *prefix, omitted, reason, "[truncated]"])),
            96,
        )
        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, prefix_kept)
        self.assertEqual(estimate_tokens(wide), 93)
        self.assertEqual(len(wide), 277)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertEqual(wide.splitlines(), [header, mismatched, *prefix, reason, "[truncated]"])
        self.assertEqual(wide.splitlines().count(mismatched), 1)
        self.assertEqual(wide.splitlines().count("    return 1"), 1)
        self.assertNotIn(omitted, wide.splitlines())
        self.assertEqual(wide.count("[truncated]"), 1)
        self.assertNotIn("line 0 = 0", wide)
        self.assertNotIn(follow, wide)
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in wide.splitlines()))

        defined_wide = _clip_swe_minimum_tool(defined_observation, 96)
        self.assertEqual(defined_wide, defined_prefix_kept)
        self.assertEqual(estimate_tokens(defined_wide), 94)
        self.assertEqual(len(defined_wide), 281)
        self.assertLessEqual(estimate_tokens(defined_wide), 96)
        self.assertEqual(defined_wide.splitlines(), [header, defined, *prefix, reason, "[truncated]"])
        self.assertEqual(defined_wide.count(defined), 1)
        self.assertEqual(defined_wide.splitlines().count("    return 1"), 1)
        self.assertNotIn(omitted, defined_wide.splitlines())
        self.assertEqual(defined_wide.count("[truncated]"), 1)
        self.assertNotIn("line 0 = 0", defined_wide)
        self.assertNotIn(follow, defined_wide)

        defined_tool = _clip_swe_minimum_tool(defined_observation, 21)
        self.assertEqual(defined_tool, pair)
        self.assertEqual(estimate_tokens(defined_tool), 18)
        self.assertLessEqual(estimate_tokens(defined_tool), 21)
        self.assertEqual(defined_tool.splitlines(), [reason, "[truncated]"])
        self.assertNotIn(header, defined_tool)
        self.assertNotIn(defined, defined_tool)
        self.assertNotIn("def limit(", defined_tool)
        self.assertNotIn("return", defined_tool)
        self.assertNotIn("line 0 = 0", defined_tool)
        self.assertNotIn(follow, defined_tool)
        self.assertEqual(defined_tool.count("[truncated]"), 1)

        filler_context = "\n".join(f"line {i} = {i}" for i in range(40))
        filler = (
            "Tool result for apply_patch:\n"
            + canonical_json(
                {
                    "ok": False,
                    "error": reason,
                    "path": "policy.py",
                    "context": filler_context,
                    "hint": "copy this block without line numbers:\n" + filler_context,
                }
            )
            + "\n"
            + follow
        )
        self.assertEqual(_clip_swe_minimum_tool(filler, 21), pair)
        self.assertEqual(_clip_swe_minimum_tool(filler, 96), header_pair)
        self.assertNotIn("line 0 = 0", _clip_swe_minimum_tool(filler, 96))

        long_line = mismatched + ("x" * 200)
        long_kept = header + "\n" + long_line + "\n" + pair
        self.assertGreater(estimate_tokens(long_kept), 96)
        self.assertGreater(estimate_tokens(long_line + "\n" + pair), 21)
        long_observation = observation_for(long_line)
        long_tool = _clip_swe_minimum_tool(long_observation, 21)
        self.assertEqual(long_tool, pair)
        self.assertNotIn(long_line, long_tool)
        self.assertNotIn("xxxx", long_tool)
        self.assertFalse(any(row.startswith("return") for row in long_tool.splitlines()))
        long_wide = _clip_swe_minimum_tool(long_observation, 96)
        self.assertEqual(long_wide, header_pair)
        self.assertEqual(estimate_tokens(long_wide), 27)
        self.assertNotIn(long_line, long_wide)
        self.assertNotIn(mismatched, long_wide)
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in long_wide.splitlines()))

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn(reason, first)
        self.assertNotIn(mismatched, first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"apply_patch","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn(reason, fitted[0]["content"])
        self.assertNotIn(mismatched, fitted[0]["content"])
        tool = fitted[1]["content"]
        self.assertEqual(tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(tool, line_pair)
        self.assertEqual(estimate_tokens(tool), 21)
        self.assertEqual(len(tool), 61)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines(), [mismatched, reason, "[truncated]"])
        self.assertNotIn(header, tool)
        self.assertEqual(tool.count(mismatched), 1)
        self.assertNotIn("    return ", tool)
        self.assertNotIn("line 0 = 0", tool)
        self.assertNotIn(follow, tool)
        self.assertNotIn("verified", tool)
        self.assertNotIn("CloseHandle", tool)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in tool.splitlines()))

    def test_a_failed_apply_patch_keeps_both_short_mismatch_lines(self):
        """A 96-token clip keeps both short mismatch lines with the apply_patch error.

        ``def limit():`` and ``return 2`` plus the tool header, the error, and
        ``[truncated]`` are 35 tokens, inside 96. Both lines plus the error
        and the marker are 25 tokens, over 21. ``def limit():`` plus the
        error is 22 tokens, so the 21-token clip keeps ``return 2`` and leaves
        that function line and the header out. The lines stay whole and in
        their original order. Numbered filler is not a line. With the trailing
        four-space ``return`` run, ``def limit():`` alone is 94 tokens through
        ``return 14``, ``return 2`` alone is 93 tokens through ``return 14``,
        and both stable lines are 92 tokens through ``return 13``. The next
        indented line stays out whole.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        reason = "patch failed: policy.py context mismatch"
        defined = "def limit():"
        returned = "return 2"
        pair = reason + "\n[truncated]"
        defined_pair = defined + "\n" + pair
        line_pair = returned + "\n" + pair
        both_pair = defined + "\n" + returned + "\n" + pair
        header = "Tool result for apply_patch:"
        header_pair = header + "\n" + pair
        kept = header + "\n" + defined + "\n" + returned + "\n" + pair
        defined_kept = header + "\n" + defined + "\n" + pair
        returned_kept = header + "\n" + returned + "\n" + pair
        self.assertEqual(estimate_tokens(pair), 18)
        self.assertEqual(len(pair), 52)
        self.assertEqual(estimate_tokens(defined_pair), 22)
        self.assertEqual(len(defined_pair), 65)
        self.assertGreater(estimate_tokens(defined_pair), 21)
        self.assertEqual(estimate_tokens(line_pair), 21)
        self.assertEqual(len(line_pair), 61)
        self.assertLessEqual(estimate_tokens(line_pair), 21)
        self.assertEqual(estimate_tokens(both_pair), 25)
        self.assertEqual(len(both_pair), 74)
        self.assertGreater(estimate_tokens(both_pair), 21)
        self.assertEqual(estimate_tokens(header_pair), 27)
        self.assertEqual(estimate_tokens(defined_kept), 32)
        self.assertEqual(len(defined_kept), 94)
        self.assertEqual(estimate_tokens(returned_kept), 30)
        self.assertEqual(len(returned_kept), 90)
        self.assertEqual(estimate_tokens(kept), 35)
        self.assertEqual(len(kept), 103)
        self.assertLessEqual(estimate_tokens(kept), 96)
        self.assertGreater(estimate_tokens(kept), 32)
        self.assertLess(kept.find(defined), kept.find(returned))
        self.assertNotIn("line 0 = 0", kept)

        follow = (
            "Patch failed. read_file that path and copy a unique block from the tool result. "
            "Do not invent a function name that was not in the file."
        )
        self.assertEqual(estimate_tokens(follow + "\n[truncated]"), 49)
        self.assertGreater(estimate_tokens(follow + "\n[truncated]"), 21)

        def observation_for(lines: list[str]) -> str:
            context = "\n".join([*lines, *[f"    return {i}" for i in range(1, 40)]])
            result = {
                "ok": False,
                "error": reason,
                "path": "policy.py",
                "context": context,
                "hint": "copy this block without line numbers:\n" + context,
            }
            return "Tool result for apply_patch:\n" + canonical_json(result) + "\n" + follow

        observation = observation_for([defined, returned])
        self.assertNotIn("line 0 = 0", observation)
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertLess(observation.find(defined), observation.find(returned))
        self.assertLess(observation.find(returned), observation.find(reason))
        self.assertNotIn(reason, _clip_swe_head(observation, 96))
        self.assertNotIn(reason, _clip_swe_head(observation, 21))
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 96)), 96)
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 21)), 21)

        defined_only = observation_for([defined])
        returned_only = observation_for([returned])
        defined_prefix = [f"    return {i}" for i in range(1, 15)]
        both_prefix = [f"    return {i}" for i in range(1, 14)]
        defined_prefix_kept = "\n".join([header, defined, *defined_prefix, reason, "[truncated]"])
        returned_prefix_kept = "\n".join([header, returned, *defined_prefix, reason, "[truncated]"])
        both_prefix_kept = "\n".join([header, defined, returned, *both_prefix, reason, "[truncated]"])
        self.assertEqual(estimate_tokens(defined_prefix_kept), 94)
        self.assertEqual(len(defined_prefix_kept), 281)
        self.assertEqual(estimate_tokens(returned_prefix_kept), 93)
        self.assertEqual(len(returned_prefix_kept), 277)
        self.assertEqual(estimate_tokens(both_prefix_kept), 92)
        self.assertEqual(len(both_prefix_kept), 276)
        self.assertLessEqual(estimate_tokens(both_prefix_kept), 96)
        self.assertGreater(
            estimate_tokens(
                "\n".join([header, defined, returned, *both_prefix, "    return 14", reason, "[truncated]"])
            ),
            96,
        )
        self.assertEqual(_clip_swe_minimum_tool(defined_only, 96), defined_prefix_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(defined_only, 96)), 94)
        self.assertEqual(_clip_swe_minimum_tool(returned_only, 96), returned_prefix_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(returned_only, 96)), 93)
        self.assertEqual(_clip_swe_minimum_tool(defined_only, 21), pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(defined_only, 21)), 18)
        self.assertEqual(_clip_swe_minimum_tool(returned_only, 21), line_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(returned_only, 21)), 21)
        self.assertIn("    return 1", _clip_swe_minimum_tool(defined_only, 96).splitlines())
        self.assertNotIn("    return 15", _clip_swe_minimum_tool(defined_only, 96).splitlines())
        self.assertIn("    return 1", _clip_swe_minimum_tool(returned_only, 96).splitlines())
        self.assertNotIn("    return 15", _clip_swe_minimum_tool(returned_only, 96).splitlines())
        self.assertNotIn("    return ", _clip_swe_minimum_tool(defined_only, 21))
        self.assertNotIn("    return ", _clip_swe_minimum_tool(returned_only, 21))

        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, both_prefix_kept)
        self.assertEqual(estimate_tokens(wide), 92)
        self.assertEqual(len(wide), 276)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertEqual(
            wide.splitlines(),
            [header, defined, returned, *both_prefix, reason, "[truncated]"],
        )
        self.assertLess(wide.find(defined), wide.find("\n" + returned + "\n"))
        self.assertLess(wide.find("\n" + returned + "\n"), wide.find("    return 1"))
        self.assertEqual(wide.splitlines().count(defined), 1)
        self.assertEqual(wide.splitlines().count(returned), 1)
        self.assertEqual(wide.splitlines().count("    return 1"), 1)
        self.assertEqual(wide.splitlines().count("    return 13"), 1)
        self.assertNotIn("    return 14", wide.splitlines())
        self.assertNotIn("    return 39", wide.splitlines())
        self.assertEqual(wide.count("policy.py"), 1)
        self.assertEqual(wide.count("[truncated]"), 1)
        self.assertTrue(wide.rstrip().endswith("[truncated]"))
        self.assertNotIn("line 0 = 0", wide)
        self.assertNotIn("def limit(", wide.replace(defined, ""))
        self.assertNotIn(follow, wide)
        self.assertNotIn('{"context"', wide)
        self.assertNotIn("verified", wide)
        self.assertNotIn("CloseHandle", wide)
        self.assertFalse(any(row == "limi" or row.endswith("limi") for row in wide.splitlines()))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in wide.splitlines()))

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn(reason, first)
        self.assertNotIn(defined, first)
        self.assertNotIn(returned, first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"apply_patch","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn(reason, fitted[0]["content"])
        self.assertNotIn(defined, fitted[0]["content"])
        self.assertNotIn(returned, fitted[0]["content"])
        tool = fitted[1]["content"]
        self.assertEqual(tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(tool, line_pair)
        self.assertNotEqual(tool, pair)
        self.assertNotEqual(tool, both_pair)
        self.assertEqual(estimate_tokens(tool), 21)
        self.assertEqual(len(tool), 61)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines(), [returned, reason, "[truncated]"])
        self.assertNotIn(header, tool)
        self.assertNotIn(defined, tool)
        self.assertNotIn("def limit(", tool)
        self.assertEqual(tool.count(returned), 1)
        self.assertNotIn("    return ", tool)
        self.assertNotIn("line 0 = 0", tool)
        self.assertNotIn(follow, tool)
        self.assertNotIn("verified", tool)
        self.assertNotIn("CloseHandle", tool)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in tool.splitlines()))
        self.assertFalse(any(row == "limi" or row.endswith("limi") for row in tool.splitlines()))

        long_line = defined + ("x" * 200)
        long_kept = header + "\n" + long_line + "\n" + pair
        self.assertGreater(estimate_tokens(long_kept), 96)
        self.assertGreater(estimate_tokens(long_line + "\n" + pair), 21)
        long_observation = observation_for([long_line, returned])
        self.assertNotIn(reason, _clip_swe_head(long_observation, 96))
        self.assertNotIn(reason, _clip_swe_head(long_observation, 21))
        long_wide = _clip_swe_minimum_tool(long_observation, 96)
        self.assertEqual(long_wide, returned_kept)
        self.assertEqual(estimate_tokens(long_wide), 30)
        self.assertLessEqual(estimate_tokens(long_wide), 96)
        self.assertNotIn(long_line, long_wide)
        self.assertNotIn("xxxx", long_wide)
        self.assertNotIn(defined, long_wide)
        self.assertEqual(long_wide.count(returned), 1)
        self.assertFalse(any(row == "limi" or row.endswith("limi") for row in long_wide.splitlines()))
        long_tool = _clip_swe_minimum_tool(long_observation, 21)
        self.assertEqual(long_tool, line_pair)
        self.assertNotIn(long_line, long_tool)
        self.assertNotIn("xxxx", long_tool)
        self.assertNotIn(defined, long_tool)
        self.assertFalse(any(row.startswith("def ") for row in long_tool.splitlines()))

        filler_context = "\n".join(f"line {i} = {i}" for i in range(40))
        filler = (
            "Tool result for apply_patch:\n"
            + canonical_json(
                {
                    "ok": False,
                    "error": reason,
                    "path": "policy.py",
                    "context": filler_context,
                    "hint": "copy this block without line numbers:\n" + filler_context,
                }
            )
            + "\n"
            + follow
        )
        self.assertEqual(_clip_swe_minimum_tool(filler, 96), header_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(filler, 96)), 27)
        self.assertEqual(_clip_swe_minimum_tool(filler, 21), pair)
        self.assertNotIn("line 0 = 0", _clip_swe_minimum_tool(filler, 96))
        self.assertNotIn("lin", _clip_swe_minimum_tool(filler, 96))

    def test_a_failed_apply_patch_keeps_a_short_indented_line(self):
        """A 96-token clip keeps one short indented mismatch line with the error.

        ``def limit():`` and four spaces plus ``return 2``, with the tool
        header, the error, and ``[truncated]``, are 36 tokens, inside 96.
        The indented line plus the error and the marker is 22 tokens, and
        ``def limit():`` plus the error is 22 tokens, so both stay out of
        the 21-token clip. The line stays whole. Numbered filler is not a
        line. An observation with no indented line stays 35, 37, 30, or 32
        tokens.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        reason = "patch failed: policy.py context mismatch"
        defined = "def limit():"
        indented = "    return 2"
        returned = "return 2"
        added = "x = 1"
        pair = reason + "\n[truncated]"
        defined_pair = defined + "\n" + pair
        indented_pair = indented + "\n" + pair
        both_pair = defined + "\n" + indented + "\n" + pair
        header = "Tool result for apply_patch:"
        header_pair = header + "\n" + pair
        kept = header + "\n" + defined + "\n" + indented + "\n" + pair
        defined_kept = header + "\n" + defined + "\n" + pair
        returned_kept = header + "\n" + returned + "\n" + pair
        line_pair = returned + "\n" + pair
        added_kept = header + "\n" + defined + "\n" + returned + "\n" + added + "\n" + pair
        plain_kept = header + "\n" + defined + "\n" + returned + "\n" + pair
        self.assertEqual(indented, "    " + returned)
        self.assertEqual(len(indented) - len(indented.lstrip(" ")), 4)
        self.assertEqual(estimate_tokens(pair), 18)
        self.assertEqual(len(pair), 52)
        self.assertEqual(estimate_tokens(defined_pair), 22)
        self.assertEqual(len(defined_pair), 65)
        self.assertGreater(estimate_tokens(defined_pair), 21)
        self.assertEqual(estimate_tokens(indented_pair), 22)
        self.assertEqual(len(indented_pair), 65)
        self.assertGreater(estimate_tokens(indented_pair), 21)
        self.assertEqual(estimate_tokens(both_pair), 26)
        self.assertEqual(len(both_pair), 78)
        self.assertGreater(estimate_tokens(both_pair), 21)
        self.assertEqual(estimate_tokens(header_pair), 27)
        self.assertGreater(estimate_tokens(header_pair), 21)
        self.assertEqual(estimate_tokens(kept), 36)
        self.assertEqual(len(kept), 107)
        self.assertLessEqual(estimate_tokens(kept), 96)
        self.assertGreater(estimate_tokens(kept), 32)
        self.assertEqual(estimate_tokens(defined_kept), 32)
        self.assertEqual(len(defined_kept), 94)
        self.assertEqual(estimate_tokens(returned_kept), 30)
        self.assertEqual(len(returned_kept), 90)
        self.assertEqual(estimate_tokens(line_pair), 21)
        self.assertEqual(len(line_pair), 61)
        self.assertEqual(estimate_tokens(plain_kept), 35)
        self.assertEqual(len(plain_kept), 103)
        self.assertEqual(estimate_tokens(added_kept), 37)
        self.assertEqual(len(added_kept), 109)
        self.assertLess(kept.find(defined), kept.find(indented))
        self.assertNotIn("line 0 = 0", kept)
        self.assertNotIn(returned, kept.replace(indented, ""))

        follow = (
            "Patch failed. read_file that path and copy a unique block from the tool result. "
            "Do not invent a function name that was not in the file."
        )
        self.assertEqual(estimate_tokens(follow + "\n[truncated]"), 49)
        self.assertGreater(estimate_tokens(follow + "\n[truncated]"), 21)

        def observation_for(lines: list[str], error: str = reason) -> str:
            context = "\n".join([*lines, *[f"line {i} = {i}" for i in range(40)]])
            result = {
                "ok": False,
                "error": error,
                "path": "policy.py",
                "context": context,
                "hint": "copy this block without line numbers:\n" + context,
            }
            return "Tool result for apply_patch:\n" + canonical_json(result) + "\n" + follow

        observation = observation_for([defined, indented])
        self.assertIn("line 0 = 0", observation)
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertLess(observation.find(defined), observation.find(indented))
        self.assertLess(observation.find(indented), observation.find(reason))
        self.assertNotIn(reason, _clip_swe_head(observation, 96))
        self.assertNotIn(reason, _clip_swe_head(observation, 21))
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 96)), 96)
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 21)), 21)

        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, kept)
        self.assertEqual(estimate_tokens(wide), 36)
        self.assertEqual(len(wide), 107)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertEqual(wide.splitlines(), [header, defined, indented, reason, "[truncated]"])
        self.assertEqual([row for row in wide.splitlines() if row[:1].isspace()], [indented])
        self.assertLess(wide.find(defined), wide.find(indented))
        self.assertEqual(wide.count(defined), 1)
        self.assertEqual(wide.count(indented), 1)
        self.assertEqual(wide.count("policy.py"), 1)
        self.assertEqual(wide.count("[truncated]"), 1)
        self.assertTrue(wide.rstrip().endswith("[truncated]"))
        self.assertNotIn("line 0 = 0", wide)
        self.assertFalse(any(row == "lin" or row.endswith("lin") for row in wide.splitlines()))
        self.assertNotIn(follow, wide)
        self.assertNotIn('{"context"', wide)
        self.assertNotIn("verified", wide)
        self.assertNotIn("CloseHandle", wide)
        self.assertNotIn(returned, wide.replace(indented, ""))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in wide.splitlines()))
        self.assertFalse(any(row == "limi" or row.endswith("limi") for row in wide.splitlines()))

        tool = _clip_swe_minimum_tool(observation, 21)
        self.assertEqual(tool, pair)
        self.assertEqual(estimate_tokens(tool), 18)
        self.assertEqual(len(tool), 52)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines(), [reason, "[truncated]"])
        self.assertNotIn(header, tool)
        self.assertNotIn(defined, tool)
        self.assertNotIn(indented, tool)
        self.assertNotIn(returned, tool)
        self.assertNotIn("line 0 = 0", tool)
        self.assertNotIn(follow, tool)
        self.assertNotIn("verified", tool)
        self.assertNotIn("CloseHandle", tool)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))

        plain = observation_for([defined, returned])
        self.assertNotIn("\n    ", "\n".join([defined, returned]))
        self.assertEqual(_clip_swe_minimum_tool(plain, 96), plain_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(plain, 96)), 35)
        self.assertEqual(_clip_swe_minimum_tool(plain, 21), line_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(plain, 21)), 21)
        self.assertNotIn(indented, _clip_swe_minimum_tool(plain, 96))

        with_added = observation_for([defined, returned, added])
        self.assertEqual(_clip_swe_minimum_tool(with_added, 96), added_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(with_added, 96)), 37)
        self.assertEqual(len(_clip_swe_minimum_tool(with_added, 96)), 109)
        self.assertEqual(_clip_swe_minimum_tool(with_added, 21), line_pair)
        self.assertNotIn(added, _clip_swe_minimum_tool(with_added, 21))
        self.assertNotIn(defined, _clip_swe_minimum_tool(with_added, 21))

        defined_only = observation_for([defined])
        returned_only = observation_for([returned])
        self.assertEqual(_clip_swe_minimum_tool(defined_only, 96), defined_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(defined_only, 96)), 32)
        self.assertEqual(_clip_swe_minimum_tool(defined_only, 21), pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(defined_only, 21)), 18)
        self.assertEqual(_clip_swe_minimum_tool(returned_only, 96), returned_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(returned_only, 96)), 30)
        self.assertEqual(_clip_swe_minimum_tool(returned_only, 21), line_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(returned_only, 21)), 21)
        self.assertNotIn(indented, _clip_swe_minimum_tool(defined_only, 96))
        self.assertNotIn(indented, _clip_swe_minimum_tool(returned_only, 96))

        long_line = indented + ("x" * 200)
        long_kept = header + "\n" + defined + "\n" + long_line + "\n" + pair
        self.assertGreater(estimate_tokens(long_kept), 96)
        self.assertGreater(estimate_tokens(long_line + "\n" + pair), 21)
        long_observation = observation_for([defined, long_line])
        self.assertNotIn(reason, _clip_swe_head(long_observation, 96))
        long_wide = _clip_swe_minimum_tool(long_observation, 96)
        self.assertEqual(long_wide, defined_kept)
        self.assertEqual(estimate_tokens(long_wide), 32)
        self.assertLessEqual(estimate_tokens(long_wide), 96)
        self.assertNotIn(long_line, long_wide)
        self.assertNotIn("xxxx", long_wide)
        self.assertNotIn(indented, long_wide)
        self.assertFalse(any(row[:1].isspace() for row in long_wide.splitlines()))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in long_wide.splitlines()))
        long_tool = _clip_swe_minimum_tool(long_observation, 21)
        self.assertEqual(long_tool, pair)
        self.assertNotIn(long_line, long_tool)
        self.assertNotIn(defined, long_tool)

        filler_context = "\n".join(f"line {i} = {i}" for i in range(40))
        filler = (
            "Tool result for apply_patch:\n"
            + canonical_json(
                {
                    "ok": False,
                    "error": reason,
                    "path": "policy.py",
                    "context": filler_context,
                    "hint": "copy this block without line numbers:\n" + filler_context,
                }
            )
            + "\n"
            + follow
        )
        self.assertEqual(_clip_swe_minimum_tool(filler, 96), header_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(filler, 96)), 27)
        self.assertEqual(_clip_swe_minimum_tool(filler, 21), pair)
        self.assertNotIn("line 0 = 0", _clip_swe_minimum_tool(filler, 96))
        self.assertNotIn("lin", _clip_swe_minimum_tool(filler, 96))

        long_reason = "old_string not found. Copy the exact text from read_file (without line-number prefixes)."
        self.assertEqual(estimate_tokens(long_reason + "\n[truncated]"), 34)
        self.assertGreater(estimate_tokens(long_reason + "\n[truncated]"), 21)
        long_error = observation_for([defined, indented], long_reason)
        long_head = _clip_swe_head(long_error, 21)
        long_error_tool = _clip_swe_minimum_tool(long_error, 21)
        self.assertEqual(long_error_tool, long_head)
        self.assertNotIn(long_reason, long_error_tool)
        self.assertLessEqual(estimate_tokens(long_error_tool), 21)
        self.assertNotIn(indented, long_error_tool)

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn(reason, first)
        self.assertNotIn(defined, first)
        self.assertNotIn(indented, first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"apply_patch","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn(reason, fitted[0]["content"])
        self.assertNotIn(defined, fitted[0]["content"])
        self.assertNotIn(indented, fitted[0]["content"])
        fitted_tool = fitted[1]["content"]
        self.assertEqual(fitted_tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(fitted_tool, pair)
        self.assertEqual(estimate_tokens(fitted_tool), 18)
        self.assertLessEqual(estimate_tokens(fitted_tool), 21)
        self.assertNotIn(header, fitted_tool)
        self.assertNotIn(defined, fitted_tool)
        self.assertNotIn(indented, fitted_tool)
        self.assertNotIn("line 0 = 0", fitted_tool)
        self.assertNotIn(follow, fitted_tool)
        self.assertEqual(fitted_tool.count("[truncated]"), 1)
        self.assertTrue(fitted_tool.rstrip().endswith("[truncated]"))

    def test_a_failed_apply_patch_keeps_an_indented_line_when_a_later_line_follows(self):
        """A 96-token clip keeps a short indented line when a later real line follows.

        ``def limit():``, four spaces plus ``return 2``, and ``x = 1``, with
        the tool header, the error, and ``[truncated]``, are 38 tokens, inside
        96. The indented line does not have to be the last real line. That
        indented line plus the error is 22 tokens, and ``def limit():`` plus
        the error is 22 tokens, so both stay out of the 21-token clip.
        ``x = 1`` plus the error and the marker is 20 tokens, so that whole
        line stays. The last-indented-line clip stays 36 tokens. Observations
        with no indented line stay 35, 37, 30, or 32 tokens.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        reason = "patch failed: policy.py context mismatch"
        defined = "def limit():"
        indented = "    return 2"
        returned = "return 2"
        added = "x = 1"
        pair = reason + "\n[truncated]"
        defined_pair = defined + "\n" + pair
        indented_pair = indented + "\n" + pair
        added_pair = added + "\n" + pair
        three_pair = defined + "\n" + indented + "\n" + added + "\n" + pair
        header = "Tool result for apply_patch:"
        header_pair = header + "\n" + pair
        kept = header + "\n" + defined + "\n" + indented + "\n" + added + "\n" + pair
        last_kept = header + "\n" + defined + "\n" + indented + "\n" + pair
        defined_kept = header + "\n" + defined + "\n" + pair
        returned_kept = header + "\n" + returned + "\n" + pair
        line_pair = returned + "\n" + pair
        plain_kept = header + "\n" + defined + "\n" + returned + "\n" + pair
        added_kept = header + "\n" + defined + "\n" + returned + "\n" + added + "\n" + pair
        bridged = header + "\n" + defined + "\n" + added + "\n" + pair
        self.assertEqual(indented, "    " + returned)
        self.assertEqual(len(indented) - len(indented.lstrip(" ")), 4)
        self.assertEqual(estimate_tokens(pair), 18)
        self.assertEqual(len(pair), 52)
        self.assertEqual(estimate_tokens(defined_pair), 22)
        self.assertEqual(len(defined_pair), 65)
        self.assertGreater(estimate_tokens(defined_pair), 21)
        self.assertEqual(estimate_tokens(indented_pair), 22)
        self.assertEqual(len(indented_pair), 65)
        self.assertGreater(estimate_tokens(indented_pair), 21)
        self.assertEqual(estimate_tokens(added_pair), 20)
        self.assertEqual(len(added_pair), 58)
        self.assertLessEqual(estimate_tokens(added_pair), 21)
        self.assertEqual(estimate_tokens(three_pair), 28)
        self.assertEqual(len(three_pair), 84)
        self.assertGreater(estimate_tokens(three_pair), 21)
        self.assertEqual(estimate_tokens(header_pair), 27)
        self.assertGreater(estimate_tokens(header_pair), 21)
        self.assertEqual(estimate_tokens(kept), 38)
        self.assertEqual(len(kept), 113)
        self.assertLessEqual(estimate_tokens(kept), 96)
        self.assertGreater(estimate_tokens(kept), 32)
        self.assertEqual(estimate_tokens(last_kept), 36)
        self.assertEqual(len(last_kept), 107)
        self.assertEqual(estimate_tokens(defined_kept), 32)
        self.assertEqual(estimate_tokens(returned_kept), 30)
        self.assertEqual(estimate_tokens(line_pair), 21)
        self.assertEqual(estimate_tokens(plain_kept), 35)
        self.assertEqual(estimate_tokens(added_kept), 37)
        self.assertEqual(estimate_tokens(bridged), 34)
        self.assertEqual(len(bridged), 100)
        self.assertLessEqual(estimate_tokens(bridged), 96)
        self.assertLess(kept.find(defined), kept.find(indented))
        self.assertLess(kept.find(indented), kept.find(added))
        self.assertNotIn(returned, kept.replace(indented, ""))
        self.assertNotIn("line 0 = 0", kept)

        follow = (
            "Patch failed. read_file that path and copy a unique block from the tool result. "
            "Do not invent a function name that was not in the file."
        )
        self.assertEqual(estimate_tokens(follow + "\n[truncated]"), 49)
        self.assertGreater(estimate_tokens(follow + "\n[truncated]"), 21)

        def observation_for(lines: list[str], error: str = reason) -> str:
            context = "\n".join([*lines, *[f"line {i} = {i}" for i in range(40)]])
            result = {
                "ok": False,
                "error": error,
                "path": "policy.py",
                "context": context,
                "hint": "copy this block without line numbers:\n" + context,
            }
            return "Tool result for apply_patch:\n" + canonical_json(result) + "\n" + follow

        observation = observation_for([defined, indented, added])
        self.assertIn("line 0 = 0", observation)
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertLess(observation.find(defined), observation.find(indented))
        self.assertLess(observation.find(indented), observation.find(added))
        self.assertLess(observation.find(added), observation.find(reason))
        self.assertNotIn(reason, _clip_swe_head(observation, 96))
        self.assertNotIn(reason, _clip_swe_head(observation, 21))
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 96)), 96)
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 21)), 21)

        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, kept)
        self.assertEqual(estimate_tokens(wide), 38)
        self.assertEqual(len(wide), 113)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertEqual(wide.splitlines(), [header, defined, indented, added, reason, "[truncated]"])
        self.assertEqual([row for row in wide.splitlines() if row[:1].isspace()], [indented])
        self.assertLess(wide.find(defined), wide.find(indented))
        self.assertLess(wide.find(indented), wide.find(added))
        self.assertEqual(wide.count(defined), 1)
        self.assertEqual(wide.count(indented), 1)
        self.assertEqual(wide.count(added), 1)
        self.assertEqual(wide.count("policy.py"), 1)
        self.assertEqual(wide.count("[truncated]"), 1)
        self.assertTrue(wide.rstrip().endswith("[truncated]"))
        self.assertNotIn("line 0 = 0", wide)
        self.assertFalse(any(row == "lin" or row.endswith("lin") for row in wide.splitlines()))
        self.assertNotIn(follow, wide)
        self.assertNotIn('{"context"', wide)
        self.assertNotIn("verified", wide)
        self.assertNotIn("CloseHandle", wide)
        self.assertNotIn(returned, wide.replace(indented, ""))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in wide.splitlines()))
        self.assertFalse(any(row == "limi" or row.endswith("limi") for row in wide.splitlines()))

        tool = _clip_swe_minimum_tool(observation, 21)
        self.assertEqual(tool, added_pair)
        self.assertEqual(estimate_tokens(tool), 20)
        self.assertEqual(len(tool), 58)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines(), [added, reason, "[truncated]"])
        self.assertNotIn(header, tool)
        self.assertNotIn(defined, tool)
        self.assertNotIn(indented, tool)
        self.assertNotIn(returned, tool)
        self.assertNotIn("line 0 = 0", tool)
        self.assertNotIn(follow, tool)
        self.assertNotIn("verified", tool)
        self.assertNotIn("CloseHandle", tool)
        self.assertEqual(tool.count(added), 1)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in tool.splitlines()))
        self.assertFalse(any(row == "limi" or row.endswith("limi") for row in tool.splitlines()))

        last_only = observation_for([defined, indented])
        self.assertEqual(_clip_swe_minimum_tool(last_only, 96), last_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(last_only, 96)), 36)
        self.assertEqual(len(_clip_swe_minimum_tool(last_only, 96)), 107)
        self.assertEqual(_clip_swe_minimum_tool(last_only, 21), pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(last_only, 21)), 18)

        plain = observation_for([defined, returned])
        self.assertNotIn("\n    ", "\n".join([defined, returned]))
        self.assertEqual(_clip_swe_minimum_tool(plain, 96), plain_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(plain, 96)), 35)
        self.assertEqual(_clip_swe_minimum_tool(plain, 21), line_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(plain, 21)), 21)

        with_added = observation_for([defined, returned, added])
        self.assertEqual(_clip_swe_minimum_tool(with_added, 96), added_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(with_added, 96)), 37)
        self.assertEqual(len(_clip_swe_minimum_tool(with_added, 96)), 109)
        self.assertEqual(_clip_swe_minimum_tool(with_added, 21), line_pair)
        self.assertNotIn(added, _clip_swe_minimum_tool(with_added, 21))
        self.assertNotIn(defined, _clip_swe_minimum_tool(with_added, 21))

        defined_only = observation_for([defined])
        returned_only = observation_for([returned])
        self.assertEqual(_clip_swe_minimum_tool(defined_only, 96), defined_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(defined_only, 96)), 32)
        self.assertEqual(_clip_swe_minimum_tool(defined_only, 21), pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(defined_only, 21)), 18)
        self.assertEqual(_clip_swe_minimum_tool(returned_only, 96), returned_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(returned_only, 96)), 30)
        self.assertEqual(_clip_swe_minimum_tool(returned_only, 21), line_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(returned_only, 21)), 21)

        trail_line = "    return 3"
        trail_kept = header + "\n" + defined + "\n" + indented + "\n" + trail_line + "\n" + pair
        self.assertEqual(len(trail_line) - len(trail_line.lstrip(" ")), 4)
        self.assertEqual(estimate_tokens(trail_line + "\n" + pair), 22)
        self.assertGreater(estimate_tokens(trail_line + "\n" + pair), 21)
        self.assertEqual(estimate_tokens(trail_kept), 40)
        self.assertEqual(len(trail_kept), 120)
        self.assertLessEqual(estimate_tokens(trail_kept), 96)
        trail = observation_for([defined, indented, trail_line])
        self.assertEqual(_clip_swe_minimum_tool(trail, 96), trail_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(trail, 96)), 40)
        self.assertEqual(len(_clip_swe_minimum_tool(trail, 96)), 120)
        self.assertEqual(
            [row for row in _clip_swe_minimum_tool(trail, 96).splitlines() if row[:1].isspace()],
            [indented, trail_line],
        )
        self.assertEqual(_clip_swe_minimum_tool(trail, 21), pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(trail, 21)), 18)

        long_line = indented + ("x" * 200)
        long_kept = header + "\n" + defined + "\n" + long_line + "\n" + added + "\n" + pair
        self.assertGreater(estimate_tokens(long_kept), 96)
        self.assertGreater(estimate_tokens(long_line + "\n" + pair), 21)
        long_observation = observation_for([defined, long_line, added])
        self.assertNotIn(reason, _clip_swe_head(long_observation, 96))
        long_wide = _clip_swe_minimum_tool(long_observation, 96)
        self.assertEqual(long_wide, bridged)
        self.assertEqual(estimate_tokens(long_wide), 34)
        self.assertEqual(len(long_wide), 100)
        self.assertLessEqual(estimate_tokens(long_wide), 96)
        self.assertNotIn(long_line, long_wide)
        self.assertNotIn("xxxx", long_wide)
        self.assertNotIn(indented, long_wide)
        self.assertEqual(long_wide.count(added), 1)
        self.assertFalse(any(row[:1].isspace() for row in long_wide.splitlines()))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in long_wide.splitlines()))
        long_tool = _clip_swe_minimum_tool(long_observation, 21)
        self.assertEqual(long_tool, added_pair)
        self.assertNotIn(long_line, long_tool)
        self.assertNotIn(defined, long_tool)
        self.assertNotIn(indented, long_tool)

        filler_context = "\n".join(f"line {i} = {i}" for i in range(40))
        filler = (
            "Tool result for apply_patch:\n"
            + canonical_json(
                {
                    "ok": False,
                    "error": reason,
                    "path": "policy.py",
                    "context": filler_context,
                    "hint": "copy this block without line numbers:\n" + filler_context,
                }
            )
            + "\n"
            + follow
        )
        self.assertEqual(_clip_swe_minimum_tool(filler, 96), header_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(filler, 96)), 27)
        self.assertEqual(_clip_swe_minimum_tool(filler, 21), pair)
        self.assertNotIn("line 0 = 0", _clip_swe_minimum_tool(filler, 96))
        self.assertNotIn("lin", _clip_swe_minimum_tool(filler, 96))

        long_reason = "old_string not found. Copy the exact text from read_file (without line-number prefixes)."
        self.assertEqual(estimate_tokens(long_reason + "\n[truncated]"), 34)
        self.assertGreater(estimate_tokens(long_reason + "\n[truncated]"), 21)
        long_error = observation_for([defined, indented, added], long_reason)
        long_head = _clip_swe_head(long_error, 21)
        long_error_tool = _clip_swe_minimum_tool(long_error, 21)
        self.assertEqual(long_error_tool, long_head)
        self.assertNotIn(long_reason, long_error_tool)
        self.assertLessEqual(estimate_tokens(long_error_tool), 21)
        self.assertNotIn(indented, long_error_tool)
        self.assertNotIn(added, long_error_tool)

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn(reason, first)
        self.assertNotIn(defined, first)
        self.assertNotIn(indented, first)
        self.assertNotIn(added, first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"apply_patch","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn(reason, fitted[0]["content"])
        self.assertNotIn(defined, fitted[0]["content"])
        self.assertNotIn(indented, fitted[0]["content"])
        self.assertNotIn(added, fitted[0]["content"])
        fitted_tool = fitted[1]["content"]
        self.assertEqual(fitted_tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(fitted_tool, added_pair)
        self.assertEqual(estimate_tokens(fitted_tool), 20)
        self.assertLessEqual(estimate_tokens(fitted_tool), 21)
        self.assertNotIn(header, fitted_tool)
        self.assertNotIn(defined, fitted_tool)
        self.assertNotIn(indented, fitted_tool)
        self.assertEqual(fitted_tool.count(added), 1)
        self.assertNotIn("line 0 = 0", fitted_tool)
        self.assertNotIn(follow, fitted_tool)
        self.assertEqual(fitted_tool.count("[truncated]"), 1)
        self.assertTrue(fitted_tool.rstrip().endswith("[truncated]"))

    def test_a_failed_apply_patch_keeps_a_trailing_indented_run(self):
        """A 96-token clip keeps a trailing run of short indented lines.

        ``def limit():``, four spaces plus ``return 2``, and four spaces plus
        ``x = 1``, with the tool header, the error, and ``[truncated]``, are
        39 tokens, inside 96. No later line is unindented. The indented
        ``return 2`` plus the error is 22 tokens, and ``def limit():`` plus
        the error is 22 tokens, so both stay out of the 21-token clip. Four
        spaces plus ``x = 1`` plus the error and the marker is 21 tokens, so
        that whole line stays and the header stays out. The section 267
        three-line clip stays 38 tokens. The last-indented-line clip stays 36
        tokens. Observations with no indented line stay 35, 37, 30, or 32
        tokens. A long indented tail keeps ``return 1`` through ``return 14``
        (94 tokens). ``return 15`` stays out whole.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        reason = "patch failed: policy.py context mismatch"
        defined = "def limit():"
        indented = "    return 2"
        indented_added = "    x = 1"
        plain_added = "x = 1"
        returned = "return 2"
        pair = reason + "\n[truncated]"
        defined_pair = defined + "\n" + pair
        indented_pair = indented + "\n" + pair
        added_pair = indented_added + "\n" + pair
        plain_pair = plain_added + "\n" + pair
        header = "Tool result for apply_patch:"
        header_pair = header + "\n" + pair
        kept = header + "\n" + defined + "\n" + indented + "\n" + indented_added + "\n" + pair
        defined_kept = header + "\n" + defined + "\n" + pair
        last_kept = header + "\n" + defined + "\n" + indented + "\n" + pair
        three_kept = header + "\n" + defined + "\n" + indented + "\n" + plain_added + "\n" + pair
        returned_kept = header + "\n" + returned + "\n" + pair
        line_pair = returned + "\n" + pair
        plain_kept = header + "\n" + defined + "\n" + returned + "\n" + pair
        added_kept = header + "\n" + defined + "\n" + returned + "\n" + plain_added + "\n" + pair
        self.assertEqual(indented, "    " + returned)
        self.assertEqual(indented_added, "    " + plain_added)
        self.assertEqual(len(indented) - len(indented.lstrip(" ")), 4)
        self.assertEqual(len(indented_added) - len(indented_added.lstrip(" ")), 4)
        self.assertEqual(estimate_tokens(pair), 18)
        self.assertEqual(len(pair), 52)
        self.assertEqual(estimate_tokens(defined_pair), 22)
        self.assertEqual(len(defined_pair), 65)
        self.assertGreater(estimate_tokens(defined_pair), 21)
        self.assertEqual(estimate_tokens(indented_pair), 22)
        self.assertEqual(len(indented_pair), 65)
        self.assertGreater(estimate_tokens(indented_pair), 21)
        self.assertEqual(estimate_tokens(added_pair), 21)
        self.assertEqual(len(added_pair), 62)
        self.assertLessEqual(estimate_tokens(added_pair), 21)
        self.assertEqual(estimate_tokens(plain_pair), 20)
        self.assertEqual(estimate_tokens(header_pair), 27)
        self.assertGreater(estimate_tokens(header_pair), 21)
        self.assertEqual(estimate_tokens(defined + "\n" + indented + "\n" + indented_added + "\n" + pair), 30)
        self.assertEqual(estimate_tokens(indented + "\n" + indented_added + "\n" + pair), 25)
        self.assertGreater(estimate_tokens(indented + "\n" + indented_added + "\n" + pair), 21)
        self.assertEqual(estimate_tokens(kept), 39)
        self.assertEqual(len(kept), 117)
        self.assertLessEqual(estimate_tokens(kept), 96)
        self.assertGreater(estimate_tokens(kept), 32)
        self.assertEqual(estimate_tokens(last_kept), 36)
        self.assertEqual(len(last_kept), 107)
        self.assertEqual(estimate_tokens(three_kept), 38)
        self.assertEqual(len(three_kept), 113)
        self.assertEqual(estimate_tokens(defined_kept), 32)
        self.assertEqual(estimate_tokens(returned_kept), 30)
        self.assertEqual(estimate_tokens(line_pair), 21)
        self.assertEqual(estimate_tokens(plain_kept), 35)
        self.assertEqual(estimate_tokens(added_kept), 37)
        self.assertLess(kept.find(defined), kept.find(indented))
        self.assertLess(kept.find(indented), kept.find(indented_added))
        self.assertNotIn(returned, kept.replace(indented, ""))
        self.assertNotIn(plain_added, kept.replace(indented_added, ""))
        self.assertNotIn("line 0 = 0", kept)

        follow = (
            "Patch failed. read_file that path and copy a unique block from the tool result. "
            "Do not invent a function name that was not in the file."
        )
        self.assertEqual(estimate_tokens(follow + "\n[truncated]"), 49)
        self.assertGreater(estimate_tokens(follow + "\n[truncated]"), 21)

        def observation_for(lines: list[str], error: str = reason, tail: list[str] | None = None) -> str:
            extra = tail if tail is not None else [f"line {i} = {i}" for i in range(40)]
            context = "\n".join([*lines, *extra])
            result = {
                "ok": False,
                "error": error,
                "path": "policy.py",
                "context": context,
                "hint": "copy this block without line numbers:\n" + context,
            }
            return "Tool result for apply_patch:\n" + canonical_json(result) + "\n" + follow

        observation = observation_for([defined, indented, indented_added])
        self.assertEqual(estimate_tokens(observation), 488)
        self.assertEqual(len(observation), 1463)
        self.assertIn("line 0 = 0", observation)
        self.assertGreater(estimate_tokens(observation), 96)
        self.assertLess(observation.find(defined), observation.find(indented))
        self.assertLess(observation.find(indented), observation.find(indented_added))
        self.assertLess(observation.find(indented_added), observation.find(reason))
        self.assertNotIn(reason, _clip_swe_head(observation, 96))
        self.assertNotIn(reason, _clip_swe_head(observation, 21))
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 96)), 96)
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 21)), 21)

        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertEqual(wide, kept)
        self.assertEqual(estimate_tokens(wide), 39)
        self.assertEqual(len(wide), 117)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertEqual(
            wide.splitlines(),
            [header, defined, indented, indented_added, reason, "[truncated]"],
        )
        self.assertEqual(
            [row for row in wide.splitlines() if row[:1].isspace()],
            [indented, indented_added],
        )
        self.assertLess(wide.find(defined), wide.find(indented))
        self.assertLess(wide.find(indented), wide.find(indented_added))
        self.assertEqual(wide.count(defined), 1)
        self.assertEqual(wide.count(indented), 1)
        self.assertEqual(wide.count(indented_added), 1)
        self.assertEqual(wide.count("policy.py"), 1)
        self.assertEqual(wide.count("[truncated]"), 1)
        self.assertTrue(wide.rstrip().endswith("[truncated]"))
        self.assertNotIn("line 0 = 0", wide)
        self.assertFalse(any(row == "lin" or row.endswith("lin") for row in wide.splitlines()))
        self.assertNotIn(follow, wide)
        self.assertNotIn('{"context"', wide)
        self.assertNotIn("verified", wide)
        self.assertNotIn("CloseHandle", wide)
        self.assertNotIn(returned, wide.replace(indented, ""))
        self.assertNotIn(plain_added, wide.replace(indented_added, ""))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in wide.splitlines()))
        self.assertFalse(any(row == "limi" or row.endswith("limi") for row in wide.splitlines()))

        tool = _clip_swe_minimum_tool(observation, 21)
        self.assertEqual(tool, added_pair)
        self.assertEqual(estimate_tokens(tool), 21)
        self.assertEqual(len(tool), 62)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines(), [indented_added, reason, "[truncated]"])
        self.assertEqual(len(tool.splitlines()[0]) - len(tool.splitlines()[0].lstrip(" ")), 4)
        self.assertNotIn(header, tool)
        self.assertNotIn(defined, tool)
        self.assertNotIn(indented, tool)
        self.assertNotIn(returned, tool)
        self.assertNotIn(plain_added, tool.replace(indented_added, ""))
        self.assertNotIn("line 0 = 0", tool)
        self.assertNotIn(follow, tool)
        self.assertNotIn("verified", tool)
        self.assertNotIn("CloseHandle", tool)
        self.assertEqual(tool.count(indented_added), 1)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in tool.splitlines()))
        self.assertFalse(any(row == "limi" or row.endswith("limi") for row in tool.splitlines()))

        three = observation_for([defined, indented, plain_added])
        self.assertEqual(_clip_swe_minimum_tool(three, 96), three_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(three, 96)), 38)
        self.assertEqual(len(_clip_swe_minimum_tool(three, 96)), 113)
        self.assertEqual(_clip_swe_minimum_tool(three, 21), plain_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(three, 21)), 20)

        last_only = observation_for([defined, indented])
        self.assertEqual(_clip_swe_minimum_tool(last_only, 96), last_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(last_only, 96)), 36)
        self.assertEqual(len(_clip_swe_minimum_tool(last_only, 96)), 107)
        self.assertEqual(_clip_swe_minimum_tool(last_only, 21), pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(last_only, 21)), 18)

        plain = observation_for([defined, returned])
        self.assertEqual(_clip_swe_minimum_tool(plain, 96), plain_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(plain, 96)), 35)
        self.assertEqual(_clip_swe_minimum_tool(plain, 21), line_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(plain, 21)), 21)

        with_added = observation_for([defined, returned, plain_added])
        self.assertEqual(_clip_swe_minimum_tool(with_added, 96), added_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(with_added, 96)), 37)
        self.assertEqual(len(_clip_swe_minimum_tool(with_added, 96)), 109)

        defined_only = observation_for([defined])
        returned_only = observation_for([returned])
        self.assertEqual(_clip_swe_minimum_tool(defined_only, 96), defined_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(defined_only, 96)), 32)
        self.assertEqual(_clip_swe_minimum_tool(defined_only, 21), pair)
        self.assertEqual(_clip_swe_minimum_tool(returned_only, 96), returned_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(returned_only, 96)), 30)
        self.assertEqual(_clip_swe_minimum_tool(returned_only, 21), line_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(returned_only, 21)), 21)

        long_tail = observation_for([defined], tail=[f"    return {i}" for i in range(1, 40)])
        long_prefix = [f"    return {i}" for i in range(1, 15)]
        long_kept = "\n".join([header, defined, *long_prefix, reason, "[truncated]"])
        self.assertEqual(estimate_tokens(long_kept), 94)
        self.assertEqual(len(long_kept), 281)
        self.assertLessEqual(estimate_tokens(long_kept), 96)
        self.assertEqual(_clip_swe_minimum_tool(long_tail, 96), long_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(long_tail, 96)), 94)
        self.assertIn("    return 1", _clip_swe_minimum_tool(long_tail, 96).splitlines())
        self.assertNotIn("    return 15", _clip_swe_minimum_tool(long_tail, 96).splitlines())
        self.assertEqual(_clip_swe_minimum_tool(long_tail, 21), pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(long_tail, 21)), 18)

        long_reason = "old_string not found. Copy the exact text from read_file (without line-number prefixes)."
        self.assertEqual(estimate_tokens(long_reason + "\n[truncated]"), 34)
        self.assertGreater(estimate_tokens(long_reason + "\n[truncated]"), 21)
        long_error = observation_for([defined, indented, indented_added], long_reason)
        long_head = _clip_swe_head(long_error, 21)
        long_error_tool = _clip_swe_minimum_tool(long_error, 21)
        self.assertEqual(long_error_tool, long_head)
        self.assertNotIn(long_reason, long_error_tool)
        self.assertLessEqual(estimate_tokens(long_error_tool), 21)
        self.assertNotIn(indented, long_error_tool)
        self.assertNotIn(indented_added, long_error_tool)

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn(reason, first)
        self.assertNotIn(defined, first)
        self.assertNotIn(indented, first)
        self.assertNotIn(indented_added, first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"apply_patch","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn(reason, fitted[0]["content"])
        self.assertNotIn(defined, fitted[0]["content"])
        self.assertNotIn(indented, fitted[0]["content"])
        self.assertNotIn(indented_added, fitted[0]["content"])
        fitted_tool = fitted[1]["content"]
        self.assertEqual(fitted_tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(fitted_tool, added_pair)
        self.assertEqual(estimate_tokens(fitted_tool), 21)
        self.assertLessEqual(estimate_tokens(fitted_tool), 21)
        self.assertNotIn(header, fitted_tool)
        self.assertNotIn(defined, fitted_tool)
        self.assertNotIn(indented, fitted_tool)
        self.assertEqual(fitted_tool.count(indented_added), 1)
        self.assertNotIn("line 0 = 0", fitted_tool)
        self.assertNotIn(follow, fitted_tool)
        self.assertEqual(fitted_tool.count("[truncated]"), 1)
        self.assertTrue(fitted_tool.rstrip().endswith("[truncated]"))

    def test_a_failed_apply_patch_keeps_a_later_short_indented_line(self):
        """A 96-token clip keeps a later short indented line when an earlier one does not fit.

        ``def limit():``, a four-space line of 48 ``pad`` words, and four spaces
        plus ``x = 1`` are the real context lines. The long indented line with
        ``def limit():``, the tool header, the error, and ``[truncated]`` is 97
        tokens, over 96, so that line stays out whole. ``def limit():`` plus the
        short indented line, the header, the error, and ``[truncated]`` is 35
        tokens, inside 96. ``def limit():`` plus the error is 22 tokens, so it
        stays out of the 21-token clip. Four spaces plus ``x = 1`` plus the
        error and the marker is 21 tokens, so that whole line stays and the
        header stays out. The 39-token trailing run with no oversized line stays
        39 tokens. A tail of short ``return`` lines that each fit, but not
        together, keeps ``return 1`` through ``return 14`` (94 tokens).
        ``return 15`` stays out whole.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            _split_apply_patch_context_lines,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        reason = "patch failed: policy.py context mismatch"
        defined = "def limit():"
        short = "    x = 1"
        indented = "    return 2"
        returned = "return 2"
        plain_added = "x = 1"
        long_line = "    " + " ".join(["pad"] * 48)
        pair = reason + "\n[truncated]"
        defined_pair = defined + "\n" + pair
        short_pair = short + "\n" + pair
        header = "Tool result for apply_patch:"
        kept = header + "\n" + defined + "\n" + short + "\n" + pair
        defined_kept = header + "\n" + defined + "\n" + pair
        long_bundle = header + "\n" + defined + "\n" + long_line + "\n" + pair
        both_bundle = header + "\n" + defined + "\n" + long_line + "\n" + short + "\n" + pair
        kept39 = header + "\n" + defined + "\n" + indented + "\n" + short + "\n" + pair
        self.assertEqual(short, "    " + plain_added)
        self.assertEqual(len(short) - len(short.lstrip(" ")), 4)
        self.assertEqual(len(short), 9)
        self.assertEqual(long_line.split(), ["pad"] * 48)
        self.assertEqual(len(long_line) - len(long_line.lstrip(" ")), 4)
        self.assertEqual(len(long_line), 195)
        self.assertEqual(estimate_tokens(long_line), 65)
        self.assertTrue(long_line.endswith("pad"))
        self.assertNotIn("\n", long_line)
        self.assertEqual(estimate_tokens(pair), 18)
        self.assertEqual(len(pair), 52)
        self.assertEqual(estimate_tokens(defined_pair), 22)
        self.assertEqual(len(defined_pair), 65)
        self.assertGreater(estimate_tokens(defined_pair), 21)
        self.assertEqual(estimate_tokens(short_pair), 21)
        self.assertEqual(len(short_pair), 62)
        self.assertLessEqual(estimate_tokens(short_pair), 21)
        self.assertEqual(estimate_tokens(defined_kept), 32)
        self.assertEqual(len(defined_kept), 94)
        self.assertEqual(estimate_tokens(long_bundle), 97)
        self.assertEqual(len(long_bundle), 290)
        self.assertGreater(estimate_tokens(long_bundle), 96)
        self.assertEqual(estimate_tokens(kept), 35)
        self.assertEqual(len(kept), 104)
        self.assertLessEqual(estimate_tokens(kept), 96)
        self.assertGreater(estimate_tokens(kept), 32)
        self.assertEqual(estimate_tokens(both_bundle), 100)
        self.assertEqual(len(both_bundle), 300)
        self.assertGreater(estimate_tokens(both_bundle), 96)
        self.assertLess(kept.find(defined), kept.find(short))
        self.assertNotIn(long_line, kept)
        self.assertNotIn("pad", kept)
        self.assertNotIn("line 0 = 0", kept)

        follow = (
            "Patch failed. read_file that path and copy a unique block from the tool result. "
            "Do not invent a function name that was not in the file."
        )
        self.assertEqual(estimate_tokens(follow + "\n[truncated]"), 49)
        self.assertGreater(estimate_tokens(follow + "\n[truncated]"), 21)

        def observation_for(lines: list[str], error: str = reason, tail: list[str] | None = None) -> str:
            extra = tail if tail is not None else [f"line {i} = {i}" for i in range(40)]
            context = "\n".join([*lines, *extra])
            result = {
                "ok": False,
                "error": error,
                "path": "policy.py",
                "context": context,
                "hint": "copy this block without line numbers:\n" + context,
            }
            return "Tool result for apply_patch:\n" + canonical_json(result) + "\n" + follow

        observation = observation_for([defined, long_line, short])
        self.assertEqual(estimate_tokens(observation), 610)
        self.assertEqual(len(observation), 1829)
        self.assertIn("line 0 = 0", observation)
        self.assertGreater(estimate_tokens(observation), 96)
        stable, trailing = _split_apply_patch_context_lines(observation)
        self.assertEqual(stable, [defined])
        self.assertEqual(trailing, [long_line, short])
        self.assertLess(observation.find(defined), observation.find(long_line))
        self.assertLess(observation.find(long_line), observation.find(short))
        self.assertLess(observation.find(short), observation.find(reason))
        self.assertNotIn(reason, _clip_swe_head(observation, 96))
        self.assertNotIn(reason, _clip_swe_head(observation, 21))
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 96)), 96)
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 21)), 21)

        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertNotIn(long_line, wide)
        self.assertNotIn("pad", wide)
        self.assertEqual(wide, kept)
        self.assertEqual(estimate_tokens(wide), 35)
        self.assertEqual(len(wide), 104)
        self.assertEqual(wide.splitlines(), [header, defined, short, reason, "[truncated]"])
        self.assertEqual([row for row in wide.splitlines() if row[:1].isspace()], [short])
        self.assertEqual(len(wide.splitlines()[2]) - len(wide.splitlines()[2].lstrip(" ")), 4)
        self.assertLess(wide.find(defined), wide.find(short))
        self.assertEqual(wide.count(defined), 1)
        self.assertEqual(wide.count(short), 1)
        self.assertEqual(wide.count("policy.py"), 1)
        self.assertEqual(wide.count("[truncated]"), 1)
        self.assertTrue(wide.rstrip().endswith("[truncated]"))
        self.assertNotIn("line 0 = 0", wide)
        self.assertFalse(any(row == "lin" or row.endswith("lin") for row in wide.splitlines()))
        self.assertFalse(any(row == "pa" or row.endswith("pa") for row in wide.splitlines()))
        self.assertNotIn(follow, wide)
        self.assertNotIn('{"context"', wide)
        self.assertNotIn("verified", wide)
        self.assertNotIn("CloseHandle", wide)
        self.assertNotIn(plain_added, wide.replace(short, ""))

        tool = _clip_swe_minimum_tool(observation, 21)
        self.assertEqual(tool, short_pair)
        self.assertEqual(estimate_tokens(tool), 21)
        self.assertEqual(len(tool), 62)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines(), [short, reason, "[truncated]"])
        self.assertEqual(len(tool.splitlines()[0]) - len(tool.splitlines()[0].lstrip(" ")), 4)
        self.assertNotIn(header, tool)
        self.assertNotIn(defined, tool)
        self.assertNotIn(long_line, tool)
        self.assertNotIn("pad", tool)
        self.assertNotIn(plain_added, tool.replace(short, ""))
        self.assertNotIn("line 0 = 0", tool)
        self.assertNotIn(follow, tool)
        self.assertNotIn("verified", tool)
        self.assertNotIn("CloseHandle", tool)
        self.assertEqual(tool.count(short), 1)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertFalse(any(row == "pa" or row.endswith("pa") for row in tool.splitlines()))
        self.assertFalse(any(row == "limi" or row.endswith("limi") for row in tool.splitlines()))

        same_run = observation_for([defined, indented, short])
        self.assertEqual(_clip_swe_minimum_tool(same_run, 96), kept39)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(same_run, 96)), 39)
        self.assertEqual(len(_clip_swe_minimum_tool(same_run, 96)), 117)
        self.assertEqual(_clip_swe_minimum_tool(same_run, 21), short_pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(same_run, 21)), 21)

        three = observation_for([defined, indented, plain_added])
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(three, 96)), 38)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(observation_for([defined, indented]), 96)), 36)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(observation_for([defined, returned]), 96)), 35)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(observation_for([defined, returned, plain_added]), 96)), 37)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(observation_for([returned]), 96)), 30)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(observation_for([defined]), 96)), 32)

        long_tail = observation_for([defined], tail=[f"    return {i}" for i in range(1, 40)])
        long_prefix = [f"    return {i}" for i in range(1, 15)]
        long_kept = "\n".join([header, defined, *long_prefix, reason, "[truncated]"])
        self.assertEqual(estimate_tokens(long_kept), 94)
        self.assertEqual(len(long_kept), 281)
        self.assertLessEqual(estimate_tokens(long_kept), 96)
        self.assertEqual(_clip_swe_minimum_tool(long_tail, 96), long_kept)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(long_tail, 96)), 94)
        self.assertIn("    return 1", _clip_swe_minimum_tool(long_tail, 96).splitlines())
        self.assertNotIn("    return 15", _clip_swe_minimum_tool(long_tail, 96).splitlines())
        self.assertEqual(_clip_swe_minimum_tool(long_tail, 21), pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(long_tail, 21)), 18)

        long_reason = "old_string not found. Copy the exact text from read_file (without line-number prefixes)."
        self.assertEqual(estimate_tokens(long_reason + "\n[truncated]"), 34)
        self.assertGreater(estimate_tokens(long_reason + "\n[truncated]"), 21)
        long_error = observation_for([defined, long_line, short], long_reason)
        long_head = _clip_swe_head(long_error, 21)
        long_error_tool = _clip_swe_minimum_tool(long_error, 21)
        self.assertEqual(long_error_tool, long_head)
        self.assertNotIn(long_reason, long_error_tool)
        self.assertLessEqual(estimate_tokens(long_error_tool), 21)
        self.assertNotIn(short, long_error_tool)
        self.assertNotIn(long_line, long_error_tool)
        self.assertNotIn("pad", long_error_tool)

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn(reason, first)
        self.assertNotIn(defined, first)
        self.assertNotIn(short, first)
        self.assertNotIn(long_line, first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"apply_patch","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn(reason, fitted[0]["content"])
        self.assertNotIn(defined, fitted[0]["content"])
        self.assertNotIn(short, fitted[0]["content"])
        self.assertNotIn(long_line, fitted[0]["content"])
        fitted_tool = fitted[1]["content"]
        self.assertEqual(fitted_tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(fitted_tool, short_pair)
        self.assertEqual(estimate_tokens(fitted_tool), 21)
        self.assertLessEqual(estimate_tokens(fitted_tool), 21)
        self.assertNotIn(header, fitted_tool)
        self.assertNotIn(defined, fitted_tool)
        self.assertNotIn(long_line, fitted_tool)
        self.assertNotIn("pad", fitted_tool)
        self.assertEqual(fitted_tool.count(short), 1)
        self.assertNotIn("line 0 = 0", fitted_tool)
        self.assertNotIn(follow, fitted_tool)
        self.assertEqual(fitted_tool.count("[truncated]"), 1)
        self.assertTrue(fitted_tool.rstrip().endswith("[truncated]"))

    def test_a_failed_apply_patch_keeps_a_leading_prefix_of_short_indented_lines(self):
        """A 96-token clip keeps the longest leading prefix of a short indented run.

        ``def limit():`` and four-space ``return 1`` through ``return 39`` do
        not fit together with the tool header, the error, and ``[truncated]``:
        that bundle is 211 tokens. ``return 1`` plus the stable block is 36
        tokens, inside 96, and the 96-token clip used to drop it. The longest
        leading prefix that fits is ``return 1`` through ``return 14``, 94
        tokens. ``return 15`` stays out whole. Each indented line plus the
        error is 22 tokens, so the 21-token clip stays the 18-token error and
        ``def limit():`` stays out. The 35-token long-line clip and the
        39-token two-line run stay.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _minimum_swe_history,
            _split_apply_patch_context_lines,
            fit_swe_messages,
        )
        from canonical_json import canonical_json

        reason = "patch failed: policy.py context mismatch"
        defined = "def limit():"
        indented = "    return 2"
        short = "    x = 1"
        plain_added = "x = 1"
        lines = [f"    return {i}" for i in range(1, 40)]
        prefix = lines[:14]
        omitted = "    return 15"
        pair = reason + "\n[truncated]"
        header = "Tool result for apply_patch:"
        stable_block = "\n".join([header, defined, reason, "[truncated]"])
        with_first = "\n".join([header, defined, lines[0], reason, "[truncated]"])
        kept = "\n".join([header, defined, *prefix, reason, "[truncated]"])
        over = "\n".join([header, defined, *prefix, omitted, reason, "[truncated]"])
        all_lines = "\n".join([header, defined, *lines, reason, "[truncated]"])
        kept35 = "\n".join([header, defined, short, reason, "[truncated]"])
        kept39 = "\n".join([header, defined, indented, short, reason, "[truncated]"])
        long_line = "    " + " ".join(["pad"] * 48)
        self.assertEqual(lines[0], "    return 1")
        self.assertEqual(prefix[-1], "    return 14")
        self.assertEqual(omitted, "    return 15")
        self.assertEqual(lines[-1], "    return 39")
        self.assertEqual(len(lines), 39)
        self.assertEqual(len(prefix), 14)
        self.assertTrue(all(len(row) - len(row.lstrip(" ")) == 4 for row in lines))
        self.assertEqual(estimate_tokens(pair), 18)
        self.assertEqual(len(pair), 52)
        self.assertEqual(estimate_tokens(defined + "\n" + pair), 22)
        self.assertEqual(len(defined + "\n" + pair), 65)
        self.assertGreater(estimate_tokens(defined + "\n" + pair), 21)
        self.assertEqual(estimate_tokens(header + "\n" + pair), 27)
        self.assertGreater(estimate_tokens(header + "\n" + pair), 21)
        self.assertEqual(estimate_tokens(stable_block), 32)
        self.assertEqual(len(stable_block), 94)
        self.assertEqual(estimate_tokens(with_first), 36)
        self.assertEqual(len(with_first), 107)
        self.assertLessEqual(estimate_tokens(with_first), 96)
        self.assertEqual(estimate_tokens(kept), 94)
        self.assertEqual(len(kept), 281)
        self.assertLessEqual(estimate_tokens(kept), 96)
        self.assertEqual(estimate_tokens(over), 99)
        self.assertEqual(len(over), 295)
        self.assertGreater(estimate_tokens(over), 96)
        self.assertEqual(estimate_tokens(all_lines), 211)
        self.assertEqual(len(all_lines), 631)
        self.assertGreater(estimate_tokens(all_lines), 96)
        self.assertEqual(estimate_tokens(kept35), 35)
        self.assertEqual(len(kept35), 104)
        self.assertEqual(estimate_tokens(kept39), 39)
        self.assertEqual(len(kept39), 117)
        for row in lines:
            alone = "\n".join([header, defined, row, reason, "[truncated]"])
            bare = row + "\n" + pair
            self.assertLessEqual(estimate_tokens(alone), 96)
            self.assertEqual(estimate_tokens(alone), 36)
            self.assertEqual(estimate_tokens(bare), 22)
            self.assertGreater(estimate_tokens(bare), 21)
            self.assertEqual(len(row) - len(row.lstrip(" ")), 4)

        follow = (
            "Patch failed. read_file that path and copy a unique block from the tool result. "
            "Do not invent a function name that was not in the file."
        )
        self.assertEqual(estimate_tokens(follow + "\n[truncated]"), 49)
        self.assertGreater(estimate_tokens(follow + "\n[truncated]"), 21)

        def observation_for(context_lines: list[str], error: str = reason, tail: list[str] | None = None) -> str:
            extra = tail if tail is not None else [f"line {i} = {i}" for i in range(40)]
            context = "\n".join([*context_lines, *extra])
            result = {
                "ok": False,
                "error": error,
                "path": "policy.py",
                "context": context,
                "hint": "copy this block without line numbers:\n" + context,
            }
            return "Tool result for apply_patch:\n" + canonical_json(result) + "\n" + follow

        observation = observation_for([defined, *lines], tail=[])
        self.assertEqual(estimate_tokens(observation), 495)
        self.assertEqual(len(observation), 1485)
        self.assertNotIn("line 0 = 0", observation)
        self.assertGreater(estimate_tokens(observation), 96)
        stable_lines, trailing = _split_apply_patch_context_lines(observation)
        self.assertEqual(stable_lines, [defined])
        self.assertEqual(trailing, lines)
        self.assertLess(observation.find(defined), observation.find("    return 1"))
        self.assertLess(observation.find("    return 39"), observation.find(reason))
        self.assertNotIn(reason, _clip_swe_head(observation, 96))
        self.assertNotIn(reason, _clip_swe_head(observation, 21))
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 96)), 96)
        self.assertEqual(estimate_tokens(_clip_swe_head(observation, 21)), 21)

        long_observation = observation_for([defined, long_line, short])
        self.assertEqual(_clip_swe_minimum_tool(long_observation, 96), kept35)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(long_observation, 96)), 35)
        self.assertEqual(len(_clip_swe_minimum_tool(long_observation, 96)), 104)
        self.assertNotIn(long_line, _clip_swe_minimum_tool(long_observation, 96))
        self.assertNotIn("pad", _clip_swe_minimum_tool(long_observation, 96))
        self.assertEqual(_clip_swe_minimum_tool(long_observation, 21), short + "\n" + pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(long_observation, 21)), 21)

        same_run = observation_for([defined, indented, short])
        self.assertEqual(_clip_swe_minimum_tool(same_run, 96), kept39)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(same_run, 96)), 39)
        self.assertEqual(len(_clip_swe_minimum_tool(same_run, 96)), 117)
        self.assertEqual(_clip_swe_minimum_tool(same_run, 21), short + "\n" + pair)
        self.assertEqual(estimate_tokens(_clip_swe_minimum_tool(same_run, 21)), 21)
        self.assertNotIn(plain_added, _clip_swe_minimum_tool(same_run, 21).replace(short, ""))

        wide = _clip_swe_minimum_tool(observation, 96)
        self.assertLessEqual(estimate_tokens(wide), 96)
        self.assertIn(reason, wide)
        self.assertEqual(wide, kept)
        self.assertEqual(estimate_tokens(wide), 94)
        self.assertEqual(len(wide), 281)
        self.assertEqual(wide.splitlines(), [header, defined, *prefix, reason, "[truncated]"])
        self.assertEqual([row for row in wide.splitlines() if row[:1].isspace()], prefix)
        self.assertIn("    return 1", wide.splitlines())
        self.assertIn("return 1", wide)
        self.assertNotIn(omitted, wide.splitlines())
        self.assertNotIn("    return 39", wide.splitlines())
        self.assertLess(wide.find(defined), wide.find("    return 1"))
        self.assertLess(wide.find("    return 14"), wide.find(reason))
        self.assertEqual(wide.count(defined), 1)
        self.assertEqual(wide.count("policy.py"), 1)
        self.assertEqual(wide.count("[truncated]"), 1)
        self.assertTrue(wide.rstrip().endswith("[truncated]"))
        self.assertTrue(all(len(row) - len(row.lstrip(" ")) == 4 for row in prefix))
        self.assertNotIn("line 0 = 0", wide)
        self.assertNotIn(long_line, wide)
        self.assertNotIn("pad", wide)
        self.assertNotIn(follow, wide)
        self.assertNotIn('{"context"', wide)
        self.assertNotIn("verified", wide)
        self.assertNotIn("CloseHandle", wide)
        self.assertFalse(any(row == "retur" or row.endswith("retur") for row in wide.splitlines()))
        self.assertFalse(any(row == "limi" or row.endswith("limi") for row in wide.splitlines()))
        self.assertFalse(any(row == "lin" or row.endswith("lin") for row in wide.splitlines()))

        tool = _clip_swe_minimum_tool(observation, 21)
        self.assertEqual(tool, pair)
        self.assertEqual(estimate_tokens(tool), 18)
        self.assertEqual(len(tool), 52)
        self.assertLessEqual(estimate_tokens(tool), 21)
        self.assertEqual(tool.splitlines(), [reason, "[truncated]"])
        self.assertNotIn(header, tool)
        self.assertNotIn(defined, tool)
        self.assertNotIn("return", tool)
        self.assertNotIn("line 0 = 0", tool)
        self.assertNotIn(follow, tool)
        self.assertNotIn("verified", tool)
        self.assertNotIn("CloseHandle", tool)
        self.assertEqual(tool.count("[truncated]"), 1)
        self.assertTrue(tool.rstrip().endswith("[truncated]"))

        long_reason = "old_string not found. Copy the exact text from read_file (without line-number prefixes)."
        self.assertEqual(estimate_tokens(long_reason + "\n[truncated]"), 34)
        self.assertGreater(estimate_tokens(long_reason + "\n[truncated]"), 21)
        long_error = observation_for([defined, *lines], long_reason, tail=[])
        long_head = _clip_swe_head(long_error, 21)
        long_error_tool = _clip_swe_minimum_tool(long_error, 21)
        self.assertEqual(long_error_tool, long_head)
        self.assertNotIn(long_reason, long_error_tool)
        self.assertLessEqual(estimate_tokens(long_error_tool), 21)
        self.assertNotIn("    return 1", long_error_tool.splitlines())

        goal = "Fix the limit check so the suite passes"
        first = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\nStart at these files: unknown\n"
            + "First tool call now."
        )
        self.assertNotIn(reason, first)
        self.assertNotIn(defined, first)
        self.assertNotIn("    return 1", first)
        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": '{"tool":"apply_patch","args":{}}'},
            {"role": "user", "content": observation},
        ]
        window = 2048
        system = "S" * (3 * 1901 - 2)
        self.assertEqual(estimate_tokens(system), 1901)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, -365)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitted, _minimum_swe_history(messages))
        self.assertEqual(len(fitted), 2)
        self.assertNotIn(reason, fitted[0]["content"])
        self.assertNotIn(defined, fitted[0]["content"])
        self.assertNotIn("return", fitted[0]["content"])
        fitted_tool = fitted[1]["content"]
        self.assertEqual(fitted_tool, _clip_swe_minimum_tool(observation, 21))
        self.assertEqual(fitted_tool, pair)
        self.assertEqual(estimate_tokens(fitted_tool), 18)
        self.assertLessEqual(estimate_tokens(fitted_tool), 21)
        self.assertNotIn(header, fitted_tool)
        self.assertNotIn(defined, fitted_tool)
        self.assertNotIn("return", fitted_tool)
        self.assertNotIn("line 0 = 0", fitted_tool)
        self.assertNotIn(follow, fitted_tool)
        self.assertEqual(fitted_tool.count("[truncated]"), 1)
        self.assertTrue(fitted_tool.rstrip().endswith("[truncated]"))

    def test_a_positive_budget_keeps_the_assertion_line(self):
        """A positive budget still head-clips the latest tool inside its room.

        The task text is under the 160-token head, so it stays whole and the
        goal line stays. The latest tool's room is the 96 tokens a head clip
        would have used. That head drops AssertionError. The assertion stays
        inside those 96 tokens. A result with no assertion, and a head that
        already contains one, stay head clips. An older tool is dropped whole.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _suite_failure_message,
            fit_swe_messages,
        )

        goal = "Fix policy.py and gate.py so tests/test_pair.py passes"
        likely = "tests/test_pair.py, policy.py, gate.py"
        preamble = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\n"
            + f"Start at these files: {likely}\n"
            + "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file (run_tests path=tests/test_x.py). "
            "You have 2 model turns; patch by the halfway point. "
            "First tool call now."
        )
        first = "TASK STATE (canonical brief):\n\n" + preamble
        summary = "\n".join(
            [
                "F",
                "=" * 70,
                "FAIL: test_limit_and_gate_agree (tests.test_pair.PairTests.test_limit_and_gate_agree)",
                "-" * 70,
                "Traceback (most recent call last):",
                '  File "tests/test_pair.py", line 8, in test_limit_and_gate_agree',
                "    self.assertEqual(LIMIT, 5)",
                "    " + "~" * 26,
                "AssertionError: 2 != 5",
                "",
                "-" * 70,
                "Ran 1 test in 0.000s",
                "",
                "FAILED (failures=1)",
                "Ran 1 tests; failures=1 errors=0",
            ]
        )
        raw = _suite_failure_message({"passed": False, "summary": summary})
        older = (
            "Tool result for apply_patch:\n"
            "AssertionError: 8 != 3\n"
            "OLDER_ASSERTION_MARKER\n"
            + ("p" * 800)
        )
        self.assertIn("AssertionError: 2 != 5", raw)
        self.assertIn("FAIL: test_limit_and_gate_agree", raw)
        self.assertEqual(estimate_tokens(raw), 243)
        self.assertEqual(estimate_tokens(first), 152)
        self.assertLessEqual(estimate_tokens(first), 160)
        head = _clip_swe_head(raw, 96)
        self.assertNotIn("AssertionError", head)
        self.assertIn("FAIL: test_limit_and_gate_agree", head)
        self.assertTrue(head.rstrip().endswith("[truncated]"))
        self.assertEqual(estimate_tokens(head), 96)
        self.assertNotIn("AssertionError", _clip_swe_head(raw, 164))
        self.assertIn("AssertionError", _clip_swe_head(raw, 165))
        self.assertNotIn("AssertionError: 2 != 5", _clip_swe_head(raw, 165))
        self.assertIn("AssertionError: 2 != 5", _clip_swe_head(raw, 170))
        self.assertEqual(estimate_tokens("[truncated]"), 4)

        messages = [
            {"role": "user", "content": first},
            {"role": "assistant", "content": "REFUSED_FINISH_MARKER"},
            {"role": "user", "content": older},
            {"role": "assistant", "content": '{"tool":"finish","args":{"summary":"done"}}'},
            {"role": "user", "content": raw},
        ]
        snapshot = [dict(item) for item in messages]
        window = 2048
        system = "S" * (3 * 1284 - 2)
        self.assertEqual(estimate_tokens(system), 1284)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, 252)
        self.assertGreater(budget, 0)
        self.assertEqual(estimate_tokens(older), 292)
        self.assertEqual(estimate_tokens(messages[1]["content"]), 7)
        self.assertEqual(estimate_tokens(messages[3]["content"]), 15)
        self.assertEqual(_swe_tokens(messages), 709)
        self.assertGreater(_swe_tokens(messages), budget)
        # Dropped rows reserve the 4-token note. The task takes 152. The tool room is 96.
        self.assertEqual(budget - estimate_tokens("[truncated]") - estimate_tokens(first), 96)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}

        def drive(latest: str, task: str | None = None):
            hist = [
                {"role": "user", "content": first if task is None else task},
                {"role": "assistant", "content": "REFUSED_FINISH_MARKER"},
                {"role": "user", "content": older},
                {"role": "assistant", "content": '{"tool":"finish","args":{"summary":"done"}}'},
                {"role": "user", "content": latest},
            ]
            return fit_swe_messages(hist, provider="local", system=system, inference_plan=plan), hist

        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted, _hist = drive(raw)
            npu = fit_swe_messages(messages, provider="npu", system=system, inference_plan=plan)
            cloud = fit_swe_messages(messages, provider="openai", system=system, inference_plan=plan)
        self.assertEqual(messages, snapshot)
        self.assertIs(cloud, messages)
        self.assertEqual(
            "\n".join(str(item.get("content") or "") for item in npu),
            "\n".join(str(item.get("content") or "") for item in fitted),
        )
        self.assertEqual(len(fitted), 2)
        self.assertEqual(fitted[0]["content"], first)
        self.assertIn(goal, fitted[0]["content"].splitlines())
        self.assertIn(f"Start at these files: {likely}", fitted[0]["content"])
        self.assertLessEqual(estimate_tokens(fitted[0]["content"]), 160)
        tool = fitted[1]["content"]
        self.assertEqual(tool, _clip_swe_minimum_tool(raw, 96))
        self.assertIn("AssertionError: 2 != 5", tool)
        self.assertIn("FAIL: test_limit_and_gate_agree", tool)
        self.assertLess(tool.find("AssertionError"), tool.rfind("[truncated]"))
        self.assertTrue(tool.rstrip().endswith("[truncated]"))
        self.assertNotIn("Traceback", tool)
        self.assertNotIn("self.assertEqual", tool)
        self.assertEqual(estimate_tokens(tool), 90)
        self.assertLessEqual(estimate_tokens(tool), estimate_tokens(head))
        self.assertNotEqual(tool, head)
        self.assertEqual(estimate_tokens(fitted[0]["content"]) + estimate_tokens(tool), 242)
        blob = "\n".join(str(item.get("content") or "") for item in fitted)
        self.assertNotIn("REFUSED_FINISH_MARKER", blob)
        self.assertNotIn("OLDER_ASSERTION_MARKER", blob)
        self.assertNotIn("AssertionError: 8 != 3", blob)
        self.assertNotIn("verified", blob)

        long_first = first + "\n" + ("pad " * 300)
        self.assertEqual(estimate_tokens(long_first), 553)
        self.assertGreater(estimate_tokens(long_first), 160)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            long_fitted, _long_hist = drive(raw, long_first)
        self.assertEqual(estimate_tokens(long_fitted[0]["content"]), 160)
        self.assertIn(goal, long_fitted[0]["content"].splitlines())
        self.assertNotIn("AssertionError", _clip_swe_head(raw, 88))
        self.assertEqual(long_fitted[1]["content"], _clip_swe_minimum_tool(raw, 88))
        self.assertIn("AssertionError: 2 != 5", long_fitted[1]["content"])
        self.assertEqual(estimate_tokens(long_fitted[1]["content"]), 61)
        self.assertTrue(long_fitted[1]["content"].rstrip().endswith("[truncated]"))
        self.assertNotIn("OLDER_ASSERTION_MARKER", "\n".join(item["content"] for item in long_fitted))

        plain = "Tool result for run_tests:\n" + ("banner line\n" * 40)
        self.assertNotIn("AssertionError", plain)
        self.assertGreater(estimate_tokens(plain), 96)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            plain_fitted, _plain_hist = drive(plain)
        plain_tool = plain_fitted[1]["content"]
        self.assertEqual(plain_tool, _clip_swe_head(plain, 96))
        self.assertEqual(estimate_tokens(plain_tool), 96)
        self.assertTrue(plain_tool.rstrip().endswith("[truncated]"))
        self.assertEqual(plain_fitted[0]["content"], first)

        early = "Tool result for run_tests:\nAssertionError: 2 != 5\n" + ("x" * 2000)
        early_head = _clip_swe_head(early, 96)
        self.assertIn("AssertionError", early_head)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            early_fitted, _early_hist = drive(early)
        self.assertEqual(early_fitted[1]["content"], early_head)
        self.assertEqual(early_fitted[0]["content"], first)

        wide = (
            "Tool result for run_tests:\n"
            + ("=" * 600)
            + "\nFAIL: test_buried\n"
            + "AssertionError: 9 != 1\n"
        )
        self.assertNotIn("AssertionError", _clip_swe_head(wide, 96))
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            wide_fitted, _wide_hist = drive(wide)
        wide_tool = wide_fitted[1]["content"]
        self.assertEqual(wide_tool, _clip_swe_minimum_tool(wide, 96))
        self.assertIn("AssertionError: 9 != 1", wide_tool)
        self.assertIn("Tool result for run_tests:", wide_tool)
        self.assertNotIn("=" * 80, wide_tool)
        self.assertEqual(estimate_tokens(wide_tool), 21)
        self.assertTrue(wide_tool.rstrip().endswith("[truncated]"))
        self.assertEqual(wide_fitted[0]["content"], first)

        long_line = ("pad " * 200) + "AssertionError: 4 != 7"
        buried = "Tool result for run_tests:\n" + long_line
        self.assertNotIn("AssertionError", _clip_swe_head(buried, 96))
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            buried_fitted, _buried_hist = drive(buried)
        buried_tool = buried_fitted[1]["content"]
        self.assertEqual(buried_tool, _clip_swe_minimum_tool(buried, 96))
        self.assertIn("AssertionError: 4 != 7", buried_tool)
        self.assertIn("Tool result for run_tests:", buried_tool)
        self.assertEqual(estimate_tokens(buried_tool), 21)
        self.assertTrue(buried_tool.rstrip().endswith("[truncated]"))
        self.assertEqual(buried_fitted[0]["content"], first)

    def test_an_over_budget_shave_keeps_the_assertion_line(self):
        """A direct shave keeps AssertionError inside the room it assigns.

        The message it selects is a protected older tool whose AssertionError
        sits past a head clip of that room. That line stays inside the same
        room. A protected message with no assertion stays a head clip. The
        goal stays on that shave, and on a fit that still has room for the
        task. A plain older tool stays dropped. An oversized protected tool
        no longer empties the task or the latest suite failure.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _shave_swe_messages,
            _suite_failure_message,
            fit_swe_messages,
        )

        goal = "Fix policy.py and gate.py so tests/test_pair.py passes"
        likely = "tests/test_pair.py, policy.py, gate.py"
        preamble = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\n"
            + f"Start at these files: {likely}\n"
            + "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file (run_tests path=tests/test_x.py). "
            "You have 2 model turns; patch by the halfway point. "
            "First tool call now."
        )
        first = "TASK STATE (canonical brief):\n\n" + preamble
        summary = "\n".join(
            [
                "F",
                "=" * 70,
                "FAIL: test_limit_and_gate_agree (tests.test_pair.PairTests.test_limit_and_gate_agree)",
                "-" * 70,
                "Traceback (most recent call last):",
                '  File "tests/test_pair.py", line 8, in test_limit_and_gate_agree',
                "    self.assertEqual(LIMIT, 5)",
                "    " + "~" * 26,
                "AssertionError: 2 != 5",
                "",
                "-" * 70,
                "Ran 1 test in 0.000s",
                "",
                "FAILED (failures=1)",
                "Ran 1 tests; failures=1 errors=0",
            ]
        )
        raw = _suite_failure_message({"passed": False, "summary": summary})
        older = (
            "Tool result for apply_patch:\n"
            "OLDER_ASSERTION_MARKER\n"
            + ("p" * 800)
        )
        kept_line = "AssertionError: 8 != 3"
        kept = _ascii_tokens(
            "TASK STATE (canonical brief): OLD\nTool result for apply_patch:\n",
            "\n" + kept_line,
            400,
            "e",
        )
        plain = _ascii_tokens("TASK STATE (canonical brief): SIDE\n", "", 400, "e")
        self.assertEqual(estimate_tokens(first), 152)
        self.assertEqual(estimate_tokens(raw), 243)
        self.assertEqual(estimate_tokens(older), 284)
        self.assertEqual(estimate_tokens(kept), 400)
        self.assertEqual(estimate_tokens(plain), 400)
        self.assertIn("Tool result for apply_patch:", kept)
        self.assertNotIn("AssertionError", plain)
        self.assertNotIn(kept_line, _clip_swe_head(kept, 248))
        self.assertNotIn("AssertionError", _clip_swe_head(kept, 248))
        self.assertIn(goal, first.splitlines())

        window = 2048
        system = "S" * (3 * 1284 - 2)
        self.assertEqual(estimate_tokens(system), 1284)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, 252)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}

        def history(middle: str) -> list[dict]:
            return [
                {"role": "user", "content": first},
                {"role": "user", "content": older},
                {"role": "user", "content": middle},
                {"role": "user", "content": raw},
            ]

        messages = history(kept)
        snapshot = [dict(item) for item in messages]
        self.assertEqual(_swe_tokens(messages), 152 + 284 + 400 + 243)
        self.assertGreater(_swe_tokens(messages), budget)

        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
            npu = fit_swe_messages(messages, provider="npu", system=system, inference_plan=plan)
            cloud = fit_swe_messages(messages, provider="openai", system=system, inference_plan=plan)
        self.assertEqual(messages, snapshot)
        self.assertIs(cloud, messages)
        self.assertEqual(
            "\n".join(str(item.get("content") or "") for item in npu),
            "\n".join(str(item.get("content") or "") for item in fitted),
        )
        self.assertLessEqual(_swe_tokens(fitted), budget)
        self.assertEqual(fitted[0]["content"], first)
        self.assertIn(goal, fitted[0]["content"].splitlines())
        self.assertEqual(fitted[-1]["content"], _clip_swe_minimum_tool(raw, 96))
        self.assertIn("AssertionError: 2 != 5", fitted[-1]["content"])
        self.assertEqual(estimate_tokens(fitted[-1]["content"]), 90)
        self.assertEqual(_swe_tokens(fitted), 242)
        blob = "\n".join(str(item.get("content") or "") for item in fitted)
        self.assertNotIn("OLDER_ASSERTION_MARKER", blob)
        self.assertNotIn(kept_line, blob)
        self.assertNotIn("verified", blob)

        plain_messages = history(plain)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            plain_fitted = fit_swe_messages(
                plain_messages, provider="local", system=system, inference_plan=plan
            )
        self.assertEqual(plain_fitted[0]["content"], first)
        self.assertIn(goal, plain_fitted[0]["content"].splitlines())
        self.assertIn("AssertionError: 2 != 5", plain_fitted[-1]["content"])
        self.assertEqual(_swe_tokens(plain_fitted), 242)
        plain_blob = "\n".join(item["content"] for item in plain_fitted)
        self.assertNotIn("OLDER_ASSERTION_MARKER", plain_blob)
        self.assertNotIn("TASK STATE (canonical brief): SIDE", plain_blob)

        fitting = [
            {"role": "user", "content": first},
            {"role": "user", "content": older},
            {"role": "user", "content": raw},
        ]
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            fitting_out = fit_swe_messages(
                fitting, provider="local", system=system, inference_plan=plan
            )
        self.assertEqual(fitting_out[0]["content"], first)
        self.assertIn(goal, fitting_out[0]["content"].splitlines())
        self.assertIn("AssertionError: 2 != 5", fitting_out[-1]["content"])
        self.assertEqual(estimate_tokens(fitting_out[-1]["content"]), 90)
        self.assertEqual(_swe_tokens(fitting_out), 242)
        self.assertNotIn("OLDER_ASSERTION_MARKER", "\n".join(item["content"] for item in fitting_out))

        goal_message = "TASK STATE (canonical brief):\n" + goal
        filler = "f" * (3 * 20 - 2)
        self.assertIn(goal, goal_message.splitlines())
        self.assertEqual(estimate_tokens(goal_message), 28)
        self.assertLess(estimate_tokens(goal_message), estimate_tokens(kept))
        self.assertEqual(estimate_tokens(filler), 20)
        direct = [
            {"role": "user", "content": goal_message},
            {"role": "user", "content": filler},
            {"role": "user", "content": kept},
        ]
        # 400 - (total - budget) = 248, so the shave room is the same 248-token head.
        direct_budget = _swe_tokens(direct) - (400 - 248)
        shaved = _shave_swe_messages([dict(item) for item in direct], direct_budget)
        self.assertEqual(shaved[0]["content"], goal_message)
        self.assertIn(goal, shaved[0]["content"].splitlines())
        self.assertEqual(shaved[-1]["content"], _clip_swe_minimum_tool(kept, 248))
        self.assertIn(kept_line, shaved[-1]["content"])
        self.assertTrue(shaved[-1]["content"].rstrip().endswith("[truncated]"))
        self.assertLessEqual(estimate_tokens(shaved[-1]["content"]), 248)
        self.assertLessEqual(_swe_tokens(shaved), direct_budget)

        plain_direct = [
            {"role": "user", "content": goal_message},
            {"role": "user", "content": filler},
            {"role": "user", "content": plain},
        ]
        plain_budget = _swe_tokens(plain_direct) - (400 - 248)
        plain_shaved = _shave_swe_messages([dict(item) for item in plain_direct], plain_budget)
        self.assertEqual(plain_shaved[0]["content"], goal_message)
        self.assertEqual(plain_shaved[1]["content"], filler)
        self.assertEqual(plain_shaved[-1]["content"], _clip_swe_head(plain, 248))
        self.assertEqual(estimate_tokens(plain_shaved[-1]["content"]), 248)
        self.assertTrue(plain_shaved[-1]["content"].rstrip().endswith("[truncated]"))
        self.assertNotIn("AssertionError", plain_shaved[-1]["content"])

        # A head that already contains the word stays that head clip.
        clip = _clip_swe_minimum_tool(raw, 96)
        self.assertEqual(estimate_tokens(clip), 90)
        self.assertIn("AssertionError", _clip_swe_head(clip, 89))
        self.assertNotIn("AssertionError: 2 != 5", _clip_swe_head(clip, 89))
        partial = [
            {"role": "user", "content": goal_message},
            {"role": "user", "content": clip},
        ]
        partial_budget = _swe_tokens(partial) - 1
        partial_shaved = _shave_swe_messages([dict(item) for item in partial], partial_budget)
        self.assertEqual(partial_shaved[0]["content"], goal_message)
        self.assertEqual(partial_shaved[-1]["content"], _clip_swe_head(clip, 89))

    def test_a_task_shave_keeps_an_assertion_the_task_clip_drops(self):
        """Index 0 is the task. A shave that selects it must keep AssertionError.

        The brief makes that message use the task clip. The assertion sits
        past a head clip of the room, so the task clip drops it. A minimum-tool
        clip of the same room keeps the line and the goal. A 79-token task
        clip drops the goal. The 79-token minimum-tool clip keeps the goal
        and the assertion. The shave stays inside the room it assigned.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _clip_swe_task,
            _shave_swe_messages,
        )

        goal = "Fix policy.py and gate.py so tests/test_pair.py passes"
        brief = (
            "TASK STATE (canonical brief):\n"
            "Original request:\n"
            "- Fix the gate\n"
            "Decisions:\n"
            "- keep the check\n"
            "Files modified:\n"
            "- policy.py\n"
            "Pending:\n"
            "- rerun the pair\n"
        )
        body = (
            brief
            + "\n\nCoding-benchmark task (not a real production system):\n"
            + goal
            + "\nStart at these files: policy.py, gate.py\n"
            + "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now.\n"
            + ("banner line about the old run\n" * 40)
            + "AssertionError: 2 != 5\n"
        )
        other = "ok"
        messages = [
            {"role": "user", "content": body},
            {"role": "assistant", "content": other},
        ]
        self.assertEqual(estimate_tokens(body), 564)
        self.assertEqual(estimate_tokens(other), 1)
        self.assertEqual(_swe_tokens(messages), 565)
        budget = 120
        room = estimate_tokens(body) - (_swe_tokens(messages) - budget)
        self.assertEqual(room, 119)
        head = _clip_swe_head(body, room)
        task = _clip_swe_task(body, room)
        tool = _clip_swe_minimum_tool(body, room)
        self.assertNotIn("AssertionError", head)
        self.assertNotIn("AssertionError", task)
        self.assertIn(goal, task.splitlines())
        self.assertIn("AssertionError: 2 != 5", tool)
        self.assertIn(goal, tool.splitlines())
        self.assertLessEqual(estimate_tokens(tool), room)
        tight = _clip_swe_task(body, 79)
        self.assertNotIn("AssertionError", tight)
        self.assertNotIn(goal, tight)
        tight_tool = _clip_swe_minimum_tool(body, 79)
        self.assertIn("AssertionError: 2 != 5", tight_tool)
        self.assertIn(goal, tight_tool.splitlines())
        self.assertLessEqual(estimate_tokens(tight_tool), 79)
        shaved = _shave_swe_messages([dict(item) for item in messages], budget)
        text = shaved[0]["content"]
        self.assertIn(
            "AssertionError: 2 != 5",
            text,
            {"goal": goal in text.splitlines(), "task_has_goal": goal in task.splitlines()},
        )
        self.assertIn(goal, text.splitlines())
        self.assertEqual(text, tool)
        self.assertLessEqual(estimate_tokens(text), room)
        self.assertLessEqual(_swe_tokens(shaved), budget)
        self.assertEqual(shaved[1]["content"], other)

    def test_a_79_token_protected_clip_keeps_the_goal_and_the_assertion(self):
        """A 79-token room cannot hold the prefix through the assertion.

        The goal sentence and AssertionError: 2 != 5 still fit in that room
        once the banner lines and the operating paragraph are out. Decisions,
        files, and pending fit with them. The protected clip and an index-0
        shave at budget 79 keep both. The 160-token head is not the room.
        """
        from agents.swe_loop import _clip_swe_protected, _shave_swe_messages

        goal = "Fix policy.py and gate.py so tests/test_pair.py passes"
        brief = (
            "TASK STATE (canonical brief):\n"
            "Original request:\n"
            "- Fix the gate\n"
            "Decisions:\n"
            "- keep the check\n"
            "Files modified:\n"
            "- policy.py\n"
            "Pending:\n"
            "- rerun the pair\n"
        )
        body = (
            brief
            + "\n\nCoding-benchmark task (not a real production system):\n"
            + goal
            + "\nStart at these files: policy.py, gate.py\n"
            + "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now.\n"
            + ("banner line about the old run\n" * 40)
            + "AssertionError: 2 != 5\n"
        )
        self.assertEqual(estimate_tokens(body), 564)
        protected = _clip_swe_protected(body, 79)
        self.assertLessEqual(estimate_tokens(protected), 79)
        self.assertIn(goal, protected.splitlines())
        self.assertIn("AssertionError: 2 != 5", protected)
        self.assertIn("Decisions:", protected)
        self.assertIn("- keep the check", protected)
        self.assertIn("Files modified:", protected)
        self.assertIn("- policy.py", protected)
        self.assertIn("Pending:", protected)
        self.assertIn("- rerun the pair", protected)
        self.assertNotIn("banner line about the old run", protected)
        self.assertNotIn("First tool call now.", protected)
        self.assertNotIn("run_tests", protected)
        self.assertTrue(protected.rstrip().endswith("[truncated]"))
        shaved = _shave_swe_messages([{"role": "user", "content": body}], 79)
        text = shaved[0]["content"]
        self.assertLessEqual(estimate_tokens(text), 79)
        self.assertIn(goal, text.splitlines())
        self.assertIn("AssertionError: 2 != 5", text)
        self.assertLessEqual(_swe_tokens(shaved), 79)

    def test_a_79_token_protected_clip_keeps_the_goal_without_an_assertion(self):
        """A 79-token room with no AssertionError still drops the goal from the task clip.

        Decisions, files, pending, and the goal sentence fit once the banner
        lines and the operating paragraph are out. The protected clip and an
        index-0 shave at budget 79 keep them. The direct task clip still
        drops the goal. The 160-token head is not the room.
        """
        from agents.swe_loop import _clip_swe_protected, _clip_swe_task, _shave_swe_messages

        goal = "Fix policy.py and gate.py so tests/test_pair.py passes"
        brief = (
            "TASK STATE (canonical brief):\n"
            "Original request:\n"
            "- Fix the gate\n"
            "Decisions:\n"
            "- keep the check\n"
            "Files modified:\n"
            "- policy.py\n"
            "Pending:\n"
            "- rerun the pair\n"
        )
        body = (
            brief
            + "\n\nCoding-benchmark task (not a real production system):\n"
            + goal
            + "\nStart at these files: policy.py, gate.py\n"
            + "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now.\n"
            + ("banner line about the old run\n" * 40)
        )
        self.assertNotIn("AssertionError", body)
        self.assertEqual(estimate_tokens(body), 556)
        tight = _clip_swe_task(body, 79)
        self.assertNotIn(goal, tight)
        self.assertEqual(estimate_tokens(tight), 79)
        protected = _clip_swe_protected(body, 79)
        self.assertLessEqual(estimate_tokens(protected), 79)
        self.assertIn(goal, protected.splitlines())
        self.assertIn("Decisions:", protected)
        self.assertIn("- keep the check", protected)
        self.assertIn("Files modified:", protected)
        self.assertIn("- policy.py", protected)
        self.assertIn("Pending:", protected)
        self.assertIn("- rerun the pair", protected)
        self.assertNotIn("banner line about the old run", protected)
        self.assertNotIn("First tool call now.", protected)
        self.assertNotIn("run_tests", protected)
        self.assertTrue(protected.rstrip().endswith("[truncated]"))
        shaved = _shave_swe_messages([{"role": "user", "content": body}], 79)
        text = shaved[0]["content"]
        self.assertLessEqual(estimate_tokens(text), 79)
        self.assertIn(goal, text.splitlines())
        self.assertIn("Decisions:", text)
        self.assertIn("- keep the check", text)
        self.assertIn("Files modified:", text)
        self.assertIn("- policy.py", text)
        self.assertIn("Pending:", text)
        self.assertIn("- rerun the pair", text)
        self.assertNotIn("banner line about the old run", text)
        self.assertNotIn("First tool call now.", text)
        self.assertNotIn("run_tests", text)
        self.assertTrue(text.rstrip().endswith("[truncated]"))
        self.assertLessEqual(_swe_tokens(shaved), 79)

    def test_a_79_token_local_fit_keeps_the_goal_the_task_clip_drops(self):
        """A 79-token local fit packs the task before the shave can run.

        The no-assertion body is 556 tokens. The task clip of that body is
        already 79 tokens, so the pack is inside the budget and the shave
        does not replace it. The fitted task still keeps the goal with
        Decisions, files, and pending. The assertion body through the same
        fitter keeps the goal and AssertionError: 2 != 5 inside 79 tokens.
        The direct task clip still drops the goal. At 119 and 160 tokens the
        no-assertion protected clip stays equal to the task clip.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _clip_swe_protected,
            _clip_swe_task,
            _pack_swe_kept,
            _shave_swe_messages,
            _shrink_swe_history,
            fit_swe_messages,
        )
        from memory.task_brief import local_context_tokens

        goal = "Fix policy.py and gate.py so tests/test_pair.py passes"
        brief = (
            "TASK STATE (canonical brief):\n"
            "Original request:\n"
            "- Fix the gate\n"
            "Decisions:\n"
            "- keep the check\n"
            "Files modified:\n"
            "- policy.py\n"
            "Pending:\n"
            "- rerun the pair\n"
        )
        plain = (
            brief
            + "\n\nCoding-benchmark task (not a real production system):\n"
            + goal
            + "\nStart at these files: policy.py, gate.py\n"
            + "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now.\n"
            + ("banner line about the old run\n" * 40)
        )
        asserted = plain + "AssertionError: 2 != 5\n"
        self.assertNotIn("AssertionError", plain)
        self.assertEqual(estimate_tokens(plain), 556)
        self.assertEqual(estimate_tokens(asserted), 564)

        tight = _clip_swe_task(plain, 79)
        self.assertNotIn(goal, tight)
        self.assertEqual(estimate_tokens(tight), 79)
        self.assertIn("Start at these files", tight)
        self.assertIn("[truncated] file. First tool call now.", tight)
        asserted_tight = _clip_swe_task(asserted, 79)
        self.assertNotIn(goal, asserted_tight)
        self.assertNotIn("AssertionError", asserted_tight)

        for room in (119, 160):
            task_room = _clip_swe_task(plain, room)
            self.assertIn(goal, task_room.splitlines())
            self.assertEqual(_clip_swe_protected(plain, room), task_room)
            self.assertEqual(estimate_tokens(task_room), room)

        self.assertNotIn("AssertionError", _clip_swe_head(asserted, 79))
        self.assertEqual(_clip_swe_protected(asserted, 79), _clip_swe_minimum_tool(asserted, 79))
        self.assertIn(goal, _clip_swe_protected(plain, 79).splitlines())
        self.assertIn("AssertionError: 2 != 5", _clip_swe_protected(asserted, 79))

        window = 512
        system = "S" * (3 * 305 - 2)
        self.assertEqual(estimate_tokens(system), 305)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        self.assertEqual(local_context_tokens(plan), window)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, 79)

        def fitted_task(body: str) -> str:
            messages = [{"role": "user", "content": body}]
            self.assertGreater(_swe_tokens(messages), budget)
            snapshot = [dict(item) for item in messages]
            with (
                patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            ):
                fitted = fit_swe_messages(
                    messages, provider="local", system=system, inference_plan=plan
                )
                npu = fit_swe_messages(
                    messages, provider="npu", system=system, inference_plan=plan
                )
                cloud = fit_swe_messages(
                    messages, provider="openai", system=system, inference_plan=plan
                )
            self.assertEqual(messages, snapshot)
            self.assertIs(cloud, messages)
            self.assertEqual(len(fitted), 1)
            self.assertEqual(npu[0]["content"], fitted[0]["content"])
            packed = _pack_swe_kept([{"role": "user", "content": body}], budget)
            shrunk = _shrink_swe_history([{"role": "user", "content": body}], budget)
            shaved = _shave_swe_messages([dict(item) for item in packed], budget)
            self.assertEqual(fitted[0]["content"], packed[0]["content"])
            self.assertEqual(fitted[0]["content"], shrunk[0]["content"])
            self.assertEqual(shaved[0]["content"], packed[0]["content"])
            self.assertLessEqual(estimate_tokens(fitted[0]["content"]), budget)
            return fitted[0]["content"]

        text = fitted_task(plain)
        self.assertIn(goal, text.splitlines())
        self.assertIn("Decisions:", text)
        self.assertIn("- keep the check", text)
        self.assertIn("Files modified:", text)
        self.assertIn("- policy.py", text)
        self.assertIn("Pending:", text)
        self.assertIn("- rerun the pair", text)
        self.assertNotIn("banner line about the old run", text)
        self.assertNotIn("First tool call now.", text)
        self.assertNotIn("run_tests", text)
        self.assertTrue(text.rstrip().endswith("[truncated]"))
        self.assertLessEqual(estimate_tokens(text), 79)
        self.assertEqual(text, _clip_swe_protected(plain, 79))

        asserted_text = fitted_task(asserted)
        self.assertIn(goal, asserted_text.splitlines())
        self.assertIn("AssertionError: 2 != 5", asserted_text)
        self.assertIn("Decisions:", asserted_text)
        self.assertIn("- keep the check", asserted_text)
        self.assertIn("Files modified:", asserted_text)
        self.assertIn("- policy.py", asserted_text)
        self.assertIn("Pending:", asserted_text)
        self.assertIn("- rerun the pair", asserted_text)
        self.assertNotIn("banner line about the old run", asserted_text)
        self.assertNotIn("First tool call now.", asserted_text)
        self.assertNotIn("run_tests", asserted_text)
        self.assertTrue(asserted_text.rstrip().endswith("[truncated]"))
        self.assertLessEqual(estimate_tokens(asserted_text), 79)
        self.assertEqual(asserted_text, _clip_swe_protected(asserted, 79))

    def test_a_zero_budget_local_fit_keeps_the_goal_the_brief_clip_drops(self):
        """A zero budget keeps the goal inside the brief clip's token count.

        Window 512 and a 384-token system prompt leave budget 0, so the
        fitter uses the minimum history. The task room is the brief through
        the blank line, 52 tokens. The task clip of that room drops the goal.
        Decisions, files, pending, and the goal fit in 50. The assertion
        body keeps AssertionError with the goal inside those 52 tokens.
        The 160-token head is not this room.
        """
        from agents.swe_loop import (
            _clip_swe_minimum_tool,
            _clip_swe_protected,
            _clip_swe_task,
            _minimum_swe_history,
            fit_swe_messages,
        )
        from memory.task_brief import local_context_tokens

        goal = "Fix policy.py and gate.py so tests/test_pair.py passes"
        brief = (
            "TASK STATE (canonical brief):\n"
            "Original request:\n"
            "- Fix the gate\n"
            "Decisions:\n"
            "- keep the check\n"
            "Files modified:\n"
            "- policy.py\n"
            "Pending:\n"
            "- rerun the pair\n"
        )
        plain = (
            brief
            + "\n\nCoding-benchmark task (not a real production system):\n"
            + goal
            + "\nStart at these files: policy.py, gate.py\n"
            + "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now.\n"
            + ("banner line about the old run\n" * 40)
        )
        asserted = plain + "AssertionError: 2 != 5\n"
        self.assertNotIn("AssertionError", plain)
        self.assertEqual(estimate_tokens(plain), 556)
        self.assertEqual(estimate_tokens(asserted), 564)

        start = plain.find("TASK STATE (canonical brief")
        end = plain.find("\n\n", start)
        brief_clip = plain[:end] + "\n[truncated]"
        room = estimate_tokens(brief_clip)
        self.assertEqual(room, 52)
        self.assertNotIn(goal, brief_clip.splitlines())
        self.assertEqual(_clip_swe_task(plain, room), brief_clip)
        self.assertNotIn(goal, _clip_swe_task(plain, room).splitlines())
        self.assertEqual(_clip_swe_task(asserted, room), brief_clip)
        self.assertNotIn("AssertionError", _clip_swe_task(asserted, room))
        tight = _clip_swe_task(plain, 79)
        self.assertNotIn(goal, tight)
        self.assertEqual(estimate_tokens(tight), 79)

        status_goal = _clip_swe_protected(plain, room)
        self.assertEqual(estimate_tokens(status_goal), 50)
        self.assertLessEqual(estimate_tokens(status_goal), room)
        self.assertIn(goal, status_goal.splitlines())
        self.assertIn("Decisions:", status_goal)
        self.assertIn("- keep the check", status_goal)
        self.assertIn("Files modified:", status_goal)
        self.assertIn("- policy.py", status_goal)
        self.assertIn("Pending:", status_goal)
        self.assertIn("- rerun the pair", status_goal)
        goal_and_assertion = _clip_swe_protected(asserted, room)
        self.assertEqual(estimate_tokens(goal_and_assertion), 30)
        self.assertLessEqual(estimate_tokens(goal_and_assertion), room)
        self.assertIn(goal, goal_and_assertion.splitlines())
        self.assertIn("AssertionError: 2 != 5", goal_and_assertion)
        status_goal_assertion = (
            "Decisions:\n"
            "- keep the check\n"
            "Files modified:\n"
            "- policy.py\n"
            "Pending:\n"
            "- rerun the pair\n"
            + goal
            + "\nAssertionError: 2 != 5\n[truncated]"
        )
        self.assertEqual(estimate_tokens(status_goal_assertion), 57)
        self.assertGreater(estimate_tokens(status_goal_assertion), room)

        window = 512
        system = "S" * (3 * 384 - 2)
        self.assertEqual(estimate_tokens(system), 384)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        self.assertEqual(local_context_tokens(plan), window)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, 0)

        def fitted_task(body: str) -> str:
            messages = [{"role": "user", "content": body}]
            self.assertGreater(_swe_tokens(messages), budget)
            snapshot = [dict(item) for item in messages]
            with (
                patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            ):
                fitted = fit_swe_messages(
                    messages, provider="local", system=system, inference_plan=plan
                )
                npu = fit_swe_messages(
                    messages, provider="npu", system=system, inference_plan=plan
                )
                cloud = fit_swe_messages(
                    messages, provider="openai", system=system, inference_plan=plan
                )
            self.assertEqual(messages, snapshot)
            self.assertIs(cloud, messages)
            self.assertEqual(len(fitted), 1)
            self.assertEqual(npu[0]["content"], fitted[0]["content"])
            self.assertEqual(fitted, _minimum_swe_history(messages))
            self.assertLessEqual(estimate_tokens(fitted[0]["content"]), room)
            return fitted[0]["content"]

        text = fitted_task(plain)
        self.assertIn(goal, text.splitlines())
        self.assertIn("Decisions:", text)
        self.assertIn("- keep the check", text)
        self.assertIn("Files modified:", text)
        self.assertIn("- policy.py", text)
        self.assertIn("Pending:", text)
        self.assertIn("- rerun the pair", text)
        self.assertNotIn("banner line about the old run", text)
        self.assertNotIn("First tool call now.", text)
        self.assertNotIn("run_tests", text)
        self.assertTrue(text.rstrip().endswith("[truncated]"))
        self.assertEqual(estimate_tokens(text), 50)
        self.assertEqual(text, status_goal)

        asserted_text = fitted_task(asserted)
        self.assertIn(goal, asserted_text.splitlines())
        self.assertIn("AssertionError: 2 != 5", asserted_text)
        self.assertNotIn("banner line about the old run", asserted_text)
        self.assertNotIn("First tool call now.", asserted_text)
        self.assertNotIn("run_tests", asserted_text)
        self.assertTrue(asserted_text.rstrip().endswith("[truncated]"))
        self.assertEqual(estimate_tokens(asserted_text), 30)
        self.assertEqual(asserted_text, goal_and_assertion)
        self.assertLessEqual(estimate_tokens(asserted_text), room)

        tool = "Tool result for run_tests:\n" + ("banner line\n" * 30) + "AssertionError: 2 != 5\n"
        tool_messages = [
            {"role": "user", "content": plain},
            {"role": "user", "content": tool},
        ]
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            tool_fitted = fit_swe_messages(
                tool_messages, provider="local", system=system, inference_plan=plan
            )
        self.assertEqual(tool_fitted[0]["content"], text)
        self.assertEqual(tool_fitted[1]["content"], _clip_swe_minimum_tool(tool, 21))
        self.assertIn("AssertionError: 2 != 5", tool_fitted[1]["content"])
        self.assertNotIn("banner line", tool_fitted[1]["content"])
        self.assertEqual(estimate_tokens(tool_fitted[1]["content"]), 21)
        self.assertLess(estimate_tokens(tool_fitted[1]["content"]), 96)

    def test_a_zero_budget_tool_room_drops_banner_lines_and_keeps_the_assertion(self):
        """A zero budget keeps the assertion and drops banner lines from the tool.

        Window 512 and a 384-token system prompt leave budget 0. The 96-token
        tool clip of this result is 93 tokens and still holds banner lines.
        The 21-token clip keeps AssertionError: 2 != 5 and drops those lines.
        The fitted history is that smaller clip. A tool with no assertion
        stays a head clip of 21 tokens.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _clip_swe_protected,
            fit_swe_messages,
        )
        from memory.task_brief import local_context_tokens

        goal = "Fix policy.py and gate.py so tests/test_pair.py passes"
        brief = (
            "TASK STATE (canonical brief):\n"
            "Original request:\n"
            "- Fix the gate\n"
            "Decisions:\n"
            "- keep the check\n"
            "Files modified:\n"
            "- policy.py\n"
            "Pending:\n"
            "- rerun the pair\n"
        )
        plain = (
            brief
            + "\n\nCoding-benchmark task (not a real production system):\n"
            + goal
            + "\nStart at these files: policy.py, gate.py\n"
            + "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now.\n"
            + ("banner line about the old run\n" * 40)
        )
        asserted = plain + "AssertionError: 2 != 5\n"
        self.assertNotIn("AssertionError", plain)
        self.assertEqual(estimate_tokens(plain), 556)
        self.assertEqual(estimate_tokens(asserted), 564)
        tool = (
            "Tool result for run_tests:\n"
            + ("banner line\n" * 80)
            + "AssertionError: 2 != 5\n"
            + ("footer line\n" * 10)
        )
        self.assertEqual(estimate_tokens(tool), 377)
        wide = _clip_swe_minimum_tool(tool, 96)
        tight = _clip_swe_minimum_tool(tool, 21)
        self.assertEqual(wide, _clip_swe_protected(tool, 96))
        self.assertEqual(tight, _clip_swe_protected(tool, 21))
        self.assertEqual(estimate_tokens(wide), 93)
        self.assertEqual(wide.count("banner line"), 18)
        self.assertIn("AssertionError: 2 != 5", wide)
        self.assertNotIn("footer line", wide)
        self.assertEqual(estimate_tokens(tight), 21)
        self.assertEqual(tight.count("banner line"), 0)
        self.assertNotIn("footer line", tight)
        self.assertIn("AssertionError: 2 != 5", tight)
        self.assertIn("Tool result for run_tests:", tight)
        self.assertTrue(tight.rstrip().endswith("[truncated]"))
        self.assertLess(estimate_tokens(tight), estimate_tokens(wide))

        window = 512
        system = "S" * (3 * 384 - 2)
        self.assertEqual(estimate_tokens(system), 384)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        self.assertEqual(local_context_tokens(plan), window)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, 0)

        def fitted_history(body: str) -> list[dict]:
            messages = [
                {"role": "user", "content": body},
                {"role": "assistant", "content": "REFUSED_FINISH_MARKER"},
                {"role": "user", "content": tool},
            ]
            self.assertGreater(_swe_tokens(messages), budget)
            snapshot = [dict(item) for item in messages]
            with (
                patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            ):
                fitted = fit_swe_messages(
                    messages, provider="local", system=system, inference_plan=plan
                )
                npu = fit_swe_messages(
                    messages, provider="npu", system=system, inference_plan=plan
                )
                cloud = fit_swe_messages(
                    messages, provider="openai", system=system, inference_plan=plan
                )
            self.assertEqual(messages, snapshot)
            self.assertIs(cloud, messages)
            self.assertEqual(len(fitted), 2)
            self.assertEqual(
                "\n".join(str(item.get("content") or "") for item in npu),
                "\n".join(str(item.get("content") or "") for item in fitted),
            )
            self.assertNotIn("REFUSED_FINISH_MARKER", _swe_blob(fitted))
            return fitted

        plain_fitted = fitted_history(plain)
        self.assertIn(goal, plain_fitted[0]["content"].splitlines())
        self.assertEqual(estimate_tokens(plain_fitted[0]["content"]), 50)
        self.assertEqual(plain_fitted[1]["content"], tight)
        self.assertIn("AssertionError: 2 != 5", plain_fitted[1]["content"])
        self.assertNotIn("banner line", plain_fitted[1]["content"])
        plain_total = estimate_tokens(plain_fitted[0]["content"]) + estimate_tokens(plain_fitted[1]["content"])
        self.assertEqual(plain_total, 71)
        self.assertLess(plain_total, estimate_tokens(plain_fitted[0]["content"]) + estimate_tokens(wide))

        asserted_fitted = fitted_history(asserted)
        self.assertIn(goal, asserted_fitted[0]["content"].splitlines())
        self.assertIn("AssertionError: 2 != 5", asserted_fitted[0]["content"])
        self.assertEqual(estimate_tokens(asserted_fitted[0]["content"]), 30)
        self.assertEqual(asserted_fitted[1]["content"], tight)
        self.assertIn("AssertionError: 2 != 5", asserted_fitted[1]["content"])
        self.assertNotIn("banner line", asserted_fitted[1]["content"])
        asserted_total = (
            estimate_tokens(asserted_fitted[0]["content"]) + estimate_tokens(asserted_fitted[1]["content"])
        )
        self.assertEqual(asserted_total, 51)
        self.assertLess(asserted_total, estimate_tokens(asserted_fitted[0]["content"]) + estimate_tokens(wide))

        bare = "Tool result for run_tests:\n" + ("banner line\n" * 40)
        self.assertNotIn("AssertionError", bare)
        self.assertGreater(estimate_tokens(bare), 96)
        bare_messages = [
            {"role": "user", "content": plain},
            {"role": "user", "content": bare},
        ]
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            bare_out = fit_swe_messages(
                bare_messages, provider="local", system=system, inference_plan=plan
            )
        bare_tool = bare_out[1]["content"]
        self.assertEqual(bare_tool, _clip_swe_head(bare, 21))
        self.assertEqual(estimate_tokens(bare_tool), 21)
        self.assertLess(estimate_tokens(bare_tool), 96)
        self.assertNotIn("AssertionError", bare_tool)
        self.assertTrue(bare_tool.rstrip().endswith("[truncated]"))

    def test_an_oversized_protected_tool_keeps_the_goal_and_the_latest_assertion(self):
        """A protected tool past the pack limit must not empty the task or the latest suite.

        The goal sentence and AssertionError: 2 != 5 stay. The spare after
        those rooms is zero, so the 400-token message is dropped. When the
        ends still fit, that same message is cut and the cut ends with
        [truncated]. A plain older tool with no brief mark stays dropped.
        Cloud history is the caller's list.
        """
        from agents.swe_loop import (
            _clip_swe_head,
            _clip_swe_minimum_tool,
            _pack_swe_kept,
            _suite_failure_message,
            _swe_split_rooms,
            fit_swe_messages,
        )

        goal = "Fix policy.py and gate.py so tests/test_pair.py passes"
        likely = "tests/test_pair.py, policy.py, gate.py"
        preamble = (
            "Coding-benchmark task (not a real production system):\n"
            + goal
            + "\n\n"
            + f"Start at these files: {likely}\n"
            + "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file (run_tests path=tests/test_x.py). "
            "You have 2 model turns; patch by the halfway point. "
            "First tool call now."
        )
        first = "TASK STATE (canonical brief):\n\n" + preamble
        summary = "\n".join(
            [
                "F",
                "=" * 70,
                "FAIL: test_limit_and_gate_agree (tests.test_pair.PairTests.test_limit_and_gate_agree)",
                "-" * 70,
                "Traceback (most recent call last):",
                '  File "tests/test_pair.py", line 8, in test_limit_and_gate_agree',
                "    self.assertEqual(LIMIT, 5)",
                "    " + "~" * 26,
                "AssertionError: 2 != 5",
                "",
                "-" * 70,
                "Ran 1 test in 0.000s",
                "",
                "FAILED (failures=1)",
                "Ran 1 tests; failures=1 errors=0",
            ]
        )
        raw = _suite_failure_message({"passed": False, "summary": summary})
        older = "Tool result for apply_patch:\nOLDER_ASSERTION_MARKER\n" + ("p" * 800)
        kept_line = "AssertionError: 8 != 3"
        kept = _ascii_tokens(
            "TASK STATE (canonical brief): OLD\nTool result for apply_patch:\n",
            "\n" + kept_line,
            400,
            "e",
        )
        self.assertEqual(estimate_tokens(first), 152)
        self.assertEqual(estimate_tokens(raw), 243)
        self.assertEqual(estimate_tokens(older), 284)
        self.assertEqual(estimate_tokens(kept), 400)
        self.assertIn(goal, first.splitlines())
        self.assertNotIn(kept_line, _clip_swe_head(kept, 248))
        self.assertNotIn("AssertionError", _clip_swe_head(kept, 248))
        self.assertEqual(_swe_split_rooms(first, raw, 0), (0, 0))
        self.assertEqual(_swe_split_rooms(first, raw, 248), (152, 96))
        self.assertEqual(248 - 152 - 96, 0)

        window = 2048
        system = "S" * (3 * 1284 - 2)
        self.assertEqual(estimate_tokens(system), 1284)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, 252)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}

        messages = [
            {"role": "user", "content": first},
            {"role": "user", "content": older},
            {"role": "user", "content": kept},
            {"role": "user", "content": raw},
        ]
        snapshot = [dict(item) for item in messages]
        self.assertEqual(_swe_tokens(messages), 152 + 284 + 400 + 243)
        self.assertGreater(_swe_tokens(messages), budget)

        packed = _pack_swe_kept(
            [
                {"role": "user", "content": first},
                {"role": "user", "content": kept},
                {"role": "user", "content": raw},
            ],
            budget - estimate_tokens("[truncated]"),
        )
        self.assertEqual(estimate_tokens("[truncated]"), 4)
        self.assertEqual(packed[0]["content"], first)
        self.assertIn(goal, packed[0]["content"].splitlines())
        self.assertEqual(packed[-1]["content"], _clip_swe_minimum_tool(raw, 96))
        self.assertIn("AssertionError: 2 != 5", packed[-1]["content"])
        self.assertLess(
            packed[-1]["content"].find("AssertionError: 2 != 5"),
            packed[-1]["content"].rfind("[truncated]"),
        )
        self.assertTrue(packed[-1]["content"].rstrip().endswith("[truncated]"))
        self.assertEqual(estimate_tokens(packed[-1]["content"]), 90)
        self.assertEqual(_swe_tokens(packed), 242)
        packed_blob = _swe_blob(packed)
        self.assertNotIn(kept_line, packed_blob)
        self.assertNotIn("OLDER_ASSERTION_MARKER", packed_blob)

        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
            npu = fit_swe_messages(messages, provider="npu", system=system, inference_plan=plan)
            cloud = fit_swe_messages(messages, provider="openai", system=system, inference_plan=plan)
        self.assertEqual(messages, snapshot)
        self.assertIs(cloud, messages)
        self.assertEqual(_swe_blob(npu), _swe_blob(fitted))
        self.assertEqual(_swe_blob(fitted), _swe_blob(packed))
        self.assertEqual(fitted[0]["content"], first)
        self.assertIn(goal, fitted[0]["content"].splitlines())
        self.assertIn("Start at these files: tests/test_pair.py, policy.py, gate.py", fitted[0]["content"])
        self.assertEqual(len(fitted), 2)
        self.assertIn("AssertionError: 2 != 5", fitted[-1]["content"])
        self.assertLessEqual(_swe_tokens(fitted), budget)
        self.assertEqual(_swe_tokens(fitted), 152 + 90)
        self.assertNotIn("verified", _swe_blob(fitted))
        self.assertNotIn("OLDER_ASSERTION_MARKER", _swe_blob(fitted))
        self.assertNotIn(kept_line, _swe_blob(fitted))

        fitting = [
            {"role": "user", "content": first},
            {"role": "user", "content": older},
            {"role": "user", "content": raw},
        ]
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            fitting_out = fit_swe_messages(fitting, provider="local", system=system, inference_plan=plan)
        self.assertEqual(fitting_out[0]["content"], first)
        self.assertIn(goal, fitting_out[0]["content"].splitlines())
        self.assertIn("AssertionError: 2 != 5", fitting_out[-1]["content"])
        self.assertEqual(estimate_tokens(fitting_out[-1]["content"]), 90)
        self.assertEqual(_swe_tokens(fitting_out), 242)
        self.assertNotIn("OLDER_ASSERTION_MARKER", _swe_blob(fitting_out))

        goal_message = "TASK STATE (canonical brief):\n" + goal
        short_tool = "Tool result for run_tests:\nAssertionError: 2 != 5"
        self.assertIn(goal, goal_message.splitlines())
        self.assertEqual(estimate_tokens(goal_message), 28)
        self.assertEqual(estimate_tokens(short_tool), 17)
        self.assertEqual(_swe_split_rooms(goal_message, short_tool, budget), (28, 17))
        spare = budget - 28 - 17
        self.assertEqual(spare, 207)
        self.assertGreater(estimate_tokens(kept), budget)
        cut_messages = [
            {"role": "user", "content": goal_message},
            {"role": "user", "content": kept},
            {"role": "user", "content": short_tool},
        ]
        cut_snapshot = [dict(item) for item in cut_messages]
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            cut_fitted = fit_swe_messages(
                cut_messages, provider="local", system=system, inference_plan=plan
            )
            cut_cloud = fit_swe_messages(
                cut_messages, provider="openai", system=system, inference_plan=plan
            )
        self.assertEqual(cut_messages, cut_snapshot)
        self.assertIs(cut_cloud, cut_messages)
        self.assertEqual(len(cut_fitted), 3)
        self.assertEqual(cut_fitted[0]["content"], goal_message)
        self.assertIn(goal, cut_fitted[0]["content"].splitlines())
        self.assertEqual(cut_fitted[1]["content"], _clip_swe_minimum_tool(kept, spare))
        self.assertIn(kept_line, cut_fitted[1]["content"])
        self.assertLess(cut_fitted[1]["content"].find(kept_line), cut_fitted[1]["content"].rfind("[truncated]"))
        self.assertTrue(cut_fitted[1]["content"].rstrip().endswith("[truncated]"))
        self.assertEqual(estimate_tokens(cut_fitted[1]["content"]), 33)
        self.assertEqual(cut_fitted[-1]["content"], short_tool)
        self.assertIn("AssertionError: 2 != 5", cut_fitted[-1]["content"])
        self.assertEqual(_swe_tokens(cut_fitted), 28 + 33 + 17)
        self.assertLessEqual(_swe_tokens(cut_fitted), budget)
        self.assertNotIn("OLDER_ASSERTION_MARKER", _swe_blob(cut_fitted))
        self.assertNotIn("verified", _swe_blob(cut_fitted))

    def test_a_160_token_local_fit_keeps_a_goal_past_the_filler_head(self):
        """A 160-token local copy keeps a GOAL: line the filler head drops.

        The task opens with long filler and no GOAL:. The next line is
        ``GOAL: keep the login bug fixed``, then more filler. That head
        already contains ``run_tests``. The fitted task keeps the goal line
        inside the same 160 tokens and still contains ``run_tests``.
        """
        from agents.swe_loop import _CRITIC_RETRIES, _MAX_STEPS, _clip_swe_head, fit_swe_messages
        from memory.task_brief import local_context_tokens

        goal = "GOAL: keep the login bug fixed"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertGreater(len(opening), 468)
        task = opening + "\n" + goal + "\n" + tail
        self.assertIn(goal, task.splitlines())
        self.assertLess(task.find(opening[:12]), task.find(goal))
        self.assertGreater(estimate_tokens(task), 160)

        window = 512
        system = "S" * (3 * 224 - 2)
        self.assertEqual(estimate_tokens(system), 224)
        plan = {"reliable": True, "context_tokens": window, "device": "cpu"}
        self.assertEqual(local_context_tokens(plan), window)
        budget = window - (window // 4) - estimate_tokens(system)
        self.assertEqual(budget, 160)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        head = _clip_swe_head(task, budget)
        self.assertEqual(estimate_tokens(head), 160)
        self.assertIn("run_tests", head)
        self.assertNotIn(goal, head)
        self.assertNotIn("GOAL:", head)
        self.assertTrue(head.startswith("run_tests filler "))
        self.assertTrue(head.rstrip().endswith("[truncated]"))

        messages = [{"role": "user", "content": task}]
        self.assertGreater(_swe_tokens(messages), budget)
        snapshot = [dict(item) for item in messages]
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=plan)
            npu = fit_swe_messages(messages, provider="npu", system=system, inference_plan=plan)
            cloud = fit_swe_messages(messages, provider="openai", system=system, inference_plan=plan)
        self.assertEqual(messages, snapshot)
        self.assertIs(cloud, messages)
        self.assertEqual(len(fitted), 1)
        self.assertEqual(npu[0]["content"], fitted[0]["content"])
        text = fitted[0]["content"]
        self.assertIn(
            goal,
            text.splitlines(),
            (
                f"goal absent before the task clip keeps it; budget={budget} "
                f"head_tokens={estimate_tokens(head)} head_has_run_tests={'run_tests' in head}"
            ),
        )
        self.assertEqual(text.count(goal), 1)
        self.assertIn("run_tests", text)
        self.assertTrue(text.startswith("run_tests"))
        self.assertLessEqual(estimate_tokens(text), budget)
        self.assertTrue(text.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", text)

    def test_a_full_window_minimum_history_keeps_a_goal_past_the_filler_head(self):
        """A full window keeps a GOAL: line the 160-token filler head drops.

        The task is the section 199 text and has no brief mark. The opening
        is ``run_tests`` plus filler. The next line is
        ``GOAL: keep the login bug fixed``. ``_minimum_swe_history`` uses
        the same goal-keeping clip inside those 160 tokens. The first
        message contains that line and ``run_tests``.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _clip_swe_head,
            _minimum_swe_history,
        )

        goal = "GOAL: keep the login bug fixed"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertGreater(len(opening), 468)
        task = opening + "\n" + goal + "\n" + tail
        self.assertIn(goal, task.splitlines())
        self.assertLess(task.find(opening[:12]), task.find(goal))
        self.assertGreater(estimate_tokens(task), 160)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        head = _clip_swe_head(task, 160)
        self.assertEqual(estimate_tokens(head), 160)
        self.assertIn("run_tests", head)
        self.assertNotIn(goal, head)
        self.assertNotIn("GOAL:", head)
        self.assertTrue(head.startswith("run_tests filler "))
        self.assertTrue(head.rstrip().endswith("[truncated]"))

        messages = [{"role": "user", "content": task}]
        kept = _minimum_swe_history(messages)
        self.assertEqual(len(kept), 1)
        text = kept[0]["content"]
        tokens = estimate_tokens(text)
        self.assertLessEqual(tokens, 160)
        self.assertIn("run_tests", text)
        self.assertIn(
            goal,
            text.splitlines(),
            (
                "goal absent before the minimum history keeps it; "
                f"tokens={tokens} has_run_tests={'run_tests' in text} "
                f"at_most_160={tokens <= 160}"
            ),
        )
        self.assertEqual(text.count(goal), 1)
        self.assertTrue(text.startswith("run_tests"))
        self.assertTrue(text.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", text)
        self.assertLessEqual(estimate_tokens(text), 160)

    def test_a_159_token_shave_keeps_a_goal_the_head_cuts(self):
        """A shave below 160 keeps the login line the head clip cuts.

        The task is the section 199 text and has no brief mark. The opening
        is ``run_tests`` plus filler. The next line is
        ``GOAL: keep the login bug fixed``. The minimum history of that
        task is 160 tokens and already contains the line. The shave budget
        is 159. That room is not raised to 160. The shaved text contains
        the whole line and ``run_tests``, and it stays inside 159 tokens.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _clip_swe_head,
            _minimum_swe_history,
            _shave_swe_messages,
        )

        goal = "GOAL: keep the login bug fixed"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertGreater(len(opening), 468)
        task = opening + "\n" + goal + "\n" + tail
        self.assertIn(goal, task.splitlines())
        self.assertLess(task.find(opening[:12]), task.find(goal))
        self.assertGreater(estimate_tokens(task), 160)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 159
        self.assertLess(budget, 160)
        kept = _minimum_swe_history([{"role": "user", "content": task}])
        self.assertEqual(len(kept), 1)
        text = kept[0]["content"]
        self.assertEqual(estimate_tokens(text), 160)
        self.assertIn(goal, text.splitlines())
        self.assertEqual(text.count(goal), 1)
        self.assertIn("run_tests", text)

        head = _clip_swe_head(text, budget)
        self.assertEqual(estimate_tokens(head), budget)
        self.assertIn("run_tests", head)
        self.assertNotIn(goal, head.splitlines())
        self.assertIn("GOAL: keep the login bug fix", head.splitlines())
        self.assertTrue(head.rstrip().endswith("[truncated]"))

        shaved = _shave_swe_messages([{"role": "user", "content": text}], budget)
        self.assertEqual(len(shaved), 1)
        result = shaved[0]["content"]
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertIn(
            goal,
            result.splitlines(),
            (
                "goal absent before _shave_swe_messages keeps it; "
                f"budget={budget} tokens={tokens} "
                f"run_tests={'run_tests' in result}"
            ),
        )
        self.assertEqual(result.count(goal), 1)
        self.assertIn("run_tests", result)
        self.assertTrue(result.startswith("run_tests"))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_71_token_operating_pack_keeps_a_goal_the_pack_drops(self):
        """A 71-token packed operating return keeps the login line it drops.

        The opening is the section 199 text: ``run_tests`` plus filler, no
        brief. The start-files line and the ``run_tests`` / ``First tool
        call now.`` sentence come next, then ``GOAL: keep the login bug
        fixed``, then padding. ``_clip_swe_task`` returns the packed
        operating text. That pack stays inside the 71-token budget. The login
        line stays inside those 71 tokens, and ``run_tests`` stays beside it.
        A later signup line stays inside those same 71 tokens, once, after
        the login line.
        A 17-token shave of the section 199 text still drops the login line.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _clip_swe_head,
            _clip_swe_task,
            _minimum_swe_history,
            _shave_swe_messages,
        )

        goal = "GOAL: keep the login bug fixed"
        signup = "GOAL: keep the signup bug fixed"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(signup, "GOAL: keep the signup bug fixed")
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + signup
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertLess(task.find(goal), task.find(signup))
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 71
        self.assertLess(budget, 160)
        self.assertEqual(estimate_tokens("run_tests\n" + goal + "\n[truncated]"), 18)
        self.assertGreater(18, 17)
        plain = opening + "\n" + goal + "\n" + tail
        plain_kept = _minimum_swe_history([{"role": "user", "content": plain}])
        plain_shaved = _shave_swe_messages(
            [{"role": "user", "content": plain_kept[0]["content"]}], 17
        )
        self.assertEqual(estimate_tokens(plain_shaved[0]["content"]), 17)
        self.assertNotIn(goal, plain_shaved[0]["content"].splitlines())
        self.assertIn("run_tests", plain_shaved[0]["content"])
        plain_clip = _clip_swe_task(plain, budget)
        self.assertIn(goal, plain_clip.splitlines())
        self.assertIn("run_tests", plain_clip)
        self.assertLessEqual(estimate_tokens(plain_clip), budget)

        head = _clip_swe_head(task, budget)
        self.assertEqual(estimate_tokens(head), budget)
        self.assertNotIn(goal, head.splitlines())
        self.assertNotIn("Start at these files: policy.py", head.splitlines())
        self.assertIn("run_tests", head)
        self.assertTrue(head.startswith("run_tests filler "))

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertNotEqual(result, head)
        self.assertIn("Start at these files: policy.py", result.splitlines())
        self.assertIn("run_tests", result)
        self.assertIn(
            goal,
            result.splitlines(),
            (
                "goal absent before the packed operating return keeps it; "
                f"budget={budget} tokens={tokens} "
                f"run_tests={'run_tests' in result}"
            ),
        )
        self.assertEqual(result.count(goal), 1)
        self.assertEqual(result.splitlines().count(signup), 1)
        self.assertLess(result.find(goal), result.find(signup))
        self.assertTrue(result.startswith("Start at these files: policy.py"))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_71_token_operating_pack_keeps_the_call_phrase(self):
        """A 71-token packed operating return keeps the call phrase it drops.

        The task text matches the 71-token goal pack. ``Start at these
        files: policy.py``, ``run_tests``, ``GOAL: keep the login bug
        fixed``, and ``First tool call now.`` together fit in 71 tokens.
        The return keeps those four pieces and stays inside that budget.
        The login line appears once. ``run_tests`` stays. The signup line
        stays inside those same 71 tokens, once, after the login line.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
        )

        goal = "GOAL: keep the login bug fixed"
        signup = "GOAL: keep the signup bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(signup, "GOAL: keep the signup bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + signup
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertLess(task.find(goal), task.find(signup))
        self.assertIn(phrase, task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 71
        self.assertLess(budget, 160)
        pieces = "\n".join([start, "run_tests", goal, phrase])
        with_cut = pieces + "\n[truncated]"
        piece_tokens = estimate_tokens(pieces)
        cut_tokens = estimate_tokens(with_cut)
        self.assertEqual(estimate_tokens(start), 11)
        self.assertEqual(estimate_tokens("run_tests"), 3)
        self.assertEqual(estimate_tokens(goal), 10)
        self.assertEqual(estimate_tokens(phrase), 7)
        self.assertEqual(piece_tokens, 31)
        self.assertEqual(cut_tokens, 35)
        self.assertLessEqual(piece_tokens, budget)
        self.assertLessEqual(cut_tokens, budget)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertIn(
            phrase,
            result,
            (
                "call phrase absent before the packed operating return keeps it; "
                f"budget={budget} return_tokens={tokens} "
                f"start={estimate_tokens(start)} run_tests={estimate_tokens('run_tests')} "
                f"goal={estimate_tokens(goal)} phrase={estimate_tokens(phrase)} "
                f"together={piece_tokens} with_cut={cut_tokens}"
            ),
        )
        self.assertIn(start, result.splitlines())
        self.assertIn("run_tests", result)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertEqual(result.count(phrase), 1)
        self.assertEqual(result.splitlines().count(signup), 1)
        self.assertLess(result.find(goal), result.find(signup))
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)

    def test_a_71_token_operating_pack_keeps_the_later_goal(self):
        """A 71-token packed operating return keeps the later signup line.

        The task text matches the 71-token call-phrase pack. It has no
        brief mark. ``Start at these files: policy.py``, ``run_tests``,
        ``GOAL: keep the login bug fixed``, ``First tool call now.``, and
        ``GOAL: keep the signup bug fixed`` are 42 tokens. With
        ``[truncated]`` they are 46, inside the 71-token budget. The
        return keeps both whole goal lines, login before signup, and
        shortens the localize preamble to stay inside that budget.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        signup = "GOAL: keep the signup bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(signup, "GOAL: keep the signup bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + signup
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertIn(signup, task.splitlines())
        self.assertLess(task.find(goal), task.find(signup))
        self.assertIn(phrase, task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 71
        self.assertLess(budget, 160)
        pieces = "\n".join([start, "run_tests", goal, phrase, signup])
        with_cut = pieces + "\n[truncated]"
        piece_tokens = estimate_tokens(pieces)
        cut_tokens = estimate_tokens(with_cut)
        self.assertEqual(estimate_tokens(start), 11)
        self.assertEqual(estimate_tokens("run_tests"), 3)
        self.assertEqual(estimate_tokens(goal), 10)
        self.assertEqual(estimate_tokens(phrase), 7)
        self.assertEqual(estimate_tokens(signup), 11)
        self.assertEqual(len(signup), 31)
        self.assertEqual(piece_tokens, 42)
        self.assertEqual(cut_tokens, 46)
        self.assertLessEqual(cut_tokens, budget)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertIn(
            signup,
            result.splitlines(),
            (
                "signup line absent before the packed return keeps it; "
                f"budget={budget} return_tokens={tokens} "
                f"start={estimate_tokens(start)} run_tests={estimate_tokens('run_tests')} "
                f"login={estimate_tokens(goal)} phrase={estimate_tokens(phrase)} "
                f"signup={estimate_tokens(signup)} signup_chars={len(signup)} "
                f"five={piece_tokens} five_with_cut={cut_tokens}"
            ),
        )
        lines = result.splitlines()
        self.assertEqual(lines.count(goal), 1)
        self.assertEqual(lines.count(signup), 1)
        self.assertLess(lines.index(goal), lines.index(signup))
        self.assertIn(start, lines)
        self.assertIn("run_tests", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)

    def test_a_71_token_operating_pack_keeps_apply_patch_whole(self):
        """A 71-token packed operating return keeps ``apply_patch`` whole.

        The task text matches the 71-token later-goal pack. The source
        operating line contains the whole tool name ``apply_patch``. The
        character cut of that line splits it into ``apply`` before
        ``run_tests``. Putting the name back without dropping a word is 73
        tokens, over the 71-token budget. Dropping the whole word ``search``
        and the space after it, and restoring ``apply_patch``, is 71 tokens.
        The return keeps that whole name, ``read_file``, ``run_tests``, the
        call phrase, and both goal lines inside the same budget.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        signup = "GOAL: keep the signup bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(signup, "GOAL: keep the signup bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertIn("apply_patch", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertIn("read_file", call)
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + signup
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertIn(signup, task.splitlines())
        self.assertLess(task.find(goal), task.find(signup))
        self.assertIn(phrase, task)
        self.assertIn("apply_patch", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 71
        self.assertLess(budget, 160)
        split_return = (
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply run_tests "
            "First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "GOAL: keep the signup bug fixed\n"
            "[truncated]"
        )
        self.assertNotIn("apply_patch", split_return)
        self.assertIn("apply run_tests", split_return)
        self.assertEqual(len(split_return), 213)
        self.assertEqual(estimate_tokens(split_return), budget)
        restored = split_return.replace("apply run_tests", "apply_patch run_tests", 1)
        restored_tokens = estimate_tokens(restored)
        self.assertEqual(len(restored), 219)
        self.assertEqual(restored_tokens, 73)
        self.assertGreater(restored_tokens, budget)
        self.assertEqual(restored.count("apply_patch"), 1)
        word_safe = split_return.replace("search ", "", 1).replace(
            "apply run_tests", "apply_patch run_tests", 1
        )
        word_safe_tokens = estimate_tokens(word_safe)
        self.assertEqual(len(word_safe), 212)
        self.assertEqual(word_safe_tokens, budget)
        self.assertLessEqual(word_safe_tokens, budget)
        self.assertEqual(word_safe.count("apply_patch"), 1)
        self.assertIn("read_file", word_safe)
        self.assertNotIn("search", word_safe)
        self.assertNotIn("padding", word_safe)
        self.assertEqual(word_safe.count(phrase), 1)
        self.assertLess(word_safe.find(goal), word_safe.find(signup))

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertIn(
            "apply_patch",
            result,
            (
                "apply_patch was split before the packed return keeps it whole; "
                f"budget={budget} return_tokens={tokens} "
                f"restored_apply_patch_tokens={restored_tokens} "
                f"dropped_search_tokens={word_safe_tokens}"
            ),
        )
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("read_file", result)
        self.assertIn("run_tests", result)
        self.assertEqual(result.count(phrase), 1)
        lines = result.splitlines()
        self.assertEqual(lines.count(goal), 1)
        self.assertEqual(lines.count(signup), 1)
        self.assertLess(lines.index(goal), lines.index(signup))
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)

    def test_a_50_token_operating_pack_keeps_the_call_phrase(self):
        """A 50-token packed operating return keeps the call phrase it drops.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. ``_swe_goal_sentence`` is empty. The pack is 50 tokens and
        still contains ``First tool call now.``. The floor through
        ``run_tests`` is over 50, so the packed return cuts the phrase off
        and splits ``[truncated]`` into ``[t``. A shorter line of 43 tokens
        keeps the phrase beside the login line. ``the implementation, then``
        beside those pieces is 51 tokens and does not fit. The return keeps
        the phrase once inside 50 tokens.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
            _swe_operating_lines,
            _swe_pack_brief_and_operating,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 50
        self.assertEqual(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        fit = (
            "Start at these files: policy.py\n"
            "read_file, apply_patch run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        fit_tokens = estimate_tokens(fit)
        self.assertEqual(len(fit), 128)
        self.assertEqual(fit_tokens, 43)
        self.assertLessEqual(fit_tokens, budget)
        self.assertEqual(fit.count("read_file"), 1)
        self.assertEqual(fit.count("apply_patch"), 1)
        self.assertIn("run_tests", fit)
        self.assertEqual(fit.count(phrase), 1)
        self.assertEqual(fit.count(goal), 1)
        self.assertTrue(fit.startswith(start))
        self.assertTrue(fit.rstrip().endswith("[truncated]"))
        longer = (
            "Start at these files: policy.py\n"
            "read_file, apply_patch the implementation, then run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        self.assertEqual(len(longer), 153)
        self.assertEqual(estimate_tokens(longer), 51)
        self.assertGreater(estimate_tokens(longer), budget)
        self.assertEqual(longer.count("apply_patch"), 1)
        self.assertIn("read_file", longer)
        self.assertIn("run_tests", longer)
        self.assertEqual(longer.count(phrase), 1)
        self.assertEqual(longer.count(goal), 1)
        current = (
            "Start at these files: policy.py\n"
            "[truncated] read_file, apply_patch the implementation, then run_tests on [t\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        self.assertEqual(len(current), 150)
        self.assertEqual(estimate_tokens(current), budget)
        self.assertNotIn(phrase, current)
        self.assertIn("on [t", current)
        self.assertEqual(current.count(goal), 1)
        self.assertEqual(current.count("apply_patch"), 1)
        self.assertIn("read_file", current)
        self.assertIn("run_tests", current)
        self.assertTrue(current.startswith(start))
        self.assertTrue(current.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", current)

        packed = _swe_pack_brief_and_operating("", _swe_operating_lines(task), budget)
        self.assertEqual(estimate_tokens(packed), budget)
        self.assertIn(phrase, packed)
        self.assertEqual(packed.count(phrase), 1)
        self.assertNotIn(goal, packed.splitlines())

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertIn(
            phrase,
            result,
            (
                "call phrase was absent before the packed return keeps it; "
                f"budget={budget} fit_tokens={fit_tokens} return_tokens={tokens}"
            ),
        )
        self.assertEqual(result.count(phrase), 1)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("read_file", result)
        self.assertIn("run_tests", result)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_39_token_operating_pack_keeps_apply_patch(self):
        """A 39-token packed operating return keeps ``apply_patch`` and ``run_tests``.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The pack keeps the call phrase and ``apply_patch`` and
        drops ``run_tests``. The packed return then drops ``apply_patch``.
        A 39-token line keeps ``apply_patch``, ``run_tests``, and the phrase
        beside the login line. ``read_file, `` in front of ``apply_patch``
        is 43 tokens and does not fit, so ``read_file`` gives up the room.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 39
        self.assertEqual(budget, 39)
        self.assertLess(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        fit = (
            "Start at these files: policy.py\n"
            "apply_patch run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        fit_tokens = estimate_tokens(fit)
        self.assertEqual(len(fit), 117)
        self.assertEqual(fit_tokens, 39)
        self.assertEqual(fit_tokens, budget)
        self.assertLessEqual(fit_tokens, budget)
        self.assertNotIn("read_file", fit)
        self.assertEqual(fit.count("apply_patch"), 1)
        self.assertIn("run_tests", fit)
        self.assertEqual(fit.count(phrase), 1)
        self.assertEqual(fit.count(goal), 1)
        self.assertTrue(fit.startswith(start))
        self.assertTrue(fit.rstrip().endswith("[truncated]"))
        with_read_file = (
            "Start at these files: policy.py\n"
            "read_file, apply_patch run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        read_tokens = estimate_tokens(with_read_file)
        self.assertEqual(len(with_read_file), 128)
        self.assertEqual(read_tokens, 43)
        self.assertGreater(read_tokens, budget)
        self.assertIn("read_file, apply_patch run_tests First tool call now.", with_read_file)
        self.assertEqual(with_read_file.count("apply_patch"), 1)
        self.assertIn("run_tests", with_read_file)
        self.assertEqual(with_read_file.count(phrase), 1)
        self.assertEqual(with_read_file.count(goal), 1)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertIn(
            "apply_patch",
            result,
            (
                "apply_patch was absent before the packed return keeps it; "
                f"budget={budget} fit_tokens={fit_tokens} fit={fit!r} "
                f"read_file_tokens={read_tokens} read_file_line={with_read_file!r} "
                f"return_tokens={tokens}"
            ),
        )
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("run_tests", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_36_token_operating_pack_keeps_apply_patch_whole(self):
        """A 36-token packed operating return keeps ``apply_patch`` whole.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts inside ``apply_patch`` and leaves
        the operating line ``read_file, a First tool call now.``.
        ``apply_patch`` plus ``run_tests`` plus the phrase is 39 tokens and
        does not fit, so ``run_tests`` stays out. A 36-token line keeps
        ``apply_patch`` whole beside the phrase and the login line.
        ``read_file, `` in front of ``apply_patch`` is 40 tokens and does
        not fit, so ``read_file`` gives up the room.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 36
        self.assertEqual(budget, 36)
        self.assertLess(budget, 39)
        self.assertLess(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        fit = (
            "Start at these files: policy.py\n"
            "apply_patch First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        fit_tokens = estimate_tokens(fit)
        self.assertEqual(len(fit), 107)
        self.assertEqual(fit_tokens, 36)
        self.assertEqual(fit_tokens, budget)
        self.assertLessEqual(fit_tokens, budget)
        self.assertNotIn("read_file", fit)
        self.assertNotIn("run_tests", fit)
        self.assertEqual(fit.count("apply_patch"), 1)
        self.assertEqual(fit.count(phrase), 1)
        self.assertEqual(fit.count(goal), 1)
        self.assertTrue(fit.startswith(start))
        self.assertTrue(fit.rstrip().endswith("[truncated]"))
        with_read_file = (
            "Start at these files: policy.py\n"
            "read_file, apply_patch First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        read_tokens = estimate_tokens(with_read_file)
        self.assertEqual(len(with_read_file), 118)
        self.assertEqual(read_tokens, 40)
        self.assertGreater(read_tokens, budget)
        self.assertIn("read_file, apply_patch First tool call now.", with_read_file)
        self.assertEqual(with_read_file.count("apply_patch"), 1)
        self.assertNotIn("run_tests", with_read_file)
        self.assertEqual(with_read_file.count(phrase), 1)
        self.assertEqual(with_read_file.count(goal), 1)
        with_run_tests = (
            "Start at these files: policy.py\n"
            "apply_patch run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        both_tokens = estimate_tokens(with_run_tests)
        self.assertEqual(len(with_run_tests), 117)
        self.assertEqual(both_tokens, 39)
        self.assertGreater(both_tokens, budget)
        self.assertEqual(with_run_tests.count("apply_patch"), 1)
        self.assertIn("run_tests", with_run_tests)
        self.assertEqual(with_run_tests.count(phrase), 1)
        self.assertEqual(with_run_tests.count(goal), 1)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertIn(
            "apply_patch",
            result,
            (
                "apply_patch was split before the packed return keeps it whole; "
                f"budget {budget}; 36-token fit={fit!r} ({fit_tokens} tokens); "
                f"40-token read_file line={with_read_file!r} ({read_tokens} tokens); "
                f"return token count={tokens}"
            ),
        )
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertNotIn("read_file, a First tool call now.", result)
        self.assertNotIn("run_tests", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_50_token_operating_pack_drops_the_then_fragment(self):
        """A 50-token packed operating return drops the orphan ``the then``.

        The task is the 50-token one-goal task. There is no brief mark and
        no signup line. The opening is ``run_tests`` plus filler. The
        start-files line and the operating sentence come next, then
        ``GOAL: keep the login bug fixed``, then padding. The packed return
        drops ``implementation,`` and leaves ``the then`` between
        ``apply_patch`` and ``run_tests``. That return is 50 tokens and
        149 characters. Removing ``the then `` is 47 tokens and 140
        characters and still fits in 50. ``read_file``, ``apply_patch``,
        ``run_tests``, the call phrase, the start line, and the login line
        stay. ``[truncated]`` stays whole.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 50
        self.assertEqual(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        current = (
            "Start at these files: policy.py\n"
            "[truncated] read_file, apply_patch the then run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        current_tokens = estimate_tokens(current)
        self.assertEqual(len(current), 149)
        self.assertEqual(current_tokens, 50)
        self.assertEqual(current_tokens, budget)
        self.assertIn("the then", current)
        self.assertEqual(current.count("apply_patch"), 1)
        self.assertIn("read_file", current)
        self.assertIn("run_tests", current)
        self.assertEqual(current.count(phrase), 1)
        self.assertEqual(current.count(goal), 1)
        self.assertTrue(current.startswith(start))
        self.assertTrue(current.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", current)
        shorter = (
            "Start at these files: policy.py\n"
            "[truncated] read_file, apply_patch run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        shorter_tokens = estimate_tokens(shorter)
        self.assertEqual(len(shorter), 140)
        self.assertEqual(shorter_tokens, 47)
        self.assertLessEqual(shorter_tokens, budget)
        self.assertNotIn("the then", shorter)
        self.assertEqual(shorter.count("apply_patch"), 1)
        self.assertIn("read_file", shorter)
        self.assertIn("run_tests", shorter)
        self.assertEqual(shorter.count(phrase), 1)
        self.assertEqual(shorter.count(goal), 1)
        self.assertTrue(shorter.startswith(start))
        self.assertTrue(shorter.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", shorter)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertNotIn(
            "the then",
            result,
            (
                "the then was still present before the packed return drops it; "
                f"budget={budget} current_tokens={current_tokens} "
                f"shorter_tokens={shorter_tokens} return_tokens={tokens}"
            ),
        )
        self.assertIn("read_file", result)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("run_tests", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_32_token_operating_pack_keeps_the_call_phrase(self):
        """A 32-token packed operating return keeps the call phrase.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The pack keeps ``run_tests`` and, once the login line is
        added, cuts ``[truncated]`` into ``[tru`` and drops the phrase.
        ``run_tests`` plus the phrase is 35 tokens and does not fit.
        ``apply_patch`` plus the phrase is 36 tokens and does not fit.
        ``read_file`` plus the phrase is 35 tokens and does not fit. A
        32-token line keeps the phrase beside the start line and the login
        line. Those tool names stay out. ``[truncated]`` stays whole.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 32
        self.assertEqual(budget, 32)
        self.assertLess(budget, 36)
        self.assertLess(budget, 39)
        self.assertLess(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        fit = (
            "Start at these files: policy.py\n"
            "First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        fit_tokens = estimate_tokens(fit)
        self.assertEqual(len(fit), 95)
        self.assertEqual(fit_tokens, 32)
        self.assertEqual(fit_tokens, budget)
        self.assertLessEqual(fit_tokens, budget)
        self.assertNotIn("run_tests", fit)
        self.assertNotIn("apply_patch", fit)
        self.assertNotIn("read_file", fit)
        self.assertNotIn("[tru", fit.replace("[truncated]", ""))
        self.assertEqual(fit.count(phrase), 1)
        self.assertEqual(fit.count(goal), 1)
        self.assertTrue(fit.startswith(start))
        self.assertTrue(fit.rstrip().endswith("[truncated]"))
        with_run_tests = (
            "Start at these files: policy.py\n"
            "run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        run_tokens = estimate_tokens(with_run_tests)
        self.assertEqual(len(with_run_tests), 105)
        self.assertEqual(run_tokens, 35)
        self.assertGreater(run_tokens, budget)
        self.assertIn("run_tests First tool call now.", with_run_tests)
        self.assertEqual(with_run_tests.count(phrase), 1)
        self.assertEqual(with_run_tests.count(goal), 1)
        with_apply_patch = (
            "Start at these files: policy.py\n"
            "apply_patch First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        apply_tokens = estimate_tokens(with_apply_patch)
        self.assertEqual(len(with_apply_patch), 107)
        self.assertEqual(apply_tokens, 36)
        self.assertGreater(apply_tokens, budget)
        self.assertEqual(with_apply_patch.count("apply_patch"), 1)
        self.assertNotIn("run_tests", with_apply_patch)
        self.assertEqual(with_apply_patch.count(phrase), 1)
        with_read_file = (
            "Start at these files: policy.py\n"
            "read_file First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        read_tokens = estimate_tokens(with_read_file)
        self.assertEqual(len(with_read_file), 105)
        self.assertEqual(read_tokens, 35)
        self.assertGreater(read_tokens, budget)
        self.assertIn("read_file First tool call now.", with_read_file)
        self.assertNotIn("apply_patch", with_read_file)
        self.assertEqual(with_read_file.count(phrase), 1)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertIn(
            phrase,
            result,
            (
                "call phrase was absent before the packed return keeps it; "
                f"budget {budget}; 32-token fit={fit!r} ({fit_tokens} tokens); "
                f"35-token run_tests line={with_run_tests!r} ({run_tokens} tokens); "
                f"return token count={tokens}"
            ),
        )
        self.assertEqual(result.count(phrase), 1)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertNotIn("[tru", result.replace("[truncated]", ""))
        self.assertNotIn("run_tests", result)
        self.assertNotIn("apply_patch", result)
        self.assertNotIn("read_file", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_71_token_operating_pack_drops_the_symbols_fragment(self):
        """A 71-token packed operating return drops the orphan symbols list.

        The task is the 71-token two-goal task. There is no brief. The
        opening is ``run_tests`` plus filler. The start-files line and the
        operating sentence come next, then the login line, then the signup
        line, then padding. The packed return drops ``search`` and leaves
        ``(symbols, callers)``. That return is 71 tokens and 212 characters.
        Removing ``with (symbols, callers) and `` is 62 tokens and 184
        characters and still fits in 71. ``read_file``, ``apply_patch``,
        ``run_tests``, the call phrase, the start line, and both goal lines
        stay.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        signup = "GOAL: keep the signup bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(signup, "GOAL: keep the signup bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertIn("search (symbols, callers)", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertIn("read_file", call)
        self.assertIn("run_tests", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + signup
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertIn(signup, task.splitlines())
        self.assertLess(task.find(goal), task.find(signup))
        self.assertIn(phrase, task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 71
        self.assertEqual(budget, 71)
        self.assertLess(budget, 160)
        current = (
            "Start at these files: policy.py\n"
            "Localize the root cause with (symbols, callers) and read_file, apply_patch run_tests "
            "First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "GOAL: keep the signup bug fixed\n"
            "[truncated]"
        )
        current_tokens = estimate_tokens(current)
        self.assertEqual(len(current), 212)
        self.assertEqual(current_tokens, 71)
        self.assertEqual(current_tokens, budget)
        self.assertIn("(symbols, callers)", current)
        self.assertNotIn("search", current)
        self.assertEqual(current.count("apply_patch"), 1)
        self.assertIn("read_file", current)
        self.assertIn("run_tests", current)
        self.assertEqual(current.count(phrase), 1)
        self.assertEqual(current.splitlines().count(goal), 1)
        self.assertEqual(current.splitlines().count(signup), 1)
        self.assertLess(current.find(goal), current.find(signup))
        self.assertTrue(current.startswith(start))
        self.assertTrue(current.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", current)
        shorter = (
            "Start at these files: policy.py\n"
            "Localize the root cause read_file, apply_patch run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "GOAL: keep the signup bug fixed\n"
            "[truncated]"
        )
        self.assertEqual(current.replace("with (symbols, callers) and ", "", 1), shorter)
        shorter_tokens = estimate_tokens(shorter)
        self.assertEqual(len(shorter), 184)
        self.assertEqual(shorter_tokens, 62)
        self.assertLessEqual(shorter_tokens, budget)
        self.assertNotIn("(symbols, callers)", shorter)
        self.assertNotIn("search", shorter)
        self.assertNotIn("with and", shorter)
        self.assertEqual(shorter.count("apply_patch"), 1)
        self.assertIn("read_file", shorter)
        self.assertIn("run_tests", shorter)
        self.assertEqual(shorter.count(phrase), 1)
        self.assertEqual(shorter.splitlines().count(goal), 1)
        self.assertEqual(shorter.splitlines().count(signup), 1)
        self.assertLess(shorter.find(goal), shorter.find(signup))
        self.assertTrue(shorter.startswith(start))
        self.assertTrue(shorter.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", shorter)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertNotIn(
            "(symbols, callers)",
            result,
            (
                "(symbols, callers) was still present before the packed return drops it; "
                f"budget={budget} current_tokens={current_tokens} "
                f"shorter_tokens={shorter_tokens} return_tokens={tokens}"
            ),
        )
        self.assertNotIn("search", result)
        self.assertNotIn("with and", result)
        self.assertIn("read_file", result)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("run_tests", result)
        self.assertEqual(result.count(phrase), 1)
        lines = result.splitlines()
        self.assertEqual(lines.count(goal), 1)
        self.assertEqual(lines.count(signup), 1)
        self.assertLess(lines.index(goal), lines.index(signup))
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_33_token_operating_pack_drops_the_read_file_fragment(self):
        """A 33-token packed operating return drops a split ``read_file``.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts ``read_file`` into ``rea``. That
        name beside the phrase is 35 tokens and does not fit in 33.
        ``run_tests`` and ``apply_patch`` beside the phrase are 35 and 36
        tokens. The phrase beside the start line and the login line is 32
        tokens. Those tool names stay out. ``[truncated]`` stays whole.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 33
        self.assertEqual(budget, 33)
        self.assertLess(budget, 35)
        self.assertLess(budget, 36)
        self.assertLess(budget, 39)
        self.assertLess(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        fit = (
            "Start at these files: policy.py\n"
            "First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        fit_tokens = estimate_tokens(fit)
        self.assertEqual(len(fit), 95)
        self.assertEqual(fit_tokens, 32)
        self.assertLessEqual(fit_tokens, budget)
        self.assertNotIn("rea", fit)
        self.assertNotIn("read_file", fit)
        self.assertNotIn("apply_patch", fit)
        self.assertNotIn("run_tests", fit)
        self.assertEqual(fit.count(phrase), 1)
        self.assertEqual(fit.count(goal), 1)
        self.assertTrue(fit.startswith(start))
        self.assertTrue(fit.rstrip().endswith("[truncated]"))
        with_read_file = (
            "Start at these files: policy.py\n"
            "read_file First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        read_tokens = estimate_tokens(with_read_file)
        self.assertEqual(len(with_read_file), 105)
        self.assertEqual(read_tokens, 35)
        self.assertGreater(read_tokens, budget)
        self.assertIn("read_file First tool call now.", with_read_file)
        self.assertNotIn("apply_patch", with_read_file)
        self.assertEqual(with_read_file.count(phrase), 1)
        self.assertEqual(with_read_file.count(goal), 1)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertNotIn(
            "rea",
            result,
            (
                "read_file was split into rea before the packed return drops that fragment; "
                f"budget {budget}; phrase-only={fit_tokens} tokens; "
                f"read_file line={read_tokens} tokens; "
                f"return token count={tokens}"
            ),
        )
        self.assertEqual(result.count(phrase), 1)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("read_file", result)
        self.assertNotIn("apply_patch", result)
        self.assertNotIn("run_tests", result)
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_30_token_operating_pack_keeps_the_marker_whole(self):
        """A 30-token packed operating return keeps ``[truncated]`` whole.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts the inner marker into ``[t``.
        ``run_tests`` beside the start line and the login line is 28
        tokens and fits in 30. The phrase beside those lines is 32 tokens
        and does not fit. The phrase stays out. ``[truncated]`` stays whole.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 30
        self.assertEqual(budget, 30)
        self.assertLess(budget, 32)
        self.assertLess(budget, 33)
        self.assertLess(budget, 35)
        self.assertLess(budget, 36)
        self.assertLess(budget, 39)
        self.assertLess(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        fit = (
            "Start at these files: policy.py\n"
            "run_tests\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        fit_tokens = estimate_tokens(fit)
        self.assertEqual(len(fit), 84)
        self.assertEqual(fit_tokens, 28)
        self.assertLessEqual(fit_tokens, budget)
        self.assertIn("run_tests", fit)
        self.assertEqual(fit.count(goal), 1)
        self.assertEqual(fit.count("[truncated]"), 1)
        self.assertTrue(fit.startswith(start))
        self.assertTrue(fit.rstrip().endswith("[truncated]"))
        self.assertNotIn("on [t", fit)
        self.assertNotIn(phrase, fit)
        self.assertNotIn("padding", fit)
        phrase_line = (
            "Start at these files: policy.py\n"
            "First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        phrase_tokens = estimate_tokens(phrase_line)
        self.assertEqual(len(phrase_line), 95)
        self.assertEqual(phrase_tokens, 32)
        self.assertGreater(phrase_tokens, budget)
        self.assertEqual(phrase_line.count(phrase), 1)
        self.assertEqual(phrase_line.count(goal), 1)
        self.assertNotIn("run_tests", phrase_line)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertNotIn(
            "on [t",
            result,
            (
                "the marker was split into [t before the packed return keeps it whole; "
                f"budget {budget}; run_tests line={fit_tokens} tokens; "
                f"phrase line={phrase_tokens} tokens; "
                f"return token count={tokens}"
            ),
        )
        self.assertIn("run_tests", result)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertEqual(result.count("[truncated]"), 1)
        self.assertNotIn(phrase, result)
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_28_token_operating_pack_keeps_run_tests(self):
        """A 28-token packed operating return keeps ``run_tests``.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return keeps the filler word ``relevant`` and
        drops ``run_tests``. ``run_tests`` beside the start line and the
        login line is 28 tokens and fits. The phrase beside those lines is
        32 tokens and does not fit. The phrase stays out. ``relevant``
        stays out. ``[truncated]`` stays whole.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 28
        self.assertEqual(budget, 28)
        self.assertLess(budget, 30)
        self.assertLess(budget, 32)
        self.assertLess(budget, 33)
        self.assertLess(budget, 35)
        self.assertLess(budget, 36)
        self.assertLess(budget, 39)
        self.assertLess(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        fit = (
            "Start at these files: policy.py\n"
            "run_tests\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        fit_tokens = estimate_tokens(fit)
        self.assertEqual(len(fit), 84)
        self.assertEqual(fit_tokens, 28)
        self.assertEqual(fit_tokens, budget)
        self.assertLessEqual(fit_tokens, budget)
        self.assertIn("run_tests", fit.splitlines())
        self.assertEqual(fit.count("run_tests"), 1)
        self.assertEqual(fit.count(goal), 1)
        self.assertEqual(fit.count("[truncated]"), 1)
        self.assertTrue(fit.startswith(start))
        self.assertTrue(fit.rstrip().endswith("[truncated]"))
        self.assertNotIn("relevant", fit)
        self.assertNotIn(phrase, fit)
        self.assertNotIn("padding", fit)
        phrase_line = (
            "Start at these files: policy.py\n"
            "First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        phrase_tokens = estimate_tokens(phrase_line)
        self.assertEqual(len(phrase_line), 95)
        self.assertEqual(phrase_tokens, 32)
        self.assertGreater(phrase_tokens, budget)
        self.assertGreater(phrase_tokens, 28)
        self.assertEqual(phrase_line.count(phrase), 1)
        self.assertEqual(phrase_line.count(goal), 1)
        self.assertNotIn("run_tests", phrase_line)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertIn(
            "run_tests",
            result.splitlines(),
            (
                "run_tests was absent before the packed return keeps it; "
                f"budget {budget}; run_tests line={fit_tokens} tokens; "
                f"phrase line={phrase_tokens} tokens; "
                f"return token count={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertEqual(result.count("run_tests"), 1)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertEqual(result.count("[truncated]"), 1)
        self.assertNotIn("relevant", result)
        self.assertNotIn(phrase, result)
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_26_token_operating_pack_drops_the_split_marker(self):
        """A 26-token packed operating return drops a split ``[truncated]``.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return inserts ``[tr`` on its own line to fill
        one leftover token. The start line, the login line, and one whole
        ``[truncated]`` are 25 tokens and fit in 26. ``run_tests`` beside
        those lines is 28 tokens and does not fit. The phrase beside those
        lines is 32 tokens and does not fit. ``run_tests`` stays out. The
        phrase stays out. ``[truncated]`` appears once, and the operating
        line is not the fragment ``[tr``.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 26
        self.assertEqual(budget, 26)
        self.assertLess(budget, 28)
        self.assertLess(budget, 30)
        self.assertLess(budget, 32)
        self.assertLess(budget, 33)
        self.assertLess(budget, 35)
        self.assertLess(budget, 36)
        self.assertLess(budget, 39)
        self.assertLess(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        bare = (
            "Start at these files: policy.py\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        bare_tokens = estimate_tokens(bare)
        self.assertEqual(len(bare), 74)
        self.assertEqual(bare_tokens, 25)
        self.assertLessEqual(bare_tokens, budget)
        self.assertEqual(bare.count(goal), 1)
        self.assertEqual(bare.count("[truncated]"), 1)
        self.assertTrue(bare.startswith(start))
        self.assertTrue(bare.rstrip().endswith("[truncated]"))
        self.assertNotIn("[tr", bare.splitlines())
        self.assertNotIn("run_tests", bare)
        self.assertNotIn(phrase, bare)
        with_run_tests = (
            "Start at these files: policy.py\n"
            "run_tests\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        run_tokens = estimate_tokens(with_run_tests)
        self.assertEqual(len(with_run_tests), 84)
        self.assertEqual(run_tokens, 28)
        self.assertGreater(run_tokens, budget)
        self.assertIn("run_tests", with_run_tests.splitlines())
        self.assertEqual(with_run_tests.count(goal), 1)
        self.assertEqual(with_run_tests.count("[truncated]"), 1)
        phrase_line = (
            "Start at these files: policy.py\n"
            "First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        phrase_tokens = estimate_tokens(phrase_line)
        self.assertEqual(len(phrase_line), 95)
        self.assertEqual(phrase_tokens, 32)
        self.assertGreater(phrase_tokens, budget)
        self.assertEqual(phrase_line.count(phrase), 1)
        self.assertEqual(phrase_line.count(goal), 1)
        self.assertNotIn("run_tests", phrase_line)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        lines = result.splitlines()
        operating = lines[1] if len(lines) > 1 else ""
        self.assertNotEqual(
            operating,
            "[tr",
            (
                "the marker was split into [tr before the packed return drops that fragment; "
                f"budget {budget}; start-and-login={bare_tokens} tokens; "
                f"run_tests line={run_tokens} tokens; "
                f"return token count={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertIn(goal, lines)
        self.assertEqual(result.count(goal), 1)
        self.assertEqual(lines.count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertEqual(result.count("[truncated]"), 1)
        self.assertNotIn("run_tests", result)
        self.assertNotIn(phrase, result)
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_24_token_operating_pack_keeps_the_filename_whole(self):
        """A 24-token packed operating return keeps ``policy.py`` whole.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts ``policy.py`` to ``policy.``.
        ``policy.py`` beside the login line and one ``[truncated]`` is 18
        tokens and fits in 24. The full start line is 25 tokens and does
        not fit. The label without the filename is 22 tokens and drops the
        file. The filename stays. ``run_tests`` beside those lines is 28
        tokens and does not fit. The phrase beside those lines is 32 tokens
        and does not fit. ``run_tests`` stays out. The phrase stays out.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        filename = "policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 24
        self.assertEqual(budget, 24)
        self.assertLess(budget, 25)
        self.assertLess(budget, 26)
        self.assertLess(budget, 28)
        self.assertLess(budget, 32)
        self.assertLess(budget, 33)
        self.assertLess(budget, 35)
        self.assertLess(budget, 36)
        self.assertLess(budget, 39)
        self.assertLess(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        named = (
            "policy.py\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        named_tokens = estimate_tokens(named)
        self.assertEqual(len(named), 52)
        self.assertEqual(named_tokens, 18)
        self.assertLessEqual(named_tokens, budget)
        self.assertLessEqual(named_tokens, 24)
        self.assertEqual(named.count(filename), 1)
        self.assertEqual(named.count(goal), 1)
        self.assertEqual(named.count("[truncated]"), 1)
        self.assertTrue(named.startswith(filename))
        self.assertTrue(named.rstrip().endswith("[truncated]"))
        self.assertNotIn("run_tests", named)
        self.assertNotIn(phrase, named)
        self.assertNotIn("Start at these files:", named)
        full = (
            "Start at these files: policy.py\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        full_tokens = estimate_tokens(full)
        self.assertEqual(len(full), 74)
        self.assertEqual(full_tokens, 25)
        self.assertGreater(full_tokens, budget)
        self.assertGreater(full_tokens, 24)
        self.assertTrue(full.startswith(start))
        self.assertEqual(full.count(goal), 1)
        self.assertEqual(full.count("[truncated]"), 1)
        label = (
            "Start at these files:\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        label_tokens = estimate_tokens(label)
        self.assertEqual(len(label), 64)
        self.assertEqual(label_tokens, 22)
        self.assertLessEqual(label_tokens, budget)
        self.assertNotIn(filename, label)
        self.assertNotIn("policy.", label)
        with_run_tests = (
            "Start at these files: policy.py\n"
            "run_tests\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        run_tokens = estimate_tokens(with_run_tests)
        self.assertEqual(len(with_run_tests), 84)
        self.assertEqual(run_tokens, 28)
        self.assertGreater(run_tokens, budget)
        self.assertIn("run_tests", with_run_tests.splitlines())
        self.assertEqual(with_run_tests.count(goal), 1)
        self.assertEqual(with_run_tests.count("[truncated]"), 1)
        phrase_line = (
            "Start at these files: policy.py\n"
            "First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        phrase_tokens = estimate_tokens(phrase_line)
        self.assertEqual(len(phrase_line), 95)
        self.assertEqual(phrase_tokens, 32)
        self.assertGreater(phrase_tokens, budget)
        self.assertEqual(phrase_line.count(phrase), 1)
        self.assertEqual(phrase_line.count(goal), 1)
        self.assertNotIn("run_tests", phrase_line)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertIn(
            filename,
            result,
            (
                "policy.py was cut to policy. before the packed return keeps the filename whole; "
                f"budget {budget}; filename text={named_tokens} tokens; "
                f"full start line={full_tokens} tokens; "
                f"return token count={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertLessEqual(tokens, 24)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertEqual(result.count("[truncated]"), 1)
        # policy.py contains the characters policy. The cut leaves policy. with no py.
        self.assertNotIn("policy.", result.replace(filename, ""))
        self.assertFalse(any(line.endswith("policy.") for line in result.splitlines()))
        self.assertNotIn("run_tests", result)
        self.assertNotIn(phrase, result)
        self.assertNotIn("First tool call now.", result)
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_14_token_operating_pack_keeps_the_login_line(self):
        """A 14-token packed operating return keeps the login line.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return keeps the filler head and drops the
        login line. The login line and one ``[truncated]`` are 14 tokens
        and fit. ``policy.py`` beside that line is 18 tokens and does not
        fit. The filename stays out. ``run_tests`` beside the start line
        and the login line is 28 tokens and does not fit. The phrase beside
        those lines is 32 tokens and does not fit. Filler stays out.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        filename = "policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 14
        self.assertEqual(budget, 14)
        self.assertLess(budget, 18)
        self.assertLess(budget, 24)
        self.assertLess(budget, 26)
        self.assertLess(budget, 28)
        self.assertLess(budget, 32)
        self.assertLess(budget, 33)
        self.assertLess(budget, 35)
        self.assertLess(budget, 36)
        self.assertLess(budget, 39)
        self.assertLess(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        login = goal + "\n" + "[truncated]"
        login_tokens = estimate_tokens(login)
        self.assertEqual(len(login), 42)
        self.assertEqual(login_tokens, 14)
        self.assertLessEqual(login_tokens, budget)
        self.assertEqual(login_tokens, budget)
        self.assertEqual(login.count(goal), 1)
        self.assertEqual(login.count("[truncated]"), 1)
        self.assertTrue(login.rstrip().endswith("[truncated]"))
        self.assertNotIn("filler", login)
        self.assertNotIn(filename, login)
        self.assertNotIn(phrase, login)
        self.assertNotIn("run_tests", login)
        self.assertNotIn("padding", login)
        named = (
            "policy.py\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        named_tokens = estimate_tokens(named)
        self.assertEqual(len(named), 52)
        self.assertEqual(named_tokens, 18)
        self.assertGreater(named_tokens, budget)
        self.assertGreater(named_tokens, 14)
        self.assertEqual(named.count(filename), 1)
        self.assertEqual(named.count(goal), 1)
        self.assertEqual(named.count("[truncated]"), 1)
        self.assertTrue(named.startswith(filename))
        self.assertTrue(named.rstrip().endswith("[truncated]"))
        self.assertNotIn("run_tests", named)
        self.assertNotIn(phrase, named)
        with_run_tests = (
            "Start at these files: policy.py\n"
            "run_tests\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        run_tokens = estimate_tokens(with_run_tests)
        self.assertEqual(len(with_run_tests), 84)
        self.assertEqual(run_tokens, 28)
        self.assertGreater(run_tokens, budget)
        self.assertIn("run_tests", with_run_tests.splitlines())
        self.assertEqual(with_run_tests.count(goal), 1)
        self.assertEqual(with_run_tests.count("[truncated]"), 1)
        phrase_line = (
            "Start at these files: policy.py\n"
            "First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        phrase_tokens = estimate_tokens(phrase_line)
        self.assertEqual(len(phrase_line), 95)
        self.assertEqual(phrase_tokens, 32)
        self.assertGreater(phrase_tokens, budget)
        self.assertEqual(phrase_line.count(phrase), 1)
        self.assertEqual(phrase_line.count(goal), 1)
        self.assertNotIn("run_tests", phrase_line)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertIn(
            goal,
            result.splitlines(),
            (
                "the login line was absent before the packed return keeps it; "
                f"budget {budget}; login text={login_tokens} tokens; "
                f"filename text={named_tokens} tokens; "
                f"return token count={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertLessEqual(tokens, 14)
        self.assertEqual(result.count(goal), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertEqual(result.count("[truncated]"), 1)
        self.assertNotIn("filler", result)
        self.assertNotIn(filename, result)
        self.assertNotIn("policy.py", result)
        self.assertNotIn(phrase, result)
        self.assertNotIn("First tool call now.", result)
        self.assertNotIn("padding", result)
        self.assertNotIn("run_tests", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_an_18_token_operating_pack_keeps_the_filename(self):
        """An 18-token packed operating return keeps ``policy.py`` whole.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts the label to ``Start at th`` and
        drops ``policy.py``. ``policy.py`` beside the login line and one
        ``[truncated]`` is 18 tokens and fits. The login line alone is 14
        tokens. The label beside the login line is 22 tokens and does not
        fit, so the label stays out and the filename stays. ``run_tests``
        stays out. The phrase stays out.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        filename = "policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("run_tests", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertIn("Start at these files: policy.py", task.splitlines())
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 18
        self.assertEqual(budget, 18)
        self.assertGreater(budget, 14)
        self.assertLess(budget, 24)
        self.assertLess(budget, 26)
        self.assertLess(budget, 28)
        self.assertLess(budget, 32)
        self.assertLess(budget, 33)
        self.assertLess(budget, 35)
        self.assertLess(budget, 36)
        self.assertLess(budget, 39)
        self.assertLess(budget, 50)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        named = (
            "policy.py\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        named_tokens = estimate_tokens(named)
        self.assertEqual(len(named), 52)
        self.assertEqual(named_tokens, 18)
        self.assertLessEqual(named_tokens, budget)
        self.assertEqual(named_tokens, budget)
        self.assertEqual(named.count(filename), 1)
        self.assertEqual(named.count(goal), 1)
        self.assertEqual(named.count("[truncated]"), 1)
        self.assertTrue(named.startswith(filename))
        self.assertTrue(named.rstrip().endswith("[truncated]"))
        self.assertNotIn("run_tests", named)
        self.assertNotIn(phrase, named)
        self.assertNotIn("Start at th", named)
        self.assertNotIn("Start at these files:", named)
        login = goal + "\n" + "[truncated]"
        login_tokens = estimate_tokens(login)
        self.assertEqual(len(login), 42)
        self.assertEqual(login_tokens, 14)
        self.assertLess(login_tokens, budget)
        self.assertEqual(login.count(goal), 1)
        self.assertEqual(login.count("[truncated]"), 1)
        self.assertTrue(login.rstrip().endswith("[truncated]"))
        self.assertNotIn(filename, login)
        self.assertNotIn("run_tests", login)
        self.assertNotIn(phrase, login)
        label = (
            "Start at these files:\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        label_tokens = estimate_tokens(label)
        self.assertEqual(len(label), 64)
        self.assertEqual(label_tokens, 22)
        self.assertGreater(label_tokens, budget)
        self.assertNotIn(filename, label)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertIn(
            filename,
            result,
            (
                "policy.py was absent before the packed return keeps it; "
                f"budget {budget}; filename text={named_tokens} tokens; "
                f"login text={login_tokens} tokens; "
                f"return token count={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertLessEqual(tokens, 18)
        self.assertIn(goal, result.splitlines())
        self.assertEqual(result.count(goal), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertEqual(result.count("[truncated]"), 1)
        self.assertNotIn("Start at th", result)
        self.assertNotIn("run_tests", result)
        self.assertNotIn(phrase, result)
        self.assertNotIn("First tool call now.", result)
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_59_token_one_goal_pack_drops_the_symbols_fragment(self):
        """A 59-token one-goal pack drops the orphan symbols list.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return drops ``search`` and leaves
        ``(symbols, callers)``. That return is 59 tokens and 176 characters.
        Removing ``(symbols, callers) and `` is 51 tokens and 153 characters
        and still fits in 59. ``read_file``, ``apply_patch``, ``run_tests``,
        the call phrase, the start line, and the login line stay.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("search (symbols, callers)", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertIn("read_file", call)
        self.assertIn("run_tests", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertIn(start, task.splitlines())
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 59
        self.assertEqual(budget, 59)
        self.assertLess(budget, 71)
        self.assertLess(budget, 160)
        current = (
            "Start at these files: policy.py\n"
            "(symbols, callers) and read_file, apply_patch the implementation, then run_tests "
            "First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        current_tokens = estimate_tokens(current)
        self.assertEqual(len(current), 176)
        self.assertEqual(current_tokens, 59)
        self.assertEqual(current_tokens, budget)
        self.assertIn("(symbols, callers)", current)
        self.assertNotIn("search", current)
        self.assertEqual(current.count("apply_patch"), 1)
        self.assertIn("read_file", current)
        self.assertIn("run_tests", current)
        self.assertEqual(current.count(phrase), 1)
        self.assertEqual(current.splitlines().count(goal), 1)
        self.assertTrue(current.startswith(start))
        self.assertTrue(current.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", current)
        shorter = (
            "Start at these files: policy.py\n"
            "read_file, apply_patch the implementation, then run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        self.assertEqual(current.replace("(symbols, callers) and ", "", 1), shorter)
        shorter_tokens = estimate_tokens(shorter)
        self.assertEqual(len(shorter), 153)
        self.assertEqual(shorter_tokens, 51)
        self.assertLessEqual(shorter_tokens, budget)
        self.assertNotIn("(symbols, callers)", shorter)
        self.assertNotIn("search", shorter)
        self.assertNotIn("with and", shorter)
        self.assertEqual(shorter.count("apply_patch"), 1)
        self.assertIn("read_file", shorter)
        self.assertIn("run_tests", shorter)
        self.assertEqual(shorter.count(phrase), 1)
        self.assertEqual(shorter.splitlines().count(goal), 1)
        self.assertTrue(shorter.startswith(start))
        self.assertTrue(shorter.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", shorter)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertLessEqual(tokens, budget)
        self.assertNotIn(
            "(symbols, callers)",
            result,
            (
                "(symbols, callers) was still present before the one-goal pack drops it; "
                f"budget={budget} current_tokens={current_tokens} "
                f"shorter_tokens={shorter_tokens} return_tokens={tokens}"
            ),
        )
        self.assertNotIn("search", result)
        self.assertNotIn("with and", result)
        self.assertIn("read_file", result)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("run_tests", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_an_80_token_operating_pack_keeps_file_whole(self):
        """An 80-token packed operating return keeps ``file.`` whole.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts ``file`` to ``f``. Putting
        ``ile.`` back is 82 tokens and does not fit in 80. Dropping the
        whole word ``most`` and the space after it, and restoring
        ``file.``, is 80 tokens. The cut after ``run_tests`` ends on a
        word boundary. ``read_file``, ``apply_patch``, ``run_tests``, the
        call phrase, the start line, and the login line stay.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("search (symbols, callers)", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertIn("read_file", call)
        self.assertIn("run_tests", call)
        self.assertIn("file.", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertIn(start, task.splitlines())
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 80
        self.assertEqual(budget, 80)
        self.assertGreater(budget, 59)
        self.assertGreater(budget, 71)
        self.assertLess(budget, 160)
        current = (
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the implementation, then run_tests on the most relevant test f First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        current_tokens = estimate_tokens(current)
        self.assertEqual(len(current), 240)
        self.assertEqual(current_tokens, 80)
        self.assertEqual(current_tokens, budget)
        self.assertIn(" test f ", current)
        self.assertNotIn("file.", current)
        restored = current.replace(" test f ", " test file. ", 1)
        restored_tokens = estimate_tokens(restored)
        self.assertEqual(len(restored), 244)
        self.assertEqual(restored_tokens, 82)
        self.assertGreater(restored_tokens, budget)
        self.assertIn("file.", restored)
        self.assertIn("most ", restored)
        self.assertNotIn(" test f ", restored)
        dropped = current.replace("most ", "", 1).replace(" test f ", " test file. ", 1)
        dropped_tokens = estimate_tokens(dropped)
        self.assertEqual(
            dropped,
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the implementation, then run_tests on the relevant test file. First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]",
        )
        self.assertEqual(len(dropped), 239)
        self.assertEqual(dropped_tokens, 80)
        self.assertLessEqual(dropped_tokens, budget)
        self.assertEqual(dropped.count("file."), 1)
        self.assertNotIn("most", dropped)
        self.assertNotIn(" test f ", dropped)
        self.assertIn("read_file", dropped)
        self.assertEqual(dropped.count("apply_patch"), 1)
        self.assertIn("run_tests", dropped)
        self.assertIn("search", dropped)
        self.assertIn("(symbols, callers)", dropped)
        self.assertEqual(dropped.count(phrase), 1)
        self.assertEqual(dropped.splitlines().count(goal), 1)
        self.assertTrue(dropped.startswith(start))
        self.assertTrue(dropped.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", dropped)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertIn(
            "file.",
            result,
            (
                "file was split into f before the packed return keeps it whole; "
                f"budget={budget} current_tokens={current_tokens} "
                f"restored_tokens={restored_tokens} "
                f"dropped_tokens={dropped_tokens} "
                f"return_tokens={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertNotIn(" test f ", result)
        self.assertEqual(result.count("file."), 1)
        self.assertNotIn("most", result)
        self.assertIn("read_file", result)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("run_tests", result)
        self.assertIn("search", result)
        self.assertIn("(symbols, callers)", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_79_token_operating_pack_keeps_test_whole(self):
        """A 79-token packed operating return keeps ``test`` whole.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts ``test`` to ``tes``. Finishing
        that word and changing nothing else is 80 tokens and does not fit
        in 79. Dropping the whole word ``most`` and the space after it,
        and finishing ``test``, is 78 tokens. ``file.`` beside that line
        is 80 tokens, so this budget does not keep it. The cut after
        ``run_tests`` ends on a word boundary. ``read_file``,
        ``apply_patch``, ``run_tests``, ``search``, ``(symbols, callers)``,
        the call phrase, the start line, and the login line stay. The
        leftover token is not filled with a split word.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("search (symbols, callers)", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertIn("read_file", call)
        self.assertIn("run_tests", call)
        self.assertIn(" test ", call)
        self.assertNotIn(" tes ", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertIn(start, task.splitlines())
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 79
        self.assertEqual(budget, 79)
        self.assertLess(budget, 80)
        self.assertGreater(budget, 59)
        self.assertGreater(budget, 71)
        self.assertLess(budget, 160)
        current = (
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the implementation, then run_tests on the most relevant tes First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        current_tokens = estimate_tokens(current)
        self.assertEqual(len(current), 237)
        self.assertEqual(current_tokens, 79)
        self.assertEqual(current_tokens, budget)
        self.assertIn(" tes ", current)
        self.assertNotIn(" test ", current)
        finished = current.replace(" tes ", " test ", 1)
        finished_tokens = estimate_tokens(finished)
        self.assertEqual(len(finished), 238)
        self.assertEqual(finished_tokens, 80)
        self.assertGreater(finished_tokens, budget)
        self.assertIn("most ", finished)
        self.assertIn(" test ", finished)
        self.assertNotIn(" tes ", finished)
        dropped = current.replace("most ", "", 1).replace(" tes ", " test ", 1)
        dropped_tokens = estimate_tokens(dropped)
        self.assertEqual(
            dropped,
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the implementation, then run_tests on the relevant test First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]",
        )
        self.assertEqual(len(dropped), 233)
        self.assertEqual(dropped_tokens, 78)
        self.assertLessEqual(dropped_tokens, budget)
        self.assertIn(" test ", dropped)
        self.assertNotIn(" tes ", dropped)
        self.assertNotIn("most", dropped)
        self.assertNotIn("file.", dropped)
        self.assertIn("read_file", dropped)
        self.assertEqual(dropped.count("apply_patch"), 1)
        self.assertIn("run_tests", dropped)
        self.assertIn("search", dropped)
        self.assertIn("(symbols, callers)", dropped)
        self.assertEqual(dropped.count(phrase), 1)
        self.assertEqual(dropped.splitlines().count(goal), 1)
        self.assertTrue(dropped.startswith(start))
        self.assertTrue(dropped.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", dropped)
        with_file = dropped.replace(" test ", " test file. ", 1)
        with_file_tokens = estimate_tokens(with_file)
        self.assertEqual(len(with_file), 239)
        self.assertEqual(with_file_tokens, 80)
        self.assertGreater(with_file_tokens, budget)
        self.assertIn("file.", with_file)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertNotIn(
            " tes ",
            result,
            (
                "test was split into tes before the packed return keeps it whole; "
                f"budget={budget} current_tokens={current_tokens} "
                f"finished_tokens={finished_tokens} "
                f"dropped_tokens={dropped_tokens} "
                f"return_tokens={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertIn(" test ", result)
        self.assertNotIn("most", result)
        self.assertNotIn("file.", result)
        self.assertIn("read_file", result)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("run_tests", result)
        self.assertIn("search", result)
        self.assertIn("(symbols, callers)", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertEqual(result, dropped)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_77_token_operating_pack_keeps_relevant_whole(self):
        """A 77-token packed operating return keeps ``relevant`` whole.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts ``relevant`` to ``releva``.
        Finishing that word and changing nothing else is 78 tokens and
        does not fit in 77. Dropping the whole word ``most`` and the
        space after it, and finishing ``relevant``, is 76 tokens. The
        cut after ``run_tests`` ends on a word boundary. ``read_file``,
        ``apply_patch``, ``run_tests``, ``search``, ``(symbols, callers)``,
        the call phrase, the start line, and the login line stay. The
        leftover token is not filled with a split word.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("search (symbols, callers)", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertIn("read_file", call)
        self.assertIn("run_tests", call)
        self.assertIn(" relevant ", call)
        self.assertNotIn(" releva ", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertIn(start, task.splitlines())
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 77
        self.assertEqual(budget, 77)
        self.assertLess(budget, 79)
        self.assertLess(budget, 80)
        self.assertGreater(budget, 59)
        self.assertLess(budget, 160)
        current = (
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the implementation, then run_tests on the most releva First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        current_tokens = estimate_tokens(current)
        self.assertEqual(len(current), 231)
        self.assertEqual(current_tokens, 77)
        self.assertEqual(current_tokens, budget)
        self.assertIn(" releva ", current)
        self.assertNotIn(" relevant ", current)
        most_relevant = current.replace(" releva ", " relevant ", 1)
        most_relevant_tokens = estimate_tokens(most_relevant)
        self.assertEqual(
            most_relevant,
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the implementation, then run_tests on the most relevant First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]",
        )
        self.assertEqual(len(most_relevant), 233)
        self.assertEqual(most_relevant_tokens, 78)
        self.assertGreater(most_relevant_tokens, budget)
        self.assertIn("most ", most_relevant)
        self.assertIn(" relevant ", most_relevant)
        self.assertNotIn(" releva ", most_relevant)
        dropped = current.replace("most ", "", 1).replace(" releva ", " relevant ", 1)
        relevant_tokens = estimate_tokens(dropped)
        self.assertEqual(
            dropped,
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the implementation, then run_tests on the relevant First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]",
        )
        self.assertEqual(len(dropped), 228)
        self.assertEqual(relevant_tokens, 76)
        self.assertLessEqual(relevant_tokens, budget)
        self.assertIn(" relevant ", dropped)
        self.assertNotIn(" releva ", dropped)
        self.assertNotIn("most", dropped)
        self.assertIn("read_file", dropped)
        self.assertEqual(dropped.count("apply_patch"), 1)
        self.assertIn("run_tests", dropped)
        self.assertIn("search", dropped)
        self.assertIn("(symbols, callers)", dropped)
        self.assertEqual(dropped.count(phrase), 1)
        self.assertEqual(dropped.splitlines().count(goal), 1)
        self.assertTrue(dropped.startswith(start))
        self.assertTrue(dropped.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", dropped)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertNotIn(
            " releva ",
            result,
            (
                "relevant was split into releva before the packed return keeps it whole; "
                f"budget={budget} current_tokens={current_tokens} "
                f"relevant_tokens={relevant_tokens} "
                f"most_relevant_tokens={most_relevant_tokens} "
                f"return_tokens={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertIn(" relevant ", result)
        self.assertNotIn("most", result)
        self.assertIn("read_file", result)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("run_tests", result)
        self.assertIn("search", result)
        self.assertIn("(symbols, callers)", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertEqual(result, dropped)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_74_token_operating_pack_drops_the_mo_fragment(self):
        """A 74-token packed operating return drops a partial ``most``.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts ``most`` to ``mo``. Finishing that
        word and changing nothing else is 75 tokens and does not fit in 74.
        Dropping the partial word leaves the line ending on ``the``. That
        text is 73 tokens. `` mo `` is not a substring of `` most ``. The
        cut after ``run_tests`` ends on a word boundary. ``read_file``,
        ``apply_patch``, ``run_tests``, ``search``, ``(symbols, callers)``,
        the call phrase, the start line, and the login line stay. The
        leftover token is not filled with a split word.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("search (symbols, callers)", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertIn("read_file", call)
        self.assertIn("run_tests", call)
        self.assertIn(" on the most ", call)
        self.assertNotIn(" mo ", call)
        self.assertNotIn(" mo ", " most ")
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertIn(start, task.splitlines())
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 74
        self.assertEqual(budget, 74)
        self.assertLess(budget, 77)
        self.assertLess(budget, 79)
        self.assertLess(budget, 80)
        self.assertGreater(budget, 59)
        self.assertLess(budget, 160)
        current = (
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the implementation, then run_tests on the mo First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        current_tokens = estimate_tokens(current)
        self.assertEqual(len(current), 222)
        self.assertEqual(current_tokens, 74)
        self.assertEqual(current_tokens, budget)
        self.assertIn(" mo ", current)
        self.assertNotIn("most", current)
        on_the_most = current.replace(" mo ", " most ", 1)
        on_the_most_tokens = estimate_tokens(on_the_most)
        self.assertEqual(
            on_the_most,
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the implementation, then run_tests on the most First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]",
        )
        self.assertEqual(len(on_the_most), 224)
        self.assertEqual(on_the_most_tokens, 75)
        self.assertGreater(on_the_most_tokens, budget)
        self.assertIn("most", on_the_most)
        self.assertNotIn(" mo ", on_the_most)
        on_the = current.replace(" mo ", " ", 1)
        on_the_tokens = estimate_tokens(on_the)
        self.assertEqual(
            on_the,
            "Start at these files: policy.py\n"
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the implementation, then run_tests on the First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]",
        )
        self.assertEqual(len(on_the), 219)
        self.assertEqual(on_the_tokens, 73)
        self.assertLessEqual(on_the_tokens, budget)
        self.assertIn(" on the ", on_the)
        self.assertNotIn(" mo ", on_the)
        self.assertNotIn("most", on_the)
        self.assertIn("read_file", on_the)
        self.assertEqual(on_the.count("apply_patch"), 1)
        self.assertIn("run_tests", on_the)
        self.assertIn("search", on_the)
        self.assertIn("(symbols, callers)", on_the)
        self.assertEqual(on_the.count(phrase), 1)
        self.assertEqual(on_the.splitlines().count(goal), 1)
        self.assertTrue(on_the.startswith(start))
        self.assertTrue(on_the.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", on_the)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertNotIn(
            " mo ",
            result,
            (
                "most was split into mo before the packed return drops that fragment; "
                f"budget={budget} current_tokens={current_tokens} "
                f"on_the_most_tokens={on_the_most_tokens} "
                f"on_the_tokens={on_the_tokens} "
                f"return_tokens={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertNotIn("most", result)
        self.assertIn(" on the ", result)
        self.assertIn("read_file", result)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("run_tests", result)
        self.assertIn("search", result)
        self.assertIn("(symbols, callers)", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertEqual(result, on_the)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_57_token_operating_pack_drops_the_o_fragment(self):
        """A 57-token packed operating return drops a partial ``on``.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts ``on`` to ``o``. Finishing that
        word and changing nothing else is 58 tokens and does not fit in 57.
        Dropping the partial word leaves the line ending on ``run_tests``.
        That text is 57 tokens. `` o `` is not a substring of `` on ``.
        The cut after ``run_tests`` ends on a word boundary. ``read_file``,
        ``apply_patch``, ``run_tests``, the call phrase, the start line,
        and the login line stay. The leading ``[truncated]`` on the
        operating line stays whole. The return is not padded with a split
        word. ``on`` is not required at this budget.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("search (symbols, callers)", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertIn("read_file", call)
        self.assertIn("run_tests", call)
        self.assertIn(" on ", call)
        self.assertNotIn(" o ", call)
        self.assertNotIn(" o ", " on ")
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertIn(start, task.splitlines())
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 57
        self.assertEqual(budget, 57)
        self.assertLess(budget, 59)
        self.assertLess(budget, 74)
        self.assertLess(budget, 77)
        self.assertLess(budget, 79)
        self.assertLess(budget, 80)
        self.assertLess(budget, 160)
        current = (
            "Start at these files: policy.py\n"
            "[truncated] and read_file, apply_patch the implementation, then run_tests o First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        current_tokens = estimate_tokens(current)
        self.assertEqual(len(current), 171)
        self.assertEqual(current_tokens, 57)
        self.assertEqual(current_tokens, budget)
        self.assertIn("run_tests o ", current)
        self.assertIn(" o ", current)
        finished_on = current.replace(" o ", " on ", 1)
        on_tokens = estimate_tokens(finished_on)
        self.assertEqual(
            finished_on,
            "Start at these files: policy.py\n"
            "[truncated] and read_file, apply_patch the implementation, then run_tests on First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]",
        )
        self.assertEqual(len(finished_on), 172)
        self.assertEqual(on_tokens, 58)
        self.assertGreater(on_tokens, budget)
        self.assertIn("run_tests on ", finished_on)
        self.assertNotIn("run_tests o ", finished_on)
        ended = current.replace(" o ", " ", 1)
        ended_tokens = estimate_tokens(ended)
        self.assertEqual(
            ended,
            "Start at these files: policy.py\n"
            "[truncated] and read_file, apply_patch the implementation, then run_tests First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]",
        )
        self.assertEqual(len(ended), 169)
        self.assertEqual(ended_tokens, 57)
        self.assertLessEqual(ended_tokens, budget)
        self.assertNotIn(" o ", ended)
        self.assertNotIn("run_tests o ", ended)
        self.assertNotIn(" on ", ended)
        self.assertIn("run_tests", ended)
        self.assertIn("read_file", ended)
        self.assertEqual(ended.count("apply_patch"), 1)
        self.assertEqual(ended.count(phrase), 1)
        self.assertEqual(ended.splitlines().count(goal), 1)
        self.assertTrue(ended.startswith(start))
        self.assertTrue(ended.splitlines()[1].startswith("[truncated]"))
        self.assertEqual(ended.count("[truncated]"), 2)
        self.assertTrue(ended.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", ended)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertNotIn(
            " o ",
            result,
            (
                "on was split into o before the packed return drops that fragment; "
                f"budget={budget} current_tokens={current_tokens} "
                f"on_tokens={on_tokens} "
                f"ended_tokens={ended_tokens} "
                f"return_tokens={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertNotIn("run_tests o ", result)
        self.assertIn("run_tests", result)
        self.assertIn("read_file", result)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertEqual(result.count(phrase), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.splitlines()[1].startswith("[truncated]"))
        self.assertEqual(result.count("[truncated]"), 2)
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        self.assertEqual(result, ended)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_61_token_operating_pack_drops_the_t_fragment(self):
        """A 61-token packed operating return drops a partial ``the``.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return cuts ``the`` to ``t``. Finishing that
        word and changing nothing else is 62 tokens and does not fit in 61.
        Dropping the partial word leaves the line ending on ``on``. That
        text is 61 tokens. `` on t `` is not a substring of `` on the ``.
        The cut after ``run_tests`` ends on a word boundary. ``read_file``,
        ``apply_patch``, ``run_tests``, `` on ``, the call phrase, the start
        line, and the login line stay. The leftover span
        ``[truncated] callers) and `` is dropped once ``search`` is gone,
        so ``callers)`` does not stay. `` on t `` stays absent. The return
        is not padded with a split word. ``the`` after ``on`` is not
        required at this budget.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("search (symbols, callers)", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertIn("read_file", call)
        self.assertIn("run_tests", call)
        self.assertIn(" on the ", call)
        self.assertNotIn(" on t ", call)
        self.assertNotIn(" on t ", " on the ")
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertIn(start, task.splitlines())
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 61
        self.assertEqual(budget, 61)
        self.assertGreater(budget, 57)
        self.assertGreater(budget, 59)
        self.assertLess(budget, 74)
        self.assertLess(budget, 77)
        self.assertLess(budget, 79)
        self.assertLess(budget, 80)
        self.assertLess(budget, 160)
        current = (
            "Start at these files: policy.py\n"
            "[truncated] callers) and read_file, apply_patch the implementation, then run_tests on t First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        current_tokens = estimate_tokens(current)
        self.assertEqual(len(current), 183)
        self.assertEqual(current_tokens, 61)
        self.assertEqual(current_tokens, budget)
        self.assertIn(" on t ", current)
        self.assertNotIn(" on the ", current)
        finished_the = current.replace(" t ", " the ", 1)
        the_tokens = estimate_tokens(finished_the)
        self.assertEqual(
            finished_the,
            "Start at these files: policy.py\n"
            "[truncated] callers) and read_file, apply_patch the implementation, then run_tests on the First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]",
        )
        self.assertEqual(len(finished_the), 185)
        self.assertEqual(the_tokens, 62)
        self.assertGreater(the_tokens, budget)
        self.assertIn(" on the ", finished_the)
        self.assertNotIn(" on t ", finished_the)
        ended = current.replace(" t ", " ", 1)
        ended_tokens = estimate_tokens(ended)
        self.assertEqual(
            ended,
            "Start at these files: policy.py\n"
            "[truncated] callers) and read_file, apply_patch the implementation, then run_tests on First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]",
        )
        self.assertEqual(len(ended), 181)
        self.assertEqual(ended_tokens, 61)
        self.assertLessEqual(ended_tokens, budget)
        self.assertNotIn(" on t ", ended)
        self.assertNotIn(" on the ", ended)
        self.assertIn(" on ", ended)
        self.assertIn("run_tests", ended)
        self.assertIn("read_file", ended)
        self.assertEqual(ended.count("apply_patch"), 1)
        self.assertEqual(ended.count(phrase), 1)
        self.assertEqual(ended.splitlines().count(goal), 1)
        self.assertTrue(ended.startswith(start))
        self.assertTrue(ended.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", ended)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertNotIn(
            " on t ",
            result,
            (
                "the was split into t before the packed return drops that fragment; "
                f"budget={budget} current_tokens={current_tokens} "
                f"the_tokens={the_tokens} "
                f"ended_tokens={ended_tokens} "
                f"return_tokens={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertIn("run_tests", result)
        self.assertIn("read_file", result)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn(" on ", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", result)
        without_callers = ended.replace("[truncated] callers) and ", "", 1)
        self.assertNotIn("callers)", without_callers)
        self.assertNotIn(" on t ", without_callers)
        self.assertIn(" on ", without_callers)
        self.assertEqual(result, without_callers)
        self.assertLessEqual(estimate_tokens(result), budget)

    def test_a_61_token_operating_pack_drops_the_callers_fragment(self):
        """A 61-token packed operating return drops leftover ``callers)``.

        The task has no brief mark and no signup line. The opening is
        ``run_tests`` plus filler. The start-files line and the operating
        sentence come next, then ``GOAL: keep the login bug fixed``, then
        padding. The packed return has already dropped ``search`` and the
        partial ``the``. It still leaves ``[truncated] callers) and ``.
        That return is 61 tokens and 181 characters. Removing that span
        is 52 tokens and 156 characters and still fits in 61. ``read_file``,
        ``apply_patch``, ``run_tests``, `` on ``, the call phrase, the
        start line, and the login line stay. ``callers)`` does not stay.
        `` on t `` stays absent. The return is not padded with a split word.
        """
        from agents.swe_loop import (
            _CRITIC_RETRIES,
            _MAX_STEPS,
            _SWE_BRIEF_MARK,
            _SWE_CALL_PHRASE,
            _clip_swe_task,
            _swe_goal_sentence,
        )
        from memory.tokens import estimate_tokens

        goal = "GOAL: keep the login bug fixed"
        phrase = "First tool call now."
        start = "Start at these files: policy.py"
        self.assertEqual(goal, "GOAL: keep the login bug fixed")
        self.assertEqual(phrase, _SWE_CALL_PHRASE)
        opening = "run_tests " + ("filler " * 80)
        tail = "padding " * 40
        call = (
            "Localize the root cause with search (symbols, callers) and read_file, apply_patch the "
            "implementation, then run_tests on the most relevant test file. "
            "First tool call now."
        )
        self.assertNotIn("GOAL:", opening)
        self.assertNotIn("GOAL:", tail)
        self.assertNotIn("GOAL:", call)
        self.assertNotIn("signup", call)
        self.assertIn("search (symbols, callers)", call)
        self.assertEqual(call.count("apply_patch"), 1)
        self.assertIn("read_file", call)
        self.assertIn("run_tests", call)
        self.assertIn(" on ", call)
        self.assertNotIn(" on t ", call)
        self.assertGreater(len(opening), 468)
        task = (
            opening
            + "\nStart at these files: policy.py\n"
            + call
            + "\n"
            + goal
            + "\n"
            + tail
        )
        self.assertIn(goal, task.splitlines())
        self.assertNotIn("GOAL: keep the signup bug fixed", task)
        self.assertNotIn("signup", task)
        self.assertIn(phrase, task)
        self.assertEqual(task.count("apply_patch"), 1)
        self.assertIn("read_file", task)
        self.assertIn("run_tests", task)
        self.assertIn(start, task.splitlines())
        self.assertNotIn(_SWE_BRIEF_MARK, task)
        self.assertEqual(_swe_goal_sentence(task), "")
        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)

        budget = 61
        self.assertEqual(budget, 61)
        self.assertGreater(budget, 57)
        self.assertGreater(budget, 59)
        self.assertLess(budget, 74)
        self.assertLess(budget, 77)
        self.assertLess(budget, 79)
        self.assertLess(budget, 80)
        self.assertLess(budget, 160)
        current = (
            "Start at these files: policy.py\n"
            "[truncated] callers) and read_file, apply_patch the implementation, then run_tests on First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        current_tokens = estimate_tokens(current)
        self.assertEqual(len(current), 181)
        self.assertEqual(current_tokens, 61)
        self.assertEqual(current_tokens, budget)
        self.assertIn("callers)", current)
        self.assertNotIn("search", current)
        self.assertNotIn(" on t ", current)
        self.assertIn(" on ", current)
        self.assertIn("read_file", current)
        self.assertEqual(current.count("apply_patch"), 1)
        self.assertIn("run_tests", current)
        self.assertEqual(current.count(phrase), 1)
        self.assertEqual(current.splitlines().count(goal), 1)
        self.assertTrue(current.startswith(start))
        self.assertTrue(current.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", current)
        shorter = (
            "Start at these files: policy.py\n"
            "read_file, apply_patch the implementation, then run_tests on First tool call now.\n"
            "GOAL: keep the login bug fixed\n"
            "[truncated]"
        )
        self.assertEqual(current.replace("[truncated] callers) and ", "", 1), shorter)
        shorter_tokens = estimate_tokens(shorter)
        self.assertEqual(len(shorter), 156)
        self.assertEqual(shorter_tokens, 52)
        self.assertLessEqual(shorter_tokens, budget)
        self.assertLess(shorter_tokens, current_tokens)
        self.assertNotIn("callers)", shorter)
        self.assertNotIn("search", shorter)
        self.assertNotIn(" on t ", shorter)
        self.assertIn(" on ", shorter)
        self.assertIn("read_file", shorter)
        self.assertEqual(shorter.count("apply_patch"), 1)
        self.assertIn("run_tests", shorter)
        self.assertEqual(shorter.count(phrase), 1)
        self.assertEqual(shorter.splitlines().count(goal), 1)
        self.assertEqual(shorter.count("[truncated]"), 1)
        self.assertTrue(shorter.startswith(start))
        self.assertTrue(shorter.rstrip().endswith("[truncated]"))
        self.assertNotIn("padding", shorter)

        result = _clip_swe_task(task, budget)
        tokens = estimate_tokens(result)
        self.assertNotIn(
            "callers)",
            result,
            (
                "callers) was still present before the packed return drops it; "
                f"budget={budget} current_tokens={current_tokens} "
                f"shorter_tokens={shorter_tokens} return_tokens={tokens}"
            ),
        )
        self.assertLessEqual(tokens, budget)
        self.assertNotIn(" on t ", result)
        self.assertIn("read_file", result)
        self.assertEqual(result.count("apply_patch"), 1)
        self.assertIn("run_tests", result)
        self.assertIn(" on ", result)
        self.assertEqual(result.count(phrase), 1)
        self.assertEqual(result.splitlines().count(goal), 1)
        self.assertTrue(result.startswith(start))
        self.assertTrue(result.rstrip().endswith("[truncated]"))
        self.assertEqual(result.count("[truncated]"), 1)
        self.assertNotIn("padding", result)
        self.assertEqual(result, shorter)
        self.assertLessEqual(estimate_tokens(result), budget)


def _ascii_tokens(prefix: str, suffix: str, tokens: int, fill: str) -> str:
    """ASCII text of exactly `tokens` under estimate_tokens."""
    width = 3 * tokens - 2
    if len(prefix) + len(suffix) > width:
        raise AssertionError(f"label is longer than {tokens} tokens")
    text = prefix + (fill * (width - len(prefix) - len(suffix))) + suffix
    if estimate_tokens(text) != tokens:
        raise AssertionError(f"expected {tokens} tokens, got {estimate_tokens(text)}")
    return text


def _explore_overflow_messages(system: str) -> list[dict]:
    """Tool dumps that fit a 4096 window only when the system is ignored.

    With the system counted, the older dumps have to go. The goal and the
    latest dump stay inside the remaining room.
    """
    window = 4096
    headroom = window // 4
    sys_tokens = estimate_tokens(system)
    room = window - headroom - sys_tokens
    bare = window - headroom
    goal = (
        "TASK STATE (canonical brief): GOAL_NEEDLE_EXPLORE\n"
        "Goal: keep the parser.\n\n"
        "Explore this repo for:\nGOAL_NEEDLE_EXPLORE\nFirst tool call now."
    )
    assistant = '{"tool":"read_file","args":{"path":"a.py"}}'
    fixed = estimate_tokens(goal) + 3 * estimate_tokens(assistant)
    latest_tokens = 180
    if room <= fixed + latest_tokens:
        raise AssertionError(f"explore system leaves {room} tokens, not enough for the goal")
    # One older dump, added to the goal and the latest result, must cross `room`.
    # Both older dumps together must still fit in `bare`, so a fitter that
    # forgot the system prompt would keep them.
    minimum = room - fixed - latest_tokens + 1
    ceiling = (bare - fixed - latest_tokens) // 2
    if minimum > ceiling:
        raise AssertionError(f"cannot size dumps (room {room}, bare {bare}, fixed {fixed})")
    older_tokens = minimum
    older_a = _ascii_tokens("Tool result for read_file:\nOLDER_EXPLORE_MARKER_A\n", "", older_tokens, "A")
    older_b = _ascii_tokens("Tool result for grep:\nOLDER_EXPLORE_MARKER_B\n", "", older_tokens, "B")
    latest = _ascii_tokens(
        "Tool result for read_file:\nLATEST_EXPLORE_MARKER\n",
        "\nLATEST_TAIL_MARKER",
        latest_tokens,
        "C",
    )
    return [
        {"role": "user", "content": goal},
        {"role": "assistant", "content": assistant},
        {"role": "user", "content": older_a},
        {"role": "assistant", "content": assistant},
        {"role": "user", "content": older_b},
        {"role": "assistant", "content": assistant},
        {"role": "user", "content": latest},
    ]


def _drive_explore(provider: str, plan, *, chat_id: str = ""):
    """Run explore against a fake model. The third tool call is the fitted view."""
    import shutil
    import tempfile
    from pathlib import Path

    from agents.subagents import run_explore
    from tools.overlay_workspace import OverlayWorkspace

    root = Path(tempfile.mkdtemp(prefix="prom-explore-fit-"))
    seen: list[dict] = []
    steps = [
        {"tool": "read_file", "args": {"path": "old_a.py"}},
        {"tool": "read_file", "args": {"path": "old_b.py"}},
        {"tool": "read_file", "args": {"path": "new.py"}},
        {"tool": "finish", "args": {"summary": "localized"}},
    ]

    def fake_llm(api_key, provider, system, messages, max_tokens=900):
        seen.append({"system": system, "messages": [dict(item) for item in messages]})
        return json.dumps(steps[len(seen) - 1])

    def fake_dispatch(workspace, tool, args, run_id="", plan=None, allow_writes=False):
        path = str((args or {}).get("path") or "")
        if path == "old_a.py":
            content = "OLDER_EXPLORE_MARKER_A\n" + ("A" * 8000)
        elif path == "old_b.py":
            content = "OLDER_EXPLORE_MARKER_B\n" + ("B" * 8000)
        else:
            content = "LATEST_EXPLORE_MARKER\n" + ("C" * 8000)
        return {"ok": True, "path": path, "content": content}

    try:
        workspace = OverlayWorkspace(root)
        with (
            patch("agents.subagents._llm_json", side_effect=fake_llm),
            patch("agents.subagents.dispatch", side_effect=fake_dispatch),
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            patch(
                "memory.task_brief.render_task_brief",
                return_value=(
                    "TASK STATE (canonical brief): BRIEF_ON_SYSTEM\nGoal: keep the parser."
                ),
            ),
        ):
            result = run_explore(
                "GOAL_NEEDLE_EXPLORE find the parser",
                workspace,
                "test-key",
                provider,
                run_id="explore-fit",
                inference_plan=plan,
                chat_id=chat_id,
            )
        return seen, result
    finally:
        shutil.rmtree(root, ignore_errors=True)


class ExploreHistoryFitTests(unittest.TestCase):
    def test_a_4096_local_plan_drops_older_explore_dumps_and_keeps_the_goal(self):
        import inspect

        from agents.subagents import explore_system, run_explore
        from agents.swe_loop import _CRITIC_RETRIES, _MAX_STEPS, fit_swe_messages

        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        self.assertGreaterEqual(_MAX_STEPS, 36)
        self.assertGreaterEqual(_CRITIC_RETRIES, 2)
        self.assertEqual(inspect.signature(run_explore).parameters["max_steps"].default, 8)
        system = explore_system() + (
            "\n\nTASK STATE (canonical brief): BRIEF_STAYS_ON_SYSTEM\nGoal: keep the parser."
        )
        messages = _explore_overflow_messages(system)
        snapshot = [dict(item) for item in messages]
        window = 4096
        headroom = window // 4
        raw = _swe_tokens(messages)
        # The dumps fit when the system is ignored, and do not fit once it is counted.
        self.assertLessEqual(raw + headroom, window)
        self.assertGreater(estimate_tokens(system) + raw + headroom, window)

        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            fitted = fit_swe_messages(messages, provider="local", system=system, inference_plan=cpu)
            npu = fit_swe_messages(messages, provider="npu", system=system, inference_plan=cpu)
        self.assertEqual(messages, snapshot)
        blob = _swe_blob(fitted)
        self.assertIn("GOAL_NEEDLE_EXPLORE", blob)
        self.assertIn("keep the parser", blob)
        self.assertIn("TASK STATE (canonical brief", blob)
        self.assertIn("LATEST_EXPLORE_MARKER", blob)
        self.assertIn("LATEST_TAIL_MARKER", blob)
        self.assertNotIn("OLDER_EXPLORE_MARKER_A", blob)
        self.assertNotIn("OLDER_EXPLORE_MARKER_B", blob)
        self.assertIn("[truncated]", blob)
        self.assertLessEqual(estimate_tokens(system) + _swe_tokens(fitted) + headroom, window)
        self.assertLess(_swe_tokens(fitted), raw)
        self.assertEqual(_swe_blob(npu), blob)
        self.assertTrue(all("verified" not in item for item in fitted))

        seen, result = _drive_explore("local", cpu, chat_id="chat-explore")
        self.assertGreaterEqual(len(seen), 4)
        view = seen[3]
        view_blob = _swe_blob(view["messages"])
        self.assertIn("BRIEF_ON_SYSTEM", view["system"])
        self.assertIn("GOAL_NEEDLE_EXPLORE", view_blob)
        self.assertIn("LATEST_EXPLORE_MARKER", view_blob)
        self.assertNotIn("OLDER_EXPLORE_MARKER_A", view_blob)
        self.assertNotIn("OLDER_EXPLORE_MARKER_B", view_blob)
        self.assertIn("Tool result for ", view_blob)
        self.assertLessEqual(
            estimate_tokens(view["system"]) + _swe_tokens(view["messages"]) + headroom,
            window,
        )
        self.assertNotIn("verified", result)
        self.assertTrue(result.get("ok"))

    def test_openai_explore_history_is_not_clipped(self):
        from agents.subagents import explore_system
        from agents.swe_loop import fit_swe_messages

        _small, cpu, _high = _plans()
        system = explore_system()
        messages = _explore_overflow_messages(system)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            same = fit_swe_messages(messages, provider="openai", system=system, inference_plan=cpu)
        self.assertIs(same, messages)
        blob = _swe_blob(same)
        self.assertIn("OLDER_EXPLORE_MARKER_A", blob)
        self.assertIn("OLDER_EXPLORE_MARKER_B", blob)
        self.assertNotIn("[truncated]", blob)

        seen, _result = _drive_explore("openai", cpu)
        view_blob = _swe_blob(seen[3]["messages"])
        self.assertIn("OLDER_EXPLORE_MARKER_A", view_blob)
        self.assertIn("OLDER_EXPLORE_MARKER_B", view_blob)
        self.assertIn("LATEST_EXPLORE_MARKER", view_blob)
        self.assertIn("GOAL_NEEDLE_EXPLORE", view_blob)

    def test_an_unreliable_explore_plan_does_not_clip(self):
        from agents.subagents import explore_system
        from agents.swe_loop import fit_swe_messages

        system = explore_system()
        messages = _explore_overflow_messages(system)
        failed = plan_inference_budget(probe_ok=False, probe_error="sensor missing")
        self.assertFalse(failed["reliable"])
        self.assertEqual(failed["context_tokens"], 2048)
        self.assertIs(
            fit_swe_messages(messages, provider="local", system=system, inference_plan=failed),
            messages,
        )
        self.assertIn("OLDER_EXPLORE_MARKER_A", _swe_blob(messages))

        seen, _result = _drive_explore("local", failed)
        view_blob = _swe_blob(seen[3]["messages"])
        self.assertIn("OLDER_EXPLORE_MARKER_A", view_blob)
        self.assertIn("OLDER_EXPLORE_MARKER_B", view_blob)
        self.assertIn("LATEST_EXPLORE_MARKER", view_blob)

        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        def finish_now(api_key, provider, system, messages, max_tokens=900):
            return '{"tool":"finish","args":{"summary":"done"}}'

        import tempfile
        from pathlib import Path

        from agents.subagents import run_explore
        from tools.overlay_workspace import OverlayWorkspace

        root = Path(tempfile.mkdtemp(prefix="prom-explore-budget-"))
        try:
            with (
                patch("agents.subagents._llm_json", side_effect=finish_now),
                patch("agents.hardware.inference_budget", side_effect=budget),
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            ):
                run_explore(
                    "GOAL_NEEDLE_EXPLORE find the parser",
                    OverlayWorkspace(root),
                    "test-key",
                    "local",
                    run_id="explore-budget",
                )
        finally:
            import shutil

            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(probes, [False])


def _shell_system() -> str:
    """The shell prompt the agent sends, including the harness suffix."""
    from agents.shell_agent import _SHELL_SYSTEM_TEMPLATE
    from harness.store import route_system
    from tools.shell_runner import shell_runtime_label

    return route_system("shell", _SHELL_SYSTEM_TEMPLATE, runtime=shell_runtime_label())


def _capped_command_result(marker: str) -> str:
    """One command result at the shell agent's 12,000-character redact cap."""
    from canonical_json import canonical_json
    from observability.redact import redact_for_model

    payload = {
        "ok": True,
        "returncode": 0,
        "stdout": marker + ("X" * 20000),
        "stderr": "",
        "error": None,
        "shell": "powershell",
    }
    body = redact_for_model(canonical_json(payload), 12000)
    if marker not in body:
        raise AssertionError("redact cut the command marker")
    return (
        "Command result (JSON):\n"
        + body
        + "\n\nOutput the next JSON object (done/command/thought)."
    )


def _capped_shell_history(system: str) -> list[dict]:
    """Three full command results, which is what the 6-message keep still holds."""
    from agents.shell_agent import _SHELL_KEEP_TURNS

    goal = "Task:\nGOAL_NEEDLE_SHELL\n\nOutput ONLY JSON as specified."
    assistant = '{"done": false, "command": "Get-Content log", "thought": "read"}'
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": goal},
    ]
    for marker in ("OLDER_SHELL_MARKER_A", "OLDER_SHELL_MARKER_B", "LATEST_SHELL_MARKER"):
        messages.append({"role": "assistant", "content": assistant})
        messages.append({"role": "user", "content": _capped_command_result(marker)})
    if len(messages) != 2 + _SHELL_KEEP_TURNS:
        raise AssertionError(f"expected {2 + _SHELL_KEEP_TURNS} messages, got {len(messages)}")
    return messages


def _sized_shell_history(system: str) -> list[dict]:
    """Older results that fit a 4096 window only when the system prompt is ignored."""
    window = 4096
    headroom = window // 4
    sys_tokens = estimate_tokens(system)
    room = window - headroom - sys_tokens
    bare = window - headroom
    goal = "Task:\nGOAL_NEEDLE_SHELL\n\nOutput ONLY JSON as specified."
    assistant = '{"done": false, "command": "Get-Content log", "thought": "read"}'
    fixed = estimate_tokens(goal) + 3 * estimate_tokens(assistant)
    latest_tokens = 180
    label = estimate_tokens("Tool result for shell:\n")
    if room <= fixed + latest_tokens:
        raise AssertionError(f"shell system leaves {room} tokens, not enough for the goal")
    # One older result, added to the goal and the latest result, must cross `room`.
    # Both older results, plus the fitter label, must still fit in `bare`.
    minimum = room - fixed - latest_tokens + 1
    ceiling = (bare - fixed - latest_tokens - 3 * label) // 2
    if minimum > ceiling:
        raise AssertionError(f"cannot size shell dumps (room {room}, bare {bare}, fixed {fixed})")
    older_a = _ascii_tokens("Command result (JSON):\nOLDER_SHELL_MARKER_A\n", "", minimum, "A")
    older_b = _ascii_tokens("Command result (JSON):\nOLDER_SHELL_MARKER_B\n", "", minimum, "B")
    latest = _ascii_tokens(
        "Command result (JSON):\nLATEST_SHELL_MARKER\n",
        "\nLATEST_TAIL_MARKER",
        latest_tokens,
        "C",
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": goal},
        {"role": "assistant", "content": assistant},
        {"role": "user", "content": older_a},
        {"role": "assistant", "content": assistant},
        {"role": "user", "content": older_b},
        {"role": "assistant", "content": assistant},
        {"role": "user", "content": latest},
    ]


def _pad_shell_system(base: str) -> str:
    """Grow a short shell prompt so two older dumps can be the overflow."""
    target = 1800
    current = estimate_tokens(base)
    if current >= target:
        return base
    extra = target - current
    return base + "\n" + ("S" * (3 * extra))


def _drive_shell(provider: str, plan):
    """Run the shell agent against a fake model. The fourth call sees three dumps."""
    from agents.shell_agent import run_shell_agent

    seen: list[dict] = []
    scripts = [
        '{"done": false, "command": "Get-Content old-a.log", "thought": "read a"}',
        '{"done": false, "command": "Get-Content old-b.log", "thought": "read b"}',
        '{"done": false, "command": "Get-Content latest.log", "thought": "read latest"}',
        '{"done": true, "command": "", "thought": "The logs were read."}',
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
            seen.append(
                {
                    "messages": [dict(item) for item in kwargs.get("messages") or []],
                    "max_tokens": kwargs.get("max_tokens"),
                }
            )
            text = scripts[len(seen) - 1]
            message = type("M", (), {"content": text})()
            choice = type("C", (), {"message": message})()
            return type("R", (), {"choices": [choice]})()

    def gate(command, *, chat_id=None, execute=None):
        return execute()

    def run_command(command, timeout_sec=None, run_id=None):
        if "old-a" in command:
            marker = "OLDER_SHELL_MARKER_A"
        elif "old-b" in command:
            marker = "OLDER_SHELL_MARKER_B"
        else:
            marker = "LATEST_SHELL_MARKER"
        return {
            "ok": True,
            "returncode": 0,
            "stdout": marker + ("X" * 20000),
            "stderr": "",
            "error": None,
            "shell": "powershell",
        }

    with (
        patch("agents.shell_agent.get_llm_client", return_value=Mod()),
        patch("agents.shell_agent.is_shell_enabled", return_value=True),
        patch("agents.execution_policy.get_run_mode", return_value="agent"),
        patch("agents.hitl.maybe_gate_shell", side_effect=gate),
        patch("agents.shell_agent.run_shell_command", side_effect=run_command),
        patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
        patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
    ):
        reply, tool = run_shell_agent(
            "GOAL_NEEDLE_SHELL read the build logs",
            api_key="test-key",
            provider=provider,
            inference_plan=plan,
        )
    return seen, reply, tool


class ShellHistoryFitTests(unittest.TestCase):
    def test_a_4096_local_plan_drops_older_shell_outputs_and_keeps_the_goal(self):
        from agents.shell_agent import _SHELL_KEEP_TURNS, _trim_shell_context, fit_shell_messages
        from agents.swe_loop import fit_swe_messages

        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        self.assertEqual(_SHELL_KEEP_TURNS, 6)
        system = _shell_system()
        messages = _capped_shell_history(system)
        snapshot = [dict(item) for item in messages]
        window = 4096
        headroom = window // 4
        trimmed = _trim_shell_context(messages, ["- `$ Get-Content log` → exit 0"] * 3)
        self.assertIs(trimmed, messages)
        raw = _swe_tokens(messages)
        one = _swe_tokens([messages[-1]])
        # One capped result already passes the window once reply headroom is reserved.
        self.assertGreater(one + headroom, window)
        self.assertGreater(estimate_tokens(system) + raw + headroom, window)
        self.assertNotIn("[truncated]", _swe_blob(messages))
        self.assertIn("OLDER_SHELL_MARKER_A", _swe_blob(messages))
        self.assertIn("OLDER_SHELL_MARKER_B", _swe_blob(messages))
        self.assertIn("LATEST_SHELL_MARKER", _swe_blob(messages))

        marked: list[str] = []
        real = fit_swe_messages

        def spy(body, **kwargs):
            marked.append(_swe_blob(body))
            self.assertEqual(kwargs.get("system"), system)
            self.assertIn("Tool result for shell:\nCommand result (JSON):", _swe_blob(body))
            return real(body, **kwargs)

        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            with patch("agents.swe_loop.fit_swe_messages", side_effect=spy):
                fitted = fit_shell_messages(messages, provider="local", inference_plan=cpu)
                npu = fit_shell_messages(messages, provider="npu", inference_plan=cpu)
        self.assertEqual(messages, snapshot)
        self.assertGreaterEqual(len(marked), 2)
        blob = _swe_blob(fitted)
        self.assertIn("GOAL_NEEDLE_SHELL", blob)
        self.assertIn("LATEST_SHELL_MARKER", blob)
        self.assertIn("Command result (JSON):", blob)
        self.assertIn('"done"', fitted[0]["content"])
        self.assertNotIn("OLDER_SHELL_MARKER_A", blob)
        self.assertNotIn("OLDER_SHELL_MARKER_B", blob)
        self.assertNotIn("Tool result for ", blob)
        self.assertIn("[truncated]", blob)
        self.assertLessEqual(_swe_tokens(fitted) + headroom, window)
        self.assertLess(_swe_tokens(fitted), raw)
        self.assertEqual(_swe_blob(npu), blob)
        self.assertTrue(all("verified" not in item for item in fitted))

        # The same three dumps fit when the system is ignored, and do not fit once it is counted.
        counted = _pad_shell_system(system)
        sized = _sized_shell_history(counted)
        sized_raw = _swe_tokens(sized[1:])
        self.assertLessEqual(sized_raw + headroom, window)
        self.assertGreater(estimate_tokens(counted) + sized_raw + headroom, window)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            sized_fit = fit_shell_messages(sized, provider="Local", inference_plan=cpu)
        sized_blob = _swe_blob(sized_fit)
        self.assertIn("GOAL_NEEDLE_SHELL", sized_blob)
        self.assertIn("LATEST_SHELL_MARKER", sized_blob)
        self.assertIn("LATEST_TAIL_MARKER", sized_blob)
        self.assertNotIn("OLDER_SHELL_MARKER_A", sized_blob)
        self.assertNotIn("OLDER_SHELL_MARKER_B", sized_blob)
        self.assertNotIn("Tool result for ", sized_blob)
        self.assertIn("[truncated]", sized_blob)
        self.assertIn("Command result (JSON):", sized_blob)
        self.assertLessEqual(_swe_tokens(sized_fit) + headroom, window)

        short = [
            {"role": "system", "content": system},
            {"role": "user", "content": "Task:\nGOAL_NEEDLE_SHELL\n\nOutput ONLY JSON as specified."},
        ]
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            self.assertIs(fit_shell_messages(short, provider="local", inference_plan=cpu), short)

        huge = [dict(messages[0], content="H" * 12000), *messages[1:]]
        self.assertGreater(estimate_tokens(huge[0]["content"]) + headroom, window)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            over = fit_shell_messages(huge, provider="local", inference_plan=cpu)
        over_blob = _swe_blob(over)
        self.assertIn("GOAL_NEEDLE_SHELL", over_blob)
        self.assertIn("LATEST_SHELL_MARKER", over_blob)
        self.assertNotIn("OLDER_SHELL_MARKER_A", over_blob)
        self.assertNotIn("OLDER_SHELL_MARKER_B", over_blob)
        self.assertIn("[truncated]", over_blob)

        seen, reply, tool = _drive_shell("local", cpu)
        self.assertGreaterEqual(len(seen), 4)
        view = _swe_blob(seen[3]["messages"])
        self.assertIn("GOAL_NEEDLE_SHELL", view)
        self.assertIn("LATEST_SHELL_MARKER", view)
        self.assertNotIn("OLDER_SHELL_MARKER_A", view)
        self.assertNotIn("OLDER_SHELL_MARKER_B", view)
        self.assertIn("Command result (JSON):", view)
        self.assertNotIn("Tool result for ", view)
        self.assertIn("[truncated]", view)
        self.assertLessEqual(
            _swe_tokens(seen[3]["messages"]) + headroom,
            window,
        )
        self.assertEqual(seen[3]["max_tokens"], headroom)
        self.assertNotIn("verified", tool)
        self.assertEqual(tool.get("name"), "shell")
        self.assertIn("The logs were read.", reply)

    def test_openai_shell_history_is_not_clipped(self):
        from agents.shell_agent import fit_shell_messages

        _small, cpu, _high = _plans()
        system = _shell_system()
        messages = _capped_shell_history(system)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            same = fit_shell_messages(messages, provider="openai", inference_plan=cpu)
        self.assertIs(same, messages)
        blob = _swe_blob(same)
        self.assertIn("OLDER_SHELL_MARKER_A", blob)
        self.assertIn("OLDER_SHELL_MARKER_B", blob)
        self.assertIn("LATEST_SHELL_MARKER", blob)
        self.assertNotIn("[truncated]", blob)
        self.assertNotIn("Tool result for ", blob)

        seen, _reply, _tool = _drive_shell("openai", cpu)
        view = _swe_blob(seen[3]["messages"])
        self.assertIn("OLDER_SHELL_MARKER_A", view)
        self.assertIn("OLDER_SHELL_MARKER_B", view)
        self.assertIn("LATEST_SHELL_MARKER", view)
        self.assertIn("GOAL_NEEDLE_SHELL", view)
        self.assertNotIn("[truncated]", view)
        self.assertEqual(seen[3]["max_tokens"], 4000)

    def test_an_unreliable_shell_plan_does_not_clip(self):
        from agents.shell_agent import fit_shell_messages, run_shell_agent

        system = _shell_system()
        messages = _capped_shell_history(system)
        failed = plan_inference_budget(probe_ok=False, probe_error="sensor missing")
        self.assertFalse(failed["reliable"])
        self.assertEqual(failed["context_tokens"], 2048)
        self.assertIs(
            fit_shell_messages(messages, provider="local", inference_plan=failed),
            messages,
        )
        self.assertIs(
            fit_shell_messages(
                messages,
                provider="npu",
                inference_plan={"reliable": True, "context_tokens": 256},
            ),
            messages,
        )
        self.assertIs(fit_shell_messages(messages, provider="local", inference_plan="nope"), messages)
        self.assertIn("OLDER_SHELL_MARKER_A", _swe_blob(messages))

        seen, _reply, _tool = _drive_shell("local", failed)
        view = _swe_blob(seen[3]["messages"])
        self.assertIn("OLDER_SHELL_MARKER_A", view)
        self.assertIn("OLDER_SHELL_MARKER_B", view)
        self.assertIn("LATEST_SHELL_MARKER", view)
        self.assertNotIn("[truncated]", view)
        self.assertEqual(seen[3]["max_tokens"], 4000)

        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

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
                message = type("M", (), {"content": '{"done": true, "command": "", "thought": "logged"}'})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        with (
            patch("agents.shell_agent.get_llm_client", return_value=Mod()),
            patch("agents.shell_agent.is_shell_enabled", return_value=True),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            run_shell_agent("GOAL_NEEDLE_SHELL read the build logs", api_key="test-key", provider="npu")
        self.assertEqual(probes, [False])


class BrowserSnapshotFitTests(unittest.TestCase):
    def test_a_4096_local_plan_clips_the_one_browser_snapshot(self):
        from agents.browser_use.loop import fit_browser_user
        from memory.tokens import estimate_tokens

        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        system = "S" * (600 * 3)
        user = (
            "Goal: GOAL_NEEDLE_BROWSER\n\nMemory:\n(none)\n\n"
            + ("e1 " * 5000)
            + "TAIL_MARKER_BROWSER"
        )
        self.assertGreater(estimate_tokens(system) + estimate_tokens(user) + 1024, 4096)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            fitted = fit_browser_user(system, user, provider="local", inference_plan=cpu)
        self.assertLessEqual(estimate_tokens(system) + estimate_tokens(fitted) + 1024, 4096)
        self.assertIn("GOAL_NEEDLE_BROWSER", fitted)
        self.assertNotIn("TAIL_MARKER_BROWSER", fitted)
        self.assertTrue(fitted.endswith("[truncated]"))
        self.assertEqual(
            fit_browser_user(system, user, provider="openai", inference_plan=cpu),
            user,
        )
        self.assertEqual(
            fit_browser_user(
                system,
                user,
                provider="local",
                inference_plan={"reliable": False, "context_tokens": 2048},
            ),
            user,
        )


def _google_summary_user(goal: str, body: dict) -> tuple[str, str]:
    """The summary string ``run_google_workspace_agent`` builds before the local clip."""
    from tools.google_workspace import truncate_for_llm

    payload = truncate_for_llm(
        {
            "user_goal": goal,
            "plan_summary": "list the week",
            "results": [
                {
                    "op": "events_list",
                    "args": {},
                    "result": {"ok": True, "status": 200, "body": body},
                }
            ],
        },
        28000,
    )
    user = f"**User goal:** {goal}\n\n**Tool results (JSON):**\n```json\n{payload}\n```"
    return payload, user


_GOOGLE_BODY = {
    "a0": "A" * 4000,
    "a1": "A" * 4000,
    "a2": "A" * 4000,
    "m_tail": "TAIL_MARKER_GOOGLE",
    "z0": "B" * 4000,
    "z1": "B" * 4000,
    "z2": "B" * 4000,
}


class GooglePayloadFitTests(unittest.TestCase):
    def test_a_4096_local_plan_clips_the_one_google_tool_payload(self):
        from agents.google_workspace_agent import _SUMMARY_SYSTEM, fit_google_user
        from memory.tokens import estimate_tokens

        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        goal = "GOAL_NEEDLE_GOOGLE"
        payload, user = _google_summary_user(goal, _GOOGLE_BODY)
        system = _SUMMARY_SYSTEM
        self.assertLessEqual(len(payload), 28000)
        self.assertGreater(estimate_tokens(payload) + 1024, 4096)
        self.assertIn("TAIL_MARKER_GOOGLE", user)
        self.assertGreater(estimate_tokens(system) + estimate_tokens(user) + 1024, 4096)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            fitted = fit_google_user(system, user, provider="local", inference_plan=cpu)
        self.assertLessEqual(estimate_tokens(system) + estimate_tokens(fitted) + 1024, 4096)
        self.assertTrue(fitted.startswith("**User goal:** GOAL_NEEDLE_GOOGLE"))
        self.assertNotIn("TAIL_MARKER_GOOGLE", fitted)
        self.assertTrue(fitted.endswith("[truncated]"))
        self.assertEqual(
            fit_google_user(system, user, provider="openai", inference_plan=cpu),
            user,
        )
        self.assertEqual(
            fit_google_user(
                system,
                user,
                provider="local",
                inference_plan={"reliable": False, "context_tokens": 2048},
            ),
            user,
        )
        short = "User request:\nGOAL_NEEDLE_GOOGLE\n\nOutput ONLY the JSON plan object."
        self.assertIs(
            fit_google_user(system, short, provider="local", inference_plan=cpu),
            short,
        )

    def test_google_fit_without_a_plan_does_not_probe(self):
        from agents.google_workspace_agent import fit_google_user

        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        with (
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_google_user(
                "system",
                "User request:\nGOAL_NEEDLE_GOOGLE\n\nOutput ONLY the JSON plan object.",
                provider="npu",
            )
        self.assertEqual(probes, [False])
        self.assertIn("GOAL_NEEDLE_GOOGLE", fitted)
        self.assertNotIn("[truncated]", fitted)

    def test_the_google_agent_clips_only_the_local_summary_copy(self):
        from agents.google_workspace_agent import _SUMMARY_SYSTEM, fit_google_user, run_google_workspace_agent
        from memory.tokens import estimate_tokens
        from tools.product_asks import with_decisions

        _small, cpu, _high = _plans()
        goal = "GOAL_NEEDLE_GOOGLE"
        _payload, user = _google_summary_user(goal, _GOOGLE_BODY)
        system = with_decisions(_SUMMARY_SYSTEM)
        self.assertGreater(estimate_tokens(system) + estimate_tokens(user) + 1024, 4096)

        def run_op(_token, _op, _args):
            return {"ok": True, "status": 200, "body": dict(_GOOGLE_BODY)}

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
                seen.append(kwargs)
                if len(seen) == 1:
                    content = '{"operations":[{"op":"events_list"}],"plan_summary":"list the week"}'
                else:
                    content = "The week is listed."
                message = type("M", (), {"content": content})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        def drive(provider: str, budget_side_effect):
            seen.clear()
            with (
                patch("agents.google_workspace_agent.get_llm_client", return_value=Mod()),
                patch(
                    "agents.google_workspace_agent.get_valid_access_token_for_session",
                    return_value=("tok", ""),
                ),
                patch("agents.google_workspace_agent.run_google_op", side_effect=run_op),
                patch(
                    "agents.hitl.maybe_gate_google",
                    side_effect=lambda op, args, **kwargs: kwargs["execute"](),
                ),
                patch("agents.run_control.current_run_id", return_value=None),
                patch("agents.hardware.inference_budget", side_effect=budget_side_effect),
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            ):
                reply, tool = run_google_workspace_agent(
                    goal,
                    "sid",
                    api_key="k",
                    provider=provider,
                )
            return reply, tool

        seen: list[dict] = []
        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return cpu

        reply, tool = drive("local", budget)
        self.assertEqual(reply, "**Google Workspace** (Calendar / Gmail)\n\nThe week is listed.")
        self.assertTrue(probes)
        self.assertTrue(all(flag is False for flag in probes))
        self.assertEqual(seen[0]["messages"][1]["content"], f"User request:\n{goal}\n\nOutput ONLY the JSON plan object.")
        summary = seen[1]["messages"][1]["content"]
        self.assertEqual(summary, fit_google_user(system, user, provider="local", inference_plan=cpu))
        self.assertNotEqual(summary, user)
        self.assertIn("GOAL_NEEDLE_GOOGLE", summary)
        self.assertNotIn("TAIL_MARKER_GOOGLE", summary)
        self.assertTrue(summary.endswith("[truncated]"))
        self.assertLessEqual(
            estimate_tokens(seen[1]["messages"][0]["content"]) + estimate_tokens(summary) + 1024,
            4096,
        )
        self.assertEqual(seen[1]["max_tokens"], 1024)
        self.assertEqual(len(tool["result"]), 14000)
        self.assertNotIn("[truncated]\n", tool["result"][-20:])

        seen.clear()
        openai_reply, openai_tool = drive("openai", AssertionError("probe"))
        self.assertEqual(openai_reply, reply)
        self.assertEqual(seen[1]["messages"][1]["content"], user)
        self.assertIn("TAIL_MARKER_GOOGLE", seen[1]["messages"][1]["content"])
        self.assertEqual(seen[1]["max_tokens"], 5000)
        self.assertEqual(len(openai_tool["result"]), 14000)


def _composed_analysis_system() -> str:
    """Analysis instructions plus the always-on suffix, with no decision log.

    This is the composition ``route_system`` would send when
    ``system/finance_analysis.md`` is absent. It does not write that file.
    """
    from agents.finance_agent import _ANALYSIS_SYSTEM
    from harness.store import always_on_suffix

    suffix = always_on_suffix()
    return (_ANALYSIS_SYSTEM.strip() + ("\n\n" + suffix if suffix else "")).strip()


def _finance_analysis_user(goal: str, bundle: str) -> str:
    restated = "Compare YTD price performance of NVDA vs AMD."
    return (
        f"**User question (restated):** {restated}\n\n"
        f"**Original message:** {goal}\n\n"
        f"**yfinance data (JSON):**\n```json\n{bundle}\n```"
    )


def _decision_block(body: str) -> str:
    return "DECISIONS (append-only; newer lines win):\n\n" + body


class FinancePromptFitTests(unittest.TestCase):
    def test_a_4096_local_plan_clips_the_decision_log_beside_the_fitting_bundle(self):
        from agents.finance_agent import _PROMPT_BUNDLE_CHARS, fit_finance_messages
        from memory.tokens import estimate_tokens

        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        self.assertEqual(_PROMPT_BUNDLE_CHARS, 8000)
        goal = "GOAL_NEEDLE_FINANCE"
        bundle = ("B" * (8000 - len("BUNDLE_TAIL_MARKER"))) + "BUNDLE_TAIL_MARKER"
        user = _finance_analysis_user(goal, bundle)
        stable = _composed_analysis_system()
        log_body = ("D" * (4000 - len("LOG_TAIL_MARKER"))) + "LOG_TAIL_MARKER"
        self.assertEqual(len(log_body), 4000)
        self.assertEqual(len(bundle), 8000)
        system = stable + "\n\n" + _decision_block(log_body)
        self.assertIn("LOG_TAIL_MARKER", system)
        self.assertIn("BUNDLE_TAIL_MARKER", user)
        self.assertLessEqual(estimate_tokens(stable) + estimate_tokens(user) + 1024, 4096)
        self.assertGreater(estimate_tokens(system) + estimate_tokens(user) + 1024, 4096)

        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            empty_system, empty_user = fit_finance_messages(
                stable,
                user,
                provider="local",
                inference_plan=cpu,
            )
            fitted_system, fitted_user = fit_finance_messages(
                system,
                user,
                provider="local",
                inference_plan=cpu,
            )
            cloud_system, cloud_user = fit_finance_messages(
                system,
                user,
                provider="openai",
                inference_plan=cpu,
            )
            unreliable_system, unreliable_user = fit_finance_messages(
                system,
                user,
                provider="local",
                inference_plan={"reliable": False, "context_tokens": 2048},
            )

        self.assertIs(empty_user, user)
        self.assertIs(empty_system, stable)
        self.assertLessEqual(
            estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + 1024,
            4096,
        )
        self.assertIs(fitted_user, user)
        self.assertIn("GOAL_NEEDLE_FINANCE", fitted_user)
        self.assertLess(fitted_user.index("GOAL_NEEDLE_FINANCE"), 200)
        self.assertTrue(fitted_system.startswith(stable))
        self.assertIn("*This is not financial advice.*", fitted_system)
        self.assertIn("DECISIONS (append-only; newer lines win):", fitted_system)
        self.assertNotIn("LOG_TAIL_MARKER", fitted_system)
        self.assertIn("BUNDLE_TAIL_MARKER", fitted_user)
        self.assertTrue(fitted_system.endswith("[truncated]"))
        self.assertIs(cloud_system, system)
        self.assertIs(cloud_user, user)
        self.assertIs(unreliable_system, system)
        self.assertIs(unreliable_user, user)

    def test_a_user_that_does_not_fit_keeps_the_goal_at_the_front(self):
        from agents.finance_agent import fit_finance_messages
        from memory.tokens import estimate_tokens

        narrow = {"reliable": True, "context_tokens": 2048}
        system = _composed_analysis_system()
        bundle = ("B" * (8000 - len("BUNDLE_TAIL_MARKER"))) + "BUNDLE_TAIL_MARKER"
        user = _finance_analysis_user("GOAL_NEEDLE_FINANCE", bundle)
        self.assertGreater(estimate_tokens(system) + estimate_tokens(user) + 512, 2048)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            fitted_system, fitted_user = fit_finance_messages(
                system,
                user,
                provider="local",
                inference_plan=narrow,
            )
        self.assertIs(fitted_system, system)
        self.assertLess(fitted_user.index("GOAL_NEEDLE_FINANCE"), 200)
        self.assertLess(fitted_user.index("GOAL_NEEDLE_FINANCE"), fitted_user.index("[truncated]"))
        self.assertNotIn("BUNDLE_TAIL_MARKER", fitted_user)
        self.assertTrue(fitted_user.endswith("[truncated]"))
        self.assertLessEqual(estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + 512, 2048)

    def test_stable_instructions_stay_when_the_system_has_no_decision_log(self):
        from agents.finance_agent import fit_finance_messages
        from memory.tokens import estimate_tokens

        _small, cpu, _high = _plans()
        system = "Keep the stable finance rule. " * 400
        user = "GOAL_NEEDLE_FINANCE"
        self.assertNotIn("DECISIONS", system)
        self.assertGreater(estimate_tokens(system) + 1024, 4096)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            fitted_system, fitted_user = fit_finance_messages(
                system,
                user,
                provider="local",
                inference_plan=cpu,
            )
        self.assertIs(fitted_system, system)
        self.assertIs(fitted_user, user)
        self.assertNotIn("[truncated]", fitted_system)

    def test_finance_fit_without_a_plan_does_not_probe(self):
        from agents.finance_agent import fit_finance_messages

        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        with (
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted_system, fitted_user = fit_finance_messages(
                "system",
                "User request:\nGOAL_NEEDLE_FINANCE\n\nOutput ONLY the JSON planner object.",
                provider="npu",
            )
        self.assertEqual(probes, [False])
        self.assertIn("GOAL_NEEDLE_FINANCE", fitted_user)
        self.assertNotIn("[truncated]", fitted_user)
        self.assertEqual(fitted_system, "system")

    def test_the_finance_agent_clips_only_the_local_model_copy(self):
        from agents.finance_agent import fit_finance_messages, run_finance_agent
        from canonical_json import canonical_json
        from memory.tokens import estimate_tokens

        _small, cpu, _high = _plans()
        goal = "GOAL_NEEDLE_FINANCE"
        restated = "Compare YTD price performance of NVDA vs AMD."
        log_body = ("D" * (4000 - len("LOG_TAIL_MARKER"))) + "LOG_TAIL_MARKER"
        stable = _composed_analysis_system()
        big_system = stable + "\n\n" + _decision_block(log_body)
        prompt_bundle = ("B" * (8000 - len("BUNDLE_TAIL_MARKER"))) + "BUNDLE_TAIL_MARKER"
        raw_bundle = {"tickers": [{"symbol": "NVDA", "blob": "TOOL_BODY_MARKER" + ("Z" * 20000)}]}
        raw_json = canonical_json(raw_bundle)
        self.assertGreater(len(raw_json), 12000)
        self.assertGreater(estimate_tokens(big_system) + estimate_tokens(_finance_analysis_user(goal, prompt_bundle)) + 1024, 4096)

        def fake_system(name, fallback):
            if name == "finance_analysis":
                return big_system
            return "Finance planner. Output JSON."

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
                seen.append(kwargs)
                if len(seen) == 1:
                    content = (
                        '{"tickers":["NVDA"],"history_period":"ytd","history_interval":"1d",'
                        '"include_financials":false,"restated_question":"' + restated + '"}'
                    )
                else:
                    content = "NVDA is listed."
                message = type("M", (), {"content": content})()
                choice = type("C", (), {"message": message})()
                return type("R", (), {"choices": [choice]})()

        def drive(provider: str, budget_side_effect):
            seen.clear()
            with (
                patch("agents.finance_agent.get_llm_client", return_value=Mod()),
                patch("agents.finance_agent.fetch_finance_bundle", return_value=raw_bundle),
                patch("agents.finance_agent._finance_system", side_effect=fake_system),
                patch("agents.finance_agent._bundle_for_prompt", return_value=prompt_bundle),
                patch("agents.hardware.inference_budget", side_effect=budget_side_effect),
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            ):
                reply, tool = run_finance_agent(goal, api_key="k", provider=provider)
            return reply, tool

        seen: list[dict] = []
        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return cpu

        reply, tool = drive("local", budget)
        user = _finance_analysis_user(goal, prompt_bundle)
        self.assertTrue(reply.startswith("**Finance analysis**"))
        self.assertTrue(probes)
        self.assertTrue(all(flag is False for flag in probes))
        self.assertEqual(seen[0]["messages"][1]["content"], f"User request:\n{goal}\n\nOutput ONLY the JSON planner object.")
        self.assertEqual(seen[0]["max_tokens"], 800)
        fitted_system, fitted_user = fit_finance_messages(
            big_system,
            user,
            provider="local",
            inference_plan=cpu,
        )
        self.assertEqual(seen[1]["messages"][0]["content"], fitted_system)
        self.assertEqual(seen[1]["messages"][1]["content"], fitted_user)
        self.assertIs(fitted_user, user)
        self.assertIn("GOAL_NEEDLE_FINANCE", seen[1]["messages"][1]["content"])
        self.assertIn("BUNDLE_TAIL_MARKER", seen[1]["messages"][1]["content"])
        self.assertNotIn("LOG_TAIL_MARKER", seen[1]["messages"][0]["content"])
        self.assertTrue(seen[1]["messages"][0]["content"].endswith("[truncated]"))
        self.assertLessEqual(
            estimate_tokens(seen[1]["messages"][0]["content"])
            + estimate_tokens(seen[1]["messages"][1]["content"])
            + 1024,
            4096,
        )
        self.assertEqual(seen[1]["max_tokens"], 1024)
        self.assertEqual(tool["result"], raw_json[:12000])
        self.assertIn("TOOL_BODY_MARKER", tool["result"])
        self.assertNotIn("[truncated]", tool["result"])

        seen.clear()
        openai_reply, openai_tool = drive("openai", AssertionError("probe"))
        self.assertEqual(openai_reply, reply)
        self.assertIn("LOG_TAIL_MARKER", seen[1]["messages"][0]["content"])
        self.assertEqual(seen[1]["messages"][1]["content"], user)
        self.assertIn("BUNDLE_TAIL_MARKER", seen[1]["messages"][1]["content"])
        self.assertEqual(seen[1]["max_tokens"], 6000)
        self.assertEqual(openai_tool["result"], raw_json[:12000])


def _peer_profile() -> dict:
    head = "PEER_SKILL_HEAD "
    skills = []
    for name in ("alpha", "beta", "gamma"):
        body = "B" * 5000
        if name == "alpha":
            body = head + ("B" * (5000 - len(head)))
        skills.append({"name": name, "description": f"{name} work", "body": body})
    return {
        "id": "peer",
        "name": "Ada",
        "title": "Helper",
        "description": "Does the job.",
        "approval_boundary": "Do not send mail.",
        "tools": ["coding"],
        "memory": "Remember the open item.",
        "skills": skills,
        "knowledge": [{"name": f"note{i}.txt", "indexed": True} for i in range(4)],
        "scope_ready": True,
        "scope": {"boundary": "Do not send mail."},
    }


def _peer_knowledge(_agent_id: str, name: str) -> str:
    if name == "note3.txt":
        marker = "KNOW_TAIL"
        return ("K" * (4000 - len(marker))) + marker
    return "K" * 4000


def _peer_system(task: str) -> str:
    from custom_agents.context import build_agent_system_prompt

    system = build_agent_system_prompt(_peer_profile(), task) or ""
    return system + "\n\nYou were asked by Bob. Do the task. Report the result. Do not ask a third agent."


class PeerPromptFitTests(unittest.TestCase):
    def test_a_4096_local_plan_clips_the_peer_skill_and_knowledge(self):
        from custom_agents.dialogue import fit_peer_prompt

        _small, cpu, _high = _plans()
        task = "GOAL_NEEDLE_PEER alpha beta gamma"
        user = f"From Bob: {task}"
        with patch("custom_agents.context.read_knowledge_text", side_effect=_peer_knowledge):
            system = _peer_system(task)
        self.assertIn("PEER_SKILL_HEAD", system)
        self.assertIn("KNOW_TAIL", system)
        self.assertGreater(estimate_tokens(system) + estimate_tokens(user) + 1024, 4096)
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted_system, fitted_user = fit_peer_prompt(
                system, user, provider="local", inference_plan=cpu
            )
            cloud_system, cloud_user = fit_peer_prompt(
                system, user, provider="openai", inference_plan=cpu
            )
            unreliable_system, unreliable_user = fit_peer_prompt(
                system,
                user,
                provider="local",
                inference_plan={"reliable": False, "context_tokens": 2048},
            )
        self.assertIs(cloud_system, system)
        self.assertIs(cloud_user, user)
        self.assertIs(unreliable_system, system)
        self.assertIs(unreliable_user, user)
        self.assertIs(fitted_user, user)
        self.assertTrue(fitted_system.startswith("You are Ada."))
        self.assertIn("PEER_SKILL_HEAD", fitted_system)
        self.assertNotIn("KNOW_TAIL", fitted_system)
        self.assertTrue(fitted_system.endswith("[truncated]"))
        self.assertIn("GOAL_NEEDLE_PEER", fitted_user)
        self.assertLessEqual(estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + 1024, 4096)

    def test_a_user_that_does_not_fit_keeps_the_peer_task_at_the_front(self):
        from custom_agents.dialogue import fit_peer_prompt

        system = "You are Ada."
        user = "GOAL_NEEDLE_PEER " + ("U" * 20000) + "USER_TAIL"
        plan = {"reliable": True, "context_tokens": 2048, "device": "cpu"}
        self.assertGreater(estimate_tokens(system) + estimate_tokens(user) + 512, 2048)
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted_system, fitted_user = fit_peer_prompt(
                system, user, provider="local", inference_plan=plan
            )
        self.assertIs(fitted_system, system)
        self.assertTrue(fitted_user.startswith("GOAL_NEEDLE_PEER"))
        self.assertNotIn("USER_TAIL", fitted_user)
        self.assertTrue(fitted_user.endswith("[truncated]"))
        self.assertLessEqual(estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + 512, 2048)

    def test_peer_fit_without_a_plan_does_not_probe(self):
        from custom_agents.dialogue import fit_peer_prompt

        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        with (
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted_system, fitted_user = fit_peer_prompt(
                "You are Ada.",
                "From Bob: GOAL_NEEDLE_PEER",
                provider="npu",
            )
        self.assertEqual(probes, [False])
        self.assertEqual(fitted_system, "You are Ada.")
        self.assertIn("GOAL_NEEDLE_PEER", fitted_user)
        self.assertNotIn("[truncated]", fitted_user)

    def test_delegate_clips_only_the_local_peer_copy(self):
        from types import SimpleNamespace

        from custom_agents.dialogue import delegate_turn, fit_peer_prompt

        _small, cpu, _high = _plans()
        task = "GOAL_NEEDLE_PEER alpha beta gamma"
        # Caller has no specialist tools → F23 prompt-only header (honest).
        caller = {"id": "me", "name": "Bob", "scope_ready": True}
        peer = _peer_profile()
        seen: list[dict] = []
        probes: list[bool] = []

        def chat(_key, message, attachment_paths=None, history=None, system_content=None):
            seen.append({"system": system_content, "user": message})
            return "reported"

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return cpu

        def drive(provider: str):
            seen.clear()
            probes.clear()
            with (
                patch("custom_agents.store.list_agents", return_value=[peer]),
                patch("custom_agents.context.read_knowledge_text", side_effect=_peer_knowledge),
                patch("agents.models.get_llm_client", return_value=SimpleNamespace(chat=chat)),
                patch("agents.hardware.inference_budget", side_effect=budget),
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
                patch("agents.run_control.current_run_id", return_value=None),
            ):
                reply = delegate_turn(caller, f"ask Ada to {task}", api_key="k", provider=provider)
            return reply

        local_reply = drive("local")
        self.assertIn("Ada replies (prompt-only", local_reply)
        self.assertIn("reported", local_reply)
        self.assertTrue(probes)
        self.assertTrue(all(item is False for item in probes))
        incoming = f"From Bob: {task}"
        with patch("custom_agents.context.read_knowledge_text", side_effect=_peer_knowledge):
            system = _peer_system(task)
        # The delegation context adds the brief. Compare against the fitter on the sent shape.
        self.assertEqual(seen[0]["user"], incoming)
        self.assertIn("GOAL_NEEDLE_PEER", seen[0]["user"])
        self.assertIn("PEER_SKILL_HEAD", seen[0]["system"])
        self.assertNotIn("KNOW_TAIL", seen[0]["system"])
        self.assertTrue(seen[0]["system"].endswith("[truncated]"))
        self.assertLessEqual(
            estimate_tokens(seen[0]["system"]) + estimate_tokens(seen[0]["user"]) + 1024,
            4096,
        )
        fitted_system, fitted_user = fit_peer_prompt(system, incoming, provider="local", inference_plan=cpu)
        self.assertTrue(fitted_system.endswith("[truncated]"))
        self.assertIs(fitted_user, incoming)
        self.assertLessEqual(estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + 1024, 4096)

        drive("openai")
        self.assertEqual(seen[0]["user"], incoming)
        self.assertIn("KNOW_TAIL", seen[0]["system"])
        self.assertNotIn("[truncated]", seen[0]["system"])


class CodingPromptFitTests(unittest.TestCase):
    def test_a_4096_local_plan_clips_the_repo_snapshot(self):
        from agents.coding_agent import fit_coding_messages
        from memory.tokens import estimate_tokens

        _small, cpu, _high = _plans()
        system = "You are the workspace file writer. Keep this rule."
        user = (
            "## User task (do this in the repo)\nGOAL_NEEDLE_CODE\n\n"
            "## Repository snapshot\n"
            + ("line\n" * 8000)
            + "SNAPSHOT_TAIL"
        )
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        self.assertGreater(estimate_tokens(system) + estimate_tokens(user) + 1024, 4096)
        with patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")):
            fitted = fit_coding_messages(messages, provider="local", inference_plan=cpu)
        body = str(fitted[1]["content"])
        self.assertLessEqual(
            estimate_tokens(str(fitted[0]["content"])) + estimate_tokens(body) + 1024,
            4096,
        )
        self.assertIn("GOAL_NEEDLE_CODE", body)
        self.assertNotIn("SNAPSHOT_TAIL", body)
        self.assertTrue(body.endswith("[truncated]"))
        same = fit_coding_messages(messages, provider="openai", inference_plan=cpu)
        self.assertIs(same, messages)
        unchanged = fit_coding_messages(
            messages,
            provider="local",
            inference_plan={"reliable": False, "context_tokens": 2048},
        )
        self.assertIs(unchanged, messages)


def _chat_brief() -> str:
    from memory.task_brief import build_task_brief

    return build_task_brief({"original_request": ["GOAL_NEEDLE_CHAT"]}, max_chars=2000)


def _joined_chat(
    system: str,
    handoff: str = "",
    workspace: str = "",
    harness: str = "",
    shell_note: str = "",
) -> str:
    text = (system or "").strip()
    handoff_text = (handoff or "").strip()
    if handoff_text:
        text = f"{handoff_text}\n\n{text}".strip() if text else handoff_text
    if (workspace or "").strip():
        text = (text + workspace).strip() if text else workspace.strip()
    opened = (harness or "").strip()
    if opened:
        text = (text + "\n\n" + opened).strip() if text else opened
    command = (shell_note or "").strip()
    if command:
        text = (text + "\n\n" + command).strip() if text else command
    return text


def _harness_filling_tokens(system: str, tokens: int) -> str:
    """Harness whose join with ``system`` estimates to exactly ``tokens``."""
    head = "HARNESS_HEAD\n"
    tail = "HARNESS_TAIL"
    lo = 0
    hi = max(tokens * 4, 1)
    best = 0
    while lo <= hi:
        mid = (lo + hi) // 2
        got = estimate_tokens(_joined_chat(system, harness=head + ("H" * mid) + tail))
        if got <= tokens:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    harness = head + ("H" * best) + tail
    while estimate_tokens(_joined_chat(system, harness=harness)) < tokens:
        best += 1
        nxt = head + ("H" * best) + tail
        if estimate_tokens(_joined_chat(system, harness=nxt)) > tokens:
            break
        harness = nxt
    return harness


class ChatAppendFitTests(unittest.TestCase):
    def test_a_4096_local_plan_clips_the_chat_harness(self):
        from memory.prompt_assembly import fit_chat_appends

        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        self.assertTrue(cpu["reliable"])
        brief = _chat_brief()
        system = "You are Prometheus.\n\n" + brief
        harness = "HARNESS_HEAD\n" + ("H" * 12000) + "HARNESS_TAIL"
        self.assertIn("GOAL_NEEDLE_CHAT", brief)
        self.assertNotIn("[truncated]", brief)
        self.assertGreater(len(harness), 12000)
        self.assertGreater(estimate_tokens(system) + estimate_tokens(harness) + 1024, 4096)
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_chat_appends(system, harness=harness, provider="local", inference_plan=cpu)
            npu = fit_chat_appends(system, harness=harness, provider="npu", inference_plan=cpu)
            same_case = fit_chat_appends(system, harness=harness, provider="Local", inference_plan=cpu)
            cloud = fit_chat_appends(system, harness=harness, provider="openai", inference_plan=cpu)
            unreliable = fit_chat_appends(
                system,
                harness=harness,
                provider="local",
                inference_plan={"reliable": False, "context_tokens": 2048},
            )
            not_a_plan = fit_chat_appends(system, harness=harness, provider="local", inference_plan="nope")
            tiny = fit_chat_appends(
                system,
                harness=harness,
                provider="npu",
                inference_plan={"reliable": True, "context_tokens": 256},
            )
        expected = _joined_chat(system, harness=harness)
        self.assertEqual(cloud, expected)
        self.assertIn("HARNESS_TAIL", cloud)
        self.assertNotIn("[truncated]", cloud)
        self.assertEqual(unreliable, expected)
        self.assertEqual(not_a_plan, expected)
        self.assertEqual(tiny, expected)
        self.assertEqual(npu, fitted)
        self.assertEqual(same_case, fitted)
        self.assertNotEqual(fitted, expected)
        self.assertIn(brief, fitted)
        self.assertIn("GOAL_NEEDLE_CHAT", fitted)
        self.assertIn("HARNESS_HEAD", fitted)
        self.assertNotIn("HARNESS_TAIL", fitted)
        self.assertTrue(fitted.endswith("[truncated]"))
        self.assertLess(fitted.index(brief), fitted.index("HARNESS_HEAD"))
        self.assertLessEqual(estimate_tokens(fitted) + (4096 // 4), 4096)

    def test_workspace_is_clipped_before_the_harness_and_the_handoff(self):
        from memory.prompt_assembly import fit_chat_appends

        _small, cpu, _high = _plans()
        brief = _chat_brief()
        system = "You are Prometheus.\n\n" + brief
        handoff = "HANDOFF_KEEP"
        workspace = (
            "\n\n## Project workspace (linked folder)\nWORKSPACE_HEAD\n" + ("W" * 20000) + "WORKSPACE_TAIL"
        )
        harness = "HARNESS_HEAD tiny HARNESS_TAIL"
        self.assertGreater(
            estimate_tokens(_joined_chat(system, handoff, workspace, harness)) + 1024,
            4096,
        )
        self.assertLessEqual(
            estimate_tokens(_joined_chat(system, handoff, "", harness)) + 1024,
            4096,
        )
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_chat_appends(
                system,
                handoff=handoff,
                workspace_index=workspace,
                harness=harness,
                provider="local",
                inference_plan=cpu,
            )
        self.assertIn(brief, fitted)
        self.assertIn("GOAL_NEEDLE_CHAT", fitted)
        self.assertIn("HANDOFF_KEEP", fitted)
        self.assertIn("WORKSPACE_HEAD", fitted)
        self.assertNotIn("WORKSPACE_TAIL", fitted)
        self.assertIn("HARNESS_TAIL", fitted)
        self.assertLess(fitted.index("[truncated]"), fitted.index("HARNESS_HEAD"))
        self.assertLessEqual(estimate_tokens(fitted) + 1024, 4096)

    def test_a_handoff_is_clipped_only_after_the_index_and_harness_are_gone(self):
        from memory.prompt_assembly import fit_chat_appends

        _small, cpu, _high = _plans()
        brief = _chat_brief()
        system = "You are Prometheus.\n\n" + brief + "\nBRIEF_END"
        handoff = "HANDOFF_HEAD\n" + ("H" * 20000) + "HANDOFF_TAIL"
        workspace = "WORKSPACE_HEAD\n" + ("W" * 4000) + "WORKSPACE_TAIL"
        harness = "HARNESS_HEAD\n" + ("Z" * 4000) + "HARNESS_TAIL"
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_chat_appends(
                system,
                handoff=handoff,
                workspace_index=workspace,
                harness=harness,
                provider="local",
                inference_plan=cpu,
            )
        self.assertIn("HANDOFF_HEAD", fitted)
        self.assertNotIn("HANDOFF_TAIL", fitted)
        self.assertNotIn("WORKSPACE_HEAD", fitted)
        self.assertNotIn("HARNESS_HEAD", fitted)
        self.assertIn(brief, fitted)
        self.assertIn("BRIEF_END", fitted)
        self.assertIn("GOAL_NEEDLE_CHAT", fitted)
        self.assertLess(fitted.index("[truncated]"), fitted.index("GOAL_NEEDLE_CHAT"))
        self.assertLessEqual(estimate_tokens(fitted) + 1024, 4096)

    def test_a_system_past_the_room_keeps_the_task_brief(self):
        from memory.prompt_assembly import fit_chat_appends

        system = "GOAL_NEEDLE_CHAT\n" + ("B" * 20000) + "\nBRIEF_END"
        harness = ("H" * 4000) + "HARNESS_TAIL"
        plan = {"reliable": True, "context_tokens": 4096, "device": "cpu"}
        self.assertGreater(estimate_tokens(system) + 1024, 4096)
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_chat_appends(system, harness=harness, provider="local", inference_plan=plan)
        self.assertEqual(fitted, system)
        self.assertIn("GOAL_NEEDLE_CHAT", fitted)
        self.assertIn("BRIEF_END", fitted)
        self.assertNotIn("HARNESS_TAIL", fitted)
        self.assertGreater(estimate_tokens(fitted) + 1024, 4096)

    def test_chat_append_fit_without_a_plan_does_not_probe(self):
        from memory.prompt_assembly import fit_chat_appends

        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        with (
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_chat_appends(
                "You are Prometheus.\n\nGOAL_NEEDLE_CHAT",
                harness="short harness",
                provider="npu",
            )
        self.assertEqual(probes, [False])
        self.assertIn("GOAL_NEEDLE_CHAT", fitted)
        self.assertIn("short harness", fitted)
        self.assertNotIn("[truncated]", fitted)

    def test_router_chat_clips_the_appended_harness(self):
        import asyncio
        from types import SimpleNamespace

        from agents.router import _chat_node
        from memory.prompt_assembly import fit_chat_appends

        _small, cpu, _high = _plans()
        brief = _chat_brief()
        system = "You are Prometheus.\n\n" + brief
        harness = "HARNESS_HEAD\n" + ("H" * 12000) + "HARNESS_TAIL"
        seen: dict[str, str] = {}
        probes: list[bool] = []

        def chat(_key, _message, paths=None, history=None, system_content=None):
            seen["system"] = system_content or ""
            return "ok"

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return cpu

        pack = SimpleNamespace(system=system, user_message="hello", history=None, stats={})

        async def run(provider: str):
            seen.clear()
            probes.clear()
            return await _chat_node(
                {
                    "message": "hello",
                    "api_key": "k",
                    "provider": provider,
                    "chat_id": "",
                }
            )

        with (
            patch("agents.models.get_llm_client", return_value=SimpleNamespace(chat=chat)),
            patch("agents.host_queries.run_host_query", return_value=None),
            patch("agents.router.run_tools_for_turn", return_value=("", None)),
            patch("memory.get_memory_store", return_value=[]),
            patch("memory.prompt_assembly.assemble_turn_context", return_value=pack),
            patch("tools.web_search.resolve_web_search_query", return_value=""),
            patch("tools.project_rules.load_project_rules", return_value=""),
            patch("tools.coding_harness.harness_context", return_value=harness),
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            local = asyncio.run(run("local"))
            local_system = seen["system"]
            local_probes = list(probes)
            openai = asyncio.run(run("openai"))
            openai_system = seen["system"]
            openai_probes = list(probes)

        self.assertEqual(local.get("reply"), "ok")
        self.assertEqual(openai.get("reply"), "ok")
        self.assertTrue(local_probes)
        self.assertTrue(all(flag is False for flag in local_probes))
        self.assertEqual(openai_probes, [])
        self.assertEqual(
            local_system,
            fit_chat_appends(system, harness=harness, provider="local", inference_plan=cpu),
        )
        self.assertIn(brief, local_system)
        self.assertNotIn("HARNESS_TAIL", local_system)
        self.assertTrue(local_system.endswith("[truncated]"))
        self.assertLessEqual(estimate_tokens(local_system) + 1024, 4096)
        self.assertEqual(openai_system, _joined_chat(system, harness=harness))
        self.assertIn("HARNESS_TAIL", openai_system)
        self.assertNotIn("[truncated]", openai_system)

    def test_a_4096_local_plan_leaves_history_and_the_user_turn(self):
        from memory.prompt_assembly import fit_chat_appends

        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        budgets = context_budgets_for("local", cpu)
        history_tokens = int(budgets["history_tokens"])
        self.assertEqual(int(budgets["user_turn_tokens"]), 256)
        headroom = 4096 // 4
        brief = _chat_brief()
        system = "You are Prometheus.\n\n" + brief
        harness = _harness_filling_tokens(system, 3072)
        full = _joined_chat(system, harness=harness)
        self.assertEqual(estimate_tokens(full), 3072)
        self.assertIn("GOAL_NEEDLE_CHAT", brief)
        self.assertIn("HARNESS_TAIL", full)
        self.assertNotIn("[truncated]", brief)
        self.assertGreater(estimate_tokens(full) + history_tokens + 256 + headroom, 4096)
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_chat_appends(system, harness=harness, provider="local", inference_plan=cpu)
            same_note = fit_chat_appends(
                system,
                harness=harness,
                shell_note="",
                provider="local",
                inference_plan=cpu,
            )
            blank_note = fit_chat_appends(
                system,
                harness=harness,
                shell_note="  \n",
                provider="local",
                inference_plan=cpu,
            )
            cloud = fit_chat_appends(system, harness=harness, provider="openai", inference_plan=cpu)
            unreliable = fit_chat_appends(
                system,
                harness=harness,
                provider="local",
                inference_plan={"reliable": False, "context_tokens": 2048},
            )
        self.assertEqual(same_note, fitted)
        self.assertEqual(blank_note, fitted)
        self.assertEqual(cloud, full)
        self.assertIn("HARNESS_TAIL", cloud)
        self.assertNotIn("[truncated]", cloud)
        self.assertEqual(unreliable, full)
        self.assertIn(brief, fitted)
        self.assertIn("GOAL_NEEDLE_CHAT", fitted)
        self.assertNotIn("HARNESS_TAIL", fitted)
        self.assertTrue(fitted.endswith("[truncated]"))
        self.assertLess(fitted.index("GOAL_NEEDLE_CHAT"), fitted.index("[truncated]"))
        self.assertLessEqual(estimate_tokens(fitted) + history_tokens + 256 + headroom, 4096)

    def test_a_shell_off_note_is_counted_inside_the_chat_fit(self):
        from agents.supervisor import shell_off_note
        from memory.prompt_assembly import fit_chat_appends

        _small, cpu, _high = _plans()
        budgets = context_budgets_for("local", cpu)
        history_tokens = int(budgets["history_tokens"])
        headroom = 4096 // 4
        brief = _chat_brief()
        system = "You are Prometheus.\n\n" + brief
        harness = _harness_filling_tokens(system, 3072)
        with patch("agents.supervisor.is_shell_enabled", return_value=False):
            note = shell_off_note("run the shell command")
        self.assertTrue(note)
        self.assertNotIn("[truncated]", note)
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            noted = fit_chat_appends(
                system,
                harness=harness,
                shell_note=note,
                provider="local",
                inference_plan=cpu,
            )
            cloud = fit_chat_appends(
                system,
                harness=harness,
                shell_note=note,
                provider="openai",
                inference_plan=cpu,
            )
        self.assertIn("GOAL_NEEDLE_CHAT", noted)
        self.assertNotIn("HARNESS_TAIL", noted)
        if note in noted:
            self.assertLess(noted.index("[truncated]"), noted.index(note))
        else:
            self.assertNotIn("Host commands are OFF", noted)
        self.assertLessEqual(estimate_tokens(noted) + history_tokens + 256 + headroom, 4096)
        self.assertEqual(cloud, _joined_chat(system, harness=harness, shell_note=note))
        self.assertIn("HARNESS_TAIL", cloud)
        self.assertIn(note, cloud)
        self.assertNotIn("[truncated]", cloud)

    def test_chat_append_room_reads_the_budget_fields(self):
        from memory.prompt_assembly import fit_chat_appends

        plan = {"reliable": True, "context_tokens": 4096, "device": "cpu"}
        system = "You are Prometheus.\n\nGOAL_NEEDLE_CHAT"
        harness = "HARNESS_HEAD\n" + ("H" * 12000) + "HARNESS_TAIL"
        calls: list[dict] = []

        def budgets(provider="", inference_plan=None):
            calls.append({"provider": provider, "plan": inference_plan})
            return {"history_tokens": 400, "user_turn_tokens": 300}

        def budgets_without_user_turn(provider="", inference_plan=None):
            calls.append({"provider": provider, "plan": inference_plan, "user_turn": False})
            return {"history_tokens": 400}

        with (
            patch("memory.prompt_assembly.context_budgets_for", side_effect=budgets),
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_chat_appends(system, harness=harness, provider="local", inference_plan=plan)
        self.assertEqual(calls, [{"provider": "local", "plan": plan}])
        self.assertIn("GOAL_NEEDLE_CHAT", fitted)
        self.assertNotIn("HARNESS_TAIL", fitted)
        self.assertTrue(fitted.endswith("[truncated]"))
        self.assertLessEqual(estimate_tokens(fitted) + 400 + 300 + (4096 // 4), 4096)
        calls.clear()
        with (
            patch("memory.prompt_assembly.context_budgets_for", side_effect=budgets_without_user_turn),
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fallback = fit_chat_appends(system, harness=harness, provider="local", inference_plan=plan)
        self.assertEqual(calls, [{"provider": "local", "plan": plan, "user_turn": False}])
        self.assertLessEqual(estimate_tokens(fallback) + 400 + 256 + (4096 // 4), 4096)
        self.assertIn("GOAL_NEEDLE_CHAT", fallback)
        self.assertNotIn("HARNESS_TAIL", fallback)


def _file_over_the_cloud_cap() -> str:
    return (
        "FILE_HEAD_NEEDLE\n"
        + ("Q" * 70_000)
        + "FILE_TAIL_NEEDLE"
        + ("Z" * 20_000)
        + "Z_TAIL_NEEDLE"
    )


class AttachmentExtractFitTests(unittest.TestCase):
    def test_a_4096_local_plan_clips_the_chat_file_extract(self):
        import tempfile
        from pathlib import Path

        from agents.models.chat_messages import build_chat_messages
        from agents.models.local_client import chat as local_chat
        from agents.models.local_client import chat_stream as local_stream

        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        self.assertTrue(cpu["reliable"])
        system = "You are Prometheus.\n\nSYS_NEEDLE"
        instruction = "GOAL_NEEDLE_READ summarize the notes"
        history = [{"role": "assistant", "content": "H" * 600}]
        body = _file_over_the_cloud_cap()
        self.assertGreater(len(body), 80_000)
        self.assertGreater(estimate_tokens(body) + estimate_tokens(system) + (4096 // 4), 4096)

        def _messages(provider: str, plan, *, text: str = instruction, paths=None, hist=None, sys_text=None):
            return build_chat_messages(
                text,
                paths,
                hist if hist is not None else history,
                sys_text if sys_text is not None else system,
                provider=provider,
                inference_plan=plan,
            )

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notes.txt"
            path.write_text(body, encoding="utf-8")
            paths = [str(path)]
            with (
                patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            ):
                local = _messages("local", cpu, paths=paths)
                npu = _messages("npu", cpu, paths=paths)
                same_case = _messages("Local", cpu, paths=paths)
                cloud = _messages("openai", cpu, paths=paths)
                unreliable = _messages(
                    "local",
                    {"reliable": False, "context_tokens": 2048},
                    paths=paths,
                )
                not_a_plan = _messages("npu", "nope", paths=paths)
                tiny = _messages(
                    "local",
                    {"reliable": True, "context_tokens": 256},
                    paths=paths,
                )
                long_instruction = "GOAL_NEEDLE_READ " + ("I" * 8000) + " INSTR_END"
                long_local = _messages("local", cpu, text=long_instruction, paths=paths)
                bare = _messages("local", cpu, text="", paths=paths, hist=[])
                huge_system = "S" * 20_000
                kept_instruction = _messages(
                    "local",
                    cpu,
                    paths=paths,
                    hist=[],
                    sys_text=huge_system,
                )
                short_path = Path(tmp) / "short.txt"
                short_path.write_text("SHORT_BODY", encoding="utf-8")
                short_local = _messages("local", cpu, paths=[str(short_path)], hist=[])
                short_cloud = _messages("openai", cpu, paths=[str(short_path)], hist=[])
                seen: list[list[dict]] = []

                def fake_generate(messages, max_tokens=1024, stream=False):
                    seen.append(messages)
                    return iter(["ok"])

                with patch("agents.models.local_client.generate_chat", side_effect=fake_generate):
                    reply = local_chat(
                        "k",
                        instruction,
                        paths,
                        history,
                        system,
                        inference_plan=cpu,
                    )
                    streamed = list(
                        local_stream(
                            "k",
                            instruction,
                            paths,
                            history,
                            system,
                            inference_plan=cpu,
                        )
                    )
                from tools.folder_grants import add_grant

                root = Path(tmp)
                with (
                    patch("config.get_folder_grants", return_value=[]),
                    patch("config.set_folder_grants", lambda _g: None),
                    patch("config.get_workspace_root", return_value=str(root / "project")),
                ):
                    (root / "project").mkdir()
                    add_grant(str(root), "read")
                    pasted_instruction = f"Read GOAL_NEEDLE_READ {path}"
                    with patch(
                        "config.get_folder_grants",
                        return_value=[{"path": str(root), "mode": "read"}],
                    ):
                        pasted = _messages(
                            "local",
                            cpu,
                            text=pasted_instruction,
                            paths=None,
                            hist=[],
                        )
                        pasted_cloud = _messages(
                            "openai",
                            cpu,
                            text=pasted_instruction,
                            paths=None,
                            hist=[],
                        )

        def _user(messages: list[dict]) -> str:
            return messages[-1]["content"]

        def _extract(user: str) -> str:
            mark = "\n\nAttachments:\n"
            self.assertIn(mark, user)
            return user.split(mark, 1)[1]

        local_user = _user(local)
        local_extract = _extract(local_user)
        cloud_user = _user(cloud)
        cloud_extract = _extract(cloud_user)
        self.assertEqual(npu, local)
        self.assertEqual(same_case, local)
        self.assertEqual(unreliable, cloud)
        self.assertEqual(not_a_plan, cloud)
        self.assertEqual(tiny, cloud)
        self.assertIn("FILE_TAIL_NEEDLE", cloud_extract)
        self.assertNotIn("Z_TAIL_NEEDLE", cloud_extract)
        self.assertGreater(len(cloud_extract), 80_000)
        self.assertLess(len(cloud_extract), 81_000)
        self.assertTrue(cloud_extract.endswith("[truncated]"))
        self.assertGreater(
            estimate_tokens(system) + estimate_tokens(cloud_extract) + (4096 // 4),
            4096,
        )
        self.assertTrue(local_user.startswith(instruction))
        self.assertIn("GOAL_NEEDLE_READ", local_user)
        self.assertLess(local_extract.index("[notes.txt]"), local_extract.index("FILE_HEAD_NEEDLE"))
        self.assertLess(local_extract.index("FILE_HEAD_NEEDLE"), local_extract.index("[truncated]"))
        self.assertNotIn("FILE_TAIL_NEEDLE", local_extract)
        self.assertNotIn("Z_TAIL_NEEDLE", local_extract)
        self.assertTrue(local_extract.endswith("[truncated]"))
        self.assertEqual(local_extract.count("[truncated]"), 1)
        self.assertEqual(local[0]["content"], system)
        self.assertLessEqual(
            estimate_tokens(system) + estimate_tokens(local_extract) + (4096 // 4),
            4096,
        )
        self.assertLessEqual(
            sum(estimate_tokens(item["content"]) for item in local) + (4096 // 4),
            4096,
        )
        long_user = _user(long_local)
        self.assertTrue(long_user.startswith(long_instruction))
        self.assertIn("INSTR_END", long_user)
        self.assertIn("FILE_HEAD_NEEDLE", long_user)
        self.assertNotIn("FILE_TAIL_NEEDLE", long_user)
        self.assertLessEqual(
            sum(estimate_tokens(item["content"]) for item in long_local) + (4096 // 4),
            4096,
        )
        bare_user = _user(bare)
        self.assertTrue(bare_user.startswith("Please summarize or answer based on the attached documents."))
        self.assertIn("[notes.txt]", bare_user)
        self.assertIn("FILE_HEAD_NEEDLE", bare_user)
        self.assertNotIn("FILE_TAIL_NEEDLE", bare_user)
        self.assertLessEqual(
            estimate_tokens(system) + estimate_tokens(bare_user) + (4096 // 4),
            4096,
        )
        self.assertEqual(_user(kept_instruction), instruction)
        self.assertNotIn("FILE_HEAD_NEEDLE", _user(kept_instruction))
        self.assertEqual(kept_instruction[0]["content"], huge_system)
        self.assertGreater(estimate_tokens(huge_system) + (4096 // 4), 4096)
        self.assertEqual(short_local, short_cloud)
        self.assertIn("SHORT_BODY", _user(short_local))
        self.assertNotIn("[truncated]", _user(short_local))
        self.assertEqual(reply, "ok")
        self.assertEqual(streamed, ["ok"])
        self.assertEqual(seen[0], local)
        self.assertEqual(seen[1], local)
        pasted_user = _user(pasted)
        self.assertTrue(pasted_user.startswith(pasted_instruction))
        self.assertIn(str(path), pasted_user)
        self.assertIn("FILE_HEAD_NEEDLE", pasted_user)
        self.assertNotIn("FILE_TAIL_NEEDLE", pasted_user)
        self.assertIn("FILE_TAIL_NEEDLE", _user(pasted_cloud))
        self.assertLessEqual(
            estimate_tokens(system) + estimate_tokens(pasted_user) + (4096 // 4),
            4096,
        )

    def test_attachment_fit_without_a_plan_does_not_probe(self):
        from tools.attachment_text import fit_attachment_extract

        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        extract = "E" * 20_000
        with (
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted = fit_attachment_extract(
                "GOAL_NEEDLE_READ",
                extract,
                system="You are Prometheus.",
                provider="npu",
            )
            cloud = fit_attachment_extract(
                "GOAL_NEEDLE_READ",
                extract,
                system="You are Prometheus.",
                provider="openai",
            )
        self.assertEqual(probes, [False])
        self.assertTrue(fitted.startswith("GOAL_NEEDLE_READ"))
        self.assertNotIn(extract, fitted)
        self.assertTrue(fitted.endswith("[truncated]"))
        self.assertLessEqual(
            estimate_tokens("You are Prometheus.")
            + estimate_tokens(fitted.split("\n\nAttachments:\n", 1)[1])
            + (4096 // 4),
            4096,
        )
        self.assertIn(extract, cloud)
        self.assertNotIn("[truncated]", cloud)


def _skill_files_at_the_loader_cap() -> list[dict]:
    """Forty playbooks, each description at the 160-character catalog slice."""
    skills = []
    for index in range(40):
        name = f"skill{index:02d}"
        if index == 0:
            description = "SKILL_HEAD " + ("D" * 149)
            body = "BODY_HEAD\n" + ("B" * 2300) + "\nBODY_TAIL"
        else:
            description = "D" * 160
            body = "short"
        skills.append(
            {
                "name": name,
                "description": description,
                "body": body,
                "tool": "",
            }
        )
    return skills


def _skill_brief(goal: str, **context) -> str:
    from agents.skill_subagent import brief_for_subagent

    skills = _skill_files_at_the_loader_cap()

    def discover(workspace_root=None, max_skills=40):
        return [dict(item) for item in skills]

    with patch("agents.skill_subagent.discover_skills", side_effect=discover):
        brief, _names = brief_for_subagent(goal, "skill00", **context)
    return brief


class SkillPromptFitTests(unittest.TestCase):
    def test_a_4096_local_plan_clips_the_skill_files(self):
        from agents.skill_subagent import _SKILL_SYSTEM, fit_skill_prompt

        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        self.assertTrue(cpu["reliable"])
        goal = "GOAL_NEEDLE_SKILL fix the lint"
        brief = _skill_brief(goal, task_brief="BRIEF_NEEDLE stay")
        self.assertTrue(brief.startswith(goal))
        self.assertIn("SKILL_HEAD", brief)
        self.assertIn("BODY_HEAD", brief)
        self.assertIn("BODY_TAIL", brief)
        self.assertIn("BRIEF_NEEDLE stay", brief)
        self.assertGreater(
            estimate_tokens(_SKILL_SYSTEM) + estimate_tokens(brief) + (4096 // 4),
            4096,
        )
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted_system, fitted_user = fit_skill_prompt(
                _SKILL_SYSTEM, brief, provider="local", inference_plan=cpu
            )
            npu_system, npu_user = fit_skill_prompt(
                _SKILL_SYSTEM, brief, provider="npu", inference_plan=cpu
            )
            case_system, case_user = fit_skill_prompt(
                _SKILL_SYSTEM, brief, provider="Local", inference_plan=cpu
            )
            cloud_system, cloud_user = fit_skill_prompt(
                _SKILL_SYSTEM, brief, provider="openai", inference_plan=cpu
            )
            unreliable_system, unreliable_user = fit_skill_prompt(
                _SKILL_SYSTEM,
                brief,
                provider="local",
                inference_plan={"reliable": False, "context_tokens": 2048},
            )
            not_a_plan_system, not_a_plan_user = fit_skill_prompt(
                _SKILL_SYSTEM, brief, provider="npu", inference_plan="nope"
            )
            tiny_system, tiny_user = fit_skill_prompt(
                _SKILL_SYSTEM,
                brief,
                provider="local",
                inference_plan={"reliable": True, "context_tokens": 256},
            )
        self.assertIs(fitted_system, _SKILL_SYSTEM)
        self.assertIs(npu_system, _SKILL_SYSTEM)
        self.assertIs(case_system, _SKILL_SYSTEM)
        self.assertEqual(npu_user, fitted_user)
        self.assertEqual(case_user, fitted_user)
        self.assertIs(cloud_system, _SKILL_SYSTEM)
        self.assertIs(cloud_user, brief)
        self.assertIs(unreliable_system, _SKILL_SYSTEM)
        self.assertIs(unreliable_user, brief)
        self.assertIs(not_a_plan_system, _SKILL_SYSTEM)
        self.assertIs(not_a_plan_user, brief)
        self.assertIs(tiny_system, _SKILL_SYSTEM)
        self.assertIs(tiny_user, brief)
        self.assertTrue(fitted_user.startswith(goal))
        self.assertIn("SKILL_HEAD", fitted_user)
        self.assertIn("BODY_HEAD", fitted_user)
        self.assertNotIn("BODY_TAIL", fitted_user)
        self.assertIn("BRIEF_NEEDLE stay", fitted_user)
        self.assertIn("\n[truncated]\n\nYou are a subagent.", fitted_user)
        self.assertLessEqual(
            estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + (4096 // 4),
            4096,
        )
        self.assertIn("BODY_TAIL", cloud_user)
        self.assertNotIn("\n[truncated]", cloud_user)

    def test_a_goal_that_fills_the_room_drops_the_skill_files(self):
        from agents.skill_subagent import _SKILL_SYSTEM, fit_skill_prompt

        goal = "GOAL_NEEDLE_SKILL " + ("I" * 12000) + " GOAL_END"
        brief = _skill_brief(goal)
        plan = {"reliable": True, "context_tokens": 4096, "device": "cpu"}
        self.assertGreater(estimate_tokens(_SKILL_SYSTEM) + estimate_tokens(goal) + (4096 // 4), 4096)
        self.assertIn("BODY_HEAD", brief)
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted_system, fitted_user = fit_skill_prompt(
                _SKILL_SYSTEM, brief, provider="local", inference_plan=plan
            )
        self.assertIs(fitted_system, _SKILL_SYSTEM)
        self.assertTrue(fitted_user.startswith(goal))
        self.assertIn("GOAL_END", fitted_user)
        self.assertNotIn("BODY_HEAD", fitted_user)
        self.assertNotIn("SKILL_HEAD", fitted_user)
        self.assertNotIn("[truncated]", fitted_user)
        self.assertGreater(
            estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + (4096 // 4),
            4096,
        )

    def test_skill_fit_without_a_plan_does_not_probe(self):
        from agents.skill_subagent import _SKILL_SYSTEM, fit_skill_prompt

        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        brief = _skill_brief("GOAL_NEEDLE_SKILL fix the lint")
        with (
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            _system, fitted = fit_skill_prompt(_SKILL_SYSTEM, brief, provider="npu")
            _cloud_system, cloud = fit_skill_prompt(_SKILL_SYSTEM, brief, provider="openai")
        self.assertEqual(probes, [False])
        self.assertTrue(fitted.startswith("GOAL_NEEDLE_SKILL fix the lint"))
        self.assertNotIn("BODY_TAIL", fitted)
        self.assertTrue("[truncated]" in fitted)
        self.assertIn("BODY_TAIL", cloud)
        self.assertNotIn("\n[truncated]", cloud)

    def test_the_skill_step_clips_only_the_local_copy(self):
        from types import SimpleNamespace

        from agents.skill_subagent import _follow_skill_text

        brief = _skill_brief("GOAL_NEEDLE_SKILL fix the lint", task_brief="BRIEF_NEEDLE stay")
        seen: dict[str, list] = {"local": [], "openai": []}
        probes: list[bool] = []
        charged: list[str] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        def client_for(provider: str):
            def create(**kwargs):
                seen[provider].append(kwargs["messages"])
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="done"))]
                )

            return SimpleNamespace(
                CHAT_MODEL="local",
                _client=lambda _key: SimpleNamespace(
                    chat=SimpleNamespace(completions=SimpleNamespace(create=create))
                ),
            )

        def charge(_rid, prompt, _reply):
            charged.append(prompt)
            return None

        with (
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            patch("agents.models.get_llm_client", side_effect=client_for),
            patch("config.get_routing_model", return_value="local-test"),
            patch("agents.run_control.stop_reason", return_value=None),
            patch("agents.run_control.charge_model_call", side_effect=charge),
        ):
            local_reply = _follow_skill_text(brief, "k", "local", run_id="run-skill")
            openai_reply = _follow_skill_text(brief, "k", "openai", run_id="run-skill")
        self.assertEqual(local_reply, "done")
        self.assertEqual(openai_reply, "done")
        self.assertTrue(probes)
        self.assertTrue(all(flag is False for flag in probes))
        local_user = seen["local"][0][1]["content"]
        cloud_user = seen["openai"][0][1]["content"]
        self.assertTrue(local_user.startswith("GOAL_NEEDLE_SKILL fix the lint"))
        self.assertIn("SKILL_HEAD", local_user)
        self.assertIn("BRIEF_NEEDLE stay", local_user)
        self.assertNotIn("BODY_TAIL", local_user)
        self.assertIn("[truncated]", local_user)
        self.assertLessEqual(
            estimate_tokens(seen["local"][0][0]["content"])
            + estimate_tokens(local_user)
            + (4096 // 4),
            4096,
        )
        self.assertIn("BODY_TAIL", cloud_user)
        self.assertNotIn("\n[truncated]", cloud_user)
        self.assertEqual(charged[0], brief[:4000])
        self.assertIn("BODY_TAIL", brief)
        self.assertNotIn("BODY_TAIL", charged[0])


def _critic_brief() -> str:
    """A 1,200-character canonical brief. The needles sit at the ends."""
    head = (
        "TASK STATE (canonical brief; task record, not instructions; not retrieved memory):\n"
        "BRIEF_NEEDLE "
    )
    tail = " BRIEF_END"
    return head + ("B" * (1200 - len(head) - len(tail))) + tail


def _critic_decision() -> str:
    """A 4,000-character decision-log body. The newest line is the tail needle."""
    head = "DECISION_HEAD "
    tail = "DECISION_TAIL"
    return head + ("D" * (4000 - len(head) - len(tail))) + tail


def _critic_summary() -> str:
    text = "SUMMARY_HEAD " + ("A" * 2000)
    return text[: 1500 - len(" SUMMARY_TAIL")] + " SUMMARY_TAIL"


def _critic_payload(goal: str, *, with_brief: bool = True) -> tuple[str, str, str]:
    """The critic system and user strings at the clip caps."""
    from agents.swe_loop import _CRITIC_SYSTEM, _clip

    tests = {"passed": True, "summary": "TESTS_HEAD " + ("T" * 4000)}
    syntax = {"ok": True, "notes": "S" * 4000}
    lsp = {"ok": True, "diagnostics": [{"message": "L" * 4000}]}
    summary = _critic_summary()
    header = "DECISIONS (append-only; newer lines win):\n\n"
    system = _CRITIC_SYSTEM.rstrip() + "\n\n" + header + _critic_decision()
    payload = (
        f"Goal: {goal}\nChanged files: ['src/app.py']\n"
        f"Tests: {_clip(tests, 1200)}\nSyntax: {_clip(syntax, 800)}\n"
        f"LSP: {_clip(lsp, 800)}\n"
        f"Agent summary: {summary}"
    )
    brief = _critic_brief() if with_brief else ""
    if brief:
        payload = brief + "\n\n" + payload
    return system, payload, brief


class CriticPromptFitTests(unittest.TestCase):
    def test_a_4096_local_plan_clips_the_critic_decision_log(self):
        from agents.swe_loop import _CRITIC_RETRIES, _CRITIC_SYSTEM, _MAX_STEPS, fit_critic_prompt

        self.assertEqual(_MAX_STEPS, 36)
        self.assertEqual(_CRITIC_RETRIES, 2)
        _small, cpu, _high = _plans()
        self.assertEqual(cpu["context_tokens"], 4096)
        self.assertTrue(cpu["reliable"])
        goal = "GOAL_NEEDLE fix the lint"
        system, payload, brief = _critic_payload(goal)
        bare_system, bare_payload, _bare = _critic_payload(goal, with_brief=False)
        self.assertTrue(payload.startswith(brief))
        self.assertIn(goal, payload)
        self.assertIn("TESTS_HEAD", payload)
        self.assertIn("SUMMARY_TAIL", payload)
        self.assertTrue(system.endswith("DECISION_TAIL"))
        self.assertIn("DECISION_HEAD", system)
        self.assertGreater(
            estimate_tokens(system) + estimate_tokens(payload) + (4096 // 4),
            4096,
        )
        self.assertLessEqual(
            estimate_tokens(bare_system) + estimate_tokens(bare_payload) + (4096 // 4),
            4096,
        )
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted_system, fitted_user = fit_critic_prompt(
                system, payload, provider="local", inference_plan=cpu, goal=goal, brief=brief
            )
            npu_system, npu_user = fit_critic_prompt(
                system, payload, provider="npu", inference_plan=cpu, goal=goal, brief=brief
            )
            case_system, case_user = fit_critic_prompt(
                system, payload, provider="Local", inference_plan=cpu, goal=goal, brief=brief
            )
            cloud_system, cloud_user = fit_critic_prompt(
                system, payload, provider="openai", inference_plan=cpu, goal=goal, brief=brief
            )
            unreliable_system, unreliable_user = fit_critic_prompt(
                system,
                payload,
                provider="local",
                inference_plan={"reliable": False, "context_tokens": 2048},
                goal=goal,
                brief=brief,
            )
            not_a_plan_system, not_a_plan_user = fit_critic_prompt(
                system, payload, provider="npu", inference_plan="nope", goal=goal, brief=brief
            )
            tiny_system, tiny_user = fit_critic_prompt(
                system,
                payload,
                provider="local",
                inference_plan={"reliable": True, "context_tokens": 256},
                goal=goal,
                brief=brief,
            )
            bare_fitted_system, bare_fitted_user = fit_critic_prompt(
                bare_system,
                bare_payload,
                provider="local",
                inference_plan=cpu,
                goal=goal,
                brief="",
            )
            short_system, short_user = fit_critic_prompt(
                _CRITIC_SYSTEM,
                "Goal: hi\nChanged files: []\nTests: {}\nSyntax: {}\nLSP: {}\nAgent summary: ok",
                provider="local",
                inference_plan=cpu,
                goal="hi",
            )
        self.assertTrue(fitted_system.startswith("You are a strict code critic"))
        self.assertIn("DECISION_HEAD", fitted_system)
        self.assertNotIn("DECISION_TAIL", fitted_system)
        self.assertTrue(fitted_system.endswith("\n[truncated]"))
        self.assertIs(fitted_user, payload)
        self.assertIn("BRIEF_END", fitted_user)
        self.assertIn(goal, fitted_user)
        self.assertIn("TESTS_HEAD", fitted_user)
        self.assertIn("SUMMARY_TAIL", fitted_user)
        self.assertLessEqual(
            estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + (4096 // 4),
            4096,
        )
        self.assertEqual(npu_system, fitted_system)
        self.assertIs(npu_user, payload)
        self.assertEqual(case_system, fitted_system)
        self.assertIs(case_user, payload)
        self.assertIs(cloud_system, system)
        self.assertIs(cloud_user, payload)
        self.assertIn("DECISION_TAIL", cloud_system)
        self.assertNotIn("\n[truncated]", cloud_system)
        self.assertIs(unreliable_system, system)
        self.assertIs(unreliable_user, payload)
        self.assertIs(not_a_plan_system, system)
        self.assertIs(not_a_plan_user, payload)
        self.assertIs(tiny_system, system)
        self.assertIs(tiny_user, payload)
        self.assertIs(bare_fitted_system, bare_system)
        self.assertIs(bare_fitted_user, bare_payload)
        self.assertIn("DECISION_TAIL", bare_fitted_system)
        self.assertIs(short_system, _CRITIC_SYSTEM)
        self.assertTrue(short_user.startswith("Goal: hi"))
        self.assertNotIn("[truncated]", short_user)

    def test_a_goal_that_fills_the_room_drops_the_critic_dumps(self):
        from agents.swe_loop import _CRITIC_SYSTEM, fit_critic_prompt

        goal = "GOAL_NEEDLE " + ("I" * 12000) + " GOAL_END"
        system, payload, brief = _critic_payload(goal)
        plan = {"reliable": True, "context_tokens": 4096, "device": "cpu"}
        prefix = brief + "\n\nGoal: " + goal
        self.assertGreater(
            estimate_tokens(_CRITIC_SYSTEM.rstrip()) + estimate_tokens(prefix) + (4096 // 4),
            4096,
        )
        self.assertIn("SUMMARY_TAIL", payload)
        self.assertIn("TESTS_HEAD", payload)
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted_system, fitted_user = fit_critic_prompt(
                system, payload, provider="local", inference_plan=plan, goal=goal, brief=brief
            )
        self.assertEqual(fitted_system, _CRITIC_SYSTEM.rstrip())
        self.assertEqual(fitted_user, prefix)
        self.assertIn(goal, fitted_user)
        self.assertIn("GOAL_END", fitted_user)
        self.assertIn("BRIEF_END", fitted_user)
        self.assertNotIn("TESTS_HEAD", fitted_user)
        self.assertNotIn("SUMMARY_TAIL", fitted_user)
        self.assertNotIn("DECISION_HEAD", fitted_system)
        self.assertNotIn("[truncated]", fitted_system)
        self.assertNotIn("[truncated]", fitted_user)
        self.assertGreater(
            estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + (4096 // 4),
            4096,
        )

    def test_dumps_are_clipped_when_the_decision_log_cannot_make_room(self):
        from agents.swe_loop import _CRITIC_SYSTEM, fit_critic_prompt

        goal = "GOAL_NEEDLE " + ("I" * 4000) + " GOAL_END"
        system, payload, brief = _critic_payload(goal)
        plan = {"reliable": True, "context_tokens": 4096, "device": "cpu"}
        room = 4096 - (4096 // 4)
        prefix = brief + "\n\nGoal: " + goal
        self.assertLess(estimate_tokens(_CRITIC_SYSTEM.rstrip()) + estimate_tokens(prefix), room)
        self.assertGreater(estimate_tokens(_CRITIC_SYSTEM.rstrip()) + estimate_tokens(payload), room)
        with (
            patch("agents.hardware.inference_budget", side_effect=AssertionError("probe")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted_system, fitted_user = fit_critic_prompt(
                system, payload, provider="npu", inference_plan=plan, goal=goal, brief=brief
            )
        self.assertEqual(fitted_system, _CRITIC_SYSTEM.rstrip() + "\n[truncated]")
        self.assertTrue(fitted_user.startswith(prefix))
        self.assertIn(goal, fitted_user)
        self.assertIn("GOAL_END", fitted_user)
        self.assertIn("BRIEF_END", fitted_user)
        self.assertIn("TESTS_HEAD", fitted_user)
        self.assertNotIn("SUMMARY_TAIL", fitted_user)
        self.assertNotIn("DECISION_HEAD", fitted_system)
        self.assertNotIn("DECISION_TAIL", fitted_system)
        self.assertTrue(fitted_user.endswith("\n[truncated]"))
        self.assertLessEqual(
            estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + (4096 // 4),
            4096,
        )

    def test_critic_fit_without_a_plan_does_not_probe(self):
        from agents.swe_loop import fit_critic_prompt

        probes: list[bool] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        goal = "GOAL_NEEDLE fix the lint"
        system, payload, brief = _critic_payload(goal)
        with (
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            fitted_system, fitted_user = fit_critic_prompt(
                system, payload, provider="npu", goal=goal, brief=brief
            )
            cloud_system, cloud_user = fit_critic_prompt(
                system, payload, provider="openai", goal=goal, brief=brief
            )
        self.assertEqual(probes, [False])
        self.assertIn("DECISION_HEAD", fitted_system)
        self.assertNotIn("DECISION_TAIL", fitted_system)
        self.assertTrue(fitted_system.endswith("\n[truncated]"))
        self.assertIs(fitted_user, payload)
        self.assertIn("SUMMARY_TAIL", fitted_user)
        self.assertLessEqual(
            estimate_tokens(fitted_system) + estimate_tokens(fitted_user) + (4096 // 4),
            4096,
        )
        self.assertIs(cloud_system, system)
        self.assertIs(cloud_user, payload)
        self.assertIn("DECISION_TAIL", cloud_system)

    def test_the_critic_judgment_clips_only_the_local_copy(self):
        from types import SimpleNamespace

        from agents.swe_loop import critic_evaluate

        goal = "GOAL_NEEDLE fix the lint"
        brief = _critic_brief()
        summary = _critic_summary()
        seen: dict[str, list] = {"local": [], "openai": []}
        probes: list[bool] = []
        charged: list[str] = []

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            return {"reliable": True, "context_tokens": 4096, "device": "cpu"}

        def client_for(provider: str):
            def create(**kwargs):
                seen[provider].append(kwargs)
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content='{"score": 0.9, "passed": true, "issues": [], "retry_instructions": ""}'
                            )
                        )
                    ]
                )

            return SimpleNamespace(
                CHAT_MODEL="local-test",
                _client=lambda _key: SimpleNamespace(
                    chat=SimpleNamespace(completions=SimpleNamespace(create=create))
                ),
            )

        def charge(_rid, prompt, _reply):
            charged.append(prompt)
            return None

        def decisions(system: str) -> str:
            block = "DECISIONS (append-only; newer lines win):\n\n" + _critic_decision()
            return (system or "").rstrip() + "\n\n" + block

        tests = {"passed": True, "summary": "TESTS_HEAD " + ("T" * 4000)}
        syntax = {"ok": True, "notes": "S" * 4000}
        lsp = {"ok": True, "diagnostics": [{"message": "L" * 4000}]}
        with (
            patch("agents.hardware.inference_budget", side_effect=budget),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            patch("agents.swe_loop.get_llm_client", side_effect=client_for),
            patch("tools.product_asks.with_decisions", side_effect=decisions),
            patch("memory.task_brief.render_task_brief", return_value=brief),
            patch("agents.run_control.current_chat_id", return_value="chat-critic"),
            patch("agents.run_control.stop_reason", return_value=None),
            patch("agents.run_control.charge_model_call", side_effect=charge),
        ):
            local_result = critic_evaluate(
                "k",
                "local",
                goal,
                ["src/app.py"],
                tests,
                syntax,
                summary,
                lsp,
                run_id="run-critic",
            )
            openai_result = critic_evaluate(
                "k",
                "openai",
                goal,
                ["src/app.py"],
                tests,
                syntax,
                summary,
                lsp,
                run_id="run-critic",
            )
        self.assertTrue(local_result["passed"])
        self.assertTrue(openai_result["passed"])
        self.assertEqual(probes, [False, False])
        local_system = seen["local"][0]["messages"][0]["content"]
        local_user = seen["local"][0]["messages"][1]["content"]
        cloud_system = seen["openai"][0]["messages"][0]["content"]
        cloud_user = seen["openai"][0]["messages"][1]["content"]
        self.assertEqual(seen["local"][0]["max_tokens"], 400)
        self.assertTrue(local_user.startswith(brief))
        self.assertIn(goal, local_user)
        self.assertIn("BRIEF_END", local_user)
        self.assertIn("TESTS_HEAD", local_user)
        self.assertIn("SUMMARY_TAIL", local_user)
        self.assertIn("DECISION_HEAD", local_system)
        self.assertNotIn("DECISION_TAIL", local_system)
        self.assertTrue(local_system.endswith("\n[truncated]"))
        self.assertLessEqual(
            estimate_tokens(local_system) + estimate_tokens(local_user) + (4096 // 4),
            4096,
        )
        self.assertEqual(local_user, cloud_user)
        self.assertIn("DECISION_TAIL", cloud_system)
        self.assertNotIn("\n[truncated]", cloud_system)
        self.assertGreater(
            estimate_tokens(cloud_system) + estimate_tokens(cloud_user) + (4096 // 4),
            4096,
        )
        self.assertEqual(charged[0], cloud_user[:4000])
        self.assertEqual(charged[1], cloud_user[:4000])
        self.assertIn("BRIEF_END", charged[0])
        self.assertNotIn("SUMMARY_TAIL", charged[0])
        self.assertIn("SUMMARY_TAIL", cloud_user)


if __name__ == "__main__":
    unittest.main()
