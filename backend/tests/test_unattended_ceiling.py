"""F05–F07: autonomy table, unattended effect ceiling, social publish grants."""
from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


class AutonomyTableTests(unittest.TestCase):
    def test_five_legacy_labels_collapse_to_two_tiers(self):
        from agents.lifecycles.mode import (
            AutonomyLevel,
            autonomy_authorization_table,
            autonomy_needs_approval,
            parse_autonomy,
        )
        from agents.lifecycles.approval import ActionRisk

        table = autonomy_authorization_table()
        self.assertEqual(len(table), 2)
        self.assertEqual({row["id"] for row in table}, {"confirm", "assist"})
        for legacy in ("recommend", "draft", "gated"):
            self.assertEqual(parse_autonomy(legacy), AutonomyLevel.CONFIRM)
            self.assertTrue(autonomy_needs_approval(legacy, ActionRisk.WRITE))
        for legacy in ("low_risk_auto", "limited_auto"):
            self.assertEqual(parse_autonomy(legacy), AutonomyLevel.ASSIST)
            self.assertFalse(autonomy_needs_approval(legacy, ActionRisk.WRITE))
            self.assertTrue(autonomy_needs_approval(legacy, ActionRisk.HIGH_IMPACT))


class UnattendedCeilingTests(unittest.TestCase):
    def test_effect_site_blocks_shell_desktop_api_when_unattended(self):
        from agents.execution_policy import assert_allowed, deny_if_blocked, unattended_scope
        from agents.hitl import maybe_gate_shell

        with (
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.hitl.get_autonomy_level", return_value="assist"),
        ):
            self.assertIsNone(assert_allowed("shell"))
            with unattended_scope(True):
                self.assertIsNotNone(assert_allowed("shell"))
                self.assertIsNotNone(assert_allowed("workspace_write"))
                self.assertIsNotNone(assert_allowed("desktop"))
                self.assertIsNotNone(assert_allowed("google_write"))
                self.assertIsNotNone(assert_allowed("browser"))
                self.assertIsNotNone(assert_allowed("social_publish"))
                blocked = deny_if_blocked("shell")
                self.assertTrue(blocked.get("blocked"))
                gated = maybe_gate_shell("echo hi", execute=lambda: {"ok": True})
                self.assertTrue(gated.get("blocked"))
                self.assertFalse(gated.get("ok", True))

    def test_scheduled_custom_agent_drops_shell_and_coding(self):
        from custom_agents.context import apply_unattended_tool_ceiling
        from agents.orchestrator_schedule import _fire_one

        tools = apply_unattended_tool_ceiling(
            ["coding", "shell", "desktop", "browser", "mcp", "send", "delete", "finance", "google"]
        )
        self.assertEqual(tools, ["finance", "google"])

        seen = {}

        class Graph:
            async def ainvoke(self, state, config=None):
                seen["tools"] = state.get("custom_agent_tools")
                from agents.execution_policy import assert_allowed, is_unattended

                seen["unattended"] = is_unattended()
                seen["shell"] = assert_allowed("shell")
                return {"reply": "ok"}

        async def fire():
            with (
                patch("agents.router.create_router_graph", return_value=Graph()),
                patch("config.get_llm_api_key", return_value=""),
                patch("config.get_llm_provider", return_value="openai"),
                patch("memory.chat_log.append_chat_log"),
                patch(
                    "custom_agents.store.get_agent",
                    return_value={
                        "id": "a",
                        "scope_ready": True,
                        "tools": ["coding", "shell", "desktop", "finance"],
                    },
                ),
                patch("custom_agents.context.build_agent_system_prompt", return_value=""),
                patch("agents.orchestrator_schedule._advance"),
            ):
                await _fire_one(
                    {
                        "id": "s1",
                        "chat_id": "",
                        "task": "check quotes",
                        "custom_agent_id": "a",
                        "custom_agent_tools": ["coding", "shell", "desktop", "finance"],
                    }
                )

        asyncio.run(fire())
        self.assertEqual(seen["tools"], ["finance"])
        self.assertTrue(seen["unattended"])
        self.assertIsNotNone(seen["shell"])

    def test_routine_fire_sets_unattended_ceiling(self):
        from custom_agents.scheduler import execute_routine

        seen = {}

        class Graph:
            async def ainvoke(self, state, config=None):
                from agents.execution_policy import assert_allowed, is_unattended

                seen["unattended"] = is_unattended()
                seen["coding"] = assert_allowed("workspace_write")
                seen["tools"] = state.get("custom_agent_tools")
                return {"reply": "ok"}

        profile = {
            "id": "r-agent",
            "name": "Reader",
            "scope_ready": True,
            "chat_id": "",
            "tools": ["shell", "coding", "finance"],
            "skills": [],
            "knowledge": [],
            "routines": [
                {
                    "id": "r1",
                    "prompt": "Check the quote",
                    "enabled": True,
                    "respect_quiet_hours": False,
                    "schedule": {"kind": "once", "at": "2020-01-01T00:00:00+00:00"},
                }
            ],
        }

        async def run():
            with (
                patch("custom_agents.store.get_agent", return_value=profile),
                patch("custom_agents.store.save_agent", side_effect=lambda a: a),
                patch("config.in_quiet_hours", return_value=False),
                patch("config.get_llm_api_key", return_value=""),
                patch("config.get_llm_provider", return_value="openai"),
                patch("memory.chat_log.append_chat_log"),
                patch("agents.router.create_router_graph", return_value=Graph()),
            ):
                return await execute_routine("r-agent", "r1")

        out = asyncio.run(run())
        self.assertEqual(out["status"], "ok")
        self.assertTrue(seen["unattended"])
        self.assertIsNotNone(seen["coding"])
        self.assertEqual(seen["tools"], ["finance"])


