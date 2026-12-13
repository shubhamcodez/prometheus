"""Held-out assessment with provenance gates (Master Spec §15.1 / §15.3 / G5)."""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from learning.consent import ConsentStore
from learning.gates import LearningDenied, refuse_mastery_claim, require_consent
from learning.protected_grader import held_out_disjoint
from learning.store import LearningStore

Authorship = Literal["user", "agent", "mixed", "external", "unknown"]
Independence = Literal["verified_within_platform", "self_reported", "unknown"]
Validity = Literal["valid", "invalid", "review"]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _grader_hash(skill_id: str, item_version: str, oracle: str) -> str:
    blob = f"{skill_id}\n{item_version}\n{oracle}".encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:24]


@dataclass
class AssessmentResult:
    assessment_id: str
    owner_id: str
    scope_id: str
    skill_id: str
    item_version: str
    item_difficulty: Optional[float]
    grader_hash: str
    attempts: int
    independence: str
    validity: str
    authorship: str
    assistance: str
    scored_outcome: dict[str, Any]
    uncertainty: dict[str, Any]
    evidence_refs: list[str]
    practice_families: list[str]
    held_out_family: str
    consent_id: str
    scored_at: str
    mastery_eligible: bool = False
    mastery_block_reason: str = ""
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class AssessmentService:
    def __init__(
        self,
        *,
        store: Optional[LearningStore] = None,
        consents: Optional[ConsentStore] = None,
    ):
        self.store = store or LearningStore()
        self.consents = consents or ConsentStore()

    def score(
        self,
        *,
        owner_id: str,
        scope_id: str,
        skill_id: str,
        item_version: str,
        oracle: str,
        passed: bool,
        authorship: Authorship = "user",
        independence: Independence = "verified_within_platform",
        assistance: str = "none",
        held_out_family: str,
        practice_families: Optional[list[str]] = None,
        practice_cases: Optional[list[Any]] = None,
        assessment_cases: Optional[list[Any]] = None,
        practice_oracle: str = "",
        item_difficulty: Optional[float] = None,
        evidence_refs: Optional[list[str]] = None,
        attempts: int = 1,
    ) -> AssessmentResult:
        consent = self.consents.get_active(owner_id, scope_id)
        decision = require_consent(consent is not None, action="assess")
        if not decision.allowed:
            raise LearningDenied(decision.reason, code=decision.code)

        families = list(practice_families or [])
        errors: list[str] = []
        validity: Validity = "valid"

        # Held-out leakage: assessment family + oracle cases must be disjoint from practice (I-07).
        disjoint = held_out_disjoint(families, held_out_family)
        if disjoint.allowed:
            from ontology.competency import verify_assessment_disjointness

            disjoint = verify_assessment_disjointness(
                practice_families=families,
                held_out_family=held_out_family,
                practice_cases=practice_cases or (),
                assessment_cases=assessment_cases or (),
                practice_oracle=practice_oracle,
                assessment_oracle=oracle,
            )
        if not disjoint.allowed:
            errors.append(disjoint.reason or "assessment family overlaps practice — leakage")
            validity = "invalid"

        if authorship == "unknown" and independence == "verified_within_platform":
            # Cannot verify independence when authorship is unknown.
            independence = "unknown"

        mastery = refuse_mastery_claim(
            independence=independence,
            authorship=authorship,
            validity=validity,
        )

        # Conservative calibration note (Wave75): single-item samples stay high-uncertainty.
        n_attempts = max(1, int(attempts))
        uncertainty = {
            "sample_note": "single_item",
            "sample_size": n_attempts,
            "calibration": "unreliable_below_5",
            "uncertainty": "high" if n_attempts < 5 else "moderate",
            "mastery_claim_allowed": mastery.allowed,
            "held_out_disjoint": disjoint.allowed,
        }

        result = AssessmentResult(
            assessment_id=uuid.uuid4().hex[:16],
            owner_id=owner_id,
            scope_id=scope_id,
            skill_id=skill_id,
            item_version=item_version,
            item_difficulty=item_difficulty,
            grader_hash=_grader_hash(skill_id, item_version, oracle),
            attempts=n_attempts,
            independence=independence,
            validity=validity,
            authorship=authorship,
            assistance=assistance,
            scored_outcome={"passed": bool(passed)},
            uncertainty=uncertainty,
            evidence_refs=list(evidence_refs or []),
            practice_families=families,
            held_out_family=held_out_family,
            consent_id=consent.consent_id if consent else "",
            scored_at=_utc_now(),
            mastery_eligible=mastery.allowed and bool(passed),
            mastery_block_reason="" if mastery.allowed else mastery.reason,
            errors=errors,
        )
        self.store.append_assessment(result.as_dict())
        if result.mastery_eligible:
            self.store.append_progress(
                {
                    "owner_id": owner_id,
                    "skill_id": skill_id,
                    "assessment_id": result.assessment_id,
                    "passed": True,
                    "kind": "mastery_evidence",
                    "scored_at": result.scored_at,
                    "grader_hash": result.grader_hash,
                }
            )
        else:
            # Formative only — record without mastery claim.
                self.store.append_progress(
                    {
                        "owner_id": owner_id,
                        "skill_id": skill_id,
                        "assessment_id": result.assessment_id,
                        "passed": bool(passed),
                        "kind": "formative_only",
                        "scored_at": result.scored_at,
                        "reason": result.mastery_block_reason or "not_mastery_eligible",
                    }
                )
        try:
            from ontology.provenance import learning_uri, record_learning_provenance

            assess_uri = learning_uri("assessment", owner_id, result.assessment_id)
            record_learning_provenance(
                kind="assessment",
                record_id=result.assessment_id,
                owner_id=owner_id,
                scope_id=scope_id,
                consent_id=result.consent_id,
                root=self.store.root.parent,
            )
            record_learning_provenance(
                kind="progress",
                record_id=f"prog_{result.assessment_id}",
                owner_id=owner_id,
                scope_id=scope_id,
                consent_id=result.consent_id,
                parent_uri=assess_uri,
                root=self.store.root.parent,
            )
        except Exception:
            pass
        return result


def score_assessment(**kwargs: Any) -> AssessmentResult:
    return AssessmentService().score(**kwargs)
