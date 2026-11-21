"""ADR-20 / GAP-30 — fail-closed public claim eligibility."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

from release_gates._paths import CLAIM_ELIGIBILITY_YAML

REASON_CLAIM_UNKNOWN = "CLAIM_UNKNOWN"
REASON_CLAIM_INELIGIBLE = "CLAIM_INELIGIBLE"
REASON_EVIDENCE_MISSING = "EVIDENCE_MISSING"


@dataclass(frozen=True)
class ClaimDecision:
    ok: bool
    reason_code: str
    claim_id: str
    missing_evidence: tuple[str, ...] = field(default_factory=tuple)
    detail: str = ""


def load_claim_eligibility(path: Optional[Path] = None) -> dict[str, Any]:
    yaml_path = path or CLAIM_ELIGIBILITY_YAML
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("learning-claim-eligibility.yaml must be a mapping")
    return raw


def _attested_ids(doc: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for row in doc.get("evidence_catalog") or []:
        if isinstance(row, dict) and row.get("attested") is True:
            eid = str(row.get("id") or "").strip()
            if eid:
                out.add(eid)
    return out


def evaluate_public_claim(
    claim_id: str,
    *,
    path: Optional[Path] = None,
    doc: Optional[dict[str, Any]] = None,
    require_public: bool = True,
) -> ClaimDecision:
    """Deny unless the claim rule exists and every required evidence_id is attested.

    Default decision is deny (schema default_decision). Unknown claim ids fail closed.
    """
    data = doc if doc is not None else load_claim_eligibility(path)
    default = str(data.get("default_decision") or "deny").strip().lower()
    if default != "deny":
        # Refuse to run open-by-default catalogs — foundations must stay fail-closed.
        return ClaimDecision(
            ok=False,
            reason_code=REASON_CLAIM_INELIGIBLE,
            claim_id=claim_id,
            detail=f"catalog default_decision must be deny, got {default!r}",
        )

    rule: Optional[dict[str, Any]] = None
    for row in data.get("claim_rules") or []:
        if isinstance(row, dict) and str(row.get("claim_id") or "") == claim_id:
            rule = row
            break
    if rule is None:
        return ClaimDecision(
            ok=False,
            reason_code=REASON_CLAIM_UNKNOWN,
            claim_id=claim_id,
            detail="claim_id not listed in learning-claim-eligibility.yaml",
        )

    if require_public and not bool(rule.get("public")):
        return ClaimDecision(
            ok=False,
            reason_code=REASON_CLAIM_INELIGIBLE,
            claim_id=claim_id,
            detail="claim is not a public marketing surface",
        )

    required = [str(x) for x in (rule.get("required_evidence") or []) if str(x).strip()]
    attested = _attested_ids(data)
    missing = tuple(eid for eid in required if eid not in attested)
    # Explicit eligible:false in YAML always wins, even if someone flips attested flags
    # without updating the rule — double fail-closed for launch honesty.
    if rule.get("eligible") is False:
        return ClaimDecision(
            ok=False,
            reason_code=REASON_CLAIM_INELIGIBLE,
            claim_id=claim_id,
            missing_evidence=missing,
            detail="claim_rules.eligible is false",
        )
    if missing:
        return ClaimDecision(
            ok=False,
            reason_code=REASON_EVIDENCE_MISSING,
            claim_id=claim_id,
            missing_evidence=missing,
            detail="required evidence not attested",
        )
    return ClaimDecision(
        ok=True,
        reason_code="OK",
        claim_id=claim_id,
        detail="all required evidence attested and rule eligible",
    )
