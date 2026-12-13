from __future__ import annotations

import pytest

from py_worker.ml_core.core.lifecycle import (
    ChatPhase,
    DownloadPhase,
    InvalidTransition,
    JobStatus,
    ReloaderPhase,
    RunStatus,
    ServePhase,
    TrainPhase,
    new_chat,
    new_download,
    new_job,
    new_reloader,
    new_run_session,
    new_serve,
    new_stage,
    new_train,
    transition_job,
    transition_stage,
)
from py_worker.ml_core.core.job import ModelJob, ModelSource
from py_worker.ml_core.core.artifacts import RunManifest
from py_worker.ml_core.training.efficiency import CellResult


def test_run_session_happy_path():
    session = new_run_session()
    assert session.state is RunStatus.IDLE
    session.transition(RunStatus.RUNNING)
    session.transition(RunStatus.COMPLETED)
    session.transition(RunStatus.IDLE)


def test_run_session_cancel_path():
    session = new_run_session(RunStatus.RUNNING)
    session.transition(RunStatus.CANCELLING)
    session.transition(RunStatus.CANCELLED)
    session.transition(RunStatus.IDLE)


def test_stage_rejects_illegal_jump():
    with pytest.raises(InvalidTransition):
        transition_stage(RunStatus.RUNNING, RunStatus.IDLE)


def test_job_advance_guards_and_allows_rerun():
    job = ModelJob(name="m", source=ModelSource.LOCAL, identifier="/m")
    job.advance(JobStatus.DOWNLOADING)
    job.advance(JobStatus.TRAINING)
    job.advance(JobStatus.COMPLETED)
    job.advance(JobStatus.DOWNLOADING)
    with pytest.raises(InvalidTransition):
        transition_job(JobStatus.PENDING, JobStatus.COMPLETED)


def test_manifest_finish_uses_stage_transitions(tmp_path):
    manifest = RunManifest(run_id="r", action={"id": "train", "name": "Finetune"}, config_digest="x")
    assert manifest.status == RunStatus.RUNNING.value
    manifest.finish(RunStatus.CANCELLED)
    assert manifest.status == RunStatus.CANCELLED.value
    with pytest.raises(InvalidTransition):
        manifest.finish(RunStatus.COMPLETED)


def test_cell_result_advance():
    cell = CellResult(method="sft", dataset="x")
    cell.advance(RunStatus.COMPLETED)
    assert cell.status == RunStatus.COMPLETED.value
    with pytest.raises(InvalidTransition):
        cell.advance(RunStatus.FAILED)


def test_serve_chat_download_train_reloader_machines():
    serve = new_serve()
    serve.transition(ServePhase.STARTING)
    serve.transition(ServePhase.SERVING)
    serve.transition(ServePhase.STOPPED)

    chat = new_chat()
    chat.transition(ChatPhase.READY)
    chat.transition(ChatPhase.BUSY)
    chat.transition(ChatPhase.READY)
    chat.transition(ChatPhase.OFFLINE)

    download = new_download()
    download.transition(DownloadPhase.DOWNLOADING)
    download.transition(DownloadPhase.FAILED)
    download.transition(DownloadPhase.IDLE)

    train = new_train()
    train.transition(TrainPhase.RESUMING)
    train.transition(TrainPhase.TRAINING)
    train.transition(TrainPhase.INTERRUPTED)

    reloader = new_reloader()
    reloader.transition(ReloaderPhase.RESTARTING)
    reloader.transition(ReloaderPhase.RUNNING)
    reloader.transition(ReloaderPhase.STOPPED)


def test_stage_machine_mirrors_helpers():
    stage = new_stage()
    assert stage.state is RunStatus.RUNNING
    stage.transition(RunStatus.FAILED)
    job = new_job()
    assert job.state is JobStatus.PENDING
