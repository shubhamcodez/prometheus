from __future__ import annotations

from pathlib import Path
from typing import Callable

from py_worker.ml_core.core.job import TrainingConfig
from py_worker.ml_core.training.dataset_formats import prepare_method_dataset
from py_worker.ml_core.training.methods import get_method
from py_worker.ml_core.training.validation import validate_training_config


def train(
    model_path: str,
    output_dir: str,
    training: TrainingConfig,
    dataset_path: str,
    log_callback: Callable[[str], None] | None = None,
) -> str:
    def log(msg: str) -> None:
        if log_callback:
            log_callback(msg)

    method = training.training_method or "sft"
    spec = get_method(method)
    if spec is None:
        raise ValueError(f"Unknown training method: {method}")
    config_errors = validate_training_config(training, method)
    if config_errors:
        raise ValueError("; ".join(config_errors))

    from py_worker.ml_core.training.accel.detect import resolve_accelerator, uses_accel_engine

    if training.quality_recipe and (training.training_method or "sft") not in {"npu", "tpu"}:
        from py_worker.ml_core.training.recipe import apply_quality_recipe

        training = apply_quality_recipe(training)
        adapter = "LoRA" if training.uses_lora() else "full SFT"
        log(
            f"Quality recipe: chat template + assistant-only loss + {adapter}. "
            "This trains the real transformer, not the NPU logit adapter."
        )

    accelerator = resolve_accelerator(training)
    if uses_accel_engine(training):
        runtime = {"device": accelerator}
    else:
        from py_worker.ml_core.training.common import require_cuda, train_runtime

        require_cuda()
        runtime = train_runtime()
    log(f"Training method: {spec.name} — {spec.description}")
    log(f"Device: {runtime['device']}")
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    if uses_accel_engine(training):
        from py_worker.ml_core.training.accel.engine import train_accel

        raw = _load_accel_rows(dataset_path)
        dataset = prepare_method_dataset(
            raw,
            method,
            allow_synthetic_preferences=training.allow_synthetic_preferences,
            seed=training.seed,
        )
        log(f"Dataset size: {len(dataset)} examples ({method} format)")
        log(f"Using NPU/TPU accelerator engine ({accelerator})")
        return train_accel(model_path, str(out), training, dataset, log)

    from py_worker.ml_core.training.common import load_raw_dataset, load_tokenizer

    raw = load_raw_dataset(dataset_path, training=training, log=log)
    dataset = prepare_method_dataset(
        raw,
        method,
        allow_synthetic_preferences=training.allow_synthetic_preferences,
        seed=training.seed,
    )
    log(f"Dataset size: {len(dataset)} examples ({method} format)")
    log(f"Loading tokenizer from {model_path}")
    tokenizer = load_tokenizer(model_path)

    if method == "sft":
        return _train_sft(model_path, training, dataset, tokenizer, out, log)
    if method == "dpo":
        return _train_dpo(model_path, training, dataset, tokenizer, out, log)
    if method == "grpo":
        return _train_grpo(model_path, training, dataset, tokenizer, out, log)
    if method == "kto":
        return _train_kto(model_path, training, dataset, tokenizer, out, log)
    if method == "reward":
        return _train_reward(model_path, training, dataset, tokenizer, out, log)
    if method == "ppo":
        return _train_ppo(model_path, training, dataset, tokenizer, out, log)
    if method == "orpo":
        return _train_orpo(model_path, training, dataset, tokenizer, out, log)
    if method == "rloo":
        return _train_rloo(model_path, training, dataset, tokenizer, out, log)
    raise ValueError(f"Unsupported training method: {method}")


def _load_accel_rows(dataset_path: str) -> list[dict]:
    import json

    path = Path(dataset_path)
    if path.is_file() and path.suffix == ".jsonl":
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        if rows:
            return rows
    if path.is_file() and path.suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            return payload
    from py_worker.ml_core.training.common import load_raw_dataset

    return [dict(row) for row in load_raw_dataset(dataset_path)]


