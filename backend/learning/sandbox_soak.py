"""Packaged coding-sandbox soak for practice items (§15.4 / TC-0337 adjacency).

Wave79 — unit-proven foundations, **not** S4 Go:

  PracticeGenerator (default ``run_sandboxed_code`` runner) →
  generate validated item → install-validate reference in clean sandbox →
  grade correct / incorrect candidates via the same packaged runner.

Does **not** claim attested pilot, claim-eligibility attestation, live
historical-repo mining product E2E, or packaged installer/NSIS soak.
Injectable runners are refused for soak honesty.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from learning.consent import ConsentStore
from learning.practice_generator import (
    GenerationResult,
    PatternSource,
    PracticeGenerator,
)
from learning.repo_mining import HistoricalRepoMiner, MiningGrant
from learning.store import LearningStore

_WRONG_BODY = "    return None\n"


def _redact_generation_public(gen: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Learner-facing soak dump: no gold tokens / expected oracles."""
    if not isinstance(gen, dict):
        return gen
    out = dict(gen)
    out["gold_exposed"] = False
    fixture = out.get("fixture")
    if isinstance(fixture, dict):
        fx = dict(fixture)
        fx["gold_tokens"] = []
        cases = []
        for row in list(fx.get("hidden_cases") or []):
            if isinstance(row, dict):
                cases.append({"case_id": row.get("case_id"), "input": row.get("input")})
        fx["hidden_cases"] = cases
        muts = []
        for row in list(fx.get("mutations") or []):
            if isinstance(row, dict):
                muts.append({"case_id": row.get("case_id"), "input": row.get("input")})
        fx["mutations"] = muts
        out["fixture"] = fx
    report = out.get("report")
    if isinstance(report, dict):
        rp = dict(report)
        rp["gold_exposed"] = False
        # Drop per-case expected leakage from public soak view.
        cleaned = []
        for row in list(rp.get("case_results") or []):
            if isinstance(row, dict):
                cleaned.append(
                    {
                        "case_id": row.get("case_id"),
                        "kind": row.get("kind"),
                        "passed": row.get("passed"),
                        "error": row.get("error"),
                    }
                )
        rp["case_results"] = cleaned
        out["report"] = rp
    return out


@dataclass
class SoakReport:
    ok: bool
    blocked: bool
    code: str
    generation: Optional[dict[str, Any]] = None
    install: Optional[dict[str, Any]] = None
    grade_correct: Optional[dict[str, Any]] = None
    grade_wrong: Optional[dict[str, Any]] = None
    errors: list[str] = field(default_factory=list)
    packaged_sandbox_soak: bool = True
    live_product_mining: bool = False
    mastery_eligible: bool = False
    runner: str = "packaged_default"

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "blocked": self.blocked,
            "code": self.code,
            "generation": _redact_generation_public(self.generation),
            "install": self.install,
            "grade_correct": self.grade_correct,
            "grade_wrong": self.grade_wrong,
            "errors": list(self.errors),
            "packaged_sandbox_soak": True,
            "live_product_mining": False,
            "mastery_eligible": False,
            "gold_exposed": False,
            "expected_exposed": False,
            "runner": self.runner,
        }


