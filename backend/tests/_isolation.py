"""Process-level suite isolation for unittest + pytest.

Leftover ``start_run`` pins, PROMETHEUS_* env, cwd, and ContextVars previously
let one suite fail another (S0: Ask-mode bleed into ``test_unattended_ceiling``).
"""
from __future__ import annotations

import os
import unittest
from typing import Optional

_INSTALLED = False
_BASE_CWD = os.getcwd()


def snapshot_prometheus_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k.startswith("PROMETHEUS")}


def restore_prometheus_env(before: dict[str, str]) -> None:
    now = {k for k in os.environ if k.startswith("PROMETHEUS")}
    for key in now - before.keys():
        os.environ.pop(key, None)
    for key, value in before.items():
        os.environ[key] = value


def reset_process_test_state(*, cwd: Optional[str] = None) -> None:
    """Clear shared runtime state that must not cross test boundaries."""
    try:
        from agents.run_control import reset_for_tests as reset_runs

        reset_runs()
    except Exception:
        pass
    try:
        from agents.execution_policy import reset_for_tests as reset_policy

        reset_policy()
    except Exception:
        pass
    try:
        from runtime.revocation import reset_for_tests as reset_revocation

        reset_revocation()
    except Exception:
        pass
    try:
        from auth.sidecar_handshake import reset_handshake_state_for_tests

        reset_handshake_state_for_tests()
    except Exception:
        pass
    try:
        from config import _invalidate_config_cache

        _invalidate_config_cache()
    except Exception:
        pass
    try:
        from ontology import reset_ontology_for_tests

        reset_ontology_for_tests()
    except Exception:
        pass
    # Workspace watch stamps are process-global; a prior suite's baseline must
    # not swallow the first change event of the next TemporaryDirectory path.
    try:
        from tools import remaining as _remaining

        stamps = getattr(_remaining, "_STAMPS", None)
        if stamps is not None:
            stamps.clear()
        events = getattr(_remaining, "_EVENTS", None)
        if isinstance(events, list):
            events.clear()
    except Exception:
        pass
    target = cwd if cwd is not None else _BASE_CWD
    try:
        if target and os.path.isdir(target) and os.getcwd() != target:
            os.chdir(target)
    except OSError:
        pass


def install_unittest_isolation() -> None:
    """Wrap TestCase.run so ``python -m unittest`` gets the same reset as pytest."""
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True
    original = unittest.TestCase.run

    def run(self, result=None):  # type: ignore[no-untyped-def]
        env_before = snapshot_prometheus_env()
        cwd_before = os.getcwd()
        reset_process_test_state(cwd=cwd_before)
        try:
            return original(self, result)
        finally:
            reset_process_test_state(cwd=cwd_before)
            restore_prometheus_env(env_before)
            try:
                from config import _invalidate_config_cache

                _invalidate_config_cache()
            except Exception:
                pass

    unittest.TestCase.run = run  # type: ignore[method-assign]
