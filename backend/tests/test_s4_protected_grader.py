"""S4 protected grader foundations (Wave75) — Master Spec §15.4 / Gate G5 / PR-24.

Oracles (8):
1. Gold token in prompt_surface refuses validation
2. Baseline fail + reference pass + mutations → sealed validated item
3. Noncanonical correct solution accepted by validation suite
4. Hardcoded gold in candidate_source refused at grade time
5. Altered grader seal refused at grade time
6. Grade payload does not expose gold / expected
7. Practice create_from_protected never mastery_eligible; mixed authorship excludes mastery
8. Claim catalog heldout_grader_negatives stays attested:false (honesty)

Does **not** claim S4 Go, attested pilot, claim-eligibility flip, or sandbox E2E.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from learning.assess import AssessmentService
from learning.consent import ConsentStore
from learning.practice import PracticeService
from learning.protected_grader import (
    HiddenCase,
    ProtectedFixture,
    freeze_grader,
    grade_attempt,
    run_validation_suite,
)


def _sum_fixture(*, leak_gold: bool = False) -> ProtectedFixture:
    prompt = "Implement add(a, b) that returns the sum."
    if leak_gold:
        prompt = prompt + " Hint gold: __GOLD_EXPECTED_42__"
    return ProtectedFixture(
        skill_id="coding.add",
        prompt_surface=prompt,
        hidden_cases=(
            HiddenCase(case_id="h1", input=(2, 3), expected=5),
            HiddenCase(case_id="h2", input=(-1, 4), expected=3),
        ),
        mutations=(
            HiddenCase(case_id="m1", input=(10, 20), expected=30),
            HiddenCase(case_id="m2", input=(0, 0), expected=0),
        ),
        gold_tokens=("__GOLD_EXPECTED_42__",),
        item_family="practice:coding.add",
        held_out_family="assess:coding.add:v1",
        item_version="v1",
    )


def _baseline(_inp):
    return None


def _reference(inp):
    a, b = inp
    return a + b


def _noncanonical(inp):
    # Alternate correct: sum via loop (behavioral equivalent).
    a, b = inp
    total = 0
    for n in (a, b):
        total += n
    return total


def _wrong(inp):
    a, b = inp
    return a * b


class ProtectedGraderTests(unittest.TestCase):
    def test_gold_leak_in_prompt_refuses(self) -> None:
        fixture = _sum_fixture(leak_gold=True)
        report = run_validation_suite(
            fixture, baseline_fn=_baseline, reference_fn=_reference
        )
        self.assertFalse(report.ok)
        self.assertTrue(report.gold_leaked)
        self.assertIsNone(report.seal)
        self.assertTrue(any("Gold" in e or "gold" in e.lower() for e in report.errors))

    def test_baseline_reference_mutations_seal_item(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            from learning.store import LearningStore

            store = LearningStore(root=root / "learning")
            svc = PracticeService(store=store, consents=consents)
            fixture = _sum_fixture()
            item, report = svc.create_from_protected(
                owner_id="u1",
                scope_id="s1",
                fixture=fixture,
                baseline_fn=_baseline,
                reference_fn=_reference,
            )
            self.assertTrue(report.ok)
            self.assertTrue(report.baseline_fails)
            self.assertTrue(report.reference_passes)
            self.assertTrue(report.mutations_ok)
            self.assertFalse(report.gold_leaked)
            self.assertIsNotNone(report.seal)
            self.assertTrue(item.validated)
            self.assertEqual(item.grader_hash, report.seal.grader_hash)
            self.assertFalse(item.as_dict()["mastery_eligible"])

    def test_noncanonical_accepted(self) -> None:
        fixture = _sum_fixture()
        report = run_validation_suite(
            fixture,
            baseline_fn=_baseline,
            reference_fn=_reference,
            noncanonical_fn=_noncanonical,
        )
        self.assertTrue(report.ok)
        self.assertTrue(report.noncanonical_accepted)

    def test_hardcoded_gold_refused(self) -> None:
        fixture = _sum_fixture()
        seal = freeze_grader(fixture)
        report = grade_attempt(
            fixture,
            seal=seal,
            candidate_fn=_reference,
            candidate_source="return __GOLD_EXPECTED_42__",
        )
        self.assertTrue(report.blocked)
        self.assertEqual(report.code, "hardcoded_gold_refused")
        self.assertFalse(report.passed)
        self.assertFalse(report.mastery_eligible)

    def test_altered_grader_seal_refused(self) -> None:
        fixture = _sum_fixture()
        seal = freeze_grader(fixture)
        from learning.protected_grader import GraderSeal

        bad = GraderSeal(
            grader_hash="0" * 24,
            skill_id=seal.skill_id,
            item_version=seal.item_version,
            hidden_count=seal.hidden_count,
            mutation_count=seal.mutation_count,
        )
        report = grade_attempt(fixture, seal=bad, candidate_fn=_reference)
        self.assertTrue(report.blocked)
        self.assertEqual(report.code, "grader_seal_mismatch")

    def test_grade_payload_hides_gold(self) -> None:
        fixture = _sum_fixture()
        seal = freeze_grader(fixture)
        report = grade_attempt(fixture, seal=seal, candidate_fn=_reference)
        self.assertTrue(report.ok)
        self.assertTrue(report.passed)
        blob = report.as_dict()
        self.assertFalse(blob.get("gold_exposed"))
        self.assertFalse(blob.get("expected_exposed"))
        text = str(blob)
        self.assertNotIn("__GOLD_EXPECTED_42__", text)
        self.assertNotIn("'expected'", text)
        # Wrong candidate fails without leaking expected values.
        bad = grade_attempt(fixture, seal=seal, candidate_fn=_wrong)
        self.assertTrue(bad.ok)
        self.assertFalse(bad.passed)
        self.assertNotIn("__GOLD_EXPECTED_42__", str(bad.as_dict()))

    def test_practice_never_mastery_and_mixed_authorship(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            from learning.store import LearningStore

            store = LearningStore(root=root / "learning")
            practice = PracticeService(store=store, consents=consents)
            fixture = _sum_fixture()
            item, report = practice.create_from_protected(
                owner_id="u1",
                scope_id="s1",
                fixture=fixture,
                baseline_fn=_baseline,
                reference_fn=_reference,
            )
            grade = practice.grade_protected(
                item,
                fixture=fixture,
                seal_hash=report.seal.grader_hash,
                candidate_fn=_reference,
            )
            self.assertTrue(grade["ok"])
            self.assertTrue(grade["passed"])
            self.assertFalse(grade["mastery_eligible"])
            self.assertFalse(grade["gold_exposed"])

            assess = AssessmentService(store=store, consents=consents)
            mixed = assess.score(
                owner_id="u1",
                scope_id="s1",
                skill_id="coding.add",
                item_version="v1",
                oracle="protected",
                passed=True,
                authorship="mixed",
                independence="verified_within_platform",
                held_out_family="assess:coding.add:v1",
                practice_families=["practice:coding.add"],
            )
            self.assertFalse(mixed.mastery_eligible)
            self.assertIn("mixed", mixed.mastery_block_reason.lower())
            self.assertEqual(mixed.uncertainty.get("calibration"), "unreliable_below_5")
            self.assertTrue(mixed.uncertainty.get("held_out_disjoint"))

    def test_claim_catalog_heldout_still_unattested(self) -> None:
        import yaml

        path = (
            Path(__file__).resolve().parents[2]
            / "docs"
            / "architecture"
            / "learning-claim-eligibility.yaml"
        )
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        catalog = doc.get("evidence_catalog") or []
        row = next(r for r in catalog if r.get("id") == "heldout_grader_negatives")
        self.assertFalse(row.get("attested"))
        # Foundations deepen ≠ attestation flip.
        self.assertEqual(doc.get("default_decision"), "deny")


if __name__ == "__main__":
    unittest.main()
