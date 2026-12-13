from __future__ import annotations

from dataclasses import dataclass, field, fields
from enum import Enum
from pathlib import Path
from typing import Any

from py_worker.ml_core.analysis.config import AnalysisConfig
from py_worker.ml_core.core.lifecycle import JobStatus, transition_job
from py_worker.ml_core.distillation.config import DistillationConfig
from py_worker.ml_core.inference.specs import InferenceOptimizationConfig
from py_worker.ml_core.quantization.specs import QuantizationConfig

# Re-export for callers that import JobStatus from this module.
__all__ = [
    "ModelSource",
    "JobStatus",
    "ModelJob",
    "TrainingConfig",
    "EvalResult",
    "ModelRunResult",
    "ProjectConfig",
    "resolve_model_path",
]


class ModelSource(str, Enum):
    HUGGINGFACE = "huggingface"
    LOCAL = "local"


@dataclass
class ModelJob:
    name: str
    source: ModelSource
    identifier: str
    status: JobStatus = JobStatus.PENDING
    output_path: str = ""
    error: str = ""

    def advance(self, status: JobStatus | str) -> JobStatus:
        """Guarded JobStatus transition used by the queue and related runners."""
        self.status = transition_job(self.status, status)
        return self.status

    def display_source(self) -> str:
        if self.source == ModelSource.HUGGINGFACE:
            return f"HF: {self.identifier}"
        return f"Local: {self.identifier}"


@dataclass
class TrainingConfig:
    dataset_path: str = ""
    dataset_hf_id: str = ""
    dataset_preset_id: str = ""
    dataset_use_bundled_only: bool = False
    training_method: str = "sft"
    reward_function: str = "exact_match"
    reward_model_id: str = ""
    dpo_beta: float = 0.1
    grpo_num_generations: int = 2
    # 0 = auto from reward/seq; used to keep SM rollouts short and on-format.
    grpo_max_completion_length: int = 0
    ppo_kl_coef: float = 0.05
    ppo_cliprange: float = 0.2
    max_steps: int = 100
    learning_rate: float = 2e-5
    lora_rank: int = 16
    lora_alpha: int = 32
    lora_target_modules: list[str] = field(default_factory=list)
    batch_size: int = 1
    gradient_accumulation_steps: int = 4
    max_seq_length: int = 2048
    use_lora: bool = False
    use_qlora: bool = False
    # 0 = auto (about every 5% of max_steps, min 25). Periodic saves enable Ctrl+C resume.
    save_steps: int = 0
    save_total_limit: int = 5
    resume_from_checkpoint: bool = True

    def uses_lora(self) -> bool:
        return bool(self.use_lora or self.use_qlora)
    allow_synthetic_preferences: bool = False
    accelerator: str = "cuda"
    npu_artifact_path: str = ""
    quality_recipe: bool = True
    use_chat_template: bool = True
    seed: int = 42
    model_path: str = ""
    # One-click weight-space programming (subject → benchmarks → edit loop).
    wsp_subject: str = ""
    wsp_editor_llm: str = ""
    wsp_target_score: float = 0.45
    wsp_max_rounds: int = 3
    wsp_forward_budget: int = 50
    wsp_eval_samples: int = 32
    recommend_family: str = ""
    recommend_size: str = ""
    recommend_domain: str = "mathematics"
    # 0 means no explicit accuracy target; the recommender uses excess-loss cuts.
    target_performance: float = 0.0
    lora_auto_rank: bool = True


@dataclass
class EvalResult:
    task_id: str
    task_name: str
    score: float
    metric: str = "accuracy"


@dataclass
class ModelRunResult:
    model_name: str
    model_identifier: str
    output_path: str
    eval_results: list[EvalResult] = field(default_factory=list)
    training_error: str = ""
    manifest_path: str = ""
    analysis_path: str = ""
    deployment_path: str = ""
    inference_path: str = ""


