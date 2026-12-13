from __future__ import annotations

from py_worker.ml_core.core.job import TrainingConfig
from py_worker.ml_core.training.validation import validate_training_config


def test_online_rl_generation_count_must_divide_effective_batch():
    config = TrainingConfig(batch_size=1, gradient_accumulation_steps=4, grpo_num_generations=3)
    assert any("must divide" in error for error in validate_training_config(config, "grpo"))
    config.grpo_num_generations = 2
    assert not any("must divide" in error for error in validate_training_config(config, "grpo"))


def test_duplicate_lora_targets_are_rejected():
    config = TrainingConfig(use_lora=True, lora_target_modules=["q_proj", "q_proj"])
    assert any("duplicates" in error for error in validate_training_config(config, "sft"))


def test_lora_rank_is_ignored_when_lora_is_off():
    config = TrainingConfig(use_lora=False, use_qlora=False, lora_rank=0)
    assert validate_training_config(config, "sft") == []


def test_sweep_defaults_validate_for_every_page_method():
    from py_worker.ml_core.training.efficiency import PAGE_METHODS

    config = TrainingConfig(
        batch_size=1,
        gradient_accumulation_steps=4,
        grpo_num_generations=2,
        use_qlora=False,
        allow_synthetic_preferences=True,
        max_steps=8,
    )
    for method in PAGE_METHODS:
        assert validate_training_config(config, method) == []
    assert validate_training_config(config, "npu") == []
    assert validate_training_config(config, "tpu") == []
