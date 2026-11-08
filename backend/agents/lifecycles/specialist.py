"""Specialist plan-step outcome machine used by the router."""
from __future__ import annotations

from enum import StrEnum
from typing import Any

from agents.lifecycles._base import parse_state


class SpecialistOutcome(StrEnum):
    COMPLETE = "complete"
    ERROR = "error"
    BLOCKED = "blocked"


def parse_specialist_outcome(
    raw: object, *, default: SpecialistOutcome = SpecialistOutcome.COMPLETE
) -> SpecialistOutcome:
    return parse_state(SpecialistOutcome, raw, default=default)


def classify_specialist_outcome(agent: str, reply: str, tool_used: Any) -> SpecialistOutcome:
    """blocked while an approval is open; error on a failed step; otherwise complete.

    An approval payload has ok:false. That must not win over the pending flag,
    or resume treats the step as a failure and drops the wait.
    """
    reply_l = (reply or "").lower()
    if _approval_pending(reply_l, tool_used):
        return SpecialistOutcome.BLOCKED
    tool_ok = True
    if isinstance(tool_used, dict):
        result = tool_used.get("result")
        if isinstance(result, dict) and result.get("ok") is False:
            tool_ok = False
        elif isinstance(result, str) and '"ok":false' in "".join(result.lower().split()):
            tool_ok = False
    failed = (not tool_ok) or ("is not armed" in reply_l) or reply_l.startswith(f"**{agent}** failed:")
    if not failed and _office_failed(reply_l, tool_used):
        failed = True
    return SpecialistOutcome.ERROR if failed else SpecialistOutcome.COMPLETE


def _office_failed(reply_l: str, tool_used: Any) -> bool:
    """A failed office check means the specialist step is not finished."""
    if "office file check failed" in reply_l or "the run is not done" in reply_l:
        return True
    if "**office check:** failed" in reply_l:
        return True
    payload: Any = tool_used
    if isinstance(tool_used, dict):
        payload = tool_used.get("result", tool_used)
    if isinstance(payload, str):
        compact = "".join(payload.lower().split())
        return '"office_checks":' in compact and '"ok":false' in compact
    return _office_checks_failed(payload)


def _office_checks_failed(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    checks = payload.get("office_checks")
    if isinstance(checks, list) and any(isinstance(item, dict) and item.get("ok") is False for item in checks):
        return True
    one = payload.get("office_check")
    return isinstance(one, dict) and one.get("ok") is False


def _approval_pending(reply_l: str, tool_used: Any) -> bool:
    if any(
        phrase in reply_l
        for phrase in (
            "awaiting user confirmation",
            "awaiting approval",
            "paused for confirmation",
        )
    ):
        return True
    if not isinstance(tool_used, dict):
        return False
    if tool_used.get("pending_approval"):
        return True
    result = tool_used.get("result")
    if isinstance(result, dict):
        return bool(result.get("pending_approval") or result.get("ask"))
    if isinstance(result, str):
        compact = "".join(result.split()).lower()
        return '"pending_approval":true' in compact
    return False