def train_sft(
    model_path: str,
    output_dir: str,
    training: TrainingConfig,
    dataset_path: str,
    log_callback: Callable[[str], None] | None = None,
) -> str:
    """Backward-compatible SFT entry point."""
    from dataclasses import replace

    return train(
        model_path,
        output_dir,
        replace(training, training_method="sft"),
        dataset_path,
        log_callback,
    )


def _flash_attn_available() -> bool:
    try:
        import flash_attn  # noqa: F401

        return True
    except Exception:
        return False


def _write_training_figures(trainer, out: Path, log) -> None:
    """Save loss and stability charts from the trainer log. Failures stay non-fatal."""
    history = list(getattr(getattr(trainer, "state", None), "log_history", None) or [])
    if not history:
        return
    try:
        from py_worker.ml_core.training.curves import write_training_figures

        clip = getattr(getattr(trainer, "args", None), "max_grad_norm", None)
        paths = write_training_figures(
            history,
            Path(out) / "figures",
            max_grad_norm=float(clip) if isinstance(clip, (int, float)) and clip > 0 else None,
            title=Path(out).name,
        )
    except Exception as exc:
        log(f"Could not write training figures: {exc}")
        return
    for path in paths:
        log(f"Figure: {path}")


def _run_trainer(trainer, training: TrainingConfig, out: Path, log) -> None:
    """Train with periodic checkpoints; Ctrl+C keeps the latest checkpoint resumable."""
    from transformers import TrainerCallback
    from transformers.trainer_callback import PrinterCallback
    from tqdm.auto import tqdm

    from py_worker.ml_core.training.common import latest_checkpoint, resolve_save_steps
    from py_worker.ml_core.training.console import banner, format_train_step
    from py_worker.ml_core.training.curves import smoothed_last

    # Drop HF's raw {'loss': ...} dumps; we print a compact colored line instead.
    try:
        trainer.pop_callback(PrinterCallback)
    except Exception:
        pass

    class _StepBarCallback(TrainerCallback):
        """Colored step lines + optional tqdm bar for non-TTY / disabled HF bars."""

        def __init__(self) -> None:
            self._bar = None

        def on_train_begin(self, args, state, control, **kwargs):
            import sys

            total = int(args.max_steps or state.max_steps or 0)
            method = (training.training_method or "sft").upper()
            log(banner(f"{method} training", f"{total} steps · {out.name}"))
            if total <= 0:
                return
            if getattr(args, "disable_tqdm", False):
                self._bar = tqdm(
                    total=total,
                    initial=int(state.global_step or 0),
                    desc="train",
                    unit="step",
                    file=sys.stdout,
                    dynamic_ncols=True,
                    mininterval=0.2,
                    colour="cyan",
                )

        def on_log(self, args, state, control, logs=None, **kwargs):
            if not logs:
                return
            # Drop fractional epoch (max_steps runs); keep step-based UI only.
            logs.pop("epoch", None)
            # Skip empty / non-step noise (eval-only keys without loss/reward).
            if not any(k in logs for k in ("loss", "reward", "mean_token_accuracy", "learning_rate")):
                return
            step = int(state.global_step or 0)
            total = int(args.max_steps or state.max_steps or 0)
            history = list(getattr(state, "log_history", None) or [])
            loss_ema = smoothed_last(history, "loss") if logs.get("loss") is not None else None
            log(format_train_step(step, total, logs, loss_ema=loss_ema))
            if self._bar is not None:
                self._bar.n = step
                postfix = {}
                if logs.get("loss") is not None:
                    postfix["loss"] = f"{float(logs['loss']):.4f}"
                if logs.get("reward") is not None:
                    postfix["rew"] = f"{float(logs['reward']):.3f}"
                if postfix:
                    self._bar.set_postfix(**postfix, refresh=False)
                self._bar.refresh()

        def on_train_end(self, args, state, control, **kwargs):
            if self._bar is not None:
                self._bar.close()
                self._bar = None

    trainer.add_callback(_StepBarCallback())

    from py_worker.ml_core.core.lifecycle import TrainPhase, new_train

    phase = new_train(TrainPhase.FRESH)
    resume = None
    if training.resume_from_checkpoint:
        resume = latest_checkpoint(out)
        if resume:
            phase.transition(TrainPhase.RESUMING)
            log(f"Resuming from checkpoint: {resume}")
        else:
            log("No checkpoint found — starting a fresh run.")
    if phase.state == TrainPhase.FRESH:
        phase.transition(TrainPhase.TRAINING)
    elif phase.state == TrainPhase.RESUMING:
        phase.transition(TrainPhase.TRAINING)
    save_steps = resolve_save_steps(training)
    log(
        f"Checkpoints every {save_steps} steps "
        f"(keep last {max(1, training.save_total_limit)}). Ctrl+C then re-run to resume."
    )
    log(
        "Metrics: loss/reward are per optimizer step; ema ~ last 50 steps. "
        "clip = share of completions hitting max length."
    )
    try:
        trainer.train(resume_from_checkpoint=resume)
    except KeyboardInterrupt:
        phase.transition(TrainPhase.INTERRUPTED)
        log("Interrupted — writing interrupt checkpoint...")
        try:
            trainer.save_model()
            trainer.save_state()
            interrupt_dir = out / f"checkpoint-interrupt-{trainer.state.global_step}"
            trainer.save_model(str(interrupt_dir))
            trainer.state.save_to_json(str(interrupt_dir / "trainer_state.json"))
            log(f"Saved interrupt checkpoint at step {trainer.state.global_step}: {interrupt_dir}")
            log(f"Re-run the same command to resume from {latest_checkpoint(out) or interrupt_dir}")
        except Exception as exc:
            log(f"Could not save interrupt checkpoint: {exc}")
            existing = latest_checkpoint(out)
            if existing:
                log(f"You can still resume from the last periodic checkpoint: {existing}")
        raise
    phase.transition(TrainPhase.FINISHED)
    _write_training_figures(trainer, out, log)


