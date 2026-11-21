"""S3 cross-modal verified-execution foundations (Master Spec §20.2 S3 / G4).

In-slice foundations only — not S3 Go. Covers:

- coding revision ↔ browser preview binding + independent-state oracle
- product coding → preview → browser wire (sandbox fixture; no Playwright Go)
- isolated-desktop fail-closed gate (ADR-12) for unattended/scheduled
- exact-bound Google draft/send approvals + reconcile helpers (mock path)
- modality fences (coding ≠ desktop; intersection ≠ union; no escalate)
- resource lease fencing for competing tab/window holders

See ``docs/release/s3-evidence.md``. Leap / Actions / installer E2E / live
Google / full desktop isolation E2E remain open.
"""
from __future__ import annotations

from cross_modal.exact_approval import (
    ExactApproval,
    ExactApprovalDenied,
    mint_exact_approval,
    validate_exact_approval,
)
from cross_modal.isolated_desktop import (
    DesktopSessionDecision,
    IsolatedDesktopSession,
    authorize_desktop_control,
    clear_isolated_sessions,
    human_takeover,
    issue_isolated_session,
)
from cross_modal.leases import (
    LeaseDecision,
    ResourceLeaseStore,
    clear_leases,
)
from cross_modal.modality import (
    ModalityDecision,
    effective_grants,
    refuse_browser_host_escalate,
    refuse_coding_implies_desktop,
    refuse_desktop_approval_bypass,
)
from cross_modal.preview import (
    PreviewBind,
    PreviewVerdict,
    bind_preview,
    grade_preview_against_revision,
    revision_digest,
)
from cross_modal.product_wire import (
    CodingPreviewHandoff,
    CodingPreviewSession,
    ProductWireResult,
    attach_preview_candidate_to_tool,
    clear_preview_handoffs,
    run_coding_to_preview_browser,
    run_preview_from_handoff,
    take_preview_handoff,
    wants_preview_browser_verify,
)

__all__ = [
    "CodingPreviewHandoff",
    "CodingPreviewSession",
    "DesktopSessionDecision",
    "ExactApproval",
    "ExactApprovalDenied",
    "IsolatedDesktopSession",
    "LeaseDecision",
    "ModalityDecision",
    "PreviewBind",
    "PreviewVerdict",
    "ProductWireResult",
    "ResourceLeaseStore",
    "attach_preview_candidate_to_tool",
    "authorize_desktop_control",
    "bind_preview",
    "clear_isolated_sessions",
    "clear_leases",
    "clear_preview_handoffs",
    "effective_grants",
    "grade_preview_against_revision",
    "human_takeover",
    "issue_isolated_session",
    "mint_exact_approval",
    "refuse_browser_host_escalate",
    "refuse_coding_implies_desktop",
    "refuse_desktop_approval_bypass",
    "revision_digest",
    "run_coding_to_preview_browser",
    "run_preview_from_handoff",
    "take_preview_handoff",
    "validate_exact_approval",
    "wants_preview_browser_verify",
]
