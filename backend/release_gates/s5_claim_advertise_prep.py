"""S5 claim-eligibility + advertise prep checklist (Wave102).

Closes an in-repo **prep** residual that does **not** need an x64 lab:

- Catalog Wave29–35 / S5 foundation prerequisites (import + evidence pointers)
- Prove advertise stay fail-closed (no platform advertised)
- Prove public claims stay denied (evidence rows unattested)
- Emit a Not-Go prep report

Does **not**:
- flip ``advertised_supported`` / ``evidence_status: tested``
- flip claim-eligibility ``attested: true``
- invent x64 / clean-lab / signed G6 / SRAT / Armed desktop Done
- claim S5 Go or product G6 Go
"""
from __future__ import annotations

import importlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]
REPORT_SCHEMA_VERSION = 1
REPORT_KIND = "s5_claim_advertise_prep"

# Public claims used to prove deny-by-default still holds.
_SAMPLE_PUBLIC_CLAIMS = (
    "learning_measurable_improvement",
    "supported_multi_os",
    "accessibility_ready",
)


@dataclass(frozen=True)
class FoundationPrerequisite:
    id: str
    wave: str
    import_name: str
    evidence_relpath: str
    note: str = ""


FOUNDATION_PREREQUISITES: tuple[FoundationPrerequisite, ...] = (
    FoundationPrerequisite(
        "os_a11y_claims",
        "S5-foundations",
        "release_gates.claim_eligibility",
        "docs/release/s5-os-a11y-claims-MERGE_NOTES.md",
        "claim/OS/a11y fail-closed foundations",
    ),
    FoundationPrerequisite(
        "a11y_e2e",
        "Wave29",
        "release_gates.a11y_readiness",
        "docs/release/WAVE29-S5-A11Y-E2E.md",
        "Playwright + axe keyboard fixture E2E",
    ),
    FoundationPrerequisite(
        "platform_attestation",
        "Wave30",
        "release_gates.platform_capabilities",
        "docs/release/WAVE30-S5-PLATFORM-ATTESTATION.md",
        "windows-arm64 automated_partial; advertise closed",
    ),
    FoundationPrerequisite(
        "a11y_keyboard",
        "Wave31",
        "release_gates.a11y_readiness",
        "docs/release/WAVE31-S5-A11Y-KEYBOARD.md",
        "mode / first-run / sidecar keyboard_only ready",
    ),
    FoundationPrerequisite(
        "g6_synthetic",
        "Wave32",
        "release_gates.platform_capabilities",
        "docs/release/WAVE32-G6-SYNTHETIC-INSTALL.md",
        "synthetic install/upgrade/uninstall drills",
    ),
    FoundationPrerequisite(
        "nsis_local_build",
        "Wave33",
        "release_gates.platform_capabilities",
        "docs/release/WAVE33-NSIS-LOCAL-BUILD.md",
        "local ARM64 NSIS publish (not clean-lab Go)",
    ),
    FoundationPrerequisite(
        "nsis_isolated_install",
        "Wave34",
        "release_gates.platform_capabilities",
        "docs/release/WAVE34-NSIS-ISOLATED-INSTALL.md",
        "isolated NSIS smoke (not signed/clean-lab Go)",
    ),
    FoundationPrerequisite(
        "sidecar_freeze",
        "Wave35",
        "release_gates.platform_capabilities",
        "docs/release/WAVE35-SIDECAR-FREEZE.md",
        "bundled /ready 200; freeze closed",
    ),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class ChecklistRow:
    id: str
    wave: str
    status: str
    detail: str = ""
    evidence_relpath: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ClaimAdvertisePrepReport:
    schema_version: int = REPORT_SCHEMA_VERSION
    kind: str = REPORT_KIND
    generated_at: str = ""
    gate_verdict: str = "Not Go"
    s5_go_claimed: bool = False
    g6_go_claimed: bool = False
    any_platform_advertised: bool = False
    claims_allowed: bool = False
    prep_foundations_ok: bool = False
    advertise_gate: dict[str, Any] = field(default_factory=dict)
    claim_gate: dict[str, Any] = field(default_factory=dict)
    a11y_gate: dict[str, Any] = field(default_factory=dict)
    foundations: list[dict[str, Any]] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    out_of_band_residuals: list[str] = field(default_factory=list)
    note: str = (
        "S5 claim/advertise prep only. Advertise + claim eligibility stay closed; "
        "S5 remains Not Go until x64/clean-lab/signed G6/SRAT/Armed/packaged a11y labs."
    )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": REPORT_SCHEMA_VERSION,
            "kind": REPORT_KIND,
            "generated_at": self.generated_at or _utc_now(),
            "gate_verdict": "Not Go",
            "s5_go_claimed": False,
            "g6_go_claimed": False,
            "any_platform_advertised": False,
            "claims_allowed": False,
            "prep_foundations_ok": bool(self.prep_foundations_ok),
            "advertise_gate": dict(self.advertise_gate),
            "claim_gate": dict(self.claim_gate),
            "a11y_gate": dict(self.a11y_gate),
            "foundations": list(self.foundations),
            "blockers": list(self.blockers),
            "out_of_band_residuals": list(self.out_of_band_residuals),
            "note": self.note,
        }


