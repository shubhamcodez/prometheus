"""Unit & integration tests for Phase 4: Skill-DAG Pre-Flight & Competency I-07."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class OntologySkillsAndLearningTests(unittest.TestCase):
    def test_all_shipped_skills_expose_typed_ontology_contracts(self) -> None:
        from tools.skills import discover_skills

        skills = discover_skills("")
        by_name = {s["name"]: s for s in skills}
        expected = {
            "browser-task",
            "code-task",
            "desktop-control",
            "google-workspace",
            "handoff",
            "market-data",
            "office-files",
            "plugin-task",
            "shell-task",
            "swe-fix",
        }
        self.assertTrue(expected.issubset(by_name.keys()))
        for name in expected:
            rec = by_name[name]
            self.assertTrue(rec.get("domain_concepts"), f"{name} missing domain_concepts")
            self.assertTrue(rec.get("inputs"), f"{name} missing inputs")
            self.assertTrue(rec.get("produces"), f"{name} missing produces")

    def test_multi_step_google_to_python_plot_plan_is_not_clobbered(self) -> None:
        from agents.router import execution_waves
        from agents.supervisor import _decision_with_agents, _sanitize_plan_entry

        # Single-step direct email send still reroutes hallucinated 'coding' -> 'google'
        single = _sanitize_plan_entry("coding", "send an email to ada@example.com", "send an email to ada@example.com")
        self.assertEqual(single["tool"], "google")

        # Multi-step plan: Step 0 fetches Gmail/Calendar, Step 1 plots in Python
        decision = _decision_with_agents(
            [
                {
                    "skill": "google-workspace",
                    "goal": "List my unread Gmail threads and upcoming Google Calendar events for this week.",
                },
                {
                    "skill": "code-task",
                    "goal": "Using the unread Gmail threads and Google Calendar events from step 1, plot a matplotlib bar chart in Python of daily load.",
                },
            ],
            user_message="Fetch my unread Gmail and Calendar events, then plot a Python chart of my daily load.",
        )
        steps = decision["agents"]
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0]["tool"], "google")
        self.assertEqual(steps[1]["tool"], "coding")
        self.assertEqual(steps[1]["skill"], "code-task")
        self.assertEqual(steps[1].get("depends_on"), [0])

        # Execution waves serialize Step 0 before Step 1
        waves = execution_waves(steps, provider="openai")
        self.assertEqual(waves, [[0], [1]])

    def test_pre_flight_precondition_checker_catches_unarmed_desktop_and_disabled_shell(self) -> None:
        from ontology.skills_dag import check_plan_preconditions

        steps = [
            {"skill": "desktop-control", "tool": "desktop", "goal": "Click start"},
            {"skill": "shell-task", "tool": "shell", "goal": "git status"},
        ]
        with (
            patch("agents.execution_policy.gui_is_armed", return_value=False),
            patch("tools.shell_runner.is_shell_enabled", return_value=False),
        ):
            report = check_plan_preconditions(steps)
        self.assertFalse(report["ok"])
        missing_preds = {m["precondition"] for m in report["missing"]}
        self.assertIn("DesktopArmed", missing_preds)
        self.assertIn("ShellEnabled", missing_preds)

    def test_competency_prerequisite_zpd_recommendations(self) -> None:
        from learning.assess import AssessmentService
        from learning.consent import ConsentStore
        from learning.progress import private_progress, recommend_next_skills
        from learning.store import LearningStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = LearningStore(root=root / "learning")
            consents = ConsentStore(path=root / "learning" / "consent.json")
            consents.enroll(owner_id="learner1", scope_id="s1")

            # Initially sql_select is ready, sql_joins is blocked on sql_select
            initial = recommend_next_skills("learner1", store=store, limit=10)
            initial_ids = {r["skill_id"] for r in initial}
            self.assertIn("sql_select", initial_ids)
            self.assertNotIn("sql_joins", initial_ids)

            # Mastering sql_select unlocks sql_joins on the ZPD frontier!
            AssessmentService(store=store, consents=consents).score(
                owner_id="learner1",
                scope_id="s1",
                skill_id="sql_select",
                item_version="v1",
                oracle="sql_select_heldout_v1",
                passed=True,
                authorship="user",
                independence="verified_within_platform",
                held_out_family="assess:sql_select:v1",
            )
            after = recommend_next_skills("learner1", store=store, limit=10)
            after_ids = [r["skill_id"] for r in after]
            self.assertIn("sql_joins", after_ids)
            self.assertNotIn("sql_select", after_ids)

            card = private_progress("learner1", store=store)
            self.assertTrue(any(r["skill_id"] == "sql_joins" for r in card["recommended_next"]))

    def test_i07_disjointness_catches_disguised_case_fingerprint_leakage(self) -> None:
        from learning.assess import AssessmentService
        from learning.consent import ConsentStore
        from learning.protected_grader import HiddenCase
        from learning.store import LearningStore
        from ontology.competency import verify_assessment_disjointness

        # Different family names, but identical hidden (input, expected) pair -> MUST fail I-07!
        p_cases = [HiddenCase("p1", [2, 5], 7), HiddenCase("p2", [10, -3], 7)]
        a_cases_leaked = [HiddenCase("h99", [2, 5], 7)]
        a_cases_clean = [HiddenCase("h99", [100, 250], 350)]

        leaked = verify_assessment_disjointness(
            practice_families=["practice:coding.add"],
            held_out_family="assess:coding.add:v2",
            practice_cases=p_cases,
            assessment_cases=a_cases_leaked,
        )
        self.assertFalse(leaked.allowed)
        self.assertEqual(leaked.code, "held_out_case_leakage")

        clean = verify_assessment_disjointness(
            practice_families=["practice:coding.add"],
            held_out_family="assess:coding.add:v2",
            practice_cases=p_cases,
            assessment_cases=a_cases_clean,
        )
        self.assertTrue(clean.allowed)

        # AssessmentService marks leaked case overlap as invalid & not mastery_eligible.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = LearningStore(root=root / "learning")
            consents = ConsentStore(path=root / "learning" / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            res = AssessmentService(store=store, consents=consents).score(
                owner_id="u1",
                scope_id="s1",
                skill_id="coding.add",
                item_version="v2",
                oracle="add_oracle_v2",
                passed=True,
                authorship="user",
                independence="verified_within_platform",
                held_out_family="assess:coding.add:v2",
                practice_families=["practice:coding.add"],
                practice_cases=p_cases,
                assessment_cases=a_cases_leaked,
            )
            self.assertEqual(res.validity, "invalid")
            self.assertFalse(res.mastery_eligible)


if __name__ == "__main__":
    unittest.main()
