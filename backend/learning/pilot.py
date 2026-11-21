"""Preregistered S4 usability pilot protocol loader (Master Spec §15.8).

Foundations only — ``results.attested`` must stay false until a real pilot
lands. Unit tests must not flip eligibility.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
PILOT_PROTOCOL_YAML = REPO_ROOT / "docs" / "architecture" / "learning-pilot-protocol.yaml"

REASON_NOT_ATTESTED = "PILOT_NOT_ATTESTED"
REASON_THRESHOLD_MISS = "PILOT_THRESHOLD_MISS"
REASON_CATALOG_OPEN = "PILOT_CATALOG_NOT_FAIL_CLOSED"


@dataclass(frozen=True)
class PilotEligibility:
    ok: bool
    reason_code: str
    protocol_id: str
    missing: tuple[str, ...] = field(default_factory=tuple)
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "eligible": self.ok,
            "reason_code": self.reason_code,
            "protocol_id": self.protocol_id,
            "missing": list(self.missing),
            "detail": self.detail,
            "claims_allowed": False if not self.ok else True,
        }


def load_pilot_protocol(path: Optional[Path] = None) -> dict[str, Any]:
    yaml_path = path or PILOT_PROTOCOL_YAML
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("learning-pilot-protocol.yaml must be a mapping")
    return raw


def evaluate_pilot_eligibility(
    *,
    path: Optional[Path] = None,
    doc: Optional[dict[str, Any]] = None,
) -> PilotEligibility:
    """Fail closed: deny unless results.attested and thresholds met.

    Foundations catalogs keep ``results.attested: false`` so Go stays Not Go.
    """
    data = doc if doc is not None else load_pilot_protocol(path)
    default = str(data.get("default_decision") or "deny").strip().lower()
    protocol = data.get("protocol") if isinstance(data.get("protocol"), dict) else {}
    protocol_id = str(protocol.get("protocol_id") or "").strip() or "unknown"
    if default != "deny":
        return PilotEligibility(
            ok=False,
            reason_code=REASON_CATALOG_OPEN,
            protocol_id=protocol_id,
            detail=f"catalog default_decision must be deny, got {default!r}",
        )

    results = data.get("results") if isinstance(data.get("results"), dict) else {}
    if not bool(results.get("attested")):
        return PilotEligibility(
            ok=False,
            reason_code=REASON_NOT_ATTESTED,
            protocol_id=protocol_id,
            missing=("results.attested",),
            detail="Usability pilot results are not attested; S4 Go criteria unmet.",
        )

    thresholds = protocol.get("precommitted_thresholds") if isinstance(protocol, dict) else {}
    if not isinstance(thresholds, dict):
        thresholds = {}
    missing: list[str] = []
    min_completers = int(thresholds.get("min_completers_per_arm") or 0)
    completers = results.get("completers_per_arm") or {}
    if not isinstance(completers, dict) or not completers:
        missing.append("completers_per_arm")
    else:
        for arm, n in completers.items():
            try:
                count = int(n)
            except (TypeError, ValueError):
                missing.append(f"completers_per_arm.{arm}")
                continue
            if count < min_completers:
                missing.append(f"completers_per_arm.{arm}<{min_completers}")

    max_attrition = float(thresholds.get("max_attrition_rate") or 1.0)
    attrition = results.get("attrition_rate")
    try:
        if attrition is None or float(attrition) > max_attrition:
            missing.append("attrition_rate")
    except (TypeError, ValueError):
        missing.append("attrition_rate")

    smi = float(thresholds.get("smallest_meaningful_improvement") or 0.0)
    deltas = results.get("primary_deltas") or {}
    if not isinstance(deltas, dict) or not deltas:
        missing.append("primary_deltas")
    else:
        for eid, delta in deltas.items():
            try:
                if float(delta) < smi:
                    missing.append(f"primary_deltas.{eid}<{smi}")
            except (TypeError, ValueError):
                missing.append(f"primary_deltas.{eid}")

    if missing:
        return PilotEligibility(
            ok=False,
            reason_code=REASON_THRESHOLD_MISS,
            protocol_id=protocol_id,
            missing=tuple(missing),
            detail="Attested pilot results miss precommitted thresholds.",
        )

    return PilotEligibility(
        ok=True,
        reason_code="PILOT_ELIGIBLE",
        protocol_id=protocol_id,
        detail="Pilot thresholds met (rare on launch trees).",
    )


def pilot_status_snapshot(*, path: Optional[Path] = None) -> dict[str, Any]:
    """Public/runtime snapshot — never invents eligibility."""
    data = load_pilot_protocol(path)
    decision = evaluate_pilot_eligibility(doc=data)
    protocol = data.get("protocol") if isinstance(data.get("protocol"), dict) else {}
    results = data.get("results") if isinstance(data.get("results"), dict) else {}
    return {
        "ok": True,
        "protocol_id": decision.protocol_id,
        "voluntary": bool(protocol.get("voluntary", True)),
        "arms": list(protocol.get("arms") or []),
        "primary_endpoints": [
            row.get("id")
            for row in (protocol.get("primary_endpoints") or [])
            if isinstance(row, dict) and row.get("id")
        ],
        "results_attested": bool(results.get("attested")),
        "eligibility": decision.as_dict(),
        "claims_allowed": False,  # public claims still require claim-eligibility attestations
        "note": (
            "Preregistered pilot protocol foundations only. "
            "S4 gate remains Not Go until attested pilot + grader Go package."
        ),
    }
