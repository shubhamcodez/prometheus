"""Mid-chat model switch gate machine."""
from __future__ import annotations

from enum import StrEnum
from typing import Any, Optional

from agents.lifecycles._base import parse_state
from agents.lifecycles.run import ChildRunStatus, RunStatus, parse_child_status, parse_run_status


class ModelSwitchGate(StrEnum):
    ALLOWED = "allowed"
    BLOCKED_LIVE_RUN = "blocked_live_run"
    BLOCKED_LIVE_CHILD = "blocked_live_child"


def parse_model_switch_gate(
    raw: object, *, default: ModelSwitchGate = ModelSwitchGate.ALLOWED
) -> ModelSwitchGate:
    return parse_state(ModelSwitchGate, raw, default=default)


def classify_model_switch_gate(
    run: Optional[dict[str, Any]],
    *,
    children: Optional[list] = None,
) -> ModelSwitchGate:
    if run and parse_run_status(run.get("status"), default=RunStatus.COMPLETE) == RunStatus.RUNNING:
        return ModelSwitchGate.BLOCKED_LIVE_RUN
    for child in children or (run or {}).get("children") or []:
        status = parse_child_status(
            (child or {}).get("status"), default=ChildRunStatus.COMPLETE
        )
        if status in {ChildRunStatus.RUNNING, ChildRunStatus.ACTIVE}:
            return ModelSwitchGate.BLOCKED_LIVE_CHILD
    return ModelSwitchGate.ALLOWED
