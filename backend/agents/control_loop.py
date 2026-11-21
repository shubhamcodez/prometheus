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
    from agents.task_machine import normalize_budget

    budget = normalize_budget(state.get("budget") or {})
    if budget.steps_used >= budget.max_steps:
        return False, StopReason.BUDGET_EXHAUSTED.value
    if budget.replans >= budget.max_replans:
        return False, StopReason.REPLAN_LIMIT.value
    if last_error:
        return True, ReplanReason.TOOL_OR_AGENT_ERROR.value
    if should_force_replan(state.get("action_signatures") or []):
        return True, ReplanReason.REPEATED_ACTION_SIGNATURES.value
    if plan_unchanged(state):
        return True, ReplanReason.PLAN_STALLED.value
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
    from agents.task_machine import MAX_REPLAN_DEPTH, normalize_budget

    budget = normalize_budget(state.get("budget") or {})
    if budget.steps_used >= budget.max_steps:
        return True, StopReason.BUDGET_EXHAUSTED.value
    sigs = state.get("action_signatures") or []
    if len(sigs) >= 3 and should_stop_streak(sigs[-1], "", [{"action": s} for s in sigs], streak_limit=3):
        return True, StopReason.NO_PROGRESS.value
    max_replans = int(budget.max_replans if budget.max_replans is not None else MAX_REPLAN_DEPTH)
    if budget.replans >= max_replans:
        return True, StopReason.REPLAN_LIMIT.value
    return False, StopReason.NONE.value


def enforce_plan_budgets(
    state: dict[str, Any],
    plan: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Clip specialist count and refuse to continue when step/replan budgets are spent.

    Returns ``(plan, stop_reason)``. A non-empty stop_reason means the caller
    must halt — exhaustion cannot silently continue (F10).
    """
    from agents.task_machine import clip_plan_to_specialist_budget, normalize_budget

    budget = normalize_budget(state.get("budget") or {})
    clipped = clip_plan_to_specialist_budget(list(plan or []), budget.as_dict())
    stop, reason = should_stop(state)
    if stop and reason:
        return clipped, reason
    return clipped, None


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


_FINISHED_STEP = frozenset(
    {
        PlanStepStatus.COMPLETE.value,
        PlanStepStatus.CANCELLED.value,
        PlanStepStatus.BLOCKED.value,
        PlanStepStatus.SKIPPED.value,
    }
)


def unfinished_plan_steps(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Plan rows that a bounded replan may still schedule (pending / active / error)."""
    out: list[dict[str, Any]] = []
    for step in list((state or {}).get("plan") or []):
        if not isinstance(step, dict):
            continue
        status = str(step.get("status") or PlanStepStatus.PENDING.value).strip().lower()
        if status in _FINISHED_STEP:
            continue
        out.append(dict(step))
    return out


def _narrow_goal(goal: str, reason: str) -> str:
    base = " ".join(str(goal or "").split()).strip() or "finish the remaining work"
    why = " ".join(str(reason or ReplanReason.PLAN_STALLED.value).split()).strip()
    prefix = f"Replan after {why}: narrow and finish — "
    if base.lower().startswith("replan after "):
        return base[:800]
    return (prefix + base)[:800]


def build_replan_agents(
    state: dict[str, Any],
    reason: str,
    *,
    records: Optional[list[dict[str, Any]]] = None,
    prior_agents: Optional[list[dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Deterministic replan plan — same tool ceiling, narrowed goals, no new powers.

    Prefers unfinished agent-state plan steps, then prior supervisor agents /
    writer records. Never invents desktop/browser/mcp when they were not already
    on the plan. Empty list means there is nothing honest to execute.
    """
    from agents.task_machine import clip_plan_to_specialist_budget, normalize_budget

    budget = normalize_budget((state or {}).get("budget") or {})
    agents: list[dict[str, Any]] = []
    for step in unfinished_plan_steps(state):
        tool = str(step.get("tool") or step.get("agent") or "").strip()
        if not tool:
            continue
        agents.append(
            {
                "agent": tool,
                "tool": tool,
                "skill": str(step.get("skill") or "").strip(),
                "goal": _narrow_goal(str(step.get("goal") or ""), reason),
            }
        )
    if not agents:
        for item in list(prior_agents or []):
            if not isinstance(item, dict):
                continue
            tool = str(item.get("tool") or item.get("agent") or "").strip()
            if not tool:
                continue
            agents.append(
                {
                    "agent": tool,
                    "tool": tool,
                    "skill": str(item.get("skill") or "").strip(),
                    "goal": _narrow_goal(str(item.get("goal") or ""), reason),
                }
            )
    if not agents:
        for row in reversed(list(records or [])):
            if not isinstance(row, dict):
                continue
            if str(row.get("status") or "") == "blocked":
                continue
            tool = str(row.get("tool") or "").strip()
            if not tool:
                continue
            title = str(row.get("title") or "").strip()
            goal = str(row.get("reply") or title or state.get("goal") or "").strip()
            # Prefer the recorded step title / original goal over a long reply.
            if title.startswith("Subagent"):
                goal = str(state.get("goal") or title)
            agents.append(
                {
                    "agent": tool,
                    "tool": tool,
                    "skill": "",
                    "goal": _narrow_goal(goal[:240], reason),
                }
            )
            break
    if not agents:
        goal = str((state or {}).get("goal") or "").strip()
        if goal:
            # Last resort: chat-only replan is not a tool elevation; skip.
            return []
    return clip_plan_to_specialist_budget(agents, budget.as_dict())


def clear_replan_stall_signals(state: dict[str, Any]) -> dict[str, Any]:
    """Drop progress-stall signatures so the admitted replan can actually run.

    Keeps errors / findings / budget counters. Does not reset ``steps_used`` or
    ``replans``.
    """
    out = dict(state or {})
    out["action_signatures"] = []
    return out