def _train_sft(model_path, training, dataset, tokenizer, out, log):
    from trl import SFTConfig, SFTTrainer

    from py_worker.ml_core.training.chat_format import conversational_rows
    from py_worker.ml_core.training.common import (
        base_training_kwargs,
        detect_text_field,
        load_lora_model,
        save_and_merge,
    )

    model = load_lora_model(model_path, training, log)
    use_chat = bool(training.use_chat_template or training.quality_recipe)
    # Packing needs FlashAttention to avoid cross-sample contamination.
    use_packing = bool(training.use_qlora and _flash_attn_available())
    if training.use_qlora and not use_packing:
        log("Packing disabled (FlashAttention not installed); using standard batching.")
    if use_chat:
        from datasets import Dataset

        dataset = Dataset.from_list(conversational_rows(dataset))
        log(
            "SFT using conversational messages + assistant-only loss"
            + (" + packing" if use_packing else "")
        )
        sft_config = SFTConfig(
            **base_training_kwargs(training, out),
            max_length=training.max_seq_length,
            assistant_only_loss=not use_packing,
            packing=use_packing,
        )
    else:
        text_field = detect_text_field(dataset)
        log(f"Using text field: {text_field}" + (" + packing" if use_packing else ""))
        sft_config = SFTConfig(
            **base_training_kwargs(training, out),
            max_length=training.max_seq_length,
            dataset_text_field=text_field,
            packing=use_packing,
        )
    trainer = SFTTrainer(
        model=model,
        args=sft_config,
        train_dataset=dataset,
        processing_class=tokenizer,
    )
    log("Starting SFT training...")
    _run_trainer(trainer, training, out, log)
    log("Training complete. Saving adapter...")
    return save_and_merge(trainer, tokenizer, out, log)


