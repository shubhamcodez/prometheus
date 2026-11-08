"""HITL approval + action-risk classification machines."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"


class ActionRisk(StrEnum):
    READ = "read"
    WRITE = "write"
    HIGH_IMPACT = "high_impact"


_APPROVAL_TRANSITIONS: dict[ApprovalStatus, frozenset[ApprovalStatus]] = {
    ApprovalStatus.PENDING: frozenset(
        {
            ApprovalStatus.APPROVED,
            ApprovalStatus.DENIED,
            ApprovalStatus.EXPIRED,
        }
    ),
    ApprovalStatus.APPROVED: frozenset(),
    ApprovalStatus.DENIED: frozenset(),
    ApprovalStatus.EXPIRED: frozenset(),
}


def parse_approval_status(
    raw: object, *, default: ApprovalStatus = ApprovalStatus.PENDING
) -> ApprovalStatus:
    return parse_state(ApprovalStatus, raw, default=default)


def resolve_approval_status(
    current: object,
    *,
    approve: bool | None = None,
    expired: bool = False,
) -> ApprovalStatus:
    cur = parse_approval_status(current)
    if expired:
        nxt = ApprovalStatus.EXPIRED
    elif approve is True:
        nxt = ApprovalStatus.APPROVED
    elif approve is False:
        nxt = ApprovalStatus.DENIED
    else:
        return cur
    return transition(cur, nxt, _APPROVAL_TRANSITIONS, strict=True)


def classify_risk_label(raw: object, *, default: ActionRisk = ActionRisk.READ) -> ActionRisk:
    return parse_state(ActionRisk, raw, default=default)
