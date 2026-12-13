from __future__ import annotations

from dataclasses import replace

from py_worker.ml_core.core.job import TrainingConfig

QUALITY_LORA_TARGETS = [
    "q_proj",
    "k_proj",
    "v_proj",
    "o_proj",
    "gate_proj",
    "up_proj",
    "down_proj",
]

# Online / preference RL needs much smaller LRs than SFT; do not floor them.
_RL_METHODS = frozenset({"grpo", "rloo", "ppo", "dpo", "kto", "orpo"})


def apply_quality_recipe(training: TrainingConfig) -> TrainingConfig:
    """Chat template + assistant-only loss on the real transformer.

    Full-weight SFT is the default when LoRA is off. LoRA/QLoRA stay opt-in
    via the training toggles; this recipe only raises adapter rank if those
    toggles are already on. The NPU logit adapter cannot change hidden
    states, so this path always leaves the frozen-decoder engine.

    For GRPO/DPO/etc., keep the caller's LR / accum / rank — SFT floors
    (lr≥1e-4, accum≥8, rank≥32) destabilize online RL.
    """
    try:
        import torch

        cuda = bool(torch.cuda.is_available())
    except Exception:
        cuda = False
    method = (training.training_method or "sft").lower()
    is_rl = method in _RL_METHODS
    seq = training.max_seq_length
    # Cap only oversized contexts. 1024 is the finance SFT length and fits a 0.6B
    # LoRA on a 6GB GPU; shrinking it clips FinQA and FinanceBench answers.
    if seq > 1024:
        seq = 768 if cuda else 384
    accum = training.gradient_accumulation_steps
    if not is_rl and accum < 4:
        accum = 8
    updates: dict = {
        "quality_recipe": True,
        "use_chat_template": True,
        "accelerator": (
            "cuda"
            if training.accelerator in {"", "auto", "npu", "tpu", "cpu"}
            else training.accelerator
        ),
        "max_seq_length": seq,
        "gradient_accumulation_steps": accum,
        "batch_size": 1,
    }
    if training.uses_lora():
        targets = list(training.lora_target_modules) or list(QUALITY_LORA_TARGETS)
        if is_rl:
            rank = training.lora_rank
            alpha = training.lora_alpha
            lr = training.learning_rate
        else:
            rank = max(training.lora_rank, 32)
            alpha = max(training.lora_alpha, rank * 2)
            lr = min(max(training.learning_rate, 1e-4), 3e-4)
        updates.update(
            use_lora=True,
            use_qlora=cuda and training.use_qlora,
            lora_rank=rank,
            lora_alpha=alpha,
            lora_target_modules=targets,
            learning_rate=lr,
        )
    else:
        updates.update(
            use_lora=False,
            use_qlora=False,
            learning_rate=(
                training.learning_rate
                if is_rl
                else min(max(training.learning_rate, 1e-5), 5e-5)
            ),
        )
    return replace(training, **updates)
