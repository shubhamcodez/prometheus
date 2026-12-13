"""Explicit lifecycle state machines for runs, jobs, serve, downloads, and related flows.

Ad-hoc status strings and boolean phase flags should transition through these helpers
so cancel / fail / complete semantics stay consistent across layers.
"""

from __future__ import annotations

from enum import Enum
from typing import Generic, Iterable, TypeVar


class InvalidTransition(ValueError):
    """Raised when a lifecycle move is not allowed from the current state."""


class RunStatus(str, Enum):
    """Shared run / stage / cell / UI-session terminal-capable lifecycle."""

    IDLE = "idle"
    RUNNING = "running"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobStatus(str, Enum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    TRAINING = "training"
    EVALUATING = "evaluating"
    DISTILLING = "distilling"
    QUANTIZING = "quantizing"
    OPTIMIZING = "optimizing"
    ANALYZING = "analyzing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ServePhase(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    SERVING = "serving"
    FAILED = "failed"


class ChatPhase(str, Enum):
    OFFLINE = "offline"
    READY = "ready"
    BUSY = "busy"


class DownloadPhase(str, Enum):
    IDLE = "idle"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    FAILED = "failed"


class TrainPhase(str, Enum):
    FRESH = "fresh"
    TRAINING = "training"
    RESUMING = "resuming"
    INTERRUPTED = "interrupted"
    FINISHED = "finished"


class ReloaderPhase(str, Enum):
    RUNNING = "running"
    RESTARTING = "restarting"
    STOPPED = "stopped"


_S = TypeVar("_S", bound=Enum)


class StateMachine(Generic[_S]):
    """Small guarded state holder. Transitions must be listed explicitly."""

    def __init__(self, initial: _S, transitions: dict[_S, frozenset[_S]]) -> None:
        self._state = initial
        self._transitions = transitions

    @property
    def state(self) -> _S:
        return self._state

    def can(self, target: _S) -> bool:
        return target in self._transitions.get(self._state, frozenset())

    def transition(self, target: _S) -> _S:
        if not self.can(target):
            raise InvalidTransition(
                f"invalid {type(target).__name__} transition: "
                f"{_value(self._state)!r} -> {_value(target)!r}"
            )
        self._state = target
        return self._state

    def force(self, target: _S) -> _S:
        """Set state without checking (load/restore only)."""
        self._state = target
        return self._state


def _value(state: Enum) -> str:
    return str(getattr(state, "value", state))


def _as_status(status: RunStatus | str) -> RunStatus:
    return status if isinstance(status, RunStatus) else RunStatus(status)


def _as_job(status: JobStatus | str) -> JobStatus:
    return status if isinstance(status, JobStatus) else JobStatus(status)


_RUN_ACTIVE = frozenset({RunStatus.RUNNING, RunStatus.CANCELLING})
_RUN_TERMINAL = frozenset({RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED})

RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.IDLE: frozenset({RunStatus.RUNNING}),
    RunStatus.RUNNING: frozenset(
        {RunStatus.CANCELLING, RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED}
    ),
    RunStatus.CANCELLING: frozenset({RunStatus.CANCELLED, RunStatus.FAILED, RunStatus.COMPLETED}),
    RunStatus.COMPLETED: frozenset({RunStatus.IDLE, RunStatus.RUNNING}),
    RunStatus.FAILED: frozenset({RunStatus.IDLE, RunStatus.RUNNING}),
    RunStatus.CANCELLED: frozenset({RunStatus.IDLE, RunStatus.RUNNING}),
}

# Manifest / stage / cell start at RUNNING (no idle).
STAGE_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.RUNNING: frozenset({RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED}),
    RunStatus.COMPLETED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
}

_JOB_ACTIVE = frozenset(
    {
        JobStatus.DOWNLOADING,
        JobStatus.TRAINING,
        JobStatus.EVALUATING,
        JobStatus.DISTILLING,
        JobStatus.QUANTIZING,
        JobStatus.OPTIMIZING,
        JobStatus.ANALYZING,
    }
)
_JOB_TERMINAL = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED})
_JOB_ACTION = _JOB_ACTIVE - {JobStatus.DOWNLOADING}

JOB_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.PENDING: _JOB_ACTIVE | {JobStatus.CANCELLED},
    JobStatus.DOWNLOADING: _JOB_ACTION | {JobStatus.FAILED, JobStatus.CANCELLED},
    JobStatus.TRAINING: _JOB_TERMINAL,
    JobStatus.EVALUATING: _JOB_TERMINAL,
    JobStatus.DISTILLING: _JOB_TERMINAL,
    JobStatus.QUANTIZING: _JOB_TERMINAL,
    JobStatus.OPTIMIZING: _JOB_TERMINAL,
    JobStatus.ANALYZING: _JOB_TERMINAL,
    # Re-runs may restart from a previous terminal status.
    JobStatus.COMPLETED: _JOB_ACTIVE | {JobStatus.PENDING},
    JobStatus.FAILED: _JOB_ACTIVE | {JobStatus.PENDING},
    JobStatus.CANCELLED: _JOB_ACTIVE | {JobStatus.PENDING},
}

