"""Pytest hooks: reset shared process state between tests (suite isolation)."""
from __future__ import annotations

import asyncio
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


@pytest.fixture(autouse=True)
def _prometheus_ci_agent_default(monkeypatch):
    """CI checkouts have no user_data; product default is Ask.

    Local workstations often have Agent in prometheus-config.yaml, so write/host
    tests pass there and fail on Actions. Seed Agent for the suite; tests that
    assert Ask behavior already patch get_run_mode back to ask.
    """
    monkeypatch.setattr("config.get_run_mode", lambda: "agent")
    monkeypatch.setattr("agents.execution_policy.get_run_mode", lambda: "agent")


@pytest.fixture(autouse=True)
def _prometheus_asyncio_run_compat(monkeypatch):
    """Windows CI plugins leave a running loop; sync tests that call asyncio.run fail.

    Route the stdlib name through tests._async_compat.run for the whole suite.
    """
    from tests._async_compat import run as safe_run

    monkeypatch.setattr(asyncio, "run", safe_run)
