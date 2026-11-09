"""Durable task + plan-step + agent-thread status machines."""
from __future__ import annotations

from enum import StrEnum
from typing import Any, Iterable, Optional

from agents.lifecycles._base import parse_state, transition


class TaskStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    BLOCKED = "blocked"
    WAITING_APPROVAL = "waiting_approval"
    PAUSED = "paused"
    COMPLETE = "complete"
    COMPLETED = "completed"  # legacy alias stored on disk
    ERROR = "error"
    CANCELLED = "cancelled"
    CANCELED = "canceled"  # legacy alias
    SKIPPED = "skipped"


class PlanStepStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    COMPLETE = "complete"
    ERROR = "error"
    BLOCKED = "blocked"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class AgentThreadStatus(StrEnum):
    IDLE = "idle"
    ACTIVE = "active"
    BLOCKED = "blocked"
    COMPLETE = "complete"
    ERROR = "error"
    UNFINISHED = "unfinished"


_OPEN = frozenset(
    {
        TaskStatus.PENDING,
        TaskStatus.ACTIVE,
        TaskStatus.BLOCKED,
        TaskStatus.WAITING_APPROVAL,
        TaskStatus.PAUSED,
        TaskStatus.ERROR,
    }
)

_TASK_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.PENDING: frozenset(
        {
            TaskStatus.ACTIVE,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
            TaskStatus.SKIPPED,
            TaskStatus.WAITING_APPROVAL,
            TaskStatus.BLOCKED,
        }
    ),
    TaskStatus.ACTIVE: frozenset(
        {
            TaskStatus.BLOCKED,
            TaskStatus.WAITING_APPROVAL,
            TaskStatus.PAUSED,
            TaskStatus.COMPLETE,
            TaskStatus.COMPLETED,
            TaskStatus.ERROR,
            TaskStatus.CANCELLED,
            TaskStatus.CANCELED,
            TaskStatus.SKIPPED,
        }
    ),
    TaskStatus.BLOCKED: frozenset(
        {
            TaskStatus.ACTIVE,
            TaskStatus.WAITING_APPROVAL,
            TaskStatus.PAUSED,
            TaskStatus.COMPLETE,
            TaskStatus.ERROR,
            TaskStatus.CANCELLED,
            TaskStatus.CANCELED,
        }
    ),
    TaskStatus.WAITING_APPROVAL: frozenset(
        {
            TaskStatus.ACTIVE,
            TaskStatus.BLOCKED,
            TaskStatus.PAUSED,
            TaskStatus.COMPLETE,
            TaskStatus.ERROR,
            TaskStatus.CANCELLED,
            TaskStatus.CANCELED,
        }
    ),
    TaskStatus.PAUSED: frozenset(
        {
            TaskStatus.ACTIVE,
            TaskStatus.PENDING,
            TaskStatus.CANCELLED,
            TaskStatus.CANCELED,
            TaskStatus.SKIPPED,
            TaskStatus.COMPLETE,
            TaskStatus.ERROR,
        }
    ),
    TaskStatus.COMPLETE: frozenset(),
    TaskStatus.COMPLETED: frozenset(),
    TaskStatus.ERROR: frozenset(
        {
            TaskStatus.PENDING,
            TaskStatus.ACTIVE,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.CANCELLED: frozenset(),
    TaskStatus.CANCELED: frozenset(),
    TaskStatus.SKIPPED: frozenset(),
}

_STEP_TRANSITIONS: dict[PlanStepStatus, frozenset[PlanStepStatus]] = {
    PlanStepStatus.PENDING: frozenset(
        {
            PlanStepStatus.ACTIVE,
            PlanStepStatus.SKIPPED,
            PlanStepStatus.BLOCKED,
            PlanStepStatus.ERROR,
            PlanStepStatus.COMPLETE,
            PlanStepStatus.CANCELLED,
        }
    ),
    PlanStepStatus.ACTIVE: frozenset(
        {
            PlanStepStatus.COMPLETE,
            PlanStepStatus.ERROR,
            PlanStepStatus.BLOCKED,
            PlanStepStatus.SKIPPED,
            PlanStepStatus.PENDING,
            PlanStepStatus.CANCELLED,
        }
    ),
    PlanStepStatus.COMPLETE: frozenset(),
    PlanStepStatus.ERROR: frozenset(
        {
            PlanStepStatus.PENDING,
            PlanStepStatus.ACTIVE,
            PlanStepStatus.SKIPPED,
        }
    ),
    PlanStepStatus.BLOCKED: frozenset(
        {
            PlanStepStatus.ACTIVE,
            PlanStepStatus.PENDING,
            PlanStepStatus.COMPLETE,
            PlanStepStatus.ERROR,
            PlanStepStatus.SKIPPED,
        }
    ),
    PlanStepStatus.SKIPPED: frozenset(),
    PlanStepStatus.CANCELLED: frozenset(),
}

_THREAD_TRANSITIONS: dict[AgentThreadStatus, frozenset[AgentThreadStatus]] = {
    AgentThreadStatus.IDLE: frozenset({AgentThreadStatus.ACTIVE}),
    AgentThreadStatus.ACTIVE: frozenset(
        {
            AgentThreadStatus.BLOCKED,
            AgentThreadStatus.COMPLETE,
            AgentThreadStatus.ERROR,
            AgentThreadStatus.UNFINISHED,
            AgentThreadStatus.IDLE,
        }
    ),
    AgentThreadStatus.BLOCKED: frozenset(
        {
            AgentThreadStatus.ACTIVE,
            AgentThreadStatus.COMPLETE,
            AgentThreadStatus.ERROR,
            AgentThreadStatus.UNFINISHED,
        }
    ),
    AgentThreadStatus.COMPLETE: frozenset(
        {
            AgentThreadStatus.ACTIVE,
            AgentThreadStatus.IDLE,
            AgentThreadStatus.UNFINISHED,
        }
    ),
    AgentThreadStatus.ERROR: frozenset({AgentThreadStatus.ACTIVE, AgentThreadStatus.IDLE}),
    AgentThreadStatus.UNFINISHED: frozenset(
        {
            AgentThreadStatus.ACTIVE,
            AgentThreadStatus.IDLE,
            AgentThreadStatus.COMPLETE,
            AgentThreadStatus.ERROR,
        }
    ),
}


def stored_task_status(raw: object) -> Optional[TaskStatus]:
    """A label already on the task. Blank and unknown stay unknown.

    This does not invent ``active``. Creating a task is the only writer that
    may store that literal when nothing was there before.
    """
    text = str(raw or "").strip().lower()
    if not text:
        return None
    try:
        return TaskStatus(text)
    except ValueError:
        return None


def normalize_task_status(raw: object, *, default: TaskStatus = TaskStatus.ACTIVE) -> TaskStatus:
    return stored_task_status(raw) or default


def is_open_task(raw: object) -> bool:
    """Same open labels as the Resume control.

    A blank or unknown label is not open. It is not treated as active.
    """
    return str(raw or "").strip().lower() in {status.value for status in _OPEN}


def task_can_resume(raw: object) -> bool:
    """True when a leftover plan may run again. Complete and cancelled stay finished."""
    return is_open_task(raw)


def set_task_status(
    current: object,
    next_status: object,
    *,
    strict: bool = False,
) -> TaskStatus:
    cur = normalize_task_status(current)
    nxt = normalize_task_status(next_status, default=cur)
    return transition(cur, nxt, _TASK_TRANSITIONS, strict=strict)


def normalize_step_status(raw: object, *, default: PlanStepStatus = PlanStepStatus.PENDING) -> PlanStepStatus:
    return parse_state(PlanStepStatus, raw, default=default)


def set_step_status(
    current: object,
    next_status: object,
    *,
    strict: bool = False,
) -> PlanStepStatus:
    cur = normalize_step_status(current)
    nxt = normalize_step_status(next_status, default=cur)
    return transition(cur, nxt, _STEP_TRANSITIONS, strict=strict)


def advance_plan_step(plan: list[dict[str, Any]], index: int, status: object) -> list[dict[str, Any]]:
    """Apply a step status and activate the next pending step when completing."""
    if not (0 <= index < len(plan)):
        return plan
    step = plan[index]
    step["status"] = str(set_step_status(step.get("status"), status))
    if index + 1 < len(plan) and step["status"] == PlanStepStatus.COMPLETE.value:
        nxt = plan[index + 1]
        if normalize_step_status(nxt.get("status")) == PlanStepStatus.PENDING:
            nxt["status"] = set_step_status(
                nxt.get("status"), PlanStepStatus.ACTIVE, strict=False
            ).value
    return plan


def derive_task_status(
    plan: Iterable[dict[str, Any]],
    *,
    errors: Optional[list] = None,
    pending_approval: bool = False,
    current: object = TaskStatus.ACTIVE,
) -> TaskStatus:
    """Mirror agents.tasks.sync_from_agent_state derivation with named states."""
    steps = list(plan or [])
    statuses = {normalize_step_status(s.get("status")) for s in steps}
    derived: TaskStatus
    if errors and PlanStepStatus.ERROR in statuses:
        derived = TaskStatus.ERROR
    elif PlanStepStatus.ACTIVE in statuses:
        derived = TaskStatus.ACTIVE
    elif PlanStepStatus.BLOCKED in statuses:
        derived = TaskStatus.BLOCKED
    elif PlanStepStatus.CANCELLED in statuses:
        derived = TaskStatus.CANCELLED
    elif steps and statuses and statuses.issubset(
        {PlanStepStatus.COMPLETE, PlanStepStatus.SKIPPED}
    ):
        derived = TaskStatus.COMPLETE
    elif PlanStepStatus.ERROR in statuses:
        derived = TaskStatus.ERROR
    else:
        derived = normalize_task_status(current, default=TaskStatus.ACTIVE)
    if pending_approval and derived in {TaskStatus.ACTIVE, TaskStatus.BLOCKED}:
        derived = TaskStatus.WAITING_APPROVAL
    return derived


def set_thread_status(
    current: object,
    next_status: object,
    *,
    strict: bool = False,
) -> AgentThreadStatus:
    cur = parse_state(AgentThreadStatus, current, default=AgentThreadStatus.IDLE)
    nxt = parse_state(AgentThreadStatus, next_status, default=cur)
    return transition(cur, nxt, _THREAD_TRANSITIONS, strict=strict)
