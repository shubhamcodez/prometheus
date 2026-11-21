"""Validated practice tasks — graded but never strong mastery evidence (§15.1/15.4)."""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from learning.consent import ConsentStore
from learning.gates import LearningDenied, require_consent
from learning.protected_grader import (
    CandidateFn,
    ProtectedFixture,
    ValidationReport,
    grade_attempt,
    run_validation_suite,
)
from learning.store import LearningStore


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class PracticeItem:
    item_id: str
    skill_id: str
    prompt: str
    baseline_fails: bool
    reference_passes: bool
    grader_hash: str
    sanitized: bool
    held_out_family: str
    mutations_ok: bool
    owner_id: str
    scope_id: str
    consent_id: str
    created_at: str
    gold_leaked: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def validated(self) -> bool:
        return (
            self.baseline_fails
            and self.reference_passes
            and self.sanitized
            and self.mutations_ok
            and not self.gold_leaked
            and not self.errors
        )

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["validated"] = self.validated
        d["mastery_eligible"] = False  # practice never counts as independent mastery
        return d


def _grader_hash(skill_id: str, prompt: str, oracle: str) -> str:
    blob = f"{skill_id}\n{prompt}\n{oracle}".encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:24]


class PracticeService:
    def __init__(
        self,
        *,
        store: Optional[LearningStore] = None,
        consents: Optional[ConsentStore] = None,
    ):
        self.store = store or LearningStore()
        self.consents = consents or ConsentStore()

    def create_item(
        self,
        *,
        owner_id: str,
        scope_id: str,
        skill_id: str,
        prompt: str,
        oracle: str,
        baseline_fails: bool,
        reference_passes: bool,
        sanitized: bool = True,
        held_out_family: str = "",
        mutations_ok: bool = True,
        gold_leaked: bool = False,
    ) -> PracticeItem:
        consent = self.consents.get_active(owner_id, scope_id)
        decision = require_consent(consent is not None, action="practice")
        if not decision.allowed:
            raise LearningDenied(decision.reason, code=decision.code)

        errors: list[str] = []
        if not sanitized:
            errors.append("source not sanitized — refuse persistent practice item")
        if gold_leaked:
            errors.append("gold leakage detected — refuse practice item")
        if not baseline_fails:
            errors.append("baseline must fail expected tests")
        if not reference_passes:
            errors.append("reference fix must pass")
        if not mutations_ok:
            errors.append("mutation/alternate-input checks failed")

        item = PracticeItem(
            item_id=uuid.uuid4().hex[:16],
            skill_id=skill_id,
            prompt=prompt,
            baseline_fails=baseline_fails,
            reference_passes=reference_passes,
            grader_hash=_grader_hash(skill_id, prompt, oracle),
            sanitized=sanitized,
            held_out_family=held_out_family or f"practice:{skill_id}",
            mutations_ok=mutations_ok,
            owner_id=owner_id,
            scope_id=scope_id,
            consent_id=consent.consent_id if consent else "",
            created_at=_utc_now(),
            gold_leaked=gold_leaked,
            errors=errors,
        )
        if item.validated:
            self.store.append_practice(item.as_dict())
        return item

    def create_from_protected(
        self,
        *,
        owner_id: str,
        scope_id: str,
        fixture: ProtectedFixture,
        baseline_fn: CandidateFn,
        reference_fn: CandidateFn,
        noncanonical_fn: Optional[CandidateFn] = None,
        sanitized: bool = True,
    ) -> tuple[PracticeItem, ValidationReport]:
        """Validate via protected grader then freeze a practice item (Wave75).

        Suite results drive baseline/reference/mutation/gold gates. The frozen
        ``grader_hash`` is the protected seal (not prompt+oracle alone).
        Practice remains never mastery-eligible.
        """
        consent = self.consents.get_active(owner_id, scope_id)
        decision = require_consent(consent is not None, action="practice")
        if not decision.allowed:
            raise LearningDenied(decision.reason, code=decision.code)

        report = run_validation_suite(
            fixture,
            baseline_fn=baseline_fn,
            reference_fn=reference_fn,
            noncanonical_fn=noncanonical_fn,
        )
        errors: list[str] = list(report.errors)
        if not sanitized:
            errors.append("source not sanitized — refuse persistent practice item")

        seal_hash = report.seal.grader_hash if report.seal is not None else ""
        item = PracticeItem(
            item_id=uuid.uuid4().hex[:16],
            skill_id=fixture.skill_id,
            prompt=fixture.prompt_surface,
            baseline_fails=report.baseline_fails,
            reference_passes=report.reference_passes,
            grader_hash=seal_hash
            or _grader_hash(fixture.skill_id, fixture.prompt_surface, "unsealed"),
            sanitized=sanitized,
            held_out_family=fixture.held_out_family
            or fixture.item_family
            or f"practice:{fixture.skill_id}",
            mutations_ok=report.mutations_ok,
            owner_id=owner_id,
            scope_id=scope_id,
            consent_id=consent.consent_id if consent else "",
            created_at=_utc_now(),
            gold_leaked=report.gold_leaked,
            errors=errors,
        )
        if item.validated:
            self.store.append_practice(item.as_dict())
        return item, report

    def grade_protected(
        self,
        item: PracticeItem,
        *,
        fixture: ProtectedFixture,
        seal_hash: str,
        candidate_fn: CandidateFn,
        candidate_source: str = "",
        assistance: str = "none",
    ) -> dict[str, Any]:
        """Grade via protected hidden/mutation cases. Never mastery_eligible."""
        if not item.validated:
            return {
                "ok": False,
                "blocked": True,
                "code": "practice_not_validated",
                "error": "Practice item failed validation; not graded.",
                "mastery_eligible": False,
                "gold_exposed": False,
            }
        from learning.protected_grader import GraderSeal

        seal = GraderSeal(
            grader_hash=seal_hash,
            skill_id=fixture.skill_id,
            item_version=fixture.item_version,
            hidden_count=len(fixture.hidden_cases),
            mutation_count=len(fixture.mutations),
        )
        report = grade_attempt(
            fixture,
            seal=seal,
            candidate_fn=candidate_fn,
            candidate_source=candidate_source,
        )
        row = report.as_dict()
        row.update(
            {
                "kind": "practice_grade_protected",
                "item_id": item.item_id,
                "skill_id": item.skill_id,
                "owner_id": item.owner_id,
                "assistance": assistance,
                "mastery_eligible": False,
                "scored_at": _utc_now(),
            }
        )
        if report.ok and not report.blocked:
            self.store.append_practice(row)
        return row

    def grade(
        self,
        item: PracticeItem,
        *,
        passed: bool,
        assistance: str = "none",
    ) -> dict[str, Any]:
        """Grade a practice attempt. Never marks mastery_eligible."""
        if not item.validated:
            return {
                "ok": False,
                "blocked": True,
                "code": "practice_not_validated",
                "error": "Practice item failed validation; not graded.",
                "mastery_eligible": False,
            }
        row = {
            "ok": True,
            "kind": "practice_grade",
            "item_id": item.item_id,
            "skill_id": item.skill_id,
            "owner_id": item.owner_id,
            "passed": bool(passed),
            "assistance": assistance,
            "grader_hash": item.grader_hash,
            "mastery_eligible": False,
            "scored_at": _utc_now(),
        }
        self.store.append_practice(row)
        return row


def grade_practice(
    item: PracticeItem,
    *,
    passed: bool,
    assistance: str = "none",
    store: Optional[LearningStore] = None,
) -> dict[str, Any]:
    return PracticeService(store=store).grade(item, passed=passed, assistance=assistance)
