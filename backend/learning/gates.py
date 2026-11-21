"""Fail-closed gates for learning surfaces (Master Spec §15.7 / G5)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from learning.modes import AssistanceMode, parse_assistance_mode


class LearningDenied(Exception):
    """Typed refusal — learning action blocked."""

    def __init__(self, reason: str, *, code: str = "learning_denied"):
        super().__init__(reason)
        self.reason = reason
        self.code = code

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "blocked": True,
            "kind": "learning",
            "code": self.code,
            "error": self.reason,
        }


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    reason: str = ""
    code: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.allowed,
            "blocked": not self.allowed,
            "kind": "learning",
            "code": self.code,
            "error": self.reason if not self.allowed else "",
        }


def require_consent(enrolled: bool, *, action: str = "learning") -> GateDecision:
    """Learning is off by default — no enrollment → deny."""
    if enrolled:
        return GateDecision(allowed=True, code="consent_ok")
    return GateDecision(
        allowed=False,
        code="consent_required",
        reason=f"Learning is off until explicit opt-in enrollment ({action}).",
    )


def require_mode(
    requested: Optional[str] | AssistanceMode,
    *,
    allowed: set[AssistanceMode] | frozenset[AssistanceMode],
    enrolled: bool,
) -> GateDecision:
    """Refuse Coach/Practice/Assess when not enrolled; Do always allowed."""
    mode = (
        requested
        if isinstance(requested, AssistanceMode)
        else parse_assistance_mode(requested)
    )
    if mode == AssistanceMode.DO:
        return GateDecision(allowed=True, code="do_ok")
    if mode == AssistanceMode.COLLABORATE and not enrolled:
        # Collaborate without enrollment: assist only, no persistent skill evidence.
        if AssistanceMode.COLLABORATE in allowed:
            return GateDecision(allowed=True, code="collaborate_ephemeral")
        return GateDecision(
            allowed=False,
            code="mode_not_allowed",
            reason="Collaborate is not enabled for this surface.",
        )
    if mode in (AssistanceMode.COACH, AssistanceMode.PRACTICE, AssistanceMode.ASSESS):
        consent = require_consent(enrolled, action=mode.value)
        if not consent.allowed:
            return consent
    if mode not in allowed:
        return GateDecision(
            allowed=False,
            code="mode_not_allowed",
            reason=f"Assistance mode {mode.value!r} is not enabled for this surface.",
        )
    return GateDecision(allowed=True, code="mode_ok")


def refuse_mastery_claim(
    *,
    independence: str,
    authorship: str,
    validity: str,
) -> GateDecision:
    """Strong mastery claims fail closed on unknown provenance or invalid grade."""
    if validity != "valid":
        return GateDecision(
            allowed=False,
            code="invalid_assessment",
            reason="Assessment is not valid for mastery claims.",
        )
    if authorship in ("unknown", "external", "agent", "mixed"):
        return GateDecision(
            allowed=False,
            code="provenance_excludes_mastery",
            reason=(
                f"Authorship {authorship!r} excludes independent mastery claims "
                "(unknown/external/agent/mixed samples are formative only)."
            ),
        )
    if independence != "verified_within_platform":
        return GateDecision(
            allowed=False,
            code="independence_not_verified",
            reason=(
                f"Independence {independence!r} is not verified_within_platform; "
                "no strong mastery update."
            ),
        )
    return GateDecision(allowed=True, code="mastery_eligible")
