"""One-click WSP agent: subject → benchmarks → weight-edit loop → saved model."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from py_worker.ml_core.core.actions import ActionCancelled
from py_worker.ml_core.core.job import EvalResult, TrainingConfig
from py_worker.ml_core.wsp.editor import improve_weights, resolve_editor
from py_worker.ml_core.wsp.subjects import SubjectPlan, resolve_subject


@dataclass
class WSPRound:
    round_index: int
    score: float
    metric: str
    eval_task_id: str
    weights_changed: int = 0
    forward_passes: int = 0
    editor_backend: str = ""
    notes: str = ""


@dataclass
class WSPRunResult:
    output_path: str
    subject: str
    plan: SubjectPlan
    baseline_score: float
    final_score: float
    target_score: float
    rounds: list[WSPRound] = field(default_factory=list)
    eval_results: list[EvalResult] = field(default_factory=list)
    achieved_target: bool = False
    editor_llm: str = ""


class OneClickWSPAgent:
    """Orchestrates benchmark download, weight-space edits, and stop-on-score."""

    def __init__(
        self,
        *,
        model_path: str,
        output_dir: str,
        training: TrainingConfig,
        subject: str,
        openai_api_key: str = "",
        anthropic_api_key: str = "",
        xai_api_key: str = "",
        kimi_api_key: str = "",
        deepseek_api_key: str = "",
        hf_token: str = "",
        log: Callable[[str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> None:
        self.model_path = model_path
        self.output_dir = Path(output_dir)
        self.training = training
        self.subject = subject.strip()
        self.openai_api_key = openai_api_key
        self.anthropic_api_key = anthropic_api_key
        self.xai_api_key = xai_api_key
        self.kimi_api_key = kimi_api_key
        self.deepseek_api_key = deepseek_api_key
        self.hf_token = hf_token
        self.log = log or (lambda _m: None)
        self.is_cancelled = is_cancelled or (lambda: False)

    def run(self) -> WSPRunResult:
        if not self.subject:
            raise ValueError("WSP subject is required.")

        plan = resolve_subject(self.subject)
        self.log(plan.rationale)
        self.log(
            "Practice data: "
            + (", ".join(plan.practice_preset_ids) or "(none)")
            + " | Evals: "
            + ", ".join(plan.eval_task_ids)
        )

        self.output_dir.mkdir(parents=True, exist_ok=True)
        target = float(getattr(self.training, "wsp_target_score", 0.45) or 0.45)
        max_rounds = max(1, int(getattr(self.training, "wsp_max_rounds", 3) or 3))
        forward_budget = max(1, int(getattr(self.training, "wsp_forward_budget", 50) or 50))
        eval_samples = max(
            4,
            int(getattr(self.training, "wsp_eval_samples", 0) or 0)
            or min(32, max(8, getattr(self.training, "max_steps", 100))),
        )

        editor = resolve_editor(
            str(getattr(self.training, "wsp_editor_llm", "") or "auto"),
            openai_api_key=self.openai_api_key,
            anthropic_api_key=self.anthropic_api_key,
            xai_api_key=self.xai_api_key,
            kimi_api_key=self.kimi_api_key,
            deepseek_api_key=self.deepseek_api_key,
        )
        editor_llm = editor.weightspace_llm
        self.log(
            f"Editor: {editor.label} ({editor_llm}) | "
            f"target score ≥ {target:.0%} | max rounds {max_rounds}"
        )

        self._prefetch_benchmarks(plan)

        model, tokenizer = self._load_model()
        probe_rows = self._load_practice_rows(plan, limit=max(8, eval_samples))
        primary = plan.primary_eval_id

        baseline = self._score_loaded(model, tokenizer, [primary], eval_samples)
        baseline_score = baseline[0].score if baseline else 0.0
        self.log(f"Baseline {primary}: {baseline_score:.1%}")

        best_score = baseline_score
        best_state: dict[str, Any] | None = None
        rounds: list[WSPRound] = []
        current_score = baseline_score

        if baseline_score >= target:
            self.log(f"Already at target ({baseline_score:.1%} ≥ {target:.0%}); skipping edits.")
        else:
            for round_idx in range(1, max_rounds + 1):
                if self.is_cancelled():
                    raise ActionCancelled("Run cancelled by user")
                self.log(f"\n--- WSP round {round_idx}/{max_rounds} ---")
                goal = (
                    f"Make this language model good at: {plan.subject}. "
                    f"Improve accuracy on {primary} without gradient descent or training loops. "
                    f"Current score is {current_score:.1%}; target is {target:.0%}."
                )
                probes = self._build_probes(model, tokenizer, probe_rows, primary)
                edit = improve_weights(
                    model,
                    goal,
                    llm=str(getattr(self.training, "wsp_editor_llm", "") or "auto"),
                    probes=probes,
                    forward_budget=forward_budget,
                    context=self._model_context(plan),
                    openai_api_key=self.openai_api_key,
                    anthropic_api_key=self.anthropic_api_key,
                    xai_api_key=self.xai_api_key,
                    kimi_api_key=self.kimi_api_key,
                    deepseek_api_key=self.deepseek_api_key,
                    log=self.log,
                    save_dir=str(self.output_dir / "wsp" / f"round_{round_idx}"),
                )
                scored = self._score_loaded(model, tokenizer, [primary], eval_samples)
                current_score = scored[0].score if scored else current_score
                rounds.append(
                    WSPRound(
                        round_index=round_idx,
                        score=current_score,
                        metric="acc",
                        eval_task_id=primary,
                        weights_changed=edit.weights_changed,
                        forward_passes=edit.forward_passes,
                        editor_backend=edit.backend,
                        notes=(edit.answer or "")[:500],
                    )
                )
                self.log(
                    f"Round {round_idx}: score={current_score:.1%} "
                    f"Δweights={edit.weights_changed} forwards={edit.forward_passes}"
                )
                if current_score >= best_score:
                    best_score = current_score
                    best_state = {
                        k: v.detach().cpu().clone()
                        for k, v in model.state_dict().items()
                    }
                if current_score >= target:
                    self.log(f"Target reached ({current_score:.1%} ≥ {target:.0%}).")
                    break

        if best_state is not None and best_score > baseline_score:
            model.load_state_dict(best_state, strict=False)
            self.log(f"Restored best checkpoint at {best_score:.1%}")

        out_path = self._save_model(model, tokenizer)
        final_evals = self._score_loaded(
            model, tokenizer, list(plan.eval_task_ids), eval_samples
        )
        final_score = next(
            (r.score for r in final_evals if r.task_id == primary),
            best_score,
        )

        result = WSPRunResult(
            output_path=out_path,
            subject=plan.subject,
            plan=plan,
            baseline_score=baseline_score,
            final_score=final_score,
            target_score=target,
            rounds=rounds,
            eval_results=final_evals,
            achieved_target=final_score >= target,
            editor_llm=f"{editor.provider_id}:{editor_llm}",
        )
        self._write_manifest(result)
        self.log(
            f"WSP done: {baseline_score:.1%} → {final_score:.1%} "
            f"(target {target:.0%}) → {out_path}"
        )
        return result

    def _prefetch_benchmarks(self, plan: SubjectPlan) -> None:
        """Download practice / eval HF splits so the loop does not stall mid-edit."""
        from py_worker.ml_core.datasets.hf_datasets import EVAL_DATASET_SPECS, load_env_file, load_hf_split

        load_env_file()
        for preset in plan.practice_presets():
            if self.is_cancelled():
                raise ActionCancelled("Run cancelled by user")
            if not preset.hf_dataset:
                continue
            if self.training.dataset_use_bundled_only and preset.bundled_filename:
                self.log(f"Using bundled sample for {preset.preset_id}")
                continue
            self.log(f"Downloading practice data: {preset.hf_dataset}")
            try:
                ds = load_hf_split(preset.hf_dataset, preset.hf_config, preset.split)
                _ = ds.select(range(min(64, len(ds))))
            except Exception as exc:
                self.log(f"Practice download warning for {preset.preset_id}: {exc}")

        for task_id in plan.eval_task_ids:
            spec = EVAL_DATASET_SPECS.get(task_id)
            if not spec:
                continue
            self.log(f"Downloading eval: {task_id}")
            try:
                ds = load_hf_split(spec["name"], spec.get("config"), spec["split"])
                _ = ds.select(range(min(32, len(ds))))
            except Exception as exc:
                self.log(f"Eval download warning for {task_id}: {exc}")

    def _load_practice_rows(self, plan: SubjectPlan, *, limit: int) -> list[dict]:
        from py_worker.ml_core.datasets.loader import load_preset_dataset

        rows: list[dict] = []
        for preset in plan.practice_presets():
            try:
                dataset = load_preset_dataset(
                    preset.preset_id,
                    max_samples=limit,
                    log=self.log,
                    bundled_only=self.training.dataset_use_bundled_only
                    and bool(preset.bundled_filename),
                )
            except Exception as exc:
                self.log(f"Could not load practice preset {preset.preset_id}: {exc}")
                continue
            for row in dataset:
                rows.append(dict(row))
                if len(rows) >= limit:
                    return rows
        return rows

    def _load_model(self):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        from py_worker.ml_core.training.common import resolve_peft_bundle, sanitize_generation_config

        self.log(f"Loading model for WSP: {self.model_path}")
        base_path, adapter_path = resolve_peft_bundle(self.model_path)
        tok_src = self.model_path if Path(self.model_path).exists() else base_path
        tokenizer = AutoTokenizer.from_pretrained(tok_src, trust_remote_code=True)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token
        model = AutoModelForCausalLM.from_pretrained(
            base_path,
            torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
            device_map="auto" if torch.cuda.is_available() else None,
            trust_remote_code=True,
        )
        if adapter_path:
            from peft import PeftModel

            self.log(f"Merging adapter {adapter_path} before weight edits")
            model = PeftModel.from_pretrained(model, adapter_path)
            model = model.merge_and_unload()
        sanitize_generation_config(model)
        model.eval()
        return model, tokenizer

    def _score_loaded(
        self,
        model,
        tokenizer,
        task_ids: list[str],
        max_samples: int,
    ) -> list[EvalResult]:
        from py_worker.ml_core.eval.runner import _run_task
        from py_worker.ml_core.eval.tasks import EVAL_TASKS

        results: list[EvalResult] = []
        for task_id in task_ids:
            if task_id not in EVAL_TASKS:
                continue
            try:
                score = _run_task(model, tokenizer, task_id, max_samples, self.log)
            except Exception as exc:
                self.log(f"Eval {task_id} failed: {exc}")
                score = 0.0
            results.append(
                EvalResult(
                    task_id=task_id,
                    task_name=EVAL_TASKS[task_id].name,
                    score=float(score),
                    metric="acc",
                )
            )
        return results

    def _build_probes(self, model, tokenizer, rows: list[dict], task_id: str):
        """Budgeted generation probe for the editor LLM (weightspace-compatible)."""
        if not rows:
            return None
        try:
            import weightspace as wsp
        except ImportError:
            return None

        sample = rows[:8]

        @wsp.probe(cost=1)
        def practice_accuracy(n: int = 4) -> dict:
            """Score a few practice prompts; returns accuracy and short samples."""
            import torch

            from py_worker.ml_core.eval.runner import strip_thinking

            n = max(1, min(int(n), len(sample)))
            correct = 0
            previews: list[dict] = []
            for row in sample[:n]:
                prompt = str(
                    row.get("question")
                    or row.get("instruction")
                    or row.get("text")
                    or row.get("prompt")
                    or ""
                )
                gold = str(row.get("answer") or row.get("output") or row.get("gold") or "")
                if not prompt:
                    continue
                inputs = tokenizer(prompt, return_tensors="pt")
                device = next(model.parameters()).device
                inputs = {k: v.to(device) for k, v in inputs.items()}
                with torch.no_grad():
                    out = model.generate(
                        **inputs,
                        max_new_tokens=64,
                        do_sample=False,
                        pad_token_id=tokenizer.pad_token_id,
                    )
                text = tokenizer.decode(
                    out[0][inputs["input_ids"].shape[-1] :],
                    skip_special_tokens=True,
                )
                text = strip_thinking(text)
                hit = bool(gold) and gold.strip().lower()[:32] in text.lower()
                correct += int(hit)
                previews.append({"prompt": prompt[:120], "pred": text[:120], "ok": hit})
            return {
                "task": task_id,
                "accuracy": correct / max(1, n),
                "n": n,
                "samples": previews[:3],
            }

        return [practice_accuracy]

    def _model_context(self, plan: SubjectPlan) -> str:
        return (
            "Causal LM being improved via weight-space programming (no gradient descent). "
            f"Subject: {plan.subject}. Benchmarks: {', '.join(plan.eval_task_ids)}. "
            "Prefer localized edits (e.g. MLP down_proj columns) that remove failure modes."
        )

    def _save_model(self, model, tokenizer) -> str:
        dest = self.output_dir / "policy"
        dest.mkdir(parents=True, exist_ok=True)
        self.log(f"Saving WSP policy model to {dest}")
        model.save_pretrained(str(dest))
        tokenizer.save_pretrained(str(dest))
        return str(dest)

    def _write_manifest(self, result: WSPRunResult) -> None:
        payload = {
            "schema_version": 1,
            "kind": "weight_space_programming",
            "subject": result.subject,
            "editor_llm": result.editor_llm,
            "baseline_score": result.baseline_score,
            "final_score": result.final_score,
            "target_score": result.target_score,
            "achieved_target": result.achieved_target,
            "eval_task_ids": list(result.plan.eval_task_ids),
            "practice_preset_ids": list(result.plan.practice_preset_ids),
            "hf_datasets": list(result.plan.hf_datasets),
            "rationale": result.plan.rationale,
            "rounds": [asdict(r) for r in result.rounds],
            "eval_results": [
                {
                    "task_id": e.task_id,
                    "task_name": e.task_name,
                    "score": e.score,
                    "metric": e.metric,
                }
                for e in result.eval_results
            ],
            "output_path": result.output_path,
        }
        path = self.output_dir / "wsp_manifest.json"
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.log(f"WSP manifest: {path}")


def run_wsp(
    model_path: str,
    output_dir: str,
    training: TrainingConfig,
    *,
    subject: str | None = None,
    openai_api_key: str = "",
    anthropic_api_key: str = "",
    xai_api_key: str = "",
    kimi_api_key: str = "",
    deepseek_api_key: str = "",
    hf_token: str = "",
    log_callback: Callable[[str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> str:
    """Entry point used by the training runner. Returns saved policy path."""
    agent = OneClickWSPAgent(
        model_path=model_path,
        output_dir=output_dir,
        training=training,
        subject=subject or getattr(training, "wsp_subject", "") or "",
        openai_api_key=openai_api_key,
        anthropic_api_key=anthropic_api_key,
        xai_api_key=xai_api_key,
        kimi_api_key=kimi_api_key,
        deepseek_api_key=deepseek_api_key,
        hf_token=hf_token,
        log=log_callback,
        is_cancelled=is_cancelled,
    )
    return agent.run().output_path
