"""Run allowance meter: ok → warn → critical → capped.

The thresholds match the live meter in the client (`frontend/src/spendLifecycle.js`).
`capped` is the only phase that halts a run. Warn and critical are signals.
"""
from __future__ import annotations

import math
from enum import StrEnum


class SpendPhase(StrEnum):
    OK = "ok"
    WARN = "warn"
    CRITICAL = "critical"
    CAPPED = "capped"


def spend_percent(used: int, cap: int) -> int:
    """Non-negative percent, rounded the way `Math.round` rounds."""
    if cap <= 0:
        return 0
    scaled = (int(used) / int(cap)) * 100
    rounded = int(math.floor(scaled + 0.5))
    return max(0, min(100, rounded))


def classify_spend_phase(used: int, cap: int, warn: int) -> SpendPhase:
    """Same order as the control-plane meter: cap, then 90%, then warn or 75%."""
    spent = int(used or 0)
    limit = int(cap or 0)
    warning = int(warn or 0)
    pct = spend_percent(spent, limit)
    if spent >= limit:
        return SpendPhase.CAPPED
    if pct >= 90:
        return SpendPhase.CRITICAL
    if spent >= warning or pct >= 75:
        return SpendPhase.WARN
    return SpendPhase.OK