class SocialPublishGrantTests(unittest.TestCase):
    def test_no_grant_and_retry_cannot_post(self):
        from personal import publish as pub

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("config.data_root", return_value=root):
                blocked = pub.publish_with_grant(
                    grant_id="",
                    account="@me",
                    audience="public",
                    text="hello world",
                    execute=lambda: (_ for _ in ()).throw(AssertionError("must not post")),
                )
                self.assertTrue(blocked.get("blocked"))

                grant = pub.create_grant(
                    account="@me",
                    audience="public",
                    text="hello world",
                )
                calls = {"n": 0}

                def once():
                    calls["n"] += 1
                    return {"posted": True}

                first = pub.publish_with_grant(
                    grant_id=grant["id"],
                    account="@me",
                    audience="public",
                    text="hello world",
                    execute=once,
                )
                self.assertTrue(first.get("ok"))
                self.assertEqual(calls["n"], 1)

                retry = pub.publish_with_grant(
                    grant_id=grant["id"],
                    account="@me",
                    audience="public",
                    text="hello world",
                    execute=once,
                )
                self.assertTrue(retry.get("blocked"))
                self.assertIn("already used", (retry.get("error") or "").lower())
                self.assertEqual(calls["n"], 1)

                changed = pub.create_grant(account="@me", audience="public", text="hello world")
                mutated = pub.publish_with_grant(
                    grant_id=changed["id"],
                    account="@me",
                    audience="public",
                    text="hello world edited",
                    execute=once,
                )
                self.assertTrue(mutated.get("blocked"))
                self.assertEqual(calls["n"], 1)

    def test_scheduled_occurrence_without_grant_stays_blocked(self):
        from personal import publish as pub

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("config.data_root", return_value=root):
                occ = pub.schedule_occurrence(
                    account="@me",
                    audience="followers",
                    text="ship it",
                    run_at=time.time() - 10,
                    grant_id="",
                )
                fired = pub.run_due_publishes(now=time.time() + 1)
                self.assertEqual(fired, 1)
                rows = pub._load_json(pub._schedule_path())
                match = next(r for r in rows if r["id"] == occ["id"])
                self.assertEqual(match["status"], "blocked")
                self.assertIn("grant", (match.get("last_error") or "").lower())

    def test_ambient_unattended_social_probe_is_blocked(self):
        from agents.execution_policy import deny_if_blocked, unattended_scope
        from agents.hitl import maybe_gate_social_publish

        with (
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            patch("agents.hitl.get_autonomy_level", return_value="assist"),
            unattended_scope(True),
        ):
            ambient = deny_if_blocked("social_publish")
            self.assertTrue(ambient.get("blocked"))
            gated = maybe_gate_social_publish(
                grant_id="",
                account="@me",
                audience="public",
                text="ambient",
                execute=lambda: {"posted": True},
            )
            self.assertTrue(gated.get("blocked"))


if __name__ == "__main__":
    unittest.main()
