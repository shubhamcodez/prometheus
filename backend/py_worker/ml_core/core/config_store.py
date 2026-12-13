from __future__ import annotations

import json

from py_worker.ml_core.core.artifacts import atomic_write_json
from py_worker.ml_core.core.job import ModelJob, ModelSource, ProjectConfig, TrainingConfig
from py_worker.ml_core.core.paths import DEFAULT_MODELS, config_path


def load_config() -> ProjectConfig:
    from py_worker.ml_core.datasets.hf_datasets import load_env_file

    load_env_file()
    path = config_path()
    if not path.exists():
        config = default_config()
    else:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            config = ProjectConfig.from_dict(data)
        except (json.JSONDecodeError, KeyError, ValueError):
            config = default_config()
    config = _merge_default_models(config)
    config = _normalize_training_dataset_ids(config)
    import os

    if not config.hf_token:
        token = os.environ.get("HF_TOKEN", "")
        if token:
            config.hf_token = token
    if not config.openai_api_key:
        config.openai_api_key = os.environ.get("OPENAI_API_KEY", "")
    if not config.anthropic_api_key:
        config.anthropic_api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not config.xai_api_key:
        config.xai_api_key = os.environ.get("XAI_API_KEY", "")
    if not config.kimi_api_key:
        config.kimi_api_key = (
            os.environ.get("MOONSHOT_API_KEY", "")
            or os.environ.get("KIMI_API_KEY", "")
        )
    if not config.deepseek_api_key:
        config.deepseek_api_key = os.environ.get("DEEPSEEK_API_KEY", "")
    return config


def _normalize_training_dataset_ids(config: ProjectConfig) -> ProjectConfig:
    from py_worker.ml_core.datasets.hf_datasets import normalize_hf_dataset_id

    if config.training.dataset_hf_id:
        config.training.dataset_hf_id = normalize_hf_dataset_id(config.training.dataset_hf_id)
    return config


def _merge_default_models(config: ProjectConfig) -> ProjectConfig:
    """Append any built-in default models missing from an existing config."""
    existing = {m.identifier for m in config.models}
    for name, repo_id in DEFAULT_MODELS:
        if repo_id not in existing:
            config.models.append(
                ModelJob(name=name, source=ModelSource.HUGGINGFACE, identifier=repo_id)
            )
    return config


def save_config(config: ProjectConfig) -> None:
    path = config_path()
    atomic_write_json(path, config.to_dict())


def default_config() -> ProjectConfig:
    return ProjectConfig(
        models=[
            ModelJob(name=name, source=ModelSource.HUGGINGFACE, identifier=repo_id)
            for name, repo_id in DEFAULT_MODELS
        ],
        training=TrainingConfig(dataset_preset_id="gsm8k"),
        enabled_evals=["gsm8k"],
    )