class PracticeSandboxSoak:
    """Real coding-sandbox soak (default runner only)."""

    def __init__(
        self,
        *,
        store: Optional[LearningStore] = None,
        consents: Optional[ConsentStore] = None,
        generator: Optional[PracticeGenerator] = None,
    ):
        self.store = store or LearningStore()
        self.consents = consents or ConsentStore()
        if generator is not None:
            if not generator.uses_packaged_sandbox:
                raise ValueError(
                    "PracticeSandboxSoak requires the packaged default sandbox runner; "
                    "injectable runners are refused for soak honesty"
                )
            self.generator = generator
        else:
            # Default constructor binds the packaged ``run_sandboxed_code`` runner.
            self.generator = PracticeGenerator(
                store=self.store,
                consents=self.consents,
            )

    def validate_install(
        self,
        generation: GenerationResult,
        *,
        timeout_sec: float = 20.0,
    ) -> dict[str, Any]:
        """TC-0337 adjacency: reference must execute cleanly in the packaged sandbox.

        In-process validation alone is not enough — refuse items that fail to
        install / run under ``run_sandboxed_code``.
        """
        if not generation.ok or generation.item is None or generation.fixture is None:
            return {
                "ok": False,
                "blocked": True,
                "code": "generation_not_ready",
                "error": "Validated generation required before sandbox install",
                "mastery_eligible": False,
            }
        if not generation.report or not generation.report.seal:
            return {
                "ok": False,
                "blocked": True,
                "code": "missing_grader_seal",
                "error": "Grader seal required for install validation",
                "mastery_eligible": False,
            }
        entry = generation.entry_name or "solve"
        ref = generation.reference_source
        if not (ref or "").strip():
            return {
                "ok": False,
                "blocked": True,
                "code": "missing_reference_source",
                "error": "Novelized reference source missing from generation",
                "mastery_eligible": False,
            }

        grade = self.generator.grade_in_sandbox(
            generation.item,
            fixture=generation.fixture,
            seal_hash=generation.report.seal.grader_hash,
            candidate_source=ref,
            entry=entry,
            timeout_sec=timeout_sec,
        )
        if grade.get("blocked") and grade.get("code") == "sandbox_exec_failed":
            return {
                "ok": False,
                "blocked": True,
                "code": "sandbox_install_failed",
                "error": str(grade.get("error") or "reference failed to run in sandbox"),
                "mastery_eligible": False,
                "sandbox_code": grade.get("code"),
            }
        if not grade.get("ok") or not grade.get("passed"):
            return {
                "ok": False,
                "blocked": True,
                "code": "sandbox_install_failed",
                "error": "Reference did not pass packaged sandbox cases",
                "mastery_eligible": False,
                "grade": {
                    "ok": grade.get("ok"),
                    "passed": grade.get("passed"),
                    "code": grade.get("code"),
                    "errors": list(grade.get("errors") or []),
                },
            }
        return {
            "ok": True,
            "blocked": False,
            "code": "sandbox_install_ok",
            "mastery_eligible": False,
            "cases_passed": grade.get("cases_passed"),
            "cases_total": grade.get("cases_total"),
            "sandbox_run_id": grade.get("sandbox_run_id"),
            "runner": "packaged_default",
        }

    def run(
        self,
        *,
        owner_id: str,
        scope_id: str,
        source: PatternSource,
        timeout_sec: float = 20.0,
    ) -> SoakReport:
        """Generate → install-validate → grade correct/wrong via packaged sandbox."""
        if not self.generator.uses_packaged_sandbox:
            return SoakReport(
                ok=False,
                blocked=True,
                code="injectable_runner_refused",
                errors=["Soak refuses injectable sandbox runners"],
            )

        generation = self.generator.generate(
            owner_id=owner_id, scope_id=scope_id, source=source
        )
        gen_dict = generation.as_dict()
        if not generation.ok:
            return SoakReport(
                ok=False,
                blocked=True,
                code=generation.code or "generation_failed",
                generation=gen_dict,
                errors=list(generation.errors),
            )

        install = self.validate_install(generation, timeout_sec=timeout_sec)
        if not install.get("ok"):
            return SoakReport(
                ok=False,
                blocked=True,
                code=str(install.get("code") or "sandbox_install_failed"),
                generation=gen_dict,
                install=install,
                errors=[str(install.get("error") or "sandbox install failed")],
            )

        assert generation.item is not None
        assert generation.fixture is not None
        assert generation.report is not None and generation.report.seal is not None
        entry = generation.entry_name
        seal = generation.report.seal.grader_hash

        good = self.generator.grade_in_sandbox(
            generation.item,
            fixture=generation.fixture,
            seal_hash=seal,
            candidate_source=generation.reference_source,
            entry=entry,
            timeout_sec=timeout_sec,
        )
        wrong_src = f"def {entry}(a, b):\n{_WRONG_BODY}"
        bad = self.generator.grade_in_sandbox(
            generation.item,
            fixture=generation.fixture,
            seal_hash=seal,
            candidate_source=wrong_src,
            entry=entry,
            timeout_sec=timeout_sec,
        )

        errors: list[str] = []
        if not (good.get("ok") and good.get("passed")):
            errors.append("correct candidate did not pass packaged sandbox grade")
        if not bad.get("ok") or bad.get("passed"):
            errors.append("wrong candidate must fail packaged sandbox grade")
        if good.get("mastery_eligible") or bad.get("mastery_eligible"):
            errors.append("practice soak must never set mastery_eligible")
        if good.get("gold_exposed") or good.get("expected_exposed"):
            errors.append("learner grade payload leaked gold/expected")

        ok = not errors
        return SoakReport(
            ok=ok,
            blocked=not ok,
            code="packaged_sandbox_soak_ok" if ok else "packaged_sandbox_soak_failed",
            generation=gen_dict,
            install=install,
            grade_correct=good,
            grade_wrong=bad,
            errors=errors,
        )

    def mine_and_soak(
        self,
        *,
        owner_id: str,
        scope_id: str,
        grant: MiningGrant,
        timeout_sec: float = 20.0,
    ) -> dict[str, Any]:
        """Fixture-grant mine → first pattern → packaged sandbox soak.

        ``live_product_mining`` stays false (fixture grant ≠ live product mining).
        """
        miner = HistoricalRepoMiner(store=self.store, consents=self.consents)
        mined = miner.mine(owner_id=owner_id, scope_id=scope_id, grant=grant)
        if not mined.ok or not mined.candidates:
            return {
                "ok": False,
                "blocked": True,
                "code": "mine_failed",
                "errors": list(mined.errors) or ["no mine candidates"],
                "packaged_sandbox_soak": True,
                "live_product_mining": False,
                "mastery_eligible": False,
                "mine": mined.as_dict(),
            }
        src = mined.candidates[0].source
        if src is None:
            return {
                "ok": False,
                "blocked": True,
                "code": "mine_candidate_empty",
                "errors": ["mine candidate missing PatternSource"],
                "packaged_sandbox_soak": True,
                "live_product_mining": False,
                "mastery_eligible": False,
                "mine": mined.as_dict(),
            }
        soak = self.run(
            owner_id=owner_id,
            scope_id=scope_id,
            source=src,
            timeout_sec=timeout_sec,
        )
        out = soak.as_dict()
        out["mine"] = mined.as_dict()
        out["live_product_mining"] = False
        return out


def soak_practice(
    *,
    owner_id: str,
    scope_id: str,
    source: PatternSource,
    store: Optional[LearningStore] = None,
    consents: Optional[ConsentStore] = None,
    timeout_sec: float = 20.0,
) -> SoakReport:
    return PracticeSandboxSoak(store=store, consents=consents).run(
        owner_id=owner_id,
        scope_id=scope_id,
        source=source,
        timeout_sec=timeout_sec,
    )
