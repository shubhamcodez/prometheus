"""Phase 4b: Competency Prerequisite DAG & I-07 Assessment Disjointness (ADR-0001).

Models prerequisite relationships over ``SkillConcept`` entities so Prometheus's
learning subsystem recommends Zone-of-Proximal-Development (ZPD) frontier skills
based on verified mastery evidence, and enforces hard runtime disjointness
between practice items and held-out assessments across both family identifiers
and normalized behavioral oracle case fingerprints (Invariant I-07).
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Optional, Sequence

from learning.gates import GateDecision
from ontology.schema import CompetencyEdge

# Canonical curriculum concepts & descriptions.
CURRICULUM_SKILLS: dict[str, dict[str, Any]] = {
    "python.basics": {"title": "Python Syntax & Control Flow", "domain": "python", "tier": 1},
    "coding.add": {"title": "Pure Functions & Arithmetic", "domain": "python", "tier": 1},
    "python.data_structures": {"title": "Collections, Dicts & Comprehensions", "domain": "python", "tier": 2},
    "python.algorithms": {"title": " Algorithmic Problem Solving & Complexity", "domain": "python", "tier": 3},
    "testing.unit_basics": {"title": "Deterministic Unit Tests & Assertions", "domain": "swe", "tier": 2},
    "swe.localization": {"title": "Fault Localization & Symbol Search", "domain": "swe", "tier": 3},
    "swe.patch_safety": {"title": "Minimal Diff Patching & Regression Verification", "domain": "swe", "tier": 4},
    "sql_select": {"title": "SQL Filtering & Projections", "domain": "sql", "tier": 1},
    "sql_joins": {"title": "Relational Joins & Key Cardinality", "domain": "sql", "tier": 2},
    "sql_aggregations": {"title": "GROUP BY, HAVING & Null-Safe Aggregations", "domain": "sql", "tier": 3},
    "sql_window_functions": {"title": "Window Functions & Point-in-Time Framing", "domain": "sql", "tier": 4},
    "python.async_basics": {"title": "Asyncio Coroutines & Cancellation", "domain": "runtime", "tier": 2},
    "runtime.concurrency_locks": {"title": "Thread/Async Locks & Idempotency", "domain": "runtime", "tier": 3},
    "security.input_validation": {"title": "Boundary Validation & Path Confinement", "domain": "security", "tier": 2},
    "security.capability_gates": {"title": "Capability Authorization & Fail-Closed Policies", "domain": "security", "tier": 3},
}

DEFAULT_PREREQUISITE_EDGES: tuple[CompetencyEdge, ...] = (
    CompetencyEdge("python.basics", "prerequisite_of", "coding.add", 1.0),
    CompetencyEdge("coding.add", "prerequisite_of", "python.data_structures", 1.0),
    CompetencyEdge("coding.add", "prerequisite_of", "testing.unit_basics", 1.0),
    CompetencyEdge("python.data_structures", "prerequisite_of", "python.algorithms", 1.0),
    CompetencyEdge("python.data_structures", "prerequisite_of", "python.async_basics", 0.8),
    CompetencyEdge("testing.unit_basics", "prerequisite_of", "swe.localization", 1.0),
    CompetencyEdge("swe.localization", "prerequisite_of", "swe.patch_safety", 1.0),
    CompetencyEdge("sql_select", "prerequisite_of", "sql_joins", 1.0),
    CompetencyEdge("sql_joins", "prerequisite_of", "sql_aggregations", 1.0),
    CompetencyEdge("sql_aggregations", "prerequisite_of", "sql_window_functions", 1.0),
    CompetencyEdge("python.async_basics", "prerequisite_of", "runtime.concurrency_locks", 1.0),
    CompetencyEdge("coding.add", "prerequisite_of", "security.input_validation", 0.8),
    CompetencyEdge("security.input_validation", "prerequisite_of", "security.capability_gates", 1.0),
)


def prerequisites_for(
    skill_id: str,
    edges: Sequence[CompetencyEdge] = DEFAULT_PREREQUISITE_EDGES,
) -> list[str]:
    sid = (skill_id or "").strip()
    return [
        e.prerequisite_skill_id
        for e in edges
        if e.dependent_skill_id == sid and e.relation == "prerequisite_of"
    ]


def dependents_for(
    skill_id: str,
    edges: Sequence[CompetencyEdge] = DEFAULT_PREREQUISITE_EDGES,
) -> list[str]:
    sid = (skill_id or "").strip()
    return [
        e.dependent_skill_id
        for e in edges
        if e.prerequisite_skill_id == sid and e.relation == "prerequisite_of"
    ]


def normalize_family_key(family: str) -> str:
    raw = (family or "").strip().lower()
    raw = re.sub(r"\s+", "", raw)
    return raw


def case_io_fingerprint(input_val: Any, expected_val: Any) -> str:
    blob = json.dumps(
        {"in": input_val, "out": expected_val},
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def extract_case_fingerprints(cases: Sequence[Any]) -> set[str]:
    fps: set[str] = set()
    for c in cases or ():
        if isinstance(c, dict):
            if "input" in c and "expected" in c:
                fps.add(case_io_fingerprint(c["input"], c["expected"]))
        elif hasattr(c, "input") and hasattr(c, "expected"):
            fps.add(case_io_fingerprint(getattr(c, "input"), getattr(c, "expected")))
    return fps


def verify_assessment_disjointness(
    *,
    practice_families: Sequence[str] = (),
    held_out_family: str = "",
    practice_cases: Sequence[Any] = (),
    assessment_cases: Sequence[Any] = (),
    practice_oracle: str = "",
    assessment_oracle: str = "",
) -> GateDecision:
    """Enforce Invariant I-07: strict PracticeFamily vs HeldOutFamily & oracle disjointness."""
    held_norm = normalize_family_key(held_out_family)
    prac_norms = {normalize_family_key(f) for f in (practice_families or ()) if (f or "").strip()}

    if held_norm and held_norm in prac_norms:
        return GateDecision(
            allowed=False,
            code="held_out_leakage",
            reason=f"Assessment family {held_out_family!r} overlaps practice family — I-07 leakage",
        )

    # Refuse held-out family explicitly prefixed as practice:*
    if held_norm.startswith("practice:"):
        return GateDecision(
            allowed=False,
            code="held_out_uses_practice_namespace",
            reason=f"Held-out family {held_out_family!r} uses 'practice:' namespace — I-07 violation",
        )

    # Check normalized behavioral case fingerprint overlap when cases are provided.
    p_fps = extract_case_fingerprints(practice_cases)
    a_fps = extract_case_fingerprints(assessment_cases)
    overlap = p_fps & a_fps
    if overlap:
        return GateDecision(
            allowed=False,
            code="held_out_case_leakage",
            reason=f"Assessment oracle shares {len(overlap)} behavioral test case fingerprint(s) with practice — I-07 leakage",
        )

    # Check non-trivial identical oracle string leakage (ignoring short single-char placeholders in legacy unit fixtures).
    p_orc = (practice_oracle or "").strip()
    a_orc = (assessment_oracle or "").strip()
    if len(p_orc) >= 12 and p_orc == a_orc:
        return GateDecision(
            allowed=False,
            code="held_out_oracle_leakage",
            reason="Assessment oracle specification is identical to practice oracle — I-07 leakage",
        )

    return GateDecision(allowed=True, code="held_out_disjoint")


def recommend_next_skills(
    owner_id: str,
    *,
    store: Any = None,
    edges: Sequence[CompetencyEdge] = DEFAULT_PREREQUISITE_EDGES,
    mastery_ratio: float = 0.75,
    min_mastery_samples: int = 1,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Recommend next curriculum skills whose prerequisites are mastered (ZPD frontier)."""
    oid = (owner_id or "").strip()
    if not oid:
        return []
    if store is None:
        from learning.store import LearningStore

        store = LearningStore()

    rows = [r for r in store.list_progress() if r.get("owner_id") == oid]
    mastery_counts: dict[str, list[int]] = {}
    formative_counts: dict[str, int] = {}

    for row in rows:
        sid = str(row.get("skill_id") or "")
        if not sid:
            continue
        if row.get("kind") == "mastery_evidence":
            bucket = mastery_counts.setdefault(sid, [0, 0])
            bucket[1] += 1
            if row.get("passed"):
                bucket[0] += 1
        else:
            formative_counts[sid] = formative_counts.get(sid, 0) + 1

    mastered: set[str] = set()
    for sid, (passed, total) in mastery_counts.items():
        if total >= max(1, int(min_mastery_samples)) and (passed / float(total)) >= float(mastery_ratio):
            mastered.add(sid)

    all_skills = dict(CURRICULUM_SKILLS)
    for e in edges:
        all_skills.setdefault(e.prerequisite_skill_id, {"title": e.prerequisite_skill_id, "domain": "general", "tier": 1})
        all_skills.setdefault(e.dependent_skill_id, {"title": e.dependent_skill_id, "domain": "general", "tier": 2})

    candidates: list[tuple[tuple[int, int, int, str], dict[str, Any]]] = []
    for sid, meta in all_skills.items():
        if sid in mastered:
            continue
        prereqs = prerequisites_for(sid, edges)
        unmet = [p for p in prereqs if p not in mastered]
        if unmet:
            continue
        unlocked_prereqs = len(prereqs)
        formative_n = formative_counts.get(sid, 0)
        m_passed, m_total = mastery_counts.get(sid, [0, 0])
        tier = int(meta.get("tier") or 1)
        # Prefer frontier skills directly unlocked by already-mastered prerequisites, then active formative work, then lower tier.
        sort_key = (-unlocked_prereqs, -formative_n, tier, sid)
        candidates.append(
            (
                sort_key,
                {
                    "skill_id": sid,
                    "title": str(meta.get("title") or sid).strip(),
                    "domain": str(meta.get("domain") or "general"),
                    "tier": tier,
                    "prerequisites_met": prereqs,
                    "mastery_passed": m_passed,
                    "mastery_total": m_total,
                    "formative_attempts": formative_n,
                    "status": "in_progress" if (m_total > 0 or formative_n > 0) else "ready",
                },
            )
        )

    candidates.sort(key=lambda item: item[0])
    return [row for _, row in candidates[: max(1, int(limit))]]
