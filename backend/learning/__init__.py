"""Opt-in coding learning MVP foundations (Master Spec §15 / S4).

Assistance modes (Do / Collaborate / Coach), Practice, and Assess are
orthogonal to security run modes. Learning is **off by default**; every
capture, practice lineage write, and mastery-eligible assessment fails closed
until explicit consent exists for the scope.

Pilot/UI surface foundations live in ``learning.ui_surface`` + ``learning.pilot``.
Protected grader foundations live in ``learning.protected_grader`` (Wave75).
Practice generator foundations live in ``learning.practice_generator`` (Wave76).
Historical-repo mining foundations live in ``learning.repo_mining`` (Wave77).
Packaged coding-sandbox soak foundations live in ``learning.sandbox_soak`` (Wave79).
Attested-pilot prep checklist + Not-Go report live in ``learning.attested_pilot_prep`` (Wave89).
This package is foundations only — not S4 Go. Usability pilot results and claim
eligibility remain open (see ``docs/release/s4-evidence.md``).
"""
from __future__ import annotations

from learning.assess import AssessmentService, score_assessment
from learning.attested_pilot_prep import (
    AttestationPrepReport,
    run_attested_pilot_prep,
    write_attestation_prep_report,
)
from learning.coach import CoachService
from learning.consent import ConsentStore, enroll, is_enrolled, revoke
from learning.gates import LearningDenied, require_consent, require_mode
from learning.modes import AssistanceMode, parse_assistance_mode
from learning.pilot import evaluate_pilot_eligibility, pilot_status_snapshot
from learning.practice import PracticeService, grade_practice
from learning.practice_generator import (
    PatternSource,
    PracticeGenerator,
    generate_practice,
)
from learning.progress import ProgressStore, delete_learning_data, private_progress
from learning.protected_grader import (
    ProtectedFixture,
    freeze_grader,
    grade_attempt,
    run_validation_suite,
)
from learning.repo_mining import (
    HistoricalRepoMiner,
    MiningGrant,
    mine_historical_patterns,
)
from learning.sandbox_soak import PracticeSandboxSoak, soak_practice
from learning.ui_surface import (
    enroll_learning,
    export_owner_learning_pack,
    lineage_register_snapshot,
    progress_card,
    revoke_learning,
    runtime_learning_snapshot,
    set_assistance_mode_for_owner,
)

__all__ = [
    "AssistanceMode",
    "AssessmentService",
    "AttestationPrepReport",
    "CoachService",
    "ConsentStore",
    "HistoricalRepoMiner",
    "LearningDenied",
    "MiningGrant",
    "PatternSource",
    "PracticeGenerator",
    "PracticeSandboxSoak",
    "PracticeService",
    "ProgressStore",
    "ProtectedFixture",
    "delete_learning_data",
    "enroll",
    "enroll_learning",
    "evaluate_pilot_eligibility",
    "export_owner_learning_pack",
    "freeze_grader",
    "generate_practice",
    "grade_attempt",
    "grade_practice",
    "is_enrolled",
    "lineage_register_snapshot",
    "mine_historical_patterns",
    "parse_assistance_mode",
    "pilot_status_snapshot",
    "private_progress",
    "progress_card",
    "require_consent",
    "require_mode",
    "revoke",
    "revoke_learning",
    "run_attested_pilot_prep",
    "run_validation_suite",
    "runtime_learning_snapshot",
    "score_assessment",
    "set_assistance_mode_for_owner",
    "soak_practice",
    "write_attestation_prep_report",
]
