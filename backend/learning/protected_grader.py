"""Protected practice / assessment graders (Master Spec §15.4 / Gate G5 / PR-24).

Deterministic in-process foundations: hidden behavioral cases, mutation inputs,
gold-leak refusal, noncanonical acceptance, and grader-seal integrity.

Does **not** claim S4 Go, attested pilot, claim-eligibility, or full coding-
sandbox E2E. Learner-facing grade payloads never include gold / expected.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional, Sequence

from learning.gates import GateDecision

CandidateFn = Callable[[Any], Any]


@dataclass(frozen=True)
class HiddenCase:
    """Behavioral oracle case — never pasted into the learner prompt surface."""

    case_id: str
    input: Any
    expected: Any


@dataclass(frozen=True)
class ProtectedFixture:
    """Frozen practice/assessment fixture with protected oracles."""

    skill_id: str
    prompt_surface: str
    hidden_cases: tuple[HiddenCase, ...]
    mutations: tuple[HiddenCase, ...] = ()
    gold_tokens: tuple[str, ...] = ()
    item_family: str = ""
    held_out_family: str = ""
    item_version: str = "v1"

    def as_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "prompt_surface": self.prompt_surface,
            "hidden_cases": [asdict(c) for c in self.hidden_cases],
            "mutations": [asdict(c) for c in self.mutations],
            "gold_tokens": list(self.gold_tokens),
            "item_family": self.item_family,
            "held_out_family": self.held_out_family,
            "item_version": self.item_version,
        }


@dataclass(frozen=True)
class GraderSeal:
    """Integrity seal over protected oracle material (not the prompt alone)."""

    grader_hash: str
    skill_id: str
    item_version: str
    hidden_count: int
    mutation_count: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CaseResult:
    case_id: str
    kind: str  # hidden | mutation
    passed: bool
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationReport:
    ok: bool
    baseline_fails: bool
    reference_passes: bool
    mutations_ok: bool
    gold_leaked: bool
    noncanonical_accepted: bool
    seal: Optional[GraderSeal]
    errors: list[str] = field(default_factory=list)
    case_results: list[CaseResult] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "baseline_fails": self.baseline_fails,
            "reference_passes": self.reference_passes,
            "mutations_ok": self.mutations_ok,
            "gold_leaked": self.gold_leaked,
            "noncanonical_accepted": self.noncanonical_accepted,
            "seal": self.seal.as_dict() if self.seal else None,
            "errors": list(self.errors),
            "case_results": [c.as_dict() for c in self.case_results],
            # Learner-facing: never embed gold / expected.
            "gold_exposed": False,
        }


@dataclass
class GradeReport:
    ok: bool
    passed: bool
    blocked: bool
    code: str
    grader_hash: str
    cases_passed: int
    cases_total: int
    errors: list[str] = field(default_factory=list)
    mastery_eligible: bool = False  # practice / formative path never true here

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # Explicit honesty: grade surface must not carry gold/expected.
        d["gold_exposed"] = False
        d["expected_exposed"] = False
        return d


def _canonical_blob(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def freeze_grader(fixture: ProtectedFixture) -> GraderSeal:
    """Hash protected oracle material. Prompt surface alone does not seal."""
    material = {
        "skill_id": fixture.skill_id,
        "item_version": fixture.item_version,
        "hidden_cases": [asdict(c) for c in fixture.hidden_cases],
        "mutations": [asdict(c) for c in fixture.mutations],
        "gold_tokens": list(fixture.gold_tokens),
        "item_family": fixture.item_family,
        "held_out_family": fixture.held_out_family,
    }
    digest = hashlib.sha256(_canonical_blob(material).encode("utf-8")).hexdigest()[:24]
    return GraderSeal(
        grader_hash=digest,
        skill_id=fixture.skill_id,
        item_version=fixture.item_version,
        hidden_count=len(fixture.hidden_cases),
        mutation_count=len(fixture.mutations),
    )


def assert_no_gold_leak(fixture: ProtectedFixture) -> GateDecision:
    """Refuse fixtures that paste gold tokens into the learner prompt."""
    surface = fixture.prompt_surface or ""
    leaked = [tok for tok in fixture.gold_tokens if tok and tok in surface]
    if leaked:
        return GateDecision(
            allowed=False,
            code="gold_leak_in_prompt",
            reason=f"Gold token(s) leaked into prompt_surface: {leaked!r}",
        )
    return GateDecision(allowed=True, code="gold_surface_clean")


def held_out_disjoint(
    practice_families: Sequence[str],
    held_out_family: str,
) -> GateDecision:
    """Assessment family must not overlap recent practice families."""
    families = [str(f) for f in practice_families if f]
    held = str(held_out_family or "")
    if held and held in families:
        return GateDecision(
            allowed=False,
            code="held_out_leakage",
            reason="Assessment family overlaps practice — leakage",
        )
    return GateDecision(allowed=True, code="held_out_disjoint")


def _run_cases(
    fn: CandidateFn,
    cases: Sequence[HiddenCase],
    *,
    kind: str,
) -> list[CaseResult]:
    out: list[CaseResult] = []
    for case in cases:
        try:
            got = fn(case.input)
            passed = got == case.expected
            out.append(
                CaseResult(
                    case_id=case.case_id,
                    kind=kind,
                    passed=passed,
                    error="" if passed else "behavioral_mismatch",
                )
            )
        except Exception as exc:  # noqa: BLE001 — grader must stay fail-closed
            out.append(
                CaseResult(
                    case_id=case.case_id,
                    kind=kind,
                    passed=False,
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
    return out


def _candidate_embeds_gold(candidate_source: str, gold_tokens: Sequence[str]) -> bool:
    text = candidate_source or ""
    return any(tok and tok in text for tok in gold_tokens)


def run_validation_suite(
    fixture: ProtectedFixture,
    *,
    baseline_fn: CandidateFn,
    reference_fn: CandidateFn,
    noncanonical_fn: Optional[CandidateFn] = None,
) -> ValidationReport:
    """Baseline must fail; reference (+ optional noncanonical) must pass.

    Mutations are required when present. Gold must not leak into the prompt.
    """
    errors: list[str] = []
    leak = assert_no_gold_leak(fixture)
    gold_leaked = not leak.allowed
    if gold_leaked:
        errors.append(leak.reason)

    if not fixture.hidden_cases:
        errors.append("protected fixture requires at least one hidden case")

    all_cases = list(fixture.hidden_cases) + list(fixture.mutations)
    baseline_results = _run_cases(baseline_fn, all_cases, kind="baseline")
    reference_results = _run_cases(reference_fn, fixture.hidden_cases, kind="hidden")
    mutation_results = _run_cases(reference_fn, fixture.mutations, kind="mutation")

    baseline_fails = bool(all_cases) and all(not r.passed for r in baseline_results)
    reference_passes = bool(fixture.hidden_cases) and all(
        r.passed for r in reference_results
    )
    if fixture.mutations:
        mutations_ok = all(r.passed for r in mutation_results)
    else:
        mutations_ok = True  # no mutations declared → not a failure

    noncanonical_accepted = False
    noncanonical_results: list[CaseResult] = []
    if noncanonical_fn is not None:
        noncanonical_results = _run_cases(
            noncanonical_fn, all_cases, kind="noncanonical"
        )
        noncanonical_accepted = bool(all_cases) and all(
            r.passed for r in noncanonical_results
        )
        if not noncanonical_accepted:
            errors.append("noncanonical solution failed protected cases")

    if not baseline_fails:
        errors.append("baseline must fail expected tests")
    if not reference_passes:
        errors.append("reference fix must pass hidden cases")
    if fixture.mutations and not mutations_ok:
        errors.append("mutation/alternate-input checks failed")

    ok = (
        not gold_leaked
        and baseline_fails
        and reference_passes
        and mutations_ok
        and (noncanonical_fn is None or noncanonical_accepted)
        and bool(fixture.hidden_cases)
    )
    seal = freeze_grader(fixture) if ok else None
    return ValidationReport(
        ok=ok,
        baseline_fails=baseline_fails,
        reference_passes=reference_passes,
        mutations_ok=mutations_ok,
        gold_leaked=gold_leaked,
        noncanonical_accepted=noncanonical_accepted if noncanonical_fn else True,
        seal=seal,
        errors=errors,
        case_results=baseline_results
        + reference_results
        + mutation_results
        + noncanonical_results,
    )


def grade_attempt(
    fixture: ProtectedFixture,
    *,
    seal: GraderSeal,
    candidate_fn: CandidateFn,
    candidate_source: str = "",
) -> GradeReport:
    """Grade a candidate against hidden + mutation cases without exposing gold.

    Refuses altered graders and hardcoded gold-token submissions.
    """
    live = freeze_grader(fixture)
    if live.grader_hash != seal.grader_hash:
        return GradeReport(
            ok=False,
            passed=False,
            blocked=True,
            code="grader_seal_mismatch",
            grader_hash=seal.grader_hash,
            cases_passed=0,
            cases_total=0,
            errors=["Grader seal mismatch — refuse altered grader"],
            mastery_eligible=False,
        )

    if _candidate_embeds_gold(candidate_source, fixture.gold_tokens):
        return GradeReport(
            ok=False,
            passed=False,
            blocked=True,
            code="hardcoded_gold_refused",
            grader_hash=seal.grader_hash,
            cases_passed=0,
            cases_total=0,
            errors=["Candidate embeds gold token(s) — refuse hardcoded gold"],
            mastery_eligible=False,
        )

    cases = list(fixture.hidden_cases) + list(fixture.mutations)
    results = _run_cases(candidate_fn, fixture.hidden_cases, kind="hidden")
    results += _run_cases(candidate_fn, fixture.mutations, kind="mutation")
    passed_n = sum(1 for r in results if r.passed)
    total = len(results)
    all_pass = bool(cases) and passed_n == total
    return GradeReport(
        ok=True,
        passed=all_pass,
        blocked=False,
        code="graded",
        grader_hash=seal.grader_hash,
        cases_passed=passed_n,
        cases_total=total,
        errors=[r.error for r in results if r.error],
        mastery_eligible=False,
    )
