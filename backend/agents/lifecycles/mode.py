"""Composer run mode and autonomy level machines."""
from __future__ import annotations

from enum import StrEnum
from typing import Any

from agents.lifecycles._base import parse_state


class RunMode(StrEnum):
    ASK = "ask"
    PLAN = "plan"
    DRAFT = "draft"
    AGENT = "agent"
    ARCHITECT = "architect"


class AutonomyLevel(StrEnum):
    """Two real authorization tiers. Legacy five-way labels alias into these."""

    CONFIRM = "confirm"
    ASSIST = "assist"


# Modes may switch freely from Settings / composer; no illegal edges.
_RUN_MODE_VALUES = frozenset(RunMode)
_AUTONOMY_VALUES = frozenset(AutonomyLevel)

# Legacy Settings values → canonical tier (F05: five labels were two behaviors).
_AUTONOMY_ALIASES: dict[str, AutonomyLevel] = {
    "confirm": AutonomyLevel.CONFIRM,
    "assist": AutonomyLevel.ASSIST,
    "recommend": AutonomyLevel.CONFIRM,
    "draft": AutonomyLevel.CONFIRM,
    "gated": AutonomyLevel.CONFIRM,
    "low_risk_auto": AutonomyLevel.ASSIST,
    "limited_auto": AutonomyLevel.ASSIST,
}

# One authorization table shared by UI and API. approve_* is what needs HITL.
AUTONOMY_AUTHORIZATION_TABLE: tuple[dict[str, Any], ...] = (
    {
        "id": AutonomyLevel.CONFIRM.value,
        "label": "Ask before changing anything",
        "description": "Looks up and reads freely. File edits, shell, mail, and screen control wait for you.",
        "approve_write": True,
        "approve_high_impact": True,
        "aliases": ("recommend", "draft", "gated"),
    },
    {
        "id": AutonomyLevel.ASSIST.value,
        "label": "Do low-risk changes on its own",
        "description": "May apply ordinary writes without asking. High-impact actions (delete, push, publish, spend) still wait.",
        "approve_write": False,
        "approve_high_impact": True,
        "aliases": ("low_risk_auto", "limited_auto"),
    },
)

_AUTONOMY_BY_ID = {row["id"]: row for row in AUTONOMY_AUTHORIZATION_TABLE}


def autonomy_authorization_table() -> list[dict[str, Any]]:
    """Public copy of the shared autonomy authorization table."""
    return [dict(row) for row in AUTONOMY_AUTHORIZATION_TABLE]


def autonomy_row(level: object) -> dict[str, Any]:
    parsed = parse_autonomy(level)
    return dict(_AUTONOMY_BY_ID[parsed.value])


def parse_run_mode(raw: object, *, default: RunMode = RunMode.ASK) -> RunMode:
    text = str(raw or "").strip().lower()
    if text in _RUN_MODE_VALUES:
        return RunMode(text)
    return default


def parse_autonomy(raw: object, *, default: AutonomyLevel = AutonomyLevel.CONFIRM) -> AutonomyLevel:
    text = str(raw or "").strip().lower()
    mapped = _AUTONOMY_ALIASES.get(text)
    if mapped is not None:
        return mapped
    if text in _AUTONOMY_VALUES:
        return AutonomyLevel(text)
    return default


def run_mode_blocks_writes(mode: object) -> bool:
    return parse_run_mode(mode) in {RunMode.ASK, RunMode.PLAN, RunMode.ARCHITECT}


def run_mode_blocks_host_exec(mode: object) -> bool:
    """Ask/Plan/Architect/Draft must not spawn host IDE Run, tests, or PTY scripts."""
    return parse_run_mode(mode) in {
        RunMode.ASK,
        RunMode.PLAN,
        RunMode.ARCHITECT,
        RunMode.DRAFT,
    }


def run_mode_force_hitl(mode: object) -> bool:
    return parse_run_mode(mode) == RunMode.DRAFT


def autonomy_needs_approval(level: object, risk: object) -> bool:
    from agents.lifecycles.approval import ActionRisk, classify_risk_label

    row = autonomy_row(level)
    r = classify_risk_label(risk)
    if r == ActionRisk.HIGH_IMPACT:
        return bool(row["approve_high_impact"])
    if r == ActionRisk.WRITE:
        return bool(row["approve_write"])
    return False
