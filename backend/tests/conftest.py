"""Pytest hooks: reset shared process state between tests (suite isolation)."""
from __future__ import annotations

import os

import pytest

from tests._isolation import (
    install_unittest_isolation,
    reset_process_test_state,
    restore_prometheus_env,
    snapshot_prometheus_env,
)

install_unittest_isolation()


@pytest.fixture(autouse=True)
def _prometheus_suite_isolation():
    env_before = snapshot_prometheus_env()
    cwd_before = os.getcwd()
    reset_process_test_state(cwd=cwd_before)
    yield
    reset_process_test_state(cwd=cwd_before)
    restore_prometheus_env(env_before)
    try:
        from config import _invalidate_config_cache

        _invalidate_config_cache()
    except Exception:
        pass
