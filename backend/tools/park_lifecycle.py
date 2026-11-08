"""Why a parked prompt wakes, and how the scheduler should resume it.

Producers (phone, webhook, CI, fan-out, issue queue, and the others) used to
stamp a free-form reason. The loop then kept a second copy of that set, plus a
third copy as system prompts. A reason in one list and missing from another
either woke as a short check-in or raised KeyError.

A reason is chosen once when the prompt is parked. It does not move.
"""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import UnknownState, parse_state


class ParkWake(StrEnum):
    TOKEN_BUDGET = "token budget"
    PHONE = "phone"
    A2A = "a2a"
    WEBHOOK = "webhook"
    AI = "ai"
    FAN = "fan"
    ISSUE = "issue"
    CI = "ci"


class ParkDispatch(StrEnum):
    """How ``session_loops._fire`` resumes a parked reason."""

    FAN = "fan"
    DIRECT = "direct"
    LOOP = "loop"


_SYSTEMS: dict[ParkWake, str] = {
    ParkWake.PHONE: (
        "You are Prometheus. The user sent this from their phone to this session. Answer that message."
    ),
    ParkWake.A2A: (
        "You are Prometheus. Another agent sent this task. Do it and reply with the result."
    ),
    ParkWake.WEBHOOK: "You are Prometheus. A webhook woke this session. Handle the event.",
    ParkWake.TOKEN_BUDGET: (
        "You are Prometheus. The token window reset. Continue the same task from where it stopped."
    ),
    ParkWake.AI: (
        "You are Prometheus. A file comment woke you. AI! means edit that spot. AI? means answer the question."
    ),
    ParkWake.ISSUE: (
        "You are Prometheus. This is the next issue in the queue. Fix that issue, then stop."
    ),
    ParkWake.CI: (
        "You are Prometheus. A watched GitHub Actions run failed. "
        "Summarize the likely cause and a concrete fix. Do not push, merge, or delete branches."
    ),
}


def parse_park_wake(raw: object) -> ParkWake | None:
    """Known reason, or None when the text is empty or not one of these wakes."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return parse_state(ParkWake, text)
    except UnknownState:
        return None


def park_reason_for_store(raw: object) -> str:
    """Value written on the parked file.

    Empty becomes token budget (the historical default). A known label is
    canonical. Any other text is kept so a check-in loop still sees it as
    not-a-direct-wake.
    """
    text = str(raw or "").strip()
    if not text:
        return ParkWake.TOKEN_BUDGET.value
    found = parse_park_wake(text)
    if found is not None:
        return found.value
    return text


def classify_park_dispatch(raw: object) -> ParkDispatch:
    wake = parse_park_wake(raw)
    if wake == ParkWake.FAN:
        return ParkDispatch.FAN
    if wake is not None:
        return ParkDispatch.DIRECT
    return ParkDispatch.LOOP


def park_wake_system(raw: object) -> str:
    """Chat system for a direct wake. Fan-out and loop check-ins have none."""
    wake = parse_park_wake(raw)
    if wake is None:
        return ""
    return _SYSTEMS.get(wake, "")
