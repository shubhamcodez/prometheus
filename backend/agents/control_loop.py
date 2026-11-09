"""Progress detection, replan triggers, and deterministic verification helpers."""
from __future__ import annotations

from typing import Any, Optional

from observability.guards import should_force_replan, should_stop_streak
from agents.lifecycles.control import (
    FailureClass,
    ReplanReason,
    StopReason,
    parse_failure_class,
)
from agents.lifecycles.task import PlanStepStatus


def plan_unchanged(state: dict[str, Any]) -> bool:
    """True only when work has happened but no plan step has finished."""
    plan = state.get("plan") or []
    if not plan:
        return False
    finished = any(
        (s.get("status") or PlanStepStatus.PENDING.value)
        in (
            PlanStepStatus.COMPLETE.value,
            PlanStepStatus.ERROR.value,
            PlanStepStatus.BLOCKED.value,
            PlanStepStatus.CANCELLED.value,
        )
        for s in plan
    )
    if finished:
        return False
    return len(state.get("action_signatures") or []) >= 6


def should_replan(state: dict[str, Any], last_error: Optional[str] = None) -> tuple[bool, str]:
    if last_error:
        return True, ReplanReason.TOOL_OR_AGENT_ERROR.value
    if should_force_replan(state.get("action_signatures") or []):
        return True, ReplanReason.REPEATED_ACTION_SIGNATURES.value
    if plan_unchanged(state):
        return True, ReplanReason.PLAN_STALLED.value
    budget = state.get("budget") or {}
    used = int(budget.get("steps_used") or 0)
    max_steps = int(budget.get("max_steps") or 20)
    if used >= max_steps:
        return False, StopReason.BUDGET_EXHAUSTED.value
    return False, ReplanReason.NONE.value


def should_stop(state: dict[str, Any]) -> tuple[bool, str]:
    try:
        from agents.run_control import is_cancelled, spend_ok

        rid = state.get("run_id")
        if is_cancelled(rid):
            return True, StopReason.USER_STOP.value
        ok, _ = spend_ok(rid)
        if not ok:
            return True, StopReason.SPEND_CAP.value
    except Exception:
        # Keep cancel/spend visible; do not silently disable them.
        raise
    budget = state.get("budget") or {}
    used = int(budget.get("steps_used") or 0)
    max_steps = int(budget.get("max_steps") or 20)
    if used >= max_steps:
        return True, StopReason.BUDGET_EXHAUSTED.value
    sigs = state.get("action_signatures") or []
    if len(sigs) >= 3 and should_stop_streak(sigs[-1], "", [{"action": s} for s in sigs], streak_limit=3):
        return True, StopReason.NO_PROGRESS.value
    replans = int(budget.get("replans") or 0)
    if replans >= 2:
        return True, StopReason.REPLAN_LIMIT.value
    return False, StopReason.NONE.value


def verify_success_criteria(state: dict[str, Any], reply: str) -> dict[str, Any]:
    """
    Deterministic checks only. Does not ask the same model if it 'succeeded'.
    """
    spec = state.get("task_spec") or {}
    criteria = list(spec.get("success_criteria") or [])
    errors = state.get("errors") or []
    results: list[dict[str, Any]] = []
    all_ok = True
    text = (reply or "").lower()
    for c in criteria:
        cl = c.lower()
        ok = True
        reason = "stated in reply or no hard failure"
        if "api acknowledgement" in cl:
            ok = "ok: false" not in text and "awaiting user confirmation" not in text
            reason = "API ack present" if ok else "missing API ack or pending approval"
        if "sandbox" in cl and errors:
            ok = False
            reason = "sandbox/agent errors recorded"
        if not ok:
            all_ok = False
        results.append({"criterion": c, "ok": ok, "reason": reason})
    if errors and all_ok:
        all_ok = False
        results.append({"criterion": "no_unresolved_errors", "ok": False, "reason": errors[-1]})
    return {"ok": all_ok, "checks": results}


_WRITER_TOOLS = frozenset({"coding", "shell", "swe", "code"})


def _reply_key(text: object) -> str:
    return " ".join(str(text or "").split()).lower()


def _clip_reply(text: object, limit: int = 240) -> str:
    flat = " ".join(str(text or "").split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def find_result_conflicts(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pairs of writer steps that named the same file and returned different text.

    A blocked step is left out. Identical text is agreement, not a conflict.
    Neither side is discarded; the caller prints both.
    """
    found: list[dict[str, Any]] = []
    rows = [row for row in (records or []) if isinstance(row, dict)]
    for i, left in enumerate(rows):
        for right in rows[i + 1 :]:
            if str(left.get("status") or "") == "blocked" or str(right.get("status") or "") == "blocked":
                continue
            shared = set(left.get("files") or []) & set(right.get("files") or [])
            if not shared:
                continue
            if _reply_key(left.get("reply")) == _reply_key(right.get("reply")):
                continue
            if str(left.get("tool") or "").lower() not in _WRITER_TOOLS:
                continue
            if str(right.get("tool") or "").lower() not in _WRITER_TOOLS:
                continue
            found.append(
                {
                    "files": sorted(shared),
                    "steps": [left.get("index"), right.get("index")],
                    "titles": [str(left.get("title") or ""), str(right.get("title") or "")],
                    "clips": [_clip_reply(left.get("reply")), _clip_reply(right.get("reply"))],
                }
            )
    return found


def format_conflict_section(conflicts: list[dict[str, Any]]) -> str:
    if not conflicts:
        return ""
    lines = [
        "### Conflict",
        "More than one step changed the same file. Both results are kept.",
    ]
    for item in conflicts:
        names = ", ".join(f"`{name}`" for name in (item.get("files") or []))
        lines.append(f"Shared files: {names}")
        titles = list(item.get("titles") or [])
        clips = list(item.get("clips") or [])
        for title, clip in zip(titles, clips):
            lines.append(f"- {title}: {clip}")
    return "\n".join(lines)


def classify_failure(first_error: Optional[str], verify: Optional[dict[str, Any]], stop_reason: str) -> str:
    if first_error:
        low = first_error.lower()
        if "approval" in low or "armed" in low:
            return FailureClass.PERMISSION.value
        if "token" in low or "oauth" in low:
            return FailureClass.PERMISSION.value
        if "argument" in low or "requires" in low:
            return FailureClass.TOOL_ARGUMENTS.value
        return FailureClass.TOOL_EXECUTION.value
    if verify and not verify.get("ok"):
        return FailureClass.VERIFICATION.value
    if stop_reason in (
        StopReason.BUDGET_EXHAUSTED.value,
        StopReason.NO_PROGRESS.value,
        StopReason.REPLAN_LIMIT.value,
    ):
        return FailureClass.TERMINATION.value
    return parse_failure_class(FailureClass.REASONING).value
