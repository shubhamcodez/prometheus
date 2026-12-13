from __future__ import annotations

from pathlib import Path
from typing import Callable

from py_worker.ml_core.core.actions import ActionCancelled, ActionEvent, ActionKind, get_action
from py_worker.ml_core.core.artifacts import atomic_write_json
from py_worker.ml_core.core.job import JobStatus, ModelJob, ModelRunResult, ProjectConfig
from py_worker.ml_core.core.paths import model_download_path, runs_dir, safe_component
from py_worker.ml_core.core.preflight import validate_action
from py_worker.ml_core.core.runner import ActionContext, execute_action


def _configured_model_path(config, action: ActionKind) -> str:
    if action == ActionKind.OPTIMIZE:
        return str((config.inference.extra_options or {}).get("model_path") or "").strip()
    if action == ActionKind.TRAIN:
        return str(config.training.model_path or "").strip()
    if action == ActionKind.QUANTIZE:
        return str(config.quantization.model_path or "").strip()
    if action == ActionKind.ANALYZE:
        return str(config.analysis.model_path or "").strip()
    if action == ActionKind.EVALUATE:
        return str(config.eval_model_path or "").strip()
    return ""


def _same_model_path(left: str, right: str) -> bool:
    if not left or not right:
        return False
    left_path, right_path = Path(left), Path(right)
    if left_path.exists() and right_path.exists():
        return left_path.resolve() == right_path.resolve()
    return left_path.as_posix().casefold() == right_path.as_posix().casefold()


_ACTION_STATUS = {
    ActionKind.TRAIN: JobStatus.TRAINING,
    ActionKind.DISTILL: JobStatus.DISTILLING,
    ActionKind.EVALUATE: JobStatus.EVALUATING,
    ActionKind.ANALYZE: JobStatus.ANALYZING,
    ActionKind.QUANTIZE: JobStatus.QUANTIZING,
    ActionKind.OPTIMIZE: JobStatus.OPTIMIZING,
}


