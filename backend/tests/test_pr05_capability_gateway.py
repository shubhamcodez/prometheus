"""PR-05: typed capability gateway, product-on defaults, negative ceilings (I-01 / I-02)."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _gateway_env(on: bool | None) -> dict[str, str]:
    """on=True force on, False force off, None clear env (use settings/packaged default)."""
    env = {**os.environ}
    env.pop("PROMETHEUS_CAPABILITY_GATEWAY", None)
    if on is True:
        env["PROMETHEUS_CAPABILITY_GATEWAY"] = "1"
    elif on is False:
        env["PROMETHEUS_CAPABILITY_GATEWAY"] = "0"
    return env


class EffectTaxonomyTests(unittest.TestCase):
    def test_kinds_map_to_effect_classes(self):
        from runtime.effects import EffectClass, classify_effect, kind_effect_class

        self.assertEqual(kind_effect_class("shell"), EffectClass.UNTRUSTED_EXECUTION)
        self.assertEqual(kind_effect_class("host_exec"), EffectClass.UNTRUSTED_EXECUTION)
        self.assertEqual(kind_effect_class("workspace_write"), EffectClass.LOCAL_WRITE)
        self.assertEqual(kind_effect_class("google_write"), EffectClass.EXTERNAL_WRITE)
        self.assertEqual(kind_effect_class("mcp"), EffectClass.EXTERNAL_WRITE)
        self.assertEqual(classify_effect("shell", risk="high_impact"), EffectClass.HIGH_IMPACT)

    def test_autonomy_table_is_confirm_assist(self):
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
        self.assertEqual(parse_autonomy("gated"), AutonomyLevel.CONFIRM)
        self.assertEqual(parse_autonomy("low_risk_auto"), AutonomyLevel.ASSIST)
        self.assertTrue(autonomy_needs_approval("confirm", ActionRisk.WRITE))
        self.assertFalse(autonomy_needs_approval("assist", ActionRisk.WRITE))
        self.assertTrue(autonomy_needs_approval("assist", ActionRisk.HIGH_IMPACT))


class ProductOnDefaultTests(unittest.TestCase):
    """0.2.0 product path: gateway ON unless explicitly disabled."""

    def test_default_without_env_is_on(self):
        from config import capability_gateway_enabled

        with (
            patch.dict(os.environ, _gateway_env(None), clear=False),
            patch("config._merged_config", return_value={"capability_gateway": True}),
            patch("config.is_packaged", return_value=False),
        ):
            self.assertTrue(capability_gateway_enabled())

    def test_packaged_default_on_even_if_key_omitted(self):
        from config import capability_gateway_enabled

        with (
            patch.dict(os.environ, _gateway_env(None), clear=False),
            patch("config._merged_config", return_value={}),
            patch("config.is_packaged", return_value=True),
        ):
            self.assertTrue(capability_gateway_enabled())

    def test_env_zero_forces_off(self):
        from config import capability_gateway_enabled
        from runtime.gateway import capability_gateway_enabled as gw_flag

        with (
            patch.dict(os.environ, _gateway_env(False), clear=False),
            patch("config._merged_config", return_value={"capability_gateway": True}),
            patch("config.is_packaged", return_value=True),
        ):
            self.assertFalse(capability_gateway_enabled())
            self.assertFalse(gw_flag())

    def test_settings_false_disables_when_env_unset(self):
        from config import capability_gateway_enabled

        with (
            patch.dict(os.environ, _gateway_env(None), clear=False),
            patch("config._merged_config", return_value={"capability_gateway": False}),
            patch("config.is_packaged", return_value=False),
        ):
            self.assertFalse(capability_gateway_enabled())

    def test_runtime_gateway_delegates_to_config(self):
        from runtime.gateway import capability_gateway_enabled as gw_flag

        with patch("config.capability_gateway_enabled", return_value=True):
            self.assertTrue(gw_flag())
        with patch("config.capability_gateway_enabled", return_value=False):
            self.assertFalse(gw_flag())


class GatewayFlagParityTests(unittest.TestCase):
    def test_flag_off_preserves_legacy_payload_shape(self):
        from agents.execution_policy import deny_if_blocked
        from runtime.gateway import check_effect

        with (
            patch.dict(os.environ, _gateway_env(False), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
        ):
            legacy = deny_if_blocked("shell")
            via_check = check_effect("shell", source="test")
        self.assertIsNotNone(legacy)
        self.assertIsNotNone(via_check)
        self.assertTrue(legacy.get("blocked"))
        self.assertTrue(via_check.get("blocked"))
        self.assertNotIn("effect_class", legacy)
        self.assertNotIn("gateway", legacy)
        self.assertEqual(legacy.get("error"), via_check.get("error"))

    def test_flag_on_adds_typed_fields(self):
        from runtime.gateway import authorize, check_effect

        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
        ):
            blocked = check_effect("shell", source="test")
            decision = authorize("shell", source="test")
        self.assertFalse(decision.allowed)
        self.assertTrue(blocked.get("blocked"))
        self.assertTrue(blocked.get("gateway"))
        self.assertEqual(blocked.get("effect_class"), "untrusted_execution")
        self.assertEqual(blocked.get("kind"), "shell")
        self.assertIn("Ask mode", blocked.get("error") or "")

    def test_product_default_on_uses_typed_deny_shim(self):
        from agents.execution_policy import deny_if_blocked

        with (
            patch.dict(os.environ, _gateway_env(None), clear=False),
            patch("config._merged_config", return_value={"capability_gateway": True}),
            patch("config.is_packaged", return_value=True),
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
        ):
            blocked = deny_if_blocked("shell")
        self.assertIsNotNone(blocked)
        self.assertTrue(blocked.get("gateway"))
        self.assertEqual(blocked.get("effect_class"), "untrusted_execution")


class AskModeNegativeTests(unittest.TestCase):
    def test_ask_cannot_shell_via_gateway(self):
        from runtime.gateway import authorize, check_effect

        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
        ):
            self.assertFalse(authorize("shell").allowed)
            self.assertIsNotNone(check_effect("shell"))

    def test_ask_cannot_shell_via_shell_runner_block(self):
        from tools.shell_runner import _run_mode_shell_block

        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
        ):
            blocked = _run_mode_shell_block()
        self.assertIsNotNone(blocked)
        self.assertTrue(blocked.get("blocked"))

    def test_ask_still_blocked_when_product_default_on(self):
        from runtime.gateway import authorize

        with (
            patch.dict(os.environ, _gateway_env(None), clear=False),
            patch("config._merged_config", return_value={"capability_gateway": True}),
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
        ):
            self.assertFalse(authorize("shell").allowed)
            self.assertFalse(authorize("host_exec").allowed)
            self.assertFalse(authorize("workspace_write").allowed)

    def test_agent_allows_shell_when_attended(self):
        from runtime.gateway import authorize

        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
        ):
            self.assertTrue(authorize("shell").allowed)


class UnattendedHostExecTests(unittest.TestCase):
    def test_unattended_cannot_host_exec(self):
        from agents.execution_policy import unattended_scope
        from runtime.gateway import authorize

        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            unattended_scope(True),
        ):
            decision = authorize("host_exec", source="test")
        self.assertFalse(decision.allowed)
        self.assertTrue(decision.unattended)
        self.assertIn("Unattended", decision.reason)

    def test_ask_blocks_host_exec_on_workspace_run(self):
        from tools.workspace_run import run_tree_file

        def boom(*_a, **_k):
            raise AssertionError("spawn must not run")

        with tempfile.TemporaryDirectory() as td:
            Path(td, "x.py").write_text("print(1)\n", encoding="utf-8")
            with (
                patch.dict(os.environ, _gateway_env(True), clear=False),
                patch("agents.execution_policy.get_run_mode", return_value="ask"),
                patch("tools.code_exec.spawn_limited", side_effect=boom),
            ):
                out = run_tree_file(Path(td), "x.py", timeout_sec=5)
        self.assertFalse(out.get("ok"))
        self.assertIn("mode", (out.get("error") or "").lower())

    def test_unattended_blocks_workspace_write(self):
        from agents.execution_policy import unattended_scope
        from runtime.gateway import check_effect

        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            unattended_scope(True),
        ):
            blocked = check_effect("workspace_write", source="test")
        self.assertIsNotNone(blocked)
        self.assertTrue(blocked.get("unattended"))


class NoSilentUnattendedWidenTests(unittest.TestCase):
    """Product-on must not grant unattended power that legacy blocked."""

    _BLOCKED = (
        "shell",
        "host_exec",
        "workspace_write",
        "google_write",
        "desktop",
        "browser",
        "social_publish",
    )

    def test_product_on_unattended_matches_legacy_denies(self):
        from agents.execution_policy import deny_if_blocked_legacy, unattended_scope
        from runtime.gateway import authorize

        with (
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            unattended_scope(True),
        ):
            for kind in self._BLOCKED:
                with self.subTest(kind=kind):
                    legacy = deny_if_blocked_legacy(kind)
                    with patch.dict(os.environ, _gateway_env(True), clear=False):
                        decision = authorize(kind, source="widen-check")
                    self.assertIsNotNone(legacy, f"legacy should block {kind}")
                    self.assertFalse(decision.allowed, f"gateway must block {kind}")
                    self.assertTrue(decision.unattended)

    def test_gateway_off_does_not_allow_unattended_host_exec(self):
        from agents.execution_policy import deny_if_blocked, unattended_scope

        with (
            patch.dict(os.environ, _gateway_env(False), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            unattended_scope(True),
        ):
            blocked = deny_if_blocked("host_exec")
        self.assertIsNotNone(blocked)
        self.assertTrue(blocked.get("blocked"))


class McpGatewayTests(unittest.TestCase):
    def test_ask_blocks_mcp_via_gateway(self):
        from runtime.gateway import authorize_mcp, check_mcp

        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
        ):
            self.assertFalse(authorize_mcp().allowed)
            blocked = check_mcp(source="test")
        self.assertIsNotNone(blocked)
        self.assertEqual(blocked.get("kind"), "mcp")
        self.assertEqual(blocked.get("effect_class"), "external_write")

    def test_unattended_blocks_mcp(self):
        from agents.execution_policy import unattended_scope
        from runtime.gateway import authorize_mcp

        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
            unattended_scope(True),
        ):
            decision = authorize_mcp()
        self.assertFalse(decision.allowed)
        self.assertTrue(decision.unattended)


class RevocationTests(unittest.TestCase):
    def tearDown(self):
        from runtime.revocation import reset_for_tests

        reset_for_tests()

    def test_revoked_kind_denied(self):
        from runtime.gateway import authorize
        from runtime.revocation import revoke_kind

        revoke_kind("shell")
        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
        ):
            decision = authorize("shell")
        self.assertFalse(decision.allowed)
        self.assertTrue(decision.revoked)

    def test_stale_grant_epoch_denied(self):
        from runtime.gateway import authorize
        from runtime.revocation import bump_epoch

        bump_epoch()
        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="agent"),
        ):
            decision = authorize("shell", grant_epoch=0)
        self.assertFalse(decision.allowed)
        self.assertTrue(decision.revoked)


class GoogleWriteGatewayTests(unittest.TestCase):
    def test_ask_blocks_google_write_through_deny_shim(self):
        from agents.execution_policy import deny_if_blocked

        with (
            patch.dict(os.environ, _gateway_env(True), clear=False),
            patch("agents.execution_policy.get_run_mode", return_value="ask"),
        ):
            blocked = deny_if_blocked("google_write")
        self.assertIsNotNone(blocked)
        self.assertTrue(blocked.get("gateway"))
        self.assertEqual(blocked.get("effect_class"), "external_write")


if __name__ == "__main__":
    unittest.main()
