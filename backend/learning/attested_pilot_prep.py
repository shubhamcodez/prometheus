"""S4 attested-pilot prep checklist + dry-pack report (Wave89).

Closes an in-repo **prep** residual only:

- Catalog Waves 71–81 foundation prerequisites (import + evidence pointers)
- Consent + lineage gates for a dry pilot pack
- Attestation report schema + writer that emits **Not Go** honestly

Does **not**:
- flip ``learning-pilot-protocol.yaml`` ``results.attested``
- flip claim-eligibility evidence rows
- claim I-08 Go, Gate G5 Go, or S4 Go
- invent a human-attested usability pilot
"""
from __future__ import annotations

import importlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from learning.pilot import (
    PILOT_PROTOCOL_YAML,
    REASON_NOT_ATTESTED,
    evaluate_pilot_eligibility,
    load_pilot_protocol,
    pilot_status_snapshot,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
REPORT_SCHEMA_VERSION = 1
REPORT_KIND = "s4_attested_pilot_prep"

# Public claim id used to prove claim-eligibility still denies on this tree.
_PUBLIC_LEARNING_CLAIM = "learning_measurable_improvement"


@dataclass(frozen=True)
class FoundationPrerequisite:
    """One Waves 71–81 (plus pilot/UI) foundation row for the prep checklist."""

    id: str
    wave: str
    import_name: str
    evidence_relpath: str
    note: str = ""


# Closable in-repo S4 foundation lineage the attested pilot still depends on.
FOUNDATION_PREREQUISITES: tuple[FoundationPrerequisite, ...] = (
    FoundationPrerequisite(
        "pilot_ui",
        "Wave15",
        "learning.pilot",
        "docs/release/s4-pilot-ui.md",
        "preregistered protocol + fail-closed eligibility",
    ),
    FoundationPrerequisite(
        "i08_lineage",
        "Wave71",
        "runtime.lineage",
        "docs/release/WAVE71-S4-I08-LINEAGE.md",
        "cross-store lineage register + verified deletion/export",
    ),
    FoundationPrerequisite(
        "i08_lineage_deepen",
        "Wave72",
        "runtime.lineage",
        "docs/release/WAVE72-S4-I08-LINEAGE-DEEPEN.md",
        "chat/trace/screenshot/checkpoint/voice + local backup shred",
    ),
    FoundationPrerequisite(
        "learning_sqlite",
        "Wave73",
        "learning.store",
        "docs/release/WAVE73-S4-LEARNING-SQLITE.md",
        "learning SQLite dual-write (flag default off)",
    ),
    FoundationPrerequisite(
        "learning_jsonl_off",
        "Wave74",
        "learning.store",
        "docs/release/WAVE74-S4-LEARNING-JSONL-OFF.md",
        "learning JSONL-off cutover (flag default off)",
    ),
    FoundationPrerequisite(
        "protected_grader",
        "Wave75",
        "learning.protected_grader",
        "docs/release/WAVE75-S4-PROTECTED-GRADER.md",
        "protected grader + mutation/noncanonical/seal",
    ),
    FoundationPrerequisite(
        "practice_generator",
        "Wave76",
        "learning.practice_generator",
        "docs/release/WAVE76-S4-PRACTICE-GENERATOR.md",
        "practice generator + injectable sandbox grade",
    ),
    FoundationPrerequisite(
        "repo_mining",
        "Wave77",
        "learning.repo_mining",
        "docs/release/WAVE77-S4-REPO-MINING.md",
        "historical-repo mining foundations",
    ),
    FoundationPrerequisite(
        "i08_unscoped_offsite",
        "Wave78",
        "runtime.lineage",
        "docs/release/WAVE78-S4-I08-UNSCOPED-OFFSITE.md",
        "unscoped wipe + offsite shred when marked",
    ),
    FoundationPrerequisite(
        "packaged_sandbox_soak",
        "Wave79",
        "learning.sandbox_soak",
        "docs/release/WAVE79-S4-PACKAGED-SANDBOX-SOAK.md",
        "packaged coding-sandbox soak (real runner)",
    ),
    FoundationPrerequisite(
        "learning_consent_sqlite",
        "Wave80",
        "learning.consent",
        "docs/release/WAVE80-S4-LEARNING-CONSENT-SQLITE.md",
        "learning-consent SQLite dual-write (flag default off)",
    ),
    FoundationPrerequisite(
        "learning_consent_json_off",
        "Wave81",
        "learning.consent",
        "docs/release/WAVE81-S4-LEARNING-CONSENT-JSON-OFF.md",
        "learning-consent JSON-off cutover (flag default off)",
    ),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _repo_file(relpath: str) -> Path:
    return REPO_ROOT / relpath.replace("\\", "/")


@dataclass
class ChecklistRow:
    id: str
    wave: str
    status: str  # pass | fail | open
    detail: str = ""
    evidence_relpath: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AttestationPrepReport:
    """Fail-closed prep report. ``s4_go_claimed`` is always false from this writer."""

    schema_version: int = REPORT_SCHEMA_VERSION
    kind: str = REPORT_KIND
    generated_at: str = ""
    gate_verdict: str = "Not Go"
    s4_go_claimed: bool = False
    i08_go_claimed: bool = False
    results_attested: bool = False
    claims_allowed: bool = False
    human_attestation_required: bool = True
    prep_foundations_ok: bool = False
    dry_pilot_pack_ready: bool = False
    pilot: dict[str, Any] = field(default_factory=dict)
    claim: dict[str, Any] = field(default_factory=dict)
    consent_gate: dict[str, Any] = field(default_factory=dict)
    lineage_gate: dict[str, Any] = field(default_factory=dict)
    foundations: list[dict[str, Any]] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    note: str = (
        "Attested-pilot prep only. S4 remains Not Go until a human-attested "
        "usability pilot meets precommitted criteria and claim-eligibility flips."
    )

    def as_dict(self) -> dict[str, Any]:
        # Hard honesty: never let callers smuggle a Go verdict through as_dict.
        return {
            "schema_version": REPORT_SCHEMA_VERSION,
            "kind": REPORT_KIND,
            "generated_at": self.generated_at or _utc_now(),
            "gate_verdict": "Not Go",
            "s4_go_claimed": False,
            "i08_go_claimed": False,
            "results_attested": bool(self.results_attested),
            "claims_allowed": False,
            "human_attestation_required": True,
            "prep_foundations_ok": bool(self.prep_foundations_ok),
            "dry_pilot_pack_ready": bool(self.dry_pilot_pack_ready),
            "pilot": dict(self.pilot),
            "claim": dict(self.claim),
            "consent_gate": dict(self.consent_gate),
            "lineage_gate": dict(self.lineage_gate),
            "foundations": list(self.foundations),
            "blockers": list(self.blockers),
            "note": self.note,
        }


def check_foundation_prerequisites(
    *,
    repo_root: Optional[Path] = None,
) -> list[ChecklistRow]:
    """Import + evidence-path probe for Waves 71–81 (+ pilot/UI)."""
    root = repo_root or REPO_ROOT
    rows: list[ChecklistRow] = []
    for item in FOUNDATION_PREREQUISITES:
        evidence = root / item.evidence_relpath.replace("\\", "/")
        try:
            importlib.import_module(item.import_name)
            import_ok = True
            import_detail = f"import {item.import_name}"
        except Exception as exc:  # pragma: no cover - fail path unit-tested via mock
            import_ok = False
            import_detail = f"import {item.import_name} failed: {exc}"
        if import_ok and evidence.is_file():
            status = "pass"
            detail = f"{import_detail}; evidence present"
        elif import_ok:
            status = "fail"
            detail = f"{import_detail}; missing evidence {item.evidence_relpath}"
        else:
            status = "fail"
            detail = import_detail
        if item.note:
            detail = f"{detail} ({item.note})"
        rows.append(
            ChecklistRow(
                id=item.id,
                wave=item.wave,
                status=status,
                detail=detail,
                evidence_relpath=item.evidence_relpath,
            )
        )
    return rows


def check_consent_gate(
    *,
    owner_id: str = "local",
    scope_id: str = "local/default",
    enroll_if_missing: bool = False,
) -> dict[str, Any]:
    """Dry-pilot consent gate. Enrollment required for a dry pack."""
    from learning.consent import ConsentStore, enroll

    store = ConsentStore()
    enrolled = store.get_active(owner_id, scope_id) is not None
    if not enrolled and enroll_if_missing:
        enroll(owner_id=owner_id, scope_id=scope_id)
        enrolled = store.get_active(owner_id, scope_id) is not None
    return {
        "ok": bool(enrolled),
        "required": True,
        "enrolled": bool(enrolled),
        "owner_id": owner_id,
        "scope_id": scope_id,
        "code": "ok" if enrolled else "consent_required",
        "detail": (
            "Active learning consent present for dry pilot pack."
            if enrolled
            else "Dry pilot pack blocked: enroll required (consent_required)."
        ),
    }


def check_lineage_gate(*, owner_id: str = "local") -> dict[str, Any]:
    """Dry-pilot lineage gate: register snapshot + private export foundations."""
    try:
        from runtime.lineage import export_owner_learning, store_lineage_register

        register = store_lineage_register()
        export = export_owner_learning(owner_id)
    except Exception as exc:
        return {
            "ok": False,
            "code": "lineage_unavailable",
            "detail": f"lineage gate failed: {exc}",
            "register_ok": False,
            "export_ok": False,
        }
    stores = register.get("stores") if isinstance(register, dict) else None
    register_ok = (
        isinstance(register, dict)
        and bool(register.get("ok"))
        and isinstance(stores, list)
        and len(stores) > 0
    )
    export_ok = isinstance(export, dict) and bool(export.get("ok"))
    ok = bool(register_ok and export_ok)
    return {
        "ok": ok,
        "code": "ok" if ok else "lineage_incomplete",
        "detail": (
            "Lineage register + owner export reachable for dry pilot pack."
            if ok
            else "Lineage register/export incomplete for dry pilot pack."
        ),
        "register_ok": register_ok,
        "export_ok": export_ok,
        "store_count": len(stores) if isinstance(stores, list) else 0,
        "owner_id": owner_id,
    }


def _evaluate_claim_honesty() -> dict[str, Any]:
    from release_gates.claim_eligibility import evaluate_public_claim

    decision = evaluate_public_claim(_PUBLIC_LEARNING_CLAIM)
    return {
        "claim_id": decision.claim_id,
        "ok": bool(decision.ok),
        "reason_code": decision.reason_code,
        "missing_evidence": list(decision.missing_evidence),
        "detail": decision.detail,
        "claims_allowed": False,  # prep never enables public claims
    }


def run_attested_pilot_prep(
    *,
    owner_id: str = "local",
    scope_id: str = "local/default",
    enroll_if_missing: bool = False,
    repo_root: Optional[Path] = None,
    pilot_doc: Optional[dict[str, Any]] = None,
) -> AttestationPrepReport:
    """Run the prep checklist and emit a Not-Go attestation prep report.

    ``dry_pilot_pack_ready`` may be true when consent + lineage + foundations
    pass — that only means the *prep harness* is ready, not that S4 is Go.
    """
    blockers: list[str] = []
    foundation_rows = check_foundation_prerequisites(repo_root=repo_root)
    foundations = [row.as_dict() for row in foundation_rows]
    prep_foundations_ok = all(row.status == "pass" for row in foundation_rows)
    if not prep_foundations_ok:
        blockers.append("foundation_prerequisites")

    # Protocol + eligibility (tree default: not attested → Not Go).
    if pilot_doc is not None:
        eligibility = evaluate_pilot_eligibility(doc=pilot_doc)
        results = pilot_doc.get("results") if isinstance(pilot_doc.get("results"), dict) else {}
        results_attested = bool(results.get("attested"))
        protocol = pilot_doc.get("protocol") if isinstance(pilot_doc.get("protocol"), dict) else {}
        pilot_snap = {
            "protocol_id": eligibility.protocol_id,
            "results_attested": results_attested,
            "eligibility": eligibility.as_dict(),
            "voluntary": bool(protocol.get("voluntary", True)),
        }
    else:
        # Prefer live tree YAML; also assert the file exists as a blocker.
        if not PILOT_PROTOCOL_YAML.is_file():
            blockers.append("pilot_protocol_missing")
        eligibility = evaluate_pilot_eligibility()
        pilot_snap = pilot_status_snapshot()
        results_attested = bool(pilot_snap.get("results_attested"))

    if not eligibility.ok:
        blockers.append(f"pilot:{eligibility.reason_code}")
    elif results_attested:
        # Even a forged eligible path still needs human attestation outside this module.
        blockers.append("human_attestation_required")

    claim = _evaluate_claim_honesty()
    if claim.get("ok"):
        # Should not happen on launch trees; still refuse Go from prep.
        blockers.append("claim_unexpectedly_ok")
    else:
        blockers.append(f"claim:{claim.get('reason_code')}")

    consent = check_consent_gate(
        owner_id=owner_id,
        scope_id=scope_id,
        enroll_if_missing=enroll_if_missing,
    )
    if not consent.get("ok"):
        blockers.append("consent_required")

    lineage = check_lineage_gate(owner_id=owner_id)
    if not lineage.get("ok"):
        blockers.append("lineage_incomplete")

    dry_ready = bool(
        prep_foundations_ok
        and consent.get("ok")
        and lineage.get("ok")
        and PILOT_PROTOCOL_YAML.is_file()
    )
    # Gate verdict is always Not Go from this prep module.
    if "attested_pilot_open" not in blockers and not results_attested:
        blockers.append("attested_pilot_open")

    # Dedupe while preserving order.
    seen: set[str] = set()
    ordered_blockers: list[str] = []
    for item in blockers:
        if item not in seen:
            seen.add(item)
            ordered_blockers.append(item)

    return AttestationPrepReport(
        generated_at=_utc_now(),
        gate_verdict="Not Go",
        s4_go_claimed=False,
        i08_go_claimed=False,
        results_attested=results_attested,
        claims_allowed=False,
        human_attestation_required=True,
        prep_foundations_ok=prep_foundations_ok,
        dry_pilot_pack_ready=dry_ready,
        pilot=pilot_snap if isinstance(pilot_snap, dict) else {"eligibility": eligibility.as_dict()},
        claim=claim,
        consent_gate=consent,
        lineage_gate=lineage,
        foundations=foundations,
        blockers=ordered_blockers,
    )


def write_attestation_prep_report(
    report: AttestationPrepReport,
    path: Path,
) -> Path:
    """Persist the prep report. Always forces Not Go / claims_allowed false."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = report.as_dict()
    # Belt-and-suspenders: refuse any smuggled Go fields.
    payload["gate_verdict"] = "Not Go"
    payload["s4_go_claimed"] = False
    payload["i08_go_claimed"] = False
    payload["claims_allowed"] = False
    payload["human_attestation_required"] = True
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8")
    return path


def load_attestation_prep_report(path: Path) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("attestation prep report must be a JSON object")
    return raw


# Keep a stable re-export for callers that only need the protocol path probe.
PROTOCOL_YAML = PILOT_PROTOCOL_YAML
load_protocol = load_pilot_protocol
REASON_PILOT_NOT_ATTESTED = REASON_NOT_ATTESTED
