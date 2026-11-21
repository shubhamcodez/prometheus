"""F20 / PR-01: red-before-green CI canary.

Default path is green so normal CI stays green.
Set PROMETHEUS_CI_CANARY_BREAK=1 (or flip the sentinel below) to prove the
gate fails closed with a nonzero pytest exit — locally or on Actions.
"""
from __future__ import annotations

import os
import unittest


# Flip to True only for a deliberate red-before-green proof PR / local probe.
# Prefer the env var so the committed tree stays green.
_FORCE_RED = False


class CiCanaryTests(unittest.TestCase):
    def test_ci_canary_green_unless_deliberately_broken(self):
        break_requested = (
            _FORCE_RED
            or os.environ.get("PROMETHEUS_CI_CANARY_BREAK", "").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        self.assertFalse(
            break_requested,
            "CI canary deliberately broken (PROMETHEUS_CI_CANARY_BREAK or "
            "_FORCE_RED). Unset the env / restore False so the gate goes green.",
        )
