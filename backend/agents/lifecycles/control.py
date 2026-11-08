"""Control-loop stop / replan / failure-class machines."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state


class StopReason(StrEnum):
    NONE = ""
    USER_STOP = "user_stop"
    SPEND_CAP = "spend_cap"
    BUDGET_EXHAUSTED = "budget_exhausted"
    NO_PROGRESS = "no_progress"
    REPLAN_LIMIT = "replan_limit"


class ReplanReason(StrEnum):
    NONE = ""
    TOOL_OR_AGENT_ERROR = "tool_or_agent_error"
    REPEATED_ACTION_SIGNATURES = "repeated_action_signatures"
    PLAN_STALLED = "plan_stalled"


class FailureClass(StrEnum):
    PERMISSION = "permission"
    TOOL_ARGUMENTS = "tool_arguments"
    TOOL_EXECUTION = "tool_execution"
    VERIFICATION = "verification"
    TERMINATION = "termination"
    REASONING = "reasoning"


def parse_stop_reason(raw: object, *, default: StopReason = StopReason.NONE) -> StopReason:
    text = str(raw or "").strip().lower()
    if not text:
        return StopReason.NONE
    return parse_state(StopReason, text, default=default)


def parse_replan_reason(raw: object, *, default: ReplanReason = ReplanReason.NONE) -> ReplanReason:
    text = str(raw or "").strip().lower()
    if not text:
        return ReplanReason.NONE
    return parse_state(ReplanReason, text, default=default)


def parse_failure_class(
    raw: object, *, default: FailureClass = FailureClass.REASONING
) -> FailureClass:
    return parse_state(FailureClass, raw, default=default)
