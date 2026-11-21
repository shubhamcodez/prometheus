"""S4 coding practice generator foundations (Wave76) — §15.4 / PR-24.

Oracles (8):
1. Unapproved / forbidden source class refused
2. Secrets + private identifiers stripped (email / home path / api key)
3. Consent required for generate
4. Clean approved pattern → validated practice item (never mastery_eligible)
5. Baseline that accidentally passes refuses validation
6. Gold token in candidate refused on sandbox grade path
7. Sandbox grade (injectable runner) accepts correct / rejects wrong
8. Claim catalog heldout_grader_negatives stays attested:false (honesty)

Does **not** claim S4 Go, attested pilot, claim-eligibility flip, or live
historical-repo mining product E2E.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from learning.consent import ConsentStore
from learning.gates import LearningDenied
from learning.practice_generator import (
    PatternSource,
    PracticeGenerator,
    parse_sandbox_results,
    refuse_unsafe_source,
    sanitize_pattern_text,
)
from learning.protected_grader import HiddenCase
from learning.store import LearningStore


def _add_cases() -> tuple[HiddenCase, ...]:
    return (
        HiddenCase(case_id="h1", input=[2, 3], expected=5),
        HiddenCase(case_id="h2", input=[-1, 4], expected=3),
    )


def _mut_cases() -> tuple[HiddenCase, ...]:
    return (
        HiddenCase(case_id="m1", input=[10, 20], expected=30),
        HiddenCase(case_id="m2", input=[0, 0], expected=0),
    )


def _clean_source(*, approved: bool = True, leak_secret: bool = False) -> PatternSource:
    baseline = (
        "def solve(a, b):\n"
        "    return None\n"
    )
    reference = (
        "def solve(a, b):\n"
        "    return a + b\n"
    )
    issue = "Historical add bug: solve returned None."
    if leak_secret:
        issue = (
            "Bug for user jane.doe@acme.example at C:\\Users\\janedoe\\proj; "
            "api_key=sk_live_SUPERSECRETVALUE99"
        )
        baseline = (
            'def solve(a, b):\n'
            '    # path C:\\Users\\janedoe\\proj\n'
            '    return None\n'
        )
    return PatternSource(
        skill_id="coding.add",
        issue_summary=issue,
        baseline_source=baseline,
        reference_source=reference,
        hidden_cases=_add_cases(),
        mutations=_mut_cases(),
        gold_tokens=("__GOLD_EXPECTED_42__",),
        entry_name="solve",
        source_kind="historical_approved" if approved else "synthetic",
        approved=approved,
        item_family="practice:coding.add",
        held_out_family="assess:coding.add:v1",
    )


def _fake_sandbox_runner(_language: str, code: str, _timeout: float) -> dict:
    """In-process stand-in for coding sandbox — captures harness JSON marker."""
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    ns: dict = {}
    try:
        with redirect_stdout(buf):
            exec(compile(code, "<fake_sandbox>", "exec"), ns, ns)  # noqa: S102
        return {"ok": True, "stdout": buf.getvalue(), "run_id": "fake1"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


class PracticeGeneratorTests(unittest.TestCase):
    def test_unapproved_and_forbidden_refused(self) -> None:
        src = _clean_source(approved=False)
        d = refuse_unsafe_source(src)
        self.assertFalse(d.allowed)
        self.assertEqual(d.code, "pattern_not_approved")

        bad = PatternSource(
            skill_id="coding.x",
            issue_summary="Contains patient medical record PHI details",
            baseline_source="def solve(x):\n    return x\n",
            reference_source="def solve(x):\n    return x\n",
            hidden_cases=(HiddenCase(case_id="h1", input=1, expected=1),),
            approved=True,
            source_kind="historical_approved",
        )
        d2 = refuse_unsafe_source(bad)
        self.assertFalse(d2.allowed)
        self.assertEqual(d2.code, "forbidden_source_class")

    def test_sanitize_strips_secrets_and_private_ids(self) -> None:
        raw = (
            "Contact jane.doe@acme.example at C:\\Users\\janedoe\\work; "
            "api_key = sk-abcdefghijklmnopqrstuv"
        )
        report = sanitize_pattern_text(raw)
        self.assertTrue(report.ok)
        self.assertIn("secrets_or_emails", report.stripped)
        self.assertIn("home_paths", report.stripped)
        self.assertNotIn("jane.doe@acme.example", report.text)
        self.assertNotIn("janedoe", report.text)
        self.assertIn("/practice/workspace", report.text)
        self.assertNotIn("sk-abcdefghijklmnopqrstuv", report.text)

    def test_consent_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            store = LearningStore(root=root / "learning")
            gen = PracticeGenerator(store=store, consents=consents)
            with self.assertRaises(LearningDenied):
                gen.generate(owner_id="u1", scope_id="s1", source=_clean_source())

    def test_generate_validated_never_mastery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            gen = PracticeGenerator(store=store, consents=consents)
            result = gen.generate(
                owner_id="u1", scope_id="s1", source=_clean_source(leak_secret=True)
            )
            self.assertTrue(result.ok, result.errors)
            self.assertFalse(result.blocked)
            self.assertIsNotNone(result.item)
            self.assertTrue(result.item.validated)
            self.assertFalse(result.item.as_dict()["mastery_eligible"])
            self.assertFalse(result.as_dict()["mastery_eligible"])
            self.assertFalse(result.as_dict()["gold_exposed"])
            self.assertIn("secrets_or_emails", result.sanitize["issue"]["stripped"])
            # Novel entry name — not the original `solve`.
            self.assertIn("practice_", result.fixture.prompt_surface)
            self.assertNotIn("jane.doe@", result.fixture.prompt_surface)

    def test_passing_baseline_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            gen = PracticeGenerator(store=store, consents=consents)
            src = PatternSource(
                skill_id="coding.add",
                issue_summary="Already fixed pattern",
                baseline_source="def solve(a, b):\n    return a + b\n",
                reference_source="def solve(a, b):\n    return a + b\n",
                hidden_cases=_add_cases(),
                mutations=_mut_cases(),
                approved=True,
                source_kind="synthetic",
            )
            result = gen.generate(owner_id="u1", scope_id="s1", source=src)
            self.assertFalse(result.ok)
            self.assertTrue(result.blocked)
            self.assertEqual(result.code, "validation_failed")
            self.assertTrue(any("baseline" in e.lower() for e in result.errors))

    def test_sandbox_gold_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            gen = PracticeGenerator(
                store=store, consents=consents, sandbox_runner=_fake_sandbox_runner
            )
            result = gen.generate(owner_id="u1", scope_id="s1", source=_clean_source())
            self.assertTrue(result.ok)
            # Entry was novelized — extract from prompt.
            import re

            m = re.search(r"Implement `([^`]+)`", result.fixture.prompt_surface)
            self.assertIsNotNone(m)
            entry = m.group(1)
            grade = gen.grade_in_sandbox(
                result.item,
                fixture=result.fixture,
                seal_hash=result.report.seal.grader_hash,
                candidate_source=(
                    f"def {entry}(a, b):\n"
                    "    return '__GOLD_EXPECTED_42__'\n"
                ),
                entry=entry,
            )
            self.assertTrue(grade["blocked"])
            self.assertEqual(grade["code"], "hardcoded_gold_refused")
            self.assertFalse(grade["mastery_eligible"])
            self.assertFalse(grade["gold_exposed"])

    def test_sandbox_grade_accept_and_reject(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            gen = PracticeGenerator(
                store=store, consents=consents, sandbox_runner=_fake_sandbox_runner
            )
            result = gen.generate(owner_id="u1", scope_id="s1", source=_clean_source())
            self.assertTrue(result.ok)
            import re

            entry = re.search(r"Implement `([^`]+)`", result.fixture.prompt_surface).group(1)
            good = gen.grade_in_sandbox(
                result.item,
                fixture=result.fixture,
                seal_hash=result.report.seal.grader_hash,
                candidate_source=f"def {entry}(a, b):\n    return a + b\n",
                entry=entry,
            )
            self.assertTrue(good["ok"])
            self.assertTrue(good["passed"])
            self.assertEqual(good["code"], "graded_sandbox")
            self.assertFalse(good["mastery_eligible"])
            self.assertFalse(good["expected_exposed"])
            self.assertNotIn('"expected":', json.dumps(good))
            self.assertNotIn("__GOLD_EXPECTED_42__", json.dumps(good))

            bad = gen.grade_in_sandbox(
                result.item,
                fixture=result.fixture,
                seal_hash=result.report.seal.grader_hash,
                candidate_source=f"def {entry}(a, b):\n    return a * b\n",
                entry=entry,
            )
            self.assertTrue(bad["ok"])
            self.assertFalse(bad["passed"])
            self.assertFalse(bad["mastery_eligible"])

            # Harness marker parse helper.
            rows = parse_sandbox_results(
                '__PRACTICE_RESULTS__[{"case_id":"h1","ok":true,"got":5}]'
            )
            self.assertEqual(rows[0]["got"], 5)

    def test_claim_catalog_still_unattested(self) -> None:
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
        self.assertEqual(doc.get("default_decision"), "deny")


if __name__ == "__main__":
    unittest.main()
