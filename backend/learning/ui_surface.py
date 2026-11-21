"""Product UI / composer assistance-mode surface (Master Spec §15.1 / PR-23).

Wires Do / Collaborate / Coach preferences to ``learning.*`` with fail-closed
enrollment. Orthogonal to Ask/Agent/Plan security run modes.

Foundations only — not S4 Go (pilot eligibility + claim package still open).
"""
from __future__ import annotations

from typing import Any, Optional

from learning.consent import ConsentStore, enroll as enroll_consent, revoke as revoke_consent
from learning.gates import LearningDenied, require_mode
from learning.modes import AssistanceMode, parse_assistance_mode
from learning.pilot import pilot_status_snapshot
from learning.progress import delete_learning_data, private_progress

DEFAULT_OWNER_ID = "local"
DEFAULT_SCOPE_ID = "local/default"

# Modes the composer may present. Practice/Assess stay API-reachable but are
# not first-class composer toggles until a fuller curriculum surface lands.
COMPOSER_ASSISTANCE_MODES = (
    AssistanceMode.DO,
    AssistanceMode.COLLABORATE,
    AssistanceMode.COACH,
)


def default_owner_id() -> str:
    return DEFAULT_OWNER_ID


def default_scope_id() -> str:
    """Prefer linked workspace path; else local/default."""
    try:
        from config import get_workspace_root

        root = (get_workspace_root() or "").strip()
        if root:
            return root
    except Exception:
        pass
    return DEFAULT_SCOPE_ID


def _mode_allowed_set() -> set[AssistanceMode]:
    return {
        AssistanceMode.DO,
        AssistanceMode.COLLABORATE,
        AssistanceMode.COACH,
        AssistanceMode.PRACTICE,
        AssistanceMode.ASSESS,
    }


def is_enrolled_for(
    owner_id: Optional[str] = None,
    scope_id: Optional[str] = None,
    *,
    consents: Optional[ConsentStore] = None,
) -> bool:
    owner = owner_id or default_owner_id()
    scope = scope_id or default_scope_id()
    store = consents or ConsentStore()
    return store.get_active(owner, scope) is not None


def resolve_assistance_mode(
    raw: Optional[str],
    *,
    enrolled: bool,
) -> AssistanceMode:
    """Parse + gate a requested mode. Raises LearningDenied when blocked."""
    mode = parse_assistance_mode(raw)
    decision = require_mode(mode, allowed=_mode_allowed_set(), enrolled=enrolled)
    if not decision.allowed:
        raise LearningDenied(decision.reason, code=decision.code)
    return mode


def set_assistance_mode_for_owner(
    raw: str,
    *,
    owner_id: Optional[str] = None,
    scope_id: Optional[str] = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Gate + optionally persist assistance mode (config)."""
    owner = owner_id or default_owner_id()
    scope = scope_id or default_scope_id()
    enrolled = is_enrolled_for(owner, scope)
    mode = resolve_assistance_mode(raw, enrolled=enrolled)
    if persist:
        from config import set_assistance_mode

        stored = set_assistance_mode(mode.value)
    else:
        stored = mode.value
    return {
        "ok": True,
        "assistance_mode": stored,
        "enrolled": enrolled,
        "owner_id": owner,
        "scope_id": scope,
        "orthogonal_to_run_mode": True,
    }


def enroll_learning(
    *,
    owner_id: Optional[str] = None,
    scope_id: Optional[str] = None,
    capture_categories: Optional[list[str]] = None,
) -> dict[str, Any]:
    owner = owner_id or default_owner_id()
    scope = scope_id or default_scope_id()
    consent = enroll_consent(
        owner_id=owner,
        scope_id=scope,
        capture_categories=capture_categories,
    )
    return {
        "ok": True,
        "enrolled": True,
        "consent": consent.as_dict(),
        "owner_id": owner,
        "scope_id": scope,
    }


def revoke_learning(
    *,
    owner_id: Optional[str] = None,
    scope_id: Optional[str] = None,
    reset_mode_to_do: bool = True,
) -> dict[str, Any]:
    owner = owner_id or default_owner_id()
    scope = scope_id or default_scope_id()
    revoked = revoke_consent(owner_id=owner, scope_id=scope)
    mode = "do"
    if reset_mode_to_do:
        try:
            from config import set_assistance_mode

            mode = set_assistance_mode("do")
        except Exception:
            mode = "do"
    return {
        "ok": True,
        "revoked": bool(revoked),
        "enrolled": False,
        "assistance_mode": mode,
        "owner_id": owner,
        "scope_id": scope,
    }


def progress_card(*, owner_id: Optional[str] = None) -> dict[str, Any]:
    owner = owner_id or default_owner_id()
    card = private_progress(owner)
    # Bind pilot eligibility honesty into the card surface.
    pilot = pilot_status_snapshot()
    card["pilot"] = {
        "protocol_id": pilot.get("protocol_id"),
        "results_attested": pilot.get("results_attested"),
        "eligible": bool((pilot.get("eligibility") or {}).get("eligible")),
    }
    # Never allow public claims from UI foundations alone.
    card["claims_allowed"] = False
    return card


def delete_owner_learning(*, owner_id: Optional[str] = None) -> dict[str, Any]:
    owner = owner_id or default_owner_id()
    report = delete_learning_data(owner)
    try:
        from config import set_assistance_mode

        set_assistance_mode("do")
    except Exception:
        pass
    return report


def export_owner_learning_pack(*, owner_id: Optional[str] = None) -> dict[str, Any]:
    """Private learning export (I-08 / V4-PV-04 foundations)."""
    from runtime.lineage import export_owner_learning

    owner = owner_id or default_owner_id()
    return export_owner_learning(owner)


def lineage_register_snapshot() -> dict[str, Any]:
    """Store lineage register for Settings / privacy surfaces."""
    from runtime.lineage import store_lineage_register

    return store_lineage_register()


def runtime_learning_snapshot(
    *,
    owner_id: Optional[str] = None,
    scope_id: Optional[str] = None,
) -> dict[str, Any]:
    """Embed under ``GET /settings/runtime`` — off by default, claims denied."""
    from config import get_assistance_mode

    owner = owner_id or default_owner_id()
    scope = scope_id or default_scope_id()
    enrolled = is_enrolled_for(owner, scope)
    mode = get_assistance_mode()
    # If persisted Coach but consent was revoked, fail closed to Do for the snapshot.
    try:
        resolve_assistance_mode(mode, enrolled=enrolled)
        effective = mode
    except LearningDenied:
        effective = AssistanceMode.DO.value
    pilot = pilot_status_snapshot()
    return {
        "assistance_mode": effective,
        "assistance_modes": [m.value for m in COMPOSER_ASSISTANCE_MODES],
        "enrolled": enrolled,
        "owner_id": owner,
        "scope_id": scope,
        "orthogonal_to_run_mode": True,
        "claims_allowed": False,
        "pilot": {
            "protocol_id": pilot.get("protocol_id"),
            "results_attested": pilot.get("results_attested"),
            "eligible": bool((pilot.get("eligibility") or {}).get("eligible")),
            "reason_code": (pilot.get("eligibility") or {}).get("reason_code"),
        },
        "note": "Learning off by default. Public skill claims denied until Gate G5.",
    }
