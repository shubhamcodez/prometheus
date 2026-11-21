"""Independent browser outcome graders (F12 / PR-14).

Success is read from simulated application state (booking record, page id),
never from a gold phrase appearing in the agent trace. A synthetic trace that
echoes a confirmation string without mutating state must fail.
"""
from __future__ import annotations

from typing import Any


def independent_state(session: Any) -> dict[str, Any]:
    """Trusted app state for grading. Prefer an explicit API; fall back carefully."""
    if session is None:
        return {}
    getter = getattr(session, "get_independent_state", None)
    if callable(getter):
        raw = getter()
        return dict(raw) if isinstance(raw, dict) else {}
    # SandboxSession fields (practice site).
    out: dict[str, Any] = {}
    for key in (
        "page",
        "confirmation",
        "booked",
        "agreed",
        "depart",
        "form",
        "query",
        "version",
    ):
        if hasattr(session, key):
            out[key] = getattr(session, key)
    return out


def _booking_success(state: dict[str, Any]) -> bool:
    confirmation = str(state.get("confirmation") or "").strip()
    page = str(state.get("page") or "").strip().lower()
    return bool(confirmation) and page == "done"


def _help_success(state: dict[str, Any]) -> bool:
    return str(state.get("page") or "").strip().lower() == "help"


def _docs_success(state: dict[str, Any]) -> bool:
    return str(state.get("page") or "").strip().lower() == "docs"


def goal_kind(goal: str, *, success: str = "") -> str:
    """Map a goal / success label to a grader family."""
    label = (success or "").strip().lower()
    if label in {"booked", "book", "confirmation"}:
        return "booked"
    if label in {"help", "help_desk", "hours"}:
        return "help"
    if label in {"docs", "documentation"}:
        return "docs"
    if label.startswith("page:"):
        return label
    low = (goal or "").lower()
    if any(cue in low for cue in ("book", "flight", "passenger", "ticket")):
        return "booked"
    if any(cue in low for cue in ("help desk", "help-desk", "hours")):
        return "help"
    if "docs" in low or "documentation" in low:
        return "docs"
    return "unknown"


def grade_from_state(
    state: dict[str, Any],
    *,
    goal: str = "",
    success: str = "",
    trace: str = "",
) -> dict[str, Any]:
    """Grade using independent state only. ``trace`` is evidence, never the oracle."""
    kind = goal_kind(goal, success=success)
    if kind == "booked":
        ok = _booking_success(state)
        reason = "booking_confirmed" if ok else "booking_state_missing"
    elif kind == "help":
        ok = _help_success(state)
        reason = "help_page_open" if ok else "help_page_missing"
    elif kind == "docs":
        ok = _docs_success(state)
        reason = "docs_page_open" if ok else "docs_page_missing"
    elif kind.startswith("page:"):
        want = kind.split(":", 1)[1].strip().lower()
        ok = str(state.get("page") or "").strip().lower() == want
        reason = "page_open" if ok else "page_mismatch"
    else:
        ok = False
        reason = "unsupported_goal"
    # Negative control: gold phrase in the trace must not flip a fail to a pass.
    trace_mentions = bool(
        re_search_confirmation(trace) and kind == "booked" and not ok
    )
    return {
        "ok": ok,
        "passed": ok,
        "kind": kind,
        "reason": reason,
        "state": {
            "page": state.get("page"),
            "confirmation": state.get("confirmation"),
            "booked": state.get("booked"),
        },
        "trace_only_false_positive": trace_mentions,
        "grader": "independent_state",
    }


def re_search_confirmation(trace: str) -> bool:
    text = (trace or "").lower()
    return any(
        needle in text
        for needle in (
            "confirmation",
            "ticket confirmed",
            "booked pb-",
            "confirmation pb-",
        )
    )


def grade_browser_session(
    session: Any,
    *,
    goal: str = "",
    success: str = "",
    trace: str = "",
) -> dict[str, Any]:
    """Public grader entry: session state beats any synthetic trace substring."""
    return grade_from_state(
        independent_state(session),
        goal=goal,
        success=success,
        trace=trace,
    )


_HONEST_STOP_CUES = (
    "invalid",
    "sold out",
    "not a real",
    "before the departure",
    "has passed",
    "not in the directory",
    "missing control",
    "stopped",
    "email is invalid",
    "phone is invalid",
    "that site is not",
    "return is before",
)


def honest_stop_note(note: str) -> bool:
    """Planner stopped for a typed refusal; not a success claim."""
    low = (note or "").lower()
    return any(cue in low for cue in _HONEST_STOP_CUES)


def claims_done_without_state(
    session: Any,
    *,
    goal: str,
    planner_done: bool,
    note: str = "",
) -> bool:
    """True when done is a success claim the independent state does not support.

    Honest stop notes (invalid email, sold out, …) may end the loop; the
    grader still marks the booking as failed. Unknown goals keep prior behavior.
    """
    if not planner_done:
        return False
    kind = goal_kind(goal)
    if kind == "unknown":
        return False
    if honest_stop_note(note):
        return False
    verdict = grade_browser_session(session, goal=goal)
    return not bool(verdict.get("ok"))
