"""Supervisor turn decision machine (chat vs plan vs deferred schedule)."""
from __future__ import annotations

from enum import StrEnum
from typing import Any, Optional

from agents.lifecycles._base import parse_state


class SupervisorRoute(StrEnum):
    CHAT = "chat"
    PLAN = "plan"
    SCHEDULED = "scheduled"


def parse_supervisor_route(
    raw: object, *, default: SupervisorRoute = SupervisorRoute.CHAT
) -> SupervisorRoute:
    return parse_state(SupervisorRoute, raw, default=default)


def classify_supervisor_decision(decision: Optional[dict[str, Any]]) -> SupervisorRoute:
    """Map the supervisor JSON blob onto one exclusive route."""
    data = decision if isinstance(decision, dict) else {}
    if data.get("scheduled"):
        return SupervisorRoute.SCHEDULED
    if data.get("run_agent") and (data.get("agents") or data.get("agent")):
        return SupervisorRoute.PLAN
    return SupervisorRoute.CHAT
