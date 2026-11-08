"""Local GGUF download / load job status machine + runtime probe health."""
from __future__ import annotations

from enum import StrEnum

from agents.lifecycles._base import parse_state, transition


class LocalModelJobStatus(StrEnum):
    IDLE = "idle"
    DOWNLOADING = "downloading"
    LOADING = "loading"
    REMOVING = "removing"
    READY = "ready"
    ERROR = "error"
    CANCELLED = "cancelled"


class RuntimeHealth(StrEnum):
    """Exclusive llama/geniex/accel probe: idle | loading | ready."""

    IDLE = "idle"
    LOADING = "loading"
    READY = "ready"


_HEALTH_TRANSITIONS: dict[RuntimeHealth, frozenset[RuntimeHealth]] = {
    RuntimeHealth.IDLE: frozenset({RuntimeHealth.LOADING, RuntimeHealth.READY}),
    RuntimeHealth.LOADING: frozenset(
        {RuntimeHealth.READY, RuntimeHealth.IDLE, RuntimeHealth.LOADING}
    ),
    RuntimeHealth.READY: frozenset({RuntimeHealth.IDLE, RuntimeHealth.LOADING}),
}


_TRANSITIONS: dict[LocalModelJobStatus, frozenset[LocalModelJobStatus]] = {
    LocalModelJobStatus.IDLE: frozenset(
        {
            LocalModelJobStatus.DOWNLOADING,
            LocalModelJobStatus.LOADING,
            LocalModelJobStatus.REMOVING,
            LocalModelJobStatus.READY,
            LocalModelJobStatus.ERROR,
        }
    ),
    LocalModelJobStatus.DOWNLOADING: frozenset(
        {
            LocalModelJobStatus.LOADING,
            LocalModelJobStatus.READY,
            LocalModelJobStatus.ERROR,
            LocalModelJobStatus.CANCELLED,
            LocalModelJobStatus.IDLE,
        }
    ),
    LocalModelJobStatus.LOADING: frozenset(
        {
            LocalModelJobStatus.READY,
            LocalModelJobStatus.ERROR,
            LocalModelJobStatus.CANCELLED,
            LocalModelJobStatus.IDLE,
            LocalModelJobStatus.DOWNLOADING,
        }
    ),
    LocalModelJobStatus.REMOVING: frozenset(
        {
            LocalModelJobStatus.IDLE,
            LocalModelJobStatus.ERROR,
            LocalModelJobStatus.CANCELLED,
        }
    ),
    LocalModelJobStatus.READY: frozenset(
        {
            LocalModelJobStatus.IDLE,
            LocalModelJobStatus.DOWNLOADING,
            LocalModelJobStatus.LOADING,
            LocalModelJobStatus.REMOVING,
            LocalModelJobStatus.ERROR,
        }
    ),
    LocalModelJobStatus.ERROR: frozenset(
        {
            LocalModelJobStatus.IDLE,
            LocalModelJobStatus.DOWNLOADING,
            LocalModelJobStatus.LOADING,
            LocalModelJobStatus.REMOVING,
        }
    ),
    LocalModelJobStatus.CANCELLED: frozenset(
        {
            LocalModelJobStatus.IDLE,
            LocalModelJobStatus.DOWNLOADING,
            LocalModelJobStatus.LOADING,
        }
    ),
}


def parse_model_job_status(
    raw: object, *, default: LocalModelJobStatus = LocalModelJobStatus.IDLE
) -> LocalModelJobStatus:
    return parse_state(LocalModelJobStatus, raw, default=default)


def set_model_job_status(
    current: object,
    next_status: object,
    *,
    strict: bool = False,
) -> LocalModelJobStatus:
    cur = parse_model_job_status(current)
    nxt = parse_model_job_status(next_status, default=cur)
    return transition(cur, nxt, _TRANSITIONS, strict=strict)


def parse_runtime_health(
    raw: object, *, default: RuntimeHealth = RuntimeHealth.IDLE
) -> RuntimeHealth:
    return parse_state(RuntimeHealth, raw, default=default)


def set_runtime_health(
    current: object,
    next_status: object,
    *,
    strict: bool = False,
) -> RuntimeHealth:
    cur = parse_runtime_health(current)
    nxt = parse_runtime_health(next_status, default=cur)
    return transition(cur, nxt, _HEALTH_TRANSITIONS, strict=strict)


def classify_runtime_health(
    *,
    ready: bool = False,
    process_alive: bool = False,
    loading: bool = False,
) -> RuntimeHealth:
    """Map process/health probes onto one exclusive runtime status."""
    if ready:
        return RuntimeHealth.READY
    if loading or process_alive:
        return RuntimeHealth.LOADING
    return RuntimeHealth.IDLE
