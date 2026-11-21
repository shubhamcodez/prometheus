"""S5 launch-slice foundations: OS matrix, a11y readiness, claim eligibility (fail-closed)."""
from __future__ import annotations

from release_gates.a11y_readiness import (
    a11y_flow_ready,
    a11y_readiness_report,
    load_a11y_readiness,
)
from release_gates.claim_eligibility import (
    ClaimDecision,
    evaluate_public_claim,
    load_claim_eligibility,
)
from release_gates.platform_capabilities import (
    PlatformDecision,
    advertise_platform,
    detect_host_platform_id,
    load_platform_capabilities,
    matrix_arch_divergence,
    platform_capabilities_report,
    platform_surface_status,
    run_host_capability_probes,
    surface_host_attested,
)

__all__ = [
    "ClaimDecision",
    "PlatformDecision",
    "a11y_flow_ready",
    "a11y_readiness_report",
    "advertise_platform",
    "detect_host_platform_id",
    "evaluate_public_claim",
    "load_a11y_readiness",
    "load_claim_eligibility",
    "load_platform_capabilities",
    "matrix_arch_divergence",
    "platform_capabilities_report",
    "platform_surface_status",
    "run_host_capability_probes",
    "surface_host_attested",
]