@dataclass
class ProjectConfig:
    models: list[ModelJob] = field(default_factory=list)
    training: TrainingConfig = field(default_factory=TrainingConfig)
    enabled_evals: list[str] = field(default_factory=lambda: ["mmlu", "gsm8k"])
    hf_token: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    xai_api_key: str = ""
    kimi_api_key: str = ""
    deepseek_api_key: str = ""
    eval_max_samples: int = 100
    eval_model_path: str = ""
    quantization: QuantizationConfig = field(default_factory=QuantizationConfig)
    inference: InferenceOptimizationConfig = field(default_factory=InferenceOptimizationConfig)
    distillation: DistillationConfig = field(default_factory=DistillationConfig)
    analysis: AnalysisConfig = field(default_factory=AnalysisConfig)

    def to_dict(self) -> dict[str, Any]:
        return {
            "models": [
                {
                    "name": m.name,
                    "source": m.source.value,
                    "identifier": m.identifier,
                    "status": m.status.value,
                    "output_path": m.output_path,
                    "error": m.error,
                }
                for m in self.models
            ],
            "training": {
                "dataset_path": self.training.dataset_path,
                "dataset_hf_id": self.training.dataset_hf_id,
                "dataset_preset_id": self.training.dataset_preset_id,
                "dataset_use_bundled_only": self.training.dataset_use_bundled_only,
                "training_method": self.training.training_method,
                "reward_function": self.training.reward_function,
                "reward_model_id": self.training.reward_model_id,
                "dpo_beta": self.training.dpo_beta,
                "grpo_num_generations": self.training.grpo_num_generations,
                "grpo_max_completion_length": self.training.grpo_max_completion_length,
                "ppo_kl_coef": self.training.ppo_kl_coef,
                "ppo_cliprange": self.training.ppo_cliprange,
                "max_steps": self.training.max_steps,
                "learning_rate": self.training.learning_rate,
                "lora_rank": self.training.lora_rank,
                "lora_alpha": self.training.lora_alpha,
                "lora_target_modules": list(self.training.lora_target_modules),
                "batch_size": self.training.batch_size,
                "gradient_accumulation_steps": self.training.gradient_accumulation_steps,
                "max_seq_length": self.training.max_seq_length,
                "use_lora": self.training.use_lora,
                "use_qlora": self.training.use_qlora,
                "save_steps": self.training.save_steps,
                "save_total_limit": self.training.save_total_limit,
                "resume_from_checkpoint": self.training.resume_from_checkpoint,
                "allow_synthetic_preferences": self.training.allow_synthetic_preferences,
                "accelerator": self.training.accelerator,
                "npu_artifact_path": self.training.npu_artifact_path,
                "quality_recipe": self.training.quality_recipe,
                "use_chat_template": self.training.use_chat_template,
                "seed": self.training.seed,
                "model_path": self.training.model_path,
                "wsp_subject": self.training.wsp_subject,
                "wsp_editor_llm": self.training.wsp_editor_llm,
                "wsp_target_score": self.training.wsp_target_score,
                "wsp_max_rounds": self.training.wsp_max_rounds,
                "wsp_forward_budget": self.training.wsp_forward_budget,
                "wsp_eval_samples": self.training.wsp_eval_samples,
                "recommend_family": self.training.recommend_family,
                "recommend_size": self.training.recommend_size,
                "recommend_domain": self.training.recommend_domain,
                "target_performance": self.training.target_performance,
                "lora_auto_rank": self.training.lora_auto_rank,
            },
            "enabled_evals": self.enabled_evals,
            "eval_max_samples": self.eval_max_samples,
            "eval_model_path": self.eval_model_path,
            "quantization": self.quantization.to_dict(),
            "inference": self.inference.to_dict(),
            "distillation": self.distillation.to_dict(),
            "analysis": self.analysis.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProjectConfig:
        training_data = data.get("training", {})
        valid = {f.name for f in fields(TrainingConfig)}
        filtered = {k: v for k, v in training_data.items() if k in valid}
        models = [
            ModelJob(
                name=m["name"],
                source=ModelSource(m["source"]),
                identifier=m["identifier"],
                status=JobStatus(m.get("status", JobStatus.PENDING.value)),
                output_path=m.get("output_path", ""),
                error=m.get("error", ""),
            )
            for m in data.get("models", [])
        ]
        training = TrainingConfig(**filtered) if filtered else TrainingConfig()
        return cls(
            models=models,
            training=training,
            enabled_evals=data.get("enabled_evals", ["mmlu", "gsm8k"]),
            # Read legacy tokens once for migration; to_dict intentionally never persists them.
            hf_token=data.get("hf_token", ""),
            openai_api_key=data.get("openai_api_key", ""),
            anthropic_api_key=data.get("anthropic_api_key", ""),
            xai_api_key=data.get("xai_api_key", ""),
            kimi_api_key=data.get("kimi_api_key", ""),
            deepseek_api_key=data.get("deepseek_api_key", ""),
            eval_max_samples=data.get("eval_max_samples", 100),
            eval_model_path=data.get("eval_model_path", ""),
            quantization=QuantizationConfig.from_dict(data.get("quantization")),
            inference=InferenceOptimizationConfig.from_dict(data.get("inference")),
            distillation=DistillationConfig.from_dict(data.get("distillation")),
            analysis=AnalysisConfig.from_dict(data.get("analysis")),
        )


def resolve_model_path(job: ModelJob) -> Path:
    if job.source == ModelSource.LOCAL:
        return Path(job.identifier)
    from py_worker.ml_core.core.paths import model_download_path

    return model_download_path(job.identifier)