def _train_dpo(model_path, training, dataset, tokenizer, out, log):
    from trl import DPOConfig, DPOTrainer

    from py_worker.ml_core.training.common import base_training_kwargs, load_lora_model, save_and_merge

    model = load_lora_model(model_path, training, log)
    dpo_config = DPOConfig(
        **base_training_kwargs(training, out),
        beta=training.dpo_beta,
        max_length=training.max_seq_length,
    )
    trainer = DPOTrainer(
        model=model,
        args=dpo_config,
        train_dataset=dataset,
        processing_class=tokenizer,
    )
    log(f"Starting DPO training (beta={training.dpo_beta})...")
    trainer.train()
    log("DPO training complete. Saving adapter...")
    return save_and_merge(trainer, tokenizer, out, log)


def _disable_qwen_thinking(tokenizer, log) -> None:
    """Disable CoT prefixes so GRPO rollouts stay short and rewardable.

    Qwen3 honors enable_thinking=False. LFM2.5 still appends a bare <think>
    on the assistant generation prompt — close it so rewards see the answer.
    """
    if not getattr(tokenizer, "apply_chat_template", None):
        return
    from py_worker.ml_core.training.chat_format import close_forced_think

    original = tokenizer.apply_chat_template

    def _apply(*args, **kwargs):
        kwargs.setdefault("enable_thinking", False)
        try:
            rendered = original(*args, **kwargs)
        except TypeError:
            kwargs.pop("enable_thinking", None)
            rendered = original(*args, **kwargs)
        if kwargs.get("tokenize", True) is False or isinstance(rendered, str):
            return close_forced_think(rendered) if isinstance(rendered, str) else rendered
        return rendered

    tokenizer.apply_chat_template = _apply  # type: ignore[method-assign]
    log("Chat template: enable_thinking=False + close forced <think> for rollouts")