SERVE_TRANSITIONS: dict[ServePhase, frozenset[ServePhase]] = {
    ServePhase.STOPPED: frozenset({ServePhase.STARTING}),
    ServePhase.STARTING: frozenset({ServePhase.SERVING, ServePhase.FAILED, ServePhase.STOPPED}),
    ServePhase.SERVING: frozenset({ServePhase.STOPPED, ServePhase.FAILED}),
    ServePhase.FAILED: frozenset({ServePhase.STOPPED, ServePhase.STARTING}),
}

CHAT_TRANSITIONS: dict[ChatPhase, frozenset[ChatPhase]] = {
    ChatPhase.OFFLINE: frozenset({ChatPhase.READY}),
    ChatPhase.READY: frozenset({ChatPhase.BUSY, ChatPhase.OFFLINE}),
    ChatPhase.BUSY: frozenset({ChatPhase.READY, ChatPhase.OFFLINE}),
}

DOWNLOAD_TRANSITIONS: dict[DownloadPhase, frozenset[DownloadPhase]] = {
    DownloadPhase.IDLE: frozenset({DownloadPhase.DOWNLOADING}),
    DownloadPhase.DOWNLOADING: frozenset({DownloadPhase.COMPLETED, DownloadPhase.FAILED}),
    DownloadPhase.COMPLETED: frozenset({DownloadPhase.IDLE, DownloadPhase.DOWNLOADING}),
    DownloadPhase.FAILED: frozenset({DownloadPhase.IDLE, DownloadPhase.DOWNLOADING}),
}

TRAIN_TRANSITIONS: dict[TrainPhase, frozenset[TrainPhase]] = {
    TrainPhase.FRESH: frozenset({TrainPhase.TRAINING, TrainPhase.RESUMING}),
    TrainPhase.RESUMING: frozenset({TrainPhase.TRAINING, TrainPhase.FINISHED, TrainPhase.INTERRUPTED}),
    TrainPhase.TRAINING: frozenset({TrainPhase.FINISHED, TrainPhase.INTERRUPTED}),
    TrainPhase.INTERRUPTED: frozenset({TrainPhase.RESUMING, TrainPhase.TRAINING, TrainPhase.FRESH}),
    TrainPhase.FINISHED: frozenset({TrainPhase.FRESH, TrainPhase.RESUMING, TrainPhase.TRAINING}),
}

RELOADER_TRANSITIONS: dict[ReloaderPhase, frozenset[ReloaderPhase]] = {
    ReloaderPhase.RUNNING: frozenset({ReloaderPhase.RESTARTING, ReloaderPhase.STOPPED}),
    ReloaderPhase.RESTARTING: frozenset({ReloaderPhase.RUNNING, ReloaderPhase.STOPPED}),
    ReloaderPhase.STOPPED: frozenset({ReloaderPhase.RUNNING}),
}


def new_run_session(initial: RunStatus = RunStatus.IDLE) -> StateMachine[RunStatus]:
    return StateMachine(initial, RUN_TRANSITIONS)


def new_stage(initial: RunStatus = RunStatus.RUNNING) -> StateMachine[RunStatus]:
    return StateMachine(initial, STAGE_TRANSITIONS)


def new_job(initial: JobStatus = JobStatus.PENDING) -> StateMachine[JobStatus]:
    return StateMachine(initial, JOB_TRANSITIONS)


def new_serve(initial: ServePhase = ServePhase.STOPPED) -> StateMachine[ServePhase]:
    return StateMachine(initial, SERVE_TRANSITIONS)


def new_chat(initial: ChatPhase = ChatPhase.OFFLINE) -> StateMachine[ChatPhase]:
    return StateMachine(initial, CHAT_TRANSITIONS)


def new_download(initial: DownloadPhase = DownloadPhase.IDLE) -> StateMachine[DownloadPhase]:
    return StateMachine(initial, DOWNLOAD_TRANSITIONS)


def new_train(initial: TrainPhase = TrainPhase.FRESH) -> StateMachine[TrainPhase]:
    return StateMachine(initial, TRAIN_TRANSITIONS)


def new_reloader(initial: ReloaderPhase = ReloaderPhase.RUNNING) -> StateMachine[ReloaderPhase]:
    return StateMachine(initial, RELOADER_TRANSITIONS)


def transition_run(current: RunStatus | str, target: RunStatus | str) -> RunStatus:
    machine = StateMachine(_as_status(current), RUN_TRANSITIONS)
    return machine.transition(_as_status(target))


def transition_stage(current: RunStatus | str, target: RunStatus | str) -> RunStatus:
    machine = StateMachine(_as_status(current), STAGE_TRANSITIONS)
    return machine.transition(_as_status(target))


def transition_job(current: JobStatus | str, target: JobStatus | str) -> JobStatus:
    machine = StateMachine(_as_job(current), JOB_TRANSITIONS)
    return machine.transition(_as_job(target))


def coerce_run_status(value: RunStatus | str) -> RunStatus:
    return _as_status(value)


def is_run_terminal(status: RunStatus | str) -> bool:
    return _as_status(status) in _RUN_TERMINAL


def is_job_terminal(status: JobStatus | str) -> bool:
    return _as_job(status) in _JOB_TERMINAL


def ensure_allowed(current: _S, target: _S, transitions: dict[_S, frozenset[_S]]) -> _S:
    allowed: Iterable[_S] = transitions.get(current, frozenset())
    if target not in allowed:
        raise InvalidTransition(
            f"invalid {type(target).__name__} transition: {_value(current)!r} -> {_value(target)!r}"
        )
    return target
