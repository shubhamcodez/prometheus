"""F26 unified trigger registry, occurrence idempotency, and misfire policy."""
from __future__ import annotations

from triggers.misfire import MisfireDecision, MisfirePolicy, apply_misfire, parse_misfire_policy
from triggers.occurrence import OccurrenceAdmit, admit_occurrence, occurrence_key
from triggers.registry import (
    REQUIRED_POLICY_FIELDS,
    TriggerRecord,
    coverage_gaps,
    get_trigger,
    list_triggers,
    registry_as_dicts,
    validate_registry,
)

__all__ = [
    "REQUIRED_POLICY_FIELDS",
    "MisfireDecision",
    "MisfirePolicy",
    "OccurrenceAdmit",
    "TriggerRecord",
    "admit_occurrence",
    "apply_misfire",
    "coverage_gaps",
    "get_trigger",
    "list_triggers",
    "occurrence_key",
    "parse_misfire_policy",
    "registry_as_dicts",
    "validate_registry",
]