def _train_grpo(model_path, training, dataset, tokenizer, out, log):
    from trl import GRPOConfig, GRPOTrainer

    from py_worker.ml_core.training.common import base_training_kwargs, load_lora_model, save_and_merge
    from py_worker.ml_core.training.rewards import build_reward_function

    model = load_lora_model(model_path, training, log)
    _disable_qwen_thinking(tokenizer, log)
    num_gen = training.grpo_num_generations
    effective_batch = training.batch_size * training.gradient_accumulation_steps
    if effective_batch % num_gen != 0:
        raise ValueError(
            f"GRPO num_generations ({num_gen}) must divide effective batch size "
            f"({effective_batch} = batch {training.batch_size} × grad accum "
            f"{training.gradient_accumulation_steps})."
        )

    reward_func = build_reward_function(
        training.reward_function,
        training.reward_model_id,
        log=log,
    )
    # Keep completions short for 6GB GRPO. Thinking models (LFM/Qwen) may burn
    # early tokens on <think>; rewards strip that before scoring. Do not enable
    # mask_truncated_completions — it would zero every sample when EOS is rare.
    if training.grpo_max_completion_length and training.grpo_max_completion_length > 0:
        max_completion = int(training.grpo_max_completion_length)
    elif training.reward_function == "rise_fall":
        max_completion = 32
    elif training.reward_function == "finance_match":
        max_completion = min(128, max(96, training.max_seq_length // 6))
    else:
        max_completion = min(128, max(48, training.max_seq_length // 6))
    grpo_kwargs = dict(
        **base_training_kwargs(training, out),
        num_generations=num_gen,
        max_completion_length=max_completion,
        remove_unused_columns=False,
        temperature=0.85,
    )
    try:
        grpo_config = GRPOConfig(
            **grpo_kwargs,
            chat_template_kwargs={"enable_thinking": False},
        )
    except TypeError:
        grpo_config = GRPOConfig(**grpo_kwargs)
    trainer = GRPOTrainer(
        model=model,
        reward_funcs=reward_func,
        args=grpo_config,
        train_dataset=dataset,
        processing_class=tokenizer,
    )
    from py_worker.ml_core.training.common import sanitize_generation_config

    sanitize_generation_config(trainer.model)
    gen_cfg = getattr(trainer, "generation_config", None)
    if gen_cfg is not None and getattr(gen_cfg, "max_length", None) not in (None,):
        try:
            gen_cfg.max_length = None
        except Exception:
            pass
    log(
        f"Starting GRPO training (generations={num_gen}, "
        f"reward={training.reward_function}, max_completion={max_completion})..."
    )
    _run_trainer(trainer, training, out, log)
    log("GRPO training complete. Saving adapter...")
    return save_and_merge(trainer, tokenizer, out, log)


def _train_kto(model_path, training, dataset, tokenizer, out, log):
    from trl import KTOConfig, KTOTrainer

    from py_worker.ml_core.training.common import base_training_kwargs, load_lora_model, save_and_merge

    model = load_lora_model(model_path, training, log)
    kto_config = KTOConfig(
        **base_training_kwargs(training, out),
        beta=training.dpo_beta,
        max_length=training.max_seq_length,
    )
    trainer = KTOTrainer(
        model=model,
        args=kto_config,
        train_dataset=dataset,
        processing_class=tokenizer,
    )
    log(f"Starting KTO training (beta={training.dpo_beta})...")
    trainer.train()
    log("KTO training complete. Saving adapter...")
    return save_and_merge(trainer, tokenizer, out, log)


def _train_reward(model_path, training, dataset, tokenizer, out, log):
    from transformers import AutoModelForSequenceClassification
    from trl import RewardConfig, RewardTrainer

    from py_worker.ml_core.training.common import base_training_kwargs, train_runtime

    runtime = train_runtime()
    log("Loading base model for reward-model training...")
    kwargs = {
        "num_labels": 1,
        "torch_dtype": runtime["dtype"],
        "trust_remote_code": True,
    }
    if runtime["device_map"]:
        kwargs["device_map"] = runtime["device_map"]
    base = AutoModelForSequenceClassification.from_pretrained(model_path, **kwargs)
    if runtime["device"] == "cpu":
        base = base.to("cpu")
    reward_config = RewardConfig(
        **base_training_kwargs(training, out),
        max_length=training.max_seq_length,
    )
    trainer = RewardTrainer(
        model=base,
        args=reward_config,
        train_dataset=dataset,
        processing_class=tokenizer,
    )
    log("Starting reward-model training...")
    trainer.train()
    reward_dir = out / "reward_model"
    reward_dir.mkdir(exist_ok=True)
    trainer.model.save_pretrained(str(reward_dir))
    tokenizer.save_pretrained(str(reward_dir))
    log(f"Reward model saved to {reward_dir}")
    return str(reward_dir)


def _train_ppo(model_path, training, dataset, tokenizer, out, log):
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoModelForSequenceClassification
    from trl.experimental.ppo import AutoModelForCausalLMWithValueHead, PPOConfig, PPOTrainer

    from py_worker.ml_core.training.common import train_runtime

    if not training.reward_model_id:
        raise ValueError(
            "PPO requires a Reward Model ID (sequence-classification checkpoint on Hugging Face)."
        )

    runtime = train_runtime()
    log("Loading policy and value models for PPO...")
    policy_kwargs = {"torch_dtype": runtime["dtype"], "trust_remote_code": True}
    if runtime["device_map"]:
        policy_kwargs["device_map"] = runtime["device_map"]
    policy = AutoModelForCausalLM.from_pretrained(model_path, **policy_kwargs)
    value_model = AutoModelForCausalLMWithValueHead.from_pretrained(
        model_path,
        torch_dtype=runtime["dtype"],
        trust_remote_code=True,
    )
    if runtime["device"] == "cpu":
        policy = policy.to("cpu")
        value_model = value_model.to("cpu")

    log(f"Loading reward model: {training.reward_model_id}")
    reward_kwargs = {"torch_dtype": runtime["dtype"], "trust_remote_code": True}
    if runtime["device_map"]:
        reward_kwargs["device_map"] = runtime["device_map"]
    reward_model = AutoModelForSequenceClassification.from_pretrained(
        training.reward_model_id,
        **reward_kwargs,
    )
    if runtime["device"] == "cpu":
        reward_model = reward_model.to("cpu")

    lora_config = None
    if training.uses_lora():
        lora_config = LoraConfig(
            r=training.lora_rank,
            lora_alpha=training.lora_alpha,
            lora_dropout=0.05,
            bias="none",
            task_type="CAUSAL_LM",
            target_modules=training.lora_target_modules or "all-linear",
        )

    def _tokenize(row):
        encoded = tokenizer(
            row["prompt"],
            truncation=True,
            max_length=min(512, training.max_seq_length),
            padding=False,
        )
        return {"input_ids": encoded["input_ids"], "query": row["prompt"]}

    tokenized = dataset.map(
        _tokenize, remove_columns=[c for c in dataset.column_names if c != "prompt"]
    )

    ppo_config = PPOConfig(
        output_dir=str(out),
        learning_rate=training.learning_rate,
        per_device_train_batch_size=training.batch_size,
        gradient_accumulation_steps=training.gradient_accumulation_steps,
        total_episodes=training.max_steps,
        response_length=min(128, training.max_seq_length // 4),
        kl_coef=training.ppo_kl_coef,
        cliprange=training.ppo_cliprange,
        fp16=runtime["fp16"],
        report_to="none",
        logging_steps=5,
    )

    trainer = PPOTrainer(
        args=ppo_config,
        processing_class=tokenizer,
        model=policy,
        ref_model=None,
        reward_model=reward_model,
        train_dataset=tokenized,
        value_model=value_model,
        peft_config=lora_config,
    )
    log(f"Starting PPO training (kl_coef={training.ppo_kl_coef})...")
    trainer.train()
    ppo_dir = out / "ppo_policy"
    ppo_dir.mkdir(exist_ok=True)
    trainer.policy_model.save_pretrained(str(ppo_dir))
    tokenizer.save_pretrained(str(ppo_dir))
    log(f"PPO policy saved to {ppo_dir}")
    return str(ppo_dir)


def _train_orpo(model_path, training, dataset, tokenizer, out, log):
    try:
        from trl.experimental.orpo import ORPOConfig, ORPOTrainer
    except ImportError as exc:
        raise RuntimeError("ORPO requires a TRL build containing trl.experimental.orpo") from exc

    from py_worker.ml_core.training.common import base_training_kwargs, load_lora_model, save_and_merge

    model = load_lora_model(model_path, training, log)
    config = ORPOConfig(
        **base_training_kwargs(training, out),
        beta=training.dpo_beta,
        max_length=training.max_seq_length,
    )
    trainer = ORPOTrainer(
        model=model,
        args=config,
        train_dataset=dataset,
        processing_class=tokenizer,
    )
    log(f"Starting ORPO training (beta={training.dpo_beta})...")
    trainer.train()
    return save_and_merge(trainer, tokenizer, out, log)


def _train_rloo(model_path, training, dataset, tokenizer, out, log):
    from trl import RLOOConfig, RLOOTrainer

    from py_worker.ml_core.training.common import base_training_kwargs, load_lora_model, save_and_merge
    from py_worker.ml_core.training.rewards import build_reward_function

    model = load_lora_model(model_path, training, log)
    reward_func = build_reward_function(
        training.reward_function,
        training.reward_model_id,
        log=log,
    )
    config = RLOOConfig(
        **base_training_kwargs(training, out),
        num_generations=training.grpo_num_generations,
        max_completion_length=min(256, training.max_seq_length // 2),
        beta=training.ppo_kl_coef,
    )
    trainer = RLOOTrainer(
        model=model,
        reward_funcs=reward_func,
        args=config,
        train_dataset=dataset,
        processing_class=tokenizer,
    )
    log(f"Starting RLOO training (generations={training.grpo_num_generations})...")
    trainer.train()
    return save_and_merge(trainer, tokenizer, out, log)
