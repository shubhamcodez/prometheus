"""Shared effect taxonomy for the capability gateway (V5 §4.2 / PR-05)."""
from __future__ import annotations

from enum import StrEnum
from typing import Any


class EffectClass(StrEnum):
    PURE_READ = "pure_read"
    ACTIVE_READ = "active_read"
    STAGED_WRITE = "staged_write"
    LOCAL_WRITE = "local_write"
    EXTERNAL_WRITE = "external_write"
    HIGH_IMPACT = "high_impact"
    UNTRUSTED_EXECUTION = "untrusted_execution"


# Capability kind → default effect class. Adapters may refine (e.g. shell risk).
KIND_EFFECT_CLASS: dict[str, EffectClass] = {
    "read": EffectClass.PURE_READ,
    "workspace_read": EffectClass.PURE_READ,
    "finance": EffectClass.ACTIVE_READ,
    "web_search": EffectClass.ACTIVE_READ,
    "google_read": EffectClass.ACTIVE_READ,
    "mcp_read": EffectClass.ACTIVE_READ,
    "staged_write": EffectClass.STAGED_WRITE,
    "workspace_write": EffectClass.LOCAL_WRITE,
    "shell": EffectClass.UNTRUSTED_EXECUTION,
    "host_exec": EffectClass.UNTRUSTED_EXECUTION,
    "sandbox_exec": EffectClass.UNTRUSTED_EXECUTION,
    "google_write": EffectClass.EXTERNAL_WRITE,
    "mcp": EffectClass.EXTERNAL_WRITE,
    "social_publish": EffectClass.EXTERNAL_WRITE,
    "desktop": EffectClass.HIGH_IMPACT,
    "browser": EffectClass.ACTIVE_READ,
}

EFFECT_TAXONOMY: tuple[dict[str, Any], ...] = (
    {
        "id": EffectClass.PURE_READ.value,
        "label": "Pure read",
        "default_treatment": "Allowed within granted scope",
    },
    {
        "id": EffectClass.ACTIVE_READ.value,
        "label": "Active read",
        "default_treatment": "Bounded sandbox/egress; never assume side-effect-free",
    },
    {
        "id": EffectClass.STAGED_WRITE.value,
        "label": "Staged write",
        "default_treatment": "Granted staging/sandbox only; reviewable",
    },
    {
        "id": EffectClass.LOCAL_WRITE.value,
        "label": "Local write",
        "default_treatment": "Scoped write grant + revision/atomic apply",
    },
    {
        "id": EffectClass.EXTERNAL_WRITE.value,
        "label": "External write",
        "default_treatment": "Explicit grant, ledger, reconciliation",
    },
    {
        "id": EffectClass.HIGH_IMPACT.value,
        "label": "High impact",
        "default_treatment": "Default deny or human approval with read-back",
    },
    {
        "id": EffectClass.UNTRUSTED_EXECUTION.value,
        "label": "Untrusted execution",
        "default_treatment": "OS sandbox + explicit execution grant",
    },
)


def kind_effect_class(kind: str) -> EffectClass:
    k = (kind or "").strip().lower()
    return KIND_EFFECT_CLASS.get(k, EffectClass.HIGH_IMPACT)


def classify_effect(kind: str, *, risk: str | None = None) -> EffectClass:
    """Map a capability kind (and optional HITL risk) to an effect class."""
    base = kind_effect_class(kind)
    r = (risk or "").strip().lower()
    if not r:
        return base
    if r == "high_impact":
        return EffectClass.HIGH_IMPACT
    if r == "write" and base in (EffectClass.PURE_READ, EffectClass.ACTIVE_READ):
        return EffectClass.LOCAL_WRITE
    if r == "read" and base == EffectClass.UNTRUSTED_EXECUTION:
        # Shell/host metadata may look like a read; still untrusted execution.
        return EffectClass.UNTRUSTED_EXECUTION
    return base
