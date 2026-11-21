"""S4 learning foundations: consent, Coach, Practice, Assess, provenance, delete.

Fail-closed: no enrollment → no Coach/Practice/Assess persistence.
Practice never mastery-eligible. Unknown provenance excludes strong mastery.
Does **not** claim S4 Go (pilot / claim-eligibility still open).
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class LearningS4FoundationsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._patcher = patch("config.data_root", return_value=self.root)
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        self._tmp.cleanup()

    def test_learning_off_by_default(self):
        from learning.consent import is_enrolled
        from learning.gates import require_consent

        self.assertFalse(is_enrolled("u1", "repo/a"))
        d = require_consent(False, action="capture")
        self.assertFalse(d.allowed)
        self.assertEqual(d.code, "consent_required")

    def test_coach_denied_without_enrollment(self):
        from learning.coach import CoachService
        from learning.gates import LearningDenied

        with self.assertRaises(LearningDenied) as ctx:
            CoachService().start(owner_id="u1", scope_id="repo/a", skill_target="async")
        self.assertEqual(ctx.exception.code, "consent_required")

    def test_coach_hint_ladder_after_enroll(self):
        from learning.coach import CoachService
        from learning.consent import enroll

        enroll(owner_id="u1", scope_id="repo/a")
        session = CoachService().start(owner_id="u1", scope_id="repo/a", skill_target="async")
        first = CoachService().request_hint(session)
        self.assertEqual(first["level"], "question")
        self.assertEqual(first["next_level"], "hint")
        second = CoachService().request_hint(session)
        self.assertEqual(second["level"], "hint")
        bypass = CoachService().bypass(session)
        self.assertTrue(bypass["bypassed"])
        self.assertFalse(bypass["penalty"])

    def test_coach_urgency_bypasses_without_penalty(self):
        from learning.coach import CoachService
        from learning.consent import enroll

        enroll(owner_id="u1", scope_id="repo/a")
        session = CoachService().start(
            owner_id="u1",
            scope_id="repo/a",
            skill_target="async",
            urgency="time_critical",
        )
        out = CoachService().request_hint(session)
        self.assertTrue(out["bypassed"])

    def test_practice_refuses_without_consent(self):
        from learning.gates import LearningDenied
        from learning.practice import PracticeService

        with self.assertRaises(LearningDenied):
            PracticeService().create_item(
                owner_id="u1",
                scope_id="repo/a",
                skill_id="sql_joins",
                prompt="fix the join",
                oracle="SELECT …",
                baseline_fails=True,
                reference_passes=True,
            )

    def test_practice_validation_and_never_mastery(self):
        from learning.consent import enroll
        from learning.practice import PracticeService

        enroll(owner_id="u1", scope_id="repo/a")
        svc = PracticeService()
        bad = svc.create_item(
            owner_id="u1",
            scope_id="repo/a",
            skill_id="sql_joins",
            prompt="x",
            oracle="y",
            baseline_fails=False,
            reference_passes=True,
            gold_leaked=True,
            sanitized=False,
        )
        self.assertFalse(bad.validated)
        grade_bad = svc.grade(bad, passed=True)
        self.assertFalse(grade_bad.get("ok"))
        self.assertFalse(grade_bad.get("mastery_eligible"))

        good = svc.create_item(
            owner_id="u1",
            scope_id="repo/a",
            skill_id="sql_joins",
            prompt="fix the join",
            oracle="pass",
            baseline_fails=True,
            reference_passes=True,
            sanitized=True,
            mutations_ok=True,
        )
        self.assertTrue(good.validated)
        self.assertFalse(good.as_dict()["mastery_eligible"])
        graded = svc.grade(good, passed=True, assistance="hint")
        self.assertTrue(graded["ok"])
        self.assertFalse(graded["mastery_eligible"])

    def test_assessment_unknown_provenance_excludes_mastery(self):
        from learning.assess import AssessmentService
        from learning.consent import enroll

        enroll(owner_id="u1", scope_id="repo/a")
        result = AssessmentService().score(
            owner_id="u1",
            scope_id="repo/a",
            skill_id="async_races",
            item_version="v1",
            oracle="tests",
            passed=True,
            authorship="unknown",
            independence="verified_within_platform",
            held_out_family="assess:async_races:v1",
            practice_families=["practice:async"],
        )
        self.assertFalse(result.mastery_eligible)
        self.assertIn("unknown", result.mastery_block_reason.lower())

    def test_assessment_agent_authorship_excludes_mastery(self):
        from learning.assess import AssessmentService
        from learning.consent import enroll

        enroll(owner_id="u1", scope_id="repo/a")
        result = AssessmentService().score(
            owner_id="u1",
            scope_id="repo/a",
            skill_id="async_races",
            item_version="v1",
            oracle="tests",
            passed=True,
            authorship="agent",
            independence="verified_within_platform",
            held_out_family="assess:async_races:v1",
        )
        self.assertFalse(result.mastery_eligible)
        self.assertEqual(result.validity, "valid")  # formative ok, mastery no

    def test_assessment_practice_leakage_invalidates(self):
        from learning.assess import AssessmentService
        from learning.consent import enroll

        enroll(owner_id="u1", scope_id="repo/a")
        result = AssessmentService().score(
            owner_id="u1",
            scope_id="repo/a",
            skill_id="async_races",
            item_version="v1",
            oracle="tests",
            passed=True,
            authorship="user",
            independence="verified_within_platform",
            held_out_family="practice:async",
            practice_families=["practice:async"],
        )
        self.assertEqual(result.validity, "invalid")
        self.assertFalse(result.mastery_eligible)

    def test_assessment_mastery_eligible_when_clean(self):
        from learning.assess import AssessmentService
        from learning.consent import enroll
        from learning.progress import private_progress

        enroll(owner_id="u1", scope_id="repo/a")
        result = AssessmentService().score(
            owner_id="u1",
            scope_id="repo/a",
            skill_id="async_races",
            item_version="v1",
            oracle="tests",
            passed=True,
            authorship="user",
            independence="verified_within_platform",
            held_out_family="assess:async_races:v1",
            practice_families=["practice:other"],
        )
        self.assertTrue(result.mastery_eligible)
        card = private_progress("u1")
        self.assertEqual(card["mastery_passed"], 1)
        self.assertFalse(card["claims_allowed"])
        self.assertIn("uncertain", card["skills"][0]["summary"].lower())

    def test_deletion_cascade(self):
        from learning.assess import AssessmentService
        from learning.consent import enroll, is_enrolled
        from learning.practice import PracticeService
        from learning.progress import delete_learning_data, private_progress

        enroll(owner_id="u1", scope_id="repo/a")
        PracticeService().create_item(
            owner_id="u1",
            scope_id="repo/a",
            skill_id="sql_joins",
            prompt="p",
            oracle="o",
            baseline_fails=True,
            reference_passes=True,
        )
        AssessmentService().score(
            owner_id="u1",
            scope_id="repo/a",
            skill_id="sql_joins",
            item_version="v1",
            oracle="o",
            passed=True,
            authorship="user",
            independence="verified_within_platform",
            held_out_family="assess:sql:v1",
        )
        report = delete_learning_data("u1")
        self.assertEqual(report["status"], "complete")
        self.assertGreaterEqual(report["deleted"]["assessments"], 1)
        self.assertFalse(is_enrolled("u1", "repo/a"))
        card = private_progress("u1")
        self.assertEqual(card["mastery_samples"], 0)

    def test_do_mode_always_allowed_without_enrollment(self):
        from learning.gates import require_mode
        from learning.modes import AssistanceMode

        d = require_mode(
            AssistanceMode.DO,
            allowed={AssistanceMode.DO, AssistanceMode.COACH},
            enrolled=False,
        )
        self.assertTrue(d.allowed)

    def test_parse_assistance_mode_fail_closed_to_do(self):
        from learning.modes import AssistanceMode, parse_assistance_mode

        self.assertEqual(parse_assistance_mode(None), AssistanceMode.DO)
        self.assertEqual(parse_assistance_mode("nope"), AssistanceMode.DO)
        self.assertEqual(parse_assistance_mode("coach"), AssistanceMode.COACH)


if __name__ == "__main__":
    unittest.main()
