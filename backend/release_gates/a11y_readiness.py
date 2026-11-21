"""§9 / §16 / S5 — fail-closed accessibility readiness gate."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yaml

from release_gates._paths import A11Y_READINESS_YAML

REASON_A11Y_UNKNOWN_FLOW = "A11Y_UNKNOWN_FLOW"
REASON_A11Y_NOT_READY = "A11Y_NOT_READY"


@dataclass(frozen=True)
class A11yDecision:
    ok: bool
    reason_code: str
    flow_id: str
    detail: str = ""


def load_a11y_readiness(path: Optional[Path] = None) -> dict[str, Any]:
    yaml_path = path or A11Y_READINESS_YAML
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("accessibility-readiness.yaml must be a mapping")
    return raw


def a11y_flow_ready(
    flow_id: str,
    *,
    path: Optional[Path] = None,
    doc: Optional[dict[str, Any]] = None,
) -> A11yDecision:
    """A flow is ready only when ready=true AND evidence_status=tested."""
    data = doc if doc is not None else load_a11y_readiness(path)
    if data.get("default_ready") is not False:
        return A11yDecision(
            ok=False,
            reason_code=REASON_A11Y_NOT_READY,
            flow_id=flow_id,
            detail="catalog default_ready must be false (fail-closed)",
        )
    for row in data.get("flows") or []:
        if not isinstance(row, dict):
            continue
        if str(row.get("id") or "") != flow_id:
            continue
        evidence = str(row.get("evidence_status") or "untested").strip().lower()
        ready_flag = bool(row.get("ready"))
        if ready_flag and evidence == "tested":
            return A11yDecision(
                ok=True,
                reason_code="OK",
                flow_id=flow_id,
                detail="ready with tested evidence",
            )
        return A11yDecision(
            ok=False,
            reason_code=REASON_A11Y_NOT_READY,
            flow_id=flow_id,
            detail=(
                f"ready={ready_flag} evidence_status={evidence!r}; "
                f"residual={row.get('residual') or ''}"
            ),
        )
    return A11yDecision(
        ok=False,
        reason_code=REASON_A11Y_UNKNOWN_FLOW,
        flow_id=flow_id,
        detail="flow_id absent from accessibility-readiness.yaml",
    )


def a11y_readiness_report(
    *,
    path: Optional[Path] = None,
    doc: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Summary used by evidence docs — never implies S5 Go by itself."""
    data = doc if doc is not None else load_a11y_readiness(path)
    flows = [r for r in (data.get("flows") or []) if isinstance(r, dict)]
    ready_ids = [
        str(r.get("id"))
        for r in flows
        if a11y_flow_ready(str(r.get("id") or ""), doc=data).ok
    ]
    automated_partial_ids = [
        str(r.get("id"))
        for r in flows
        if str(r.get("evidence_status") or "").strip().lower() == "automated_partial"
    ]
    untested_ids = [
        str(r.get("id"))
        for r in flows
        if str(r.get("evidence_status") or "untested").strip().lower() == "untested"
    ]
    # All flows must be ready+tested before any caller may treat a11y as launch-ready.
    # Report helper still hard-fails S5 a11y Go (claims stay deny-by-default).
    return {
        "flow_count": len(flows),
        "ready_count": len(ready_ids),
        "ready_ids": ready_ids,
        "automated_partial_ids": automated_partial_ids,
        "untested_ids": untested_ids,
        "s5_a11y_go": False,  # never auto-promote — claim attestation + SR/OS still open
        "default_ready": bool(data.get("default_ready")),
        "all_flows_ready": bool(flows) and len(ready_ids) == len(flows),
    }
