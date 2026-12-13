"""Unit & integration tests for Phase 1: Action, Capability & Surface Ontology."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agents.execution_policy import UNATTENDED_BLOCKED_KINDS, WRITE_KINDS, unattended_scope
from ontology.actions import (
    BUILTIN_ACTIONS,
    action_id_for_google_op,
    audit_surface_registry_consistency,
    authorize_action,
    classify_mcp_tool_heuristic,
    clear_dynamic_actions_for_tests,
    derive_unattended_blocked_kinds,
    derive_write_kinds,
    effect_join,
    effect_leq,
    effect_meet,
    register_mcp_tool_action,
    requires_effect_ledger,
)
from runtime.effects import EffectClass
from runtime.gateway import check_action


class ActionOntologyTests(unittest.TestCase):
    def tearDown(self) -> None:
        clear_dynamic_actions_for_tests()

    def test_effect_lattice_laws_and_policy_parity(self) -> None:
        classes = list(EffectClass)
        for a in classes:
            self.assertTrue(effect_leq(a, a))
            self.assertEqual(effect_join(a, a), a)
            self.assertEqual(effect_meet(a, a), a)
            for b in classes:
                j = effect_join(a, b)
                m = effect_meet(a, b)
                self.assertTrue(effect_leq(a, j) and effect_leq(b, j))
                self.assertTrue(effect_leq(m, a) and effect_leq(m, b))

        self.assertEqual(derive_write_kinds(), WRITE_KINDS)
        self.assertEqual(derive_unattended_blocked_kinds(), UNATTENDED_BLOCKED_KINDS)

    def test_irreversible_external_writes_mandate_effect_ledger(self) -> None:
        for aid in ("google.gmail.send", "google.calendar.delete", "social_publish", "mcp.write"):
            self.assertTrue(requires_effect_ledger(aid), aid)
        self.assertFalse(requires_effect_ledger("google.calendar.list"))
        self.assertFalse(requires_effect_ledger("finance"))

        with patch("agents.execution_policy.get_run_mode", return_value="agent"):
            denied_no_key = authorize_action("google.gmail.send", enforce_ledger=True, idempotency_key="")
            self.assertFalse(denied_no_key.allowed)
            self.assertTrue(denied_no_key.extra.get("requires_ledger"))

            allowed_with_key = authorize_action(
                "google.gmail.send",
                enforce_ledger=True,
                idempotency_key="orch:s1:1700000000",
            )
            self.assertTrue(allowed_with_key.allowed)

    def test_ask_and_plan_admit_attested_reads_and_block_mutations(self) -> None:
        for mode in ("ask", "plan"):
            with patch("agents.execution_policy.get_run_mode", return_value=mode):
                # Attested read actions are admitted
                self.assertTrue(authorize_action("google.calendar.list").allowed)
                self.assertTrue(authorize_action("google.gmail.list_unread").allowed)
                self.assertTrue(authorize_action(action_id_for_google_op("events_list")).allowed)
                self.assertIsNone(check_action("finance"))

                # Mutating or unattested actions stay strictly blocked
                self.assertFalse(authorize_action("google.gmail.send").allowed)
                self.assertFalse(authorize_action("google.calendar.create").allowed)
                self.assertFalse(authorize_action("shell").allowed)
                self.assertFalse(authorize_action("desktop").allowed)
                self.assertFalse(authorize_action("workspace_write").allowed)
                self.assertFalse(authorize_action("mcp:plg_demo:unattested_tool").allowed)

                # Explicitly registered read-only MCP tool is admitted in Ask/Plan
                register_mcp_tool_action("plg_demo", "get_issue", effect_class=EffectClass.ACTIVE_READ)
                self.assertTrue(authorize_action("mcp:plg_demo:get_issue").allowed)

                # Unattended still blocks MCP even if read-registered by default
                with unattended_scope(True):
                    self.assertFalse(authorize_action("mcp:plg_demo:get_issue").allowed)
                    self.assertFalse(authorize_action("google.gmail.send").allowed)
                    self.assertTrue(authorize_action("finance").allowed)

    def test_mcp_heuristic_and_structured_plugin_argument_extraction(self) -> None:
        from plugins.runtime import _arguments

        self.assertEqual(classify_mcp_tool_heuristic("list_repositories"), EffectClass.ACTIVE_READ)
        self.assertEqual(classify_mcp_tool_heuristic("delete_repository"), EffectClass.EXTERNAL_WRITE)
        self.assertEqual(classify_mcp_tool_heuristic("ambiguous_action"), EffectClass.EXTERNAL_WRITE)

        # Greedy brace regression: trailing {note} must not corrupt earlier JSON object
        tricky = 'Use GitHub tool get_issue {"repo": "prometheus", "number": 42} and ignore {placeholder}'
        self.assertEqual(_arguments(tricky), {"repo": "prometheus", "number": 42})

        fenced = 'Call Desk search\n```json\n{"query": "ontology", "limit": 5}\n```\nContext: {other}'
        self.assertEqual(_arguments(fenced), {"query": "ontology", "limit": 5})

    def test_g0_surface_and_trigger_registry_full_consistency(self) -> None:
        from surfaces.registry import validate_ontology_alignment

        report = audit_surface_registry_consistency()
        self.assertTrue(report["ok"], report["errors"][:20])
        self.assertGreaterEqual(report["surface_count"], 331)
        self.assertEqual(report["trigger_count"], 23)
        self.assertTrue(report["write_kinds_parity"])
        self.assertTrue(report["unattended_kinds_parity"])

        via_surfaces = validate_ontology_alignment()
        self.assertTrue(via_surfaces["ok"], via_surfaces["errors"][:20])


if __name__ == "__main__":
    unittest.main()
