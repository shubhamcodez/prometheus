from __future__ import annotations

import pytest

from py_worker.ml_core.core.actions import ActionKind
from py_worker.ml_core.core.job import ProjectConfig
from py_worker.ml_core.core.preflight import collect_action_issues
from py_worker.ml_core.training.validation import validate_training_config
from py_worker.ml_core.wsp.editor import resolve_editor_llm
from py_worker.ml_core.wsp.subjects import resolve_subject


def test_resolve_math_subject_maps_to_gsm8k():
    plan = resolve_subject("make my model good at math")
    assert plan.primary_eval_id == "gsm8k"
    assert "gsm8k" in plan.practice_preset_ids
    assert plan.hf_datasets


def test_resolve_fraud_subject_maps_to_finance_evals():
    plan = resolve_subject("fraud detection")
    assert plan.primary_eval_id in {"financebench", "flare_fiqasa"}
    assert plan.eval_task_ids
    assert any("finance" in p or "flare" in p or "fingpt" in p for p in plan.practice_preset_ids)


def test_resolve_empty_subject_raises():
    with pytest.raises(ValueError, match="empty"):
        resolve_subject("   ")


def test_wsp_preflight_skips_dataset_when_subject_set(tmp_path):
    model = tmp_path / "model"
    model.mkdir()
    config = ProjectConfig()
    config.training.model_path = str(model)
    config.training.wsp_subject = "math"
    config.training.training_method = "wsp"
    messages = [issue.message for issue in collect_action_issues(config, ActionKind.TRAIN)]
    assert "Select a local, preset, or Hugging Face dataset" not in messages
    assert not any("subject" in m.lower() and "needs" in m.lower() for m in messages)


def test_wsp_preflight_requires_subject_for_wsp_method():
    config = ProjectConfig()
    config.training.training_method = "wsp"
    messages = [issue.message for issue in collect_action_issues(config, ActionKind.TRAIN)]
    assert any("subject" in m.lower() for m in messages)


def test_wsp_validation_ignores_classic_hyperparams():
    from py_worker.ml_core.core.job import TrainingConfig

    cfg = TrainingConfig(
        training_method="wsp",
        wsp_subject="science",
        max_steps=0,
        learning_rate=0,
    )
    assert validate_training_config(cfg) == []


def test_config_round_trip_keeps_wsp_fields():
    config = ProjectConfig()
    config.training.wsp_subject = "trading"
    config.training.wsp_editor_llm = "deepseek"
    config.training.wsp_target_score = 0.6
    config.training.wsp_max_rounds = 5
    config.training.wsp_forward_budget = 25
    config.training.wsp_eval_samples = 16
    restored = ProjectConfig.from_dict(config.to_dict())
    assert restored.training.wsp_subject == "trading"
    assert restored.training.wsp_editor_llm == "deepseek"
    assert restored.training.wsp_target_score == 0.6
    assert restored.training.wsp_max_rounds == 5
    assert restored.training.wsp_forward_budget == 25
    assert restored.training.wsp_eval_samples == 16


def test_resolve_editor_defaults_to_scripted_without_keys(monkeypatch):
    for name in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "XAI_API_KEY",
        "MOONSHOT_API_KEY",
        "KIMI_API_KEY",
        "DEEPSEEK_API_KEY",
        "WSP_LLM",
        "WSP_USE_LOCAL",
    ):
        monkeypatch.delenv(name, raising=False)
    assert resolve_editor_llm("") == "scripted"
    assert resolve_editor_llm("gpt", openai_api_key="sk") == "openai:gpt-5"
    assert resolve_editor_llm("claude", anthropic_api_key="ak") == "anthropic:claude-sonnet-4-5"