class JobQueue:
    def __init__(
        self,
        config: ProjectConfig,
        action: ActionKind | str = ActionKind.TRAIN,
        log_callback: Callable[[str], None] | None = None,
        progress_callback: Callable[[str, int, int], None] | None = None,
        model_done_callback: Callable[[ModelRunResult], None] | None = None,
        download_progress_callback: Callable[[int, str], None] | None = None,
        stage_event_callback: Callable[[ActionEvent], None] | None = None,
    ) -> None:
        self.config = config
        self.action = ActionKind(action)
        self.log = log_callback or (lambda _msg: None)
        self.on_progress = progress_callback or (lambda _phase, _cur, _total: None)
        self.on_model_done = model_done_callback or (lambda _r: None)
        self.on_download_progress = download_progress_callback or (lambda _pct, _desc: None)
        self.on_stage_event = stage_event_callback or (lambda _event: None)
        self._cancelled = False
        self.results: list[ModelRunResult] = []

    def cancel(self) -> None:
        self._cancelled = True

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def run(self) -> list[ModelRunResult]:
        import uuid

        spec = get_action(self.action)
        validate_action(self.config, spec.action)

        run_id = uuid.uuid4().hex[:8]
        run_root = runs_dir() / run_id
        run_root.mkdir(parents=True, exist_ok=True)
        subjects = self._subjects(spec.needs_models)
        total = len(subjects)
        self.results = []
        self.log(f"Starting {spec.title.lower()}")

        for idx, model in enumerate(subjects):
            if self._cancelled:
                self.log("Run cancelled by user.")
                break

            self.on_progress(spec.action.value, idx + 1, total)
            label = model.name if model else spec.title
            self.log(f"\n=== {spec.title} {idx + 1}/{total}: {label} ===")

            result = ModelRunResult(
                model_name=label,
                model_identifier=model.identifier if model else self.config.distillation.student_model,
                output_path="",
            )

            try:
                if model:
                    model.advance(JobStatus.DOWNLOADING)
                    model_path = self._ensure_model_ready(model)
                    subject = model.name
                else:
                    model_path = self.config.distillation.student_model
                    subject = Path(model_path).name or "student"
                output_path = run_root / safe_component(subject or spec.action.value)
                output_path.mkdir(parents=True, exist_ok=True)

                dataset = self._resolve_dataset(required=spec.needs_dataset)
                if dataset:
                    self.log(f"Dataset: {dataset}")

                if model:
                    model.advance(_ACTION_STATUS[spec.action])
                execution = execute_action(
                    ActionContext(
                        run_id=f"{run_id}-{idx + 1}",
                        run_dir=output_path,
                        model_path=str(model_path),
                        dataset_path=dataset,
                        project_config=self.config,
                        action=spec.action,
                        log=self.log,
                        is_cancelled=lambda: self._cancelled,
                        event_callback=self.on_stage_event,
                        subject=subject,
                        index=idx + 1,
                        total=total,
                    )
                )
                trained_path = execution.artifacts.get("policy_model", model_path)
                result.output_path = str(trained_path)
                result.manifest_path = str(execution.artifacts.get("manifest", ""))
                result.analysis_path = str(execution.artifacts.get("analysis", ""))
                result.deployment_path = str(execution.artifacts.get("deployment_model", ""))
                result.inference_path = str(execution.artifacts.get("inference_engine", ""))
                result.eval_results = execution.artifacts.get("eval_results", [])
                if model:
                    model.output_path = result.output_path
                    model.advance(JobStatus.COMPLETED)

            except ActionCancelled:
                if model:
                    model.advance(JobStatus.CANCELLED)
                self.log("Run cancelled by user.")
                stop = True
            except Exception as exc:
                msg = str(exc)
                result.training_error = msg
                if model:
                    model.error = msg
                    model.advance(
                        JobStatus.CANCELLED if self._cancelled else JobStatus.FAILED
                    )
                self.log(f"ERROR: {msg}")
                stop = self._cancelled
            else:
                stop = False

            self.results.append(result)
            self.on_model_done(result)
            if stop:
                break

        self._save_results(run_root)
        return self.results

    def _subjects(self, needs_models: bool) -> list[ModelJob | None]:
        if not needs_models:
            return [None]
        queued = [model for model in self.config.models if model.identifier]
        selected = _configured_model_path(self.config, self.action)
        if self.action not in {
            ActionKind.OPTIMIZE,
            ActionKind.TRAIN,
            ActionKind.QUANTIZE,
            ActionKind.ANALYZE,
            ActionKind.EVALUATE,
        }:
            return queued
        if not selected:
            return queued
        matched = [model for model in queued if _same_model_path(self._job_path(model), selected)]
        if matched:
            return matched[:1]
        if Path(selected).exists():
            from py_worker.ml_core.core.job import ModelSource

            return [ModelJob(name=Path(selected).name, source=ModelSource.LOCAL, identifier=selected)]
        return queued

    def _job_path(self, model: ModelJob) -> str:
        from py_worker.ml_core.core.job import ModelSource
        from py_worker.ml_core.core.model_catalog import find_downloaded_model

        if model.source == ModelSource.LOCAL:
            return model.identifier
        if model.output_path and Path(model.output_path).exists():
            return model.output_path
        return find_downloaded_model(model.identifier)

    def _ensure_model_ready(self, model: ModelJob) -> Path:
        from py_worker.ml_core.core.job import ModelSource
        from py_worker.ml_core.core.model_validation import validate_local_model

        if model.source == ModelSource.LOCAL:
            path = Path(model.identifier)
            ok, msg = validate_local_model(path)
            if not ok:
                raise ValueError(msg)
            return path

        from py_worker.ml_core.core.model_catalog import find_downloaded_model

        cached = find_downloaded_model(model.identifier)
        if cached:
            self.log(f"Using cached model at {cached}")
            return Path(cached)

        dest = model_download_path(model.identifier)

        self.log(f"Downloading {model.identifier}...")
        from py_worker.ml_core.core.hf_download import download_hf_model

        download_hf_model(
            repo_id=model.identifier,
            dest=dest,
            token=self.config.hf_token or None,
            on_progress=self.on_download_progress,
            on_log=self.log,
        )
        model.output_path = str(dest)
        return dest

    def _resolve_dataset(self, *, required: bool = True) -> str:
        training = self.config.training
        if training.dataset_path and Path(training.dataset_path).exists():
            return training.dataset_path
        if training.dataset_preset_id:
            return f"preset://{training.dataset_preset_id}"
        if training.dataset_hf_id:
            from py_worker.ml_core.datasets.hf_datasets import normalize_hf_dataset_id

            return normalize_hf_dataset_id(training.dataset_hf_id)
        # WSP downloads subject benchmarks itself.
        if (getattr(training, "wsp_subject", "") or "").strip() or training.training_method == "wsp":
            return ""
        if required:
            raise ValueError(
                "No dataset configured. Select a preset, provide a JSONL path, or set an HF dataset ID."
            )
        return ""

    def _save_results(self, run_root: Path) -> None:
        spec = get_action(self.action)
        payload = {
            "schema_version": 1,
            "action": {"id": spec.action.value, "name": spec.title},
            "results": [
                {
                    "model_name": r.model_name,
                    "model_identifier": r.model_identifier,
                    "output_path": r.output_path,
                    "training_error": r.training_error,
                    "manifest_path": r.manifest_path,
                    "analysis_path": r.analysis_path,
                    "deployment_path": r.deployment_path,
                    "inference_path": r.inference_path,
                    "eval_results": [
                        {
                            "task_id": e.task_id,
                            "task_name": e.task_name,
                            "score": e.score,
                            "metric": e.metric,
                        }
                        for e in r.eval_results
                    ],
                }
                for r in self.results
            ],
        }
        out = run_root / "results.json"
        atomic_write_json(out, payload)
        self.log(f"Results saved to {out}")
