"""Private evidence-backed progress + deletion cascade (§15.2 step 7 / I-08)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Union

from learning.consent import ConsentStore
from learning.store import LearningStore


def private_progress(
    owner_id: str,
    *,
    skill_id: Optional[str] = None,
    store: Optional[LearningStore] = None,
) -> dict[str, Any]:
    """Return an honest private progress card — no invented precision."""
    store = store or LearningStore()
    rows = [
        r
        for r in store.list_progress()
        if r.get("owner_id") == owner_id
        and (skill_id is None or r.get("skill_id") == skill_id)
    ]
    mastery = [r for r in rows if r.get("kind") == "mastery_evidence"]
    formative = [r for r in rows if r.get("kind") == "formative_only"]
    passed = sum(1 for r in mastery if r.get("passed"))
    total = len(mastery)
    by_skill: dict[str, dict[str, int]] = {}
    for r in mastery:
        sid = str(r.get("skill_id") or "unknown")
        bucket = by_skill.setdefault(sid, {"passed": 0, "total": 0})
        bucket["total"] += 1
        if r.get("passed"):
            bucket["passed"] += 1

    cards = []
    for sid, counts in sorted(by_skill.items()):
        cards.append(
            {
                "skill_id": sid,
                "independent_passed": counts["passed"],
                "independent_total": counts["total"],
                "summary": (
                    f"On {counts['total']} independent held-out exercise(s) of comparable "
                    f"difficulty, {counts['passed']} passed. Estimates are uncertain."
                ),
                "uncertainty": "high" if counts["total"] < 5 else "moderate",
            }
        )

    try:
        from ontology.competency import recommend_next_skills as _rec_skills

        recommended_next = _rec_skills(owner_id, store=store, limit=5)
    except Exception:
        recommended_next = []

    return {
        "ok": True,
        "owner_id": owner_id,
        "mastery_samples": total,
        "mastery_passed": passed,
        "formative_samples": len(formative),
        "skills": cards,
        "recommended_next": recommended_next,
        "claims_allowed": False,  # public improvement claims require pilot eligibility
        "note": (
            "Private observational progress only. No causal or public skill-improvement "
            "claim without Gate G5 / pilot eligibility."
        ),
    }


def recommend_next_skills(
    owner_id: str,
    *,
    store: Optional[LearningStore] = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Recommend curriculum skills whose prerequisites have verified mastery evidence."""
    from ontology.competency import recommend_next_skills as _rec_skills

    return _rec_skills(owner_id, store=store, limit=limit)


def delete_learning_data(
    owner_id: str,
    *,
    store: Optional[LearningStore] = None,
    consents: Optional[ConsentStore] = None,
    revoke_all_scopes: bool = True,
    root: Optional[Union[Path, str]] = None,
) -> dict[str, Any]:
    """Delete practice/assessment/progress lineage and optionally revoke consents.

    Wave71/72/78: prefers cross-store verified deletion (I-08 / PR-37) via
    ``runtime.lineage.delete_owner_cross_store`` (Wave72 owner-tagged product
    traversal + local backup shred; Wave78 opt-in unscoped wipe /
    offsite shred-when-marked). The ``store`` / ``consents`` kwargs remain for
    unit isolation; when both are omitted the lineage path runs.
    """
    # Cross-store path (default product + most tests).
    if store is None and consents is None:
        from runtime.lineage import delete_owner_cross_store

        return delete_owner_cross_store(
            owner_id,
            root=Path(root) if root is not None else None,
            revoke_all_scopes=revoke_all_scopes,
        )

    # Legacy isolated path when callers inject stores (unit fixtures).
    store = store or LearningStore()
    consents = consents or ConsentStore()
    report = store.delete_owner(owner_id)
    revoked = 0
    if revoke_all_scopes:
        for c in consents.list_consents(owner_id=owner_id, active_only=True):
            if consents.revoke(owner_id=owner_id, scope_id=c.scope_id):
                revoked += 1
    report["consents_revoked"] = revoked
    return report


class ProgressStore:
    """Thin facade for progress + delete."""

    def __init__(self, store: Optional[LearningStore] = None):
        self.store = store or LearningStore()

    def card(self, owner_id: str, skill_id: Optional[str] = None) -> dict[str, Any]:
        return private_progress(owner_id, skill_id=skill_id, store=self.store)

    def delete(self, owner_id: str) -> dict[str, Any]:
        return delete_learning_data(owner_id, store=self.store)
