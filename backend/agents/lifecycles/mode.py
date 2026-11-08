"""Composer run mode and autonomy level machines."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state


class RunMode(StrEnum):
    ASK = "ask"
    PLAN = "plan"
    DRAFT = "draft"
    AGENT = "agent"
    ARCHITECT = "architect"


class AutonomyLevel(StrEnum):
    RECOMMEND = "recommend"
    DRAFT = "draft"
    LOW_RISK_AUTO = "low_risk_auto"
    GATED = "gated"
    LIMITED_AUTO = "limited_auto"


# Modes may switch freely from Settings / composer; no illegal edges.
_RUN_MODE_VALUES = frozenset(RunMode)
_AUTONOMY_VALUES = frozenset(AutonomyLevel)


def parse_run_mode(raw: object, *, default: RunMode = RunMode.ASK) -> RunMode:
    text = str(raw or "").strip().lower()
    if text in _RUN_MODE_VALUES:
        return RunMode(text)
    return default


def parse_autonomy(raw: object, *, default: AutonomyLevel = AutonomyLevel.GATED) -> AutonomyLevel:
    text = str(raw or "").strip().lower()
    if text in _AUTONOMY_VALUES:
        return AutonomyLevel(text)
    return default


def run_mode_blocks_writes(mode: object) -> bool:
    return parse_run_mode(mode) in {RunMode.ASK, RunMode.PLAN, RunMode.ARCHITECT}


def run_mode_force_hitl(mode: object) -> bool:
    return parse_run_mode(mode) == RunMode.DRAFT


def autonomy_needs_approval(level: object, risk: object) -> bool:
    from agents.lifecycles.approval import ActionRisk, classify_risk_label

    lvl = parse_autonomy(level)
    r = classify_risk_label(risk)
    if lvl in (AutonomyLevel.RECOMMEND, AutonomyLevel.DRAFT):
        return r in (ActionRisk.WRITE, ActionRisk.HIGH_IMPACT)
    if lvl in (AutonomyLevel.LOW_RISK_AUTO, AutonomyLevel.LIMITED_AUTO):
        return r == ActionRisk.HIGH_IMPACT
    return r in (ActionRisk.WRITE, ActionRisk.HIGH_IMPACT)
