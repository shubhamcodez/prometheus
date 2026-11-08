"""Coding-agent exclusive route (snippet / SWE / workspace propose / sandbox)."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state


class CodingRoute(StrEnum):
    SNIPPET = "snippet"
    SWE = "swe"
    WORKSPACE_PROPOSE = "workspace_propose"
    SANDBOX = "sandbox"


def parse_coding_route(
    raw: object, *, default: CodingRoute = CodingRoute.SANDBOX
) -> CodingRoute:
    return parse_state(CodingRoute, raw, default=default)


def classify_coding_route(
    *,
    snippet: bool = False,
    swe: bool = False,
    workspace_propose: bool = False,
) -> CodingRoute:
    """Pick one exclusive coding path. Priority matches ``run_coding_agent``."""
    if snippet:
        return CodingRoute.SNIPPET
    if swe:
        return CodingRoute.SWE
    if workspace_propose:
        return CodingRoute.WORKSPACE_PROPOSE
    return CodingRoute.SANDBOX
