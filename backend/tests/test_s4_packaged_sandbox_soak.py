"""S4 packaged coding-sandbox soak foundations (Wave79) — §15.4 / TC-0337.

Oracles (8):
1. Injectable sandbox runner refused for soak honesty
2. Clean pattern → generate + install-ok + correct pass / wrong fail (real runner)
3. Never mastery_eligible / no gold-expected leak on soak payload
4. Broken sandbox install (forbidden import) → sandbox_install_failed (TC-0337)
5. Gold token still refused on packaged grade path
6. Mine fixture grant → soak; live_product_mining stays false
7. Generation without packaged soak still works; uses_packaged_sandbox flag honesty
8. Claim catalog heldout_grader_negatives stays attested:false + pilot unattested

Does **not** claim S4 Go, attested pilot, claim-eligibility flip, live product
mining E2E, or NSIS/installer packaged soak.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from learning.consent import ConsentStore
from learning.practice_generator import PatternSource, PracticeGenerator
from learning.protected_grader import HiddenCase
from learning.repo_mining import MiningGrant
from learning.sandbox_soak import PracticeSandboxSoak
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


def _clean_source() -> PatternSource:
    return PatternSource(
        skill_id="coding.add",
        issue_summary="Historical add bug: solve returned None.",
        baseline_source="def solve(a, b):\n    return None\n",
        reference_source="def solve(a, b):\n    return a + b\n",
        hidden_cases=_add_cases(),
        mutations=_mut_cases(),
        gold_tokens=("__GOLD_EXPECTED_42__",),
        entry_name="solve",
        source_kind="synthetic",
        approved=True,
    )


def _broken_install_source() -> PatternSource:
    # Host in-process validation can still succeed; packaged sandbox refuses
    # ``subprocess`` import (TC-0337 adjacency).
    return PatternSource(
        skill_id="coding.add",
        issue_summary="Pattern that cannot install in clean sandbox.",
        baseline_source="def solve(a, b):\n    return None\n",
        reference_source=(
            "import subprocess  # noqa: F401 — forbidden in sandbox worker\n"
            "def solve(a, b):\n"
            "    return a + b\n"
        ),
        hidden_cases=_add_cases(),
        mutations=_mut_cases(),
        gold_tokens=("__GOLD_EXPECTED_42__",),
        entry_name="solve",
        source_kind="synthetic",
        approved=True,
    )


def _write_clean_pattern(repo: Path) -> Path:
    patterns = repo / "patterns" / "add_bug"
    patterns.mkdir(parents=True, exist_ok=True)
    (patterns / "baseline.py").write_text(
        "def solve(a, b):\n    return None\n",
        encoding="utf-8",
    )
    (patterns / "reference.py").write_text(
        "def solve(a, b):\n    return a + b\n",
        encoding="utf-8",
    )
    meta = {
        "skill_id": "coding.add",
        "issue_summary": "Historical add bug: solve returned None.",
        "entry_name": "solve",
        "approved": True,
        "item_family": "practice:coding.add",
        "held_out_family": "assess:coding.add:v1",
        "item_version": "v1",
        "gold_tokens": ["__GOLD_EXPECTED_42__"],
        "hidden_cases": [
            {"case_id": "h1", "input": [2, 3], "expected": 5},
            {"case_id": "h2", "input": [-1, 4], "expected": 3},
        ],
        "mutations": [
            {"case_id": "m1", "input": [10, 20], "expected": 30},
            {"case_id": "m2", "input": [0, 0], "expected": 0},
        ],
    }
    (patterns / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return patterns


def _fake_runner(language: str, code: str, timeout_sec: float) -> dict:
    return {"ok": True, "stdout": "__PRACTICE_RESULTS__[]", "run_id": "fake"}


class TestS4PackagedSandboxSoak(unittest.TestCase):
    def test_injectable_runner_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = LearningStore(root=root / "learning")
            consents = ConsentStore(path=root / "consent.json")
            gen = PracticeGenerator(
                store=store, consents=consents, sandbox_runner=_fake_runner
            )
            with self.assertRaises(ValueError):
                PracticeSandboxSoak(store=store, consents=consents, generator=gen)

    def test_packaged_soak_accept_and_reject(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            soak = PracticeSandboxSoak(store=store, consents=consents)
            self.assertTrue(soak.generator.uses_packaged_sandbox)
            report = soak.run(owner_id="u1", scope_id="s1", source=_clean_source())
            self.assertTrue(report.ok, report.errors)
            self.assertEqual(report.code, "packaged_sandbox_soak_ok")
            self.assertTrue(report.packaged_sandbox_soak)
            self.assertFalse(report.live_product_mining)
            self.assertFalse(report.mastery_eligible)
            self.assertTrue(report.install and report.install.get("ok"))
            self.assertTrue(report.grade_correct and report.grade_correct.get("passed"))
            self.assertTrue(report.grade_wrong and report.grade_wrong.get("ok"))
            self.assertFalse(report.grade_wrong.get("passed"))
            blob = json.dumps(report.as_dict())
            self.assertNotIn("__GOLD_EXPECTED_42__", blob)
            self.assertNotIn('"expected":', blob)

    def test_soak_never_mastery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            report = PracticeSandboxSoak(store=store, consents=consents).run(
                owner_id="u1", scope_id="s1", source=_clean_source()
            )
            self.assertTrue(report.ok, report.errors)
            d = report.as_dict()
            self.assertFalse(d["mastery_eligible"])
            self.assertFalse(d["gold_exposed"])
            self.assertFalse(d["expected_exposed"])
            self.assertFalse(d["generation"]["mastery_eligible"])
            self.assertFalse(d["grade_correct"]["mastery_eligible"])

    def test_broken_install_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            soak = PracticeSandboxSoak(store=store, consents=consents)
            # In-process generate may still succeed.
            gen = soak.generator.generate(
                owner_id="u1", scope_id="s1", source=_broken_install_source()
            )
            self.assertTrue(gen.ok, gen.errors)
            install = soak.validate_install(gen)
            self.assertFalse(install.get("ok"))
            self.assertEqual(install.get("code"), "sandbox_install_failed")
            report = soak.run(owner_id="u1", scope_id="s1", source=_broken_install_source())
            self.assertFalse(report.ok)
            self.assertEqual(report.code, "sandbox_install_failed")
            self.assertFalse(report.mastery_eligible)

    def test_packaged_gold_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            soak = PracticeSandboxSoak(store=store, consents=consents)
            gen = soak.generator.generate(
                owner_id="u1", scope_id="s1", source=_clean_source()
            )
            self.assertTrue(gen.ok, gen.errors)
            entry = gen.entry_name
            grade = soak.generator.grade_in_sandbox(
                gen.item,
                fixture=gen.fixture,
                seal_hash=gen.report.seal.grader_hash,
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

    def test_mine_then_soak_not_live_mining(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            _write_clean_pattern(repo)
            consents = ConsentStore(path=root / "consent.json")
            consents.enroll(owner_id="u1", scope_id="s1")
            store = LearningStore(root=root / "learning")
            soak = PracticeSandboxSoak(store=store, consents=consents)
            out = soak.mine_and_soak(
                owner_id="u1",
                scope_id="s1",
                grant=MiningGrant(root=str(repo), approved=True),
            )
            self.assertTrue(out["ok"], out)
            self.assertTrue(out["packaged_sandbox_soak"])
            self.assertFalse(out["live_product_mining"])
            self.assertFalse(out["mastery_eligible"])
            self.assertFalse(out["mine"]["live_mining"])

    def test_uses_packaged_sandbox_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = LearningStore(root=root / "learning")
            consents = ConsentStore(path=root / "consent.json")
            default = PracticeGenerator(store=store, consents=consents)
            injected = PracticeGenerator(
                store=store, consents=consents, sandbox_runner=_fake_runner
            )
            self.assertTrue(default.uses_packaged_sandbox)
            self.assertFalse(injected.uses_packaged_sandbox)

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
        pilot = (
            Path(__file__).resolve().parents[2]
            / "docs"
            / "architecture"
            / "learning-pilot-protocol.yaml"
        )
        pdoc = yaml.safe_load(pilot.read_text(encoding="utf-8"))
        self.assertFalse((pdoc.get("results") or {}).get("attested"))


if __name__ == "__main__":
    unittest.main()