def check_foundation_prerequisites(
    *,
    repo_root: Optional[Path] = None,
) -> list[ChecklistRow]:
    root = repo_root or REPO_ROOT
    rows: list[ChecklistRow] = []
    for item in FOUNDATION_PREREQUISITES:
        evidence = root / item.evidence_relpath.replace("\\", "/")
        try:
            importlib.import_module(item.import_name)
            import_ok = True
            import_detail = f"import {item.import_name}"
        except Exception as exc:  # pragma: no cover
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


def check_advertise_gate() -> dict[str, Any]:
    from release_gates.platform_capabilities import (
        advertise_platform,
        platform_capabilities_report,
    )

    report = platform_capabilities_report()
    arm = advertise_platform("windows-arm64")
    x64 = advertise_platform("windows-x64")
    any_adv = bool(report.get("any_platform_advertised"))
    ok_closed = (not any_adv) and (not arm.ok) and (not x64.ok)
    return {
        "ok": ok_closed,
        "code": "advertise_closed" if ok_closed else "advertise_leaked",
        "any_platform_advertised": any_adv,
        "windows_arm64_ok": bool(arm.ok),
        "windows_x64_ok": bool(x64.ok),
        "windows_arm64_reason": arm.reason_code,
        "windows_x64_reason": x64.reason_code,
        "advertised_ids": list(report.get("advertised_ids") or []),
        "detail": (
            "No platform advertised; arm64/x64 advertise fail-closed."
            if ok_closed
            else "Advertise gate leaked — must stay closed for S5 prep."
        ),
    }


def check_claim_gate() -> dict[str, Any]:
    from release_gates.claim_eligibility import (
        evaluate_public_claim,
        load_claim_eligibility,
    )

    doc = load_claim_eligibility()
    attested = [
        str(r.get("id"))
        for r in (doc.get("evidence_catalog") or [])
        if isinstance(r, dict) and r.get("attested") is True
    ]
    decisions = {}
    any_allowed = False
    for cid in _SAMPLE_PUBLIC_CLAIMS:
        d = evaluate_public_claim(cid, doc=doc)
        decisions[cid] = {
            "ok": bool(d.ok),
            "reason_code": d.reason_code,
            "missing_evidence": list(d.missing_evidence),
        }
        if d.ok:
            any_allowed = True
    ok_denied = (not any_allowed) and len(attested) == 0
    return {
        "ok": ok_denied,
        "code": "claims_denied" if ok_denied else "claims_leaked",
        "attested_evidence_ids": attested,
        "decisions": decisions,
        "detail": (
            "All sample public claims denied; evidence catalog unattested."
            if ok_denied
            else "Claim gate leaked — attested rows or eligible public claim."
        ),
    }


def check_a11y_gate() -> dict[str, Any]:
    from release_gates.a11y_readiness import a11y_readiness_report

    report = a11y_readiness_report()
    s5_go = bool(report.get("s5_a11y_go"))
    ready = list(report.get("ready_ids") or [])
    return {
        "ok": not s5_go,
        "code": "a11y_not_s5_go" if not s5_go else "a11y_s5_go_leaked",
        "s5_a11y_go": s5_go,
        "ready_count": len(ready),
        "ready_ids": ready,
        "detail": (
            f"s5_a11y_go=false; {len(ready)} keyboard_only ready on fixture (not S5 Go)."
            if not s5_go
            else "a11y report claimed s5_a11y_go — refuse."
        ),
    }


_OUT_OF_BAND = (
    "x64_lab_windows_x64_untested",
    "clean_lab_installer_e2e",
    "production_ev_ov_authenticode",
    "signed_g6_install_upgrade_uninstall",
    "srat_armed_packaged_a11y",
    "claim_evidence_attestation_flip",
    "advertise_supported_os_cells",
)


def run_s5_claim_advertise_prep(
    *,
    repo_root: Optional[Path] = None,
) -> ClaimAdvertisePrepReport:
    foundations = check_foundation_prerequisites(repo_root=repo_root)
    prep_ok = all(r.status == "pass" for r in foundations)
    advertise = check_advertise_gate()
    claim = check_claim_gate()
    a11y = check_a11y_gate()

    blockers: list[str] = []
    if not prep_ok:
        blockers.append("foundation_prerequisites_incomplete")
    if not advertise.get("ok"):
        blockers.append("advertise_gate_leaked")
    else:
        blockers.append("os_matrix_advertise_closed")
    if not claim.get("ok"):
        blockers.append("claim_gate_leaked")
    else:
        blockers.append("claim_eligibility_unattested")
    if not a11y.get("ok"):
        blockers.append("a11y_s5_go_leaked")
    else:
        blockers.append("a11y_s5_go_false")
    blockers.extend(
        [
            "x64_and_non_windows_labs_open",
            "s5_go_open",
        ]
    )

    return ClaimAdvertisePrepReport(
        generated_at=_utc_now(),
        prep_foundations_ok=prep_ok,
        advertise_gate=advertise,
        claim_gate=claim,
        a11y_gate=a11y,
        foundations=[r.as_dict() for r in foundations],
        blockers=blockers,
        out_of_band_residuals=list(_OUT_OF_BAND),
    )


def write_claim_advertise_prep_report(
    path: Path,
    report: Optional[ClaimAdvertisePrepReport] = None,
) -> dict[str, Any]:
    payload = (report or run_s5_claim_advertise_prep()).as_dict()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload


def load_claim_advertise_prep_report(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
