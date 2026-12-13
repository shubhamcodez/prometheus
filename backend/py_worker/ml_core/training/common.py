from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable

from datasets import Dataset
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

from py_worker.ml_core.core.job import TrainingConfig
from py_worker.ml_core.training.kv_cache import install_kv_dtype_guard


def allow_cpu_train() -> bool:
    return os.environ.get("FINETUNER_ALLOW_CPU_TRAIN", "").strip().lower() in {"1", "true", "yes"}


def cuda_available() -> bool:
    import torch

    return bool(torch.cuda.is_available())


def train_runtime() -> dict[str, Any]:
    import torch

    cuda = cuda_available()
    return {
        "device": "cuda" if cuda else "cpu",
        "dtype": torch.float16 if cuda else torch.float32,
        "fp16": cuda,
        "device_map": "auto" if cuda else None,
    }


def require_cuda() -> None:
    import torch

    if cuda_available():
        return
    if allow_cpu_train():
        return
    version = getattr(torch, "__version__", "unknown")
    raise RuntimeError(
        "CUDA GPU not available. Fine-tuning requires an NVIDIA GPU with PyTorch CUDA support.\n"
        f"Installed torch: {version}\n"
        "If this shows '+cpu', reinstall with:\n"
        "  pip install torch==2.11.0 torchvision torchaudio "
        "--index-url https://download.pytorch.org/whl/cu128\n"
        "Research sweeps can set FINETUNER_ALLOW_CPU_TRAIN=1 and disable QLoRA."
    )


def load_tokenizer(model_path: str):
    tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    return tokenizer


def _enable_quality_checkpointing(model, log: Callable[[str], None]) -> None:
    if hasattr(model, "enable_input_require_grads"):
        model.enable_input_require_grads()
    if hasattr(model, "gradient_checkpointing_enable"):
        model.gradient_checkpointing_enable()
        log("Gradient checkpointing enabled.")


def sanitize_generation_config(model) -> None:
    """Prefer max_new_tokens-only generate; clear LFM/HF default max_length.

    Otherwise every GRPO/eval step logs:
    Both `max_new_tokens` and `max_length` seem to have been set...
    """
    seen: set[int] = set()
    stack = [model]
    while stack:
        obj = stack.pop()
        if obj is None:
            continue
        ident = id(obj)
        if ident in seen:
            continue
        seen.add(ident)
        gen = getattr(obj, "generation_config", None)
        if gen is not None and getattr(gen, "max_length", None) not in (None,):
            try:
                gen.max_length = None
            except Exception:
                pass
        for attr in ("base_model", "model", "module"):
            child = getattr(obj, attr, None)
            if child is not None and id(child) not in seen:
                stack.append(child)


def _unsloth_enabled() -> bool:
    flag = os.environ.get("FINETUNER_USE_UNSLOTH", "1").strip().lower()
    if flag in {"0", "false", "no", "off"}:
        return False
    try:
        import unsloth  # noqa: F401
    except ImportError:
        return False
    return cuda_available()


def lfm_lora_targets(model_path: str) -> list[str] | None:
    """Liquid/Unsloth LFM2.* LoRA modules (hybrid conv + attention)."""
    try:
        from transformers import AutoConfig

        cfg = AutoConfig.from_pretrained(model_path, trust_remote_code=True)
    except Exception:
        return None
    model_type = str(getattr(cfg, "model_type", "") or "").lower()
    name = str(getattr(cfg, "_name_or_path", "") or model_path).lower()
    if "lfm" in model_type or "lfm" in name or "liquid" in name:
        return ["q_proj", "k_proj", "v_proj", "out_proj", "in_proj", "w1", "w2", "w3"]
    return None


def _load_unsloth_lora_model(
    model_path: str,
    training: TrainingConfig,
    log: Callable[[str], None],
):
    """Unsloth path: ~2× faster kernels, packing, less VRAM (Liquid-recommended for LFM)."""
    from unsloth import FastLanguageModel

    peft = training.uses_lora()
    base_path, prior_adapter = resolve_peft_bundle(model_path)
    if prior_adapter:
        log(f"PEFT bundle: base={base_path} adapter={prior_adapter}")

    targets = training.lora_target_modules or lfm_lora_targets(base_path) or [
        "q_proj",
        "k_proj",
        "v_proj",
        "o_proj",
        "gate_proj",
        "up_proj",
        "down_proj",
    ]
    log(
        f"Loading with Unsloth (qlora={training.use_qlora}, "
        f"targets={targets}, seq={training.max_seq_length})..."
    )
    model, _tokenizer = FastLanguageModel.from_pretrained(
        model_name=base_path,
        max_seq_length=training.max_seq_length,
        load_in_4bit=bool(training.use_qlora),
        dtype=None,
    )
    if prior_adapter:
        from peft import PeftModel

        log(f"Merging prior adapter into weights: {prior_adapter}")
        model = PeftModel.from_pretrained(model, prior_adapter)
        model = model.merge_and_unload()

    if peft:
        model = FastLanguageModel.get_peft_model(
            model,
            r=training.lora_rank,
            target_modules=targets,
            lora_alpha=training.lora_alpha,
            lora_dropout=0,
            bias="none",
            use_gradient_checkpointing="unsloth",
            random_state=training.seed,
        )
        sanitize_generation_config(model)
        model.print_trainable_parameters()
        return model

    if hasattr(model, "enable_input_require_grads"):
        model.enable_input_require_grads()
    sanitize_generation_config(model)
    return model


def load_lora_model(model_path: str, training: TrainingConfig, log: Callable[[str], None]):
    import torch
    from transformers import AutoConfig

    install_kv_dtype_guard()
    runtime = train_runtime()
    peft = training.uses_lora()
    use_unsloth = _unsloth_enabled() and peft and runtime["device"] == "cuda"
    if use_unsloth:
        try:
            return _load_unsloth_lora_model(model_path, training, log)
        except Exception as exc:
            log(f"Unsloth load failed ({type(exc).__name__}: {exc}); falling back to HF/PEFT.")

    base_path, prior_adapter = resolve_peft_bundle(model_path)
    if prior_adapter:
        log(f"PEFT bundle: base={base_path} adapter={prior_adapter}")

    cfg = AutoConfig.from_pretrained(base_path, trust_remote_code=True)
    already_quant = getattr(cfg, "quantization_config", None) is not None

    if training.use_qlora:
        if runtime["device"] != "cuda":
            raise RuntimeError("QLoRA requires CUDA. Disable QLoRA to train with LoRA or full SFT on CPU.")
        log("Loading model with QLoRA (4-bit)...")
        compute_dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        try:
            if already_quant:
                model = AutoModelForCausalLM.from_pretrained(
                    base_path,
                    device_map="auto",
                    trust_remote_code=True,
                )
            else:
                bnb_config = BitsAndBytesConfig(
                    load_in_4bit=True,
                    bnb_4bit_quant_type="nf4",
                    bnb_4bit_compute_dtype=compute_dtype,
                    bnb_4bit_use_double_quant=True,
                )
                model = AutoModelForCausalLM.from_pretrained(
                    base_path,
                    quantization_config=bnb_config,
                    device_map="auto",
                    trust_remote_code=True,
                )
        except Exception as exc:
            raise RuntimeError(
                f"QLoRA load failed: {exc}\n"
                "Disable QLoRA in Training settings to use fp16 LoRA or full SFT instead."
            ) from exc
        log("QLoRA load successful.")
    else:
        mode = "LoRA" if peft else "full SFT"
        log(f"Loading model with {runtime['dtype']} {mode} on {runtime['device']}...")
        kwargs: dict[str, Any] = {
            "torch_dtype": runtime["dtype"],
            "trust_remote_code": True,
        }
        if runtime["device_map"]:
            kwargs["device_map"] = runtime["device_map"]
        model = AutoModelForCausalLM.from_pretrained(base_path, **kwargs)
        if runtime["device"] == "cpu":
            model = model.to("cpu")

    if prior_adapter:
        from peft import PeftModel

        log(f"Merging prior adapter into weights: {prior_adapter}")
        model = PeftModel.from_pretrained(model, prior_adapter)
        model = model.merge_and_unload()

    if training.use_qlora:
        model = prepare_model_for_kbit_training(model)

    if peft:
        targets = training.lora_target_modules or lfm_lora_targets(base_path) or "all-linear"
        # Dropout=0 matches Unsloth/Liquid LFM recipes (faster, no accuracy loss for LoRA).
        lora_config = LoraConfig(
            r=training.lora_rank,
            lora_alpha=training.lora_alpha,
            lora_dropout=0.0 if training.quality_recipe else 0.05,
            bias="none",
            task_type="CAUSAL_LM",
            target_modules=targets,
        )
        model = get_peft_model(model, lora_config)
        # Checkpointing saves VRAM but cuts tokens/sec; skip for QLoRA where 4-bit already frees memory.
        if training.quality_recipe and not training.use_qlora:
            _enable_quality_checkpointing(model, log)
        elif training.use_qlora:
            log("QLoRA: gradient checkpointing off for higher throughput.")
        log(f"LoRA targets: {targets}")
        sanitize_generation_config(model)
        model.print_trainable_parameters()
        return model

    for param in model.parameters():
        param.requires_grad = True
    if training.quality_recipe:
        _enable_quality_checkpointing(model, log)
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    log(f"Full SFT: trainable params: {trainable:,} / {total:,} (100%)")
    sanitize_generation_config(model)
    return model


def resolve_save_steps(training: TrainingConfig) -> int:
    """How often to write checkpoint-* folders for interruptible / resumable runs."""
    if training.save_steps and training.save_steps > 0:
        return min(training.save_steps, training.max_steps)
    # ~every 5% of the run, but at least every 25 steps on long jobs.
    auto = max(25, training.max_steps // 20)
    return min(auto, training.max_steps)


def latest_checkpoint(output_dir: Path) -> str | None:
    """Return newest Hugging Face checkpoint-* directory, if any."""
    root = Path(output_dir)
    if not root.is_dir():
        return None
    checkpoints = sorted(
        (path for path in root.glob("checkpoint-*") if path.is_dir()),
        key=lambda path: int(path.name.split("-")[-1]) if path.name.split("-")[-1].isdigit() else -1,
    )
    return str(checkpoints[-1]) if checkpoints else None


def base_training_kwargs(training: TrainingConfig, output_dir: Path) -> dict:
    import torch

    runtime = train_runtime()
    use_bf16 = bool(
        runtime["device"] == "cuda"
        and training.use_qlora
        and torch.cuda.is_bf16_supported()
    )
    save_steps = resolve_save_steps(training)
    kwargs = {
        "output_dir": str(output_dir),
        "max_steps": training.max_steps,
        "learning_rate": training.learning_rate,
        "per_device_train_batch_size": training.batch_size,
        "gradient_accumulation_steps": training.gradient_accumulation_steps,
        # 1 = loss line every optimizer step (pairs with our colored step bar).
        "logging_steps": 1,
        "save_steps": save_steps,
        "save_total_limit": max(1, training.save_total_limit),
        "save_strategy": "steps",
        # Keep optimizer/scheduler so resume continues the same run.
        "save_only_model": False,
        # HF ProgressCallback prints the raw metrics dict (incl. noisy fractional
        # "epoch"); we draw our own bar + compact step lines instead.
        "disable_tqdm": True,
        # QLoRA + fp16 GradScaler crashes on bf16 adapter grads; use native bf16 AMP instead.
        "fp16": False if use_bf16 else runtime["fp16"],
        "bf16": use_bf16,
        "report_to": "none",
    }
    if runtime["device"] == "cpu":
        kwargs["use_cpu"] = True
    if training.quality_recipe:
        kwargs["lr_scheduler_type"] = "cosine"
        kwargs["warmup_steps"] = 0.05
        kwargs["max_grad_norm"] = 1.0
        kwargs["optim"] = "adamw_torch"
    return kwargs


def resolve_peft_bundle(model_path: str) -> tuple[str, str | None]:
    """Return (base_path, adapter_path|None) for PEFT bundles or plain checkpoints."""
    path = Path(model_path)
    bundle = path / "peft_bundle.json"
    if bundle.exists():
        data = json.loads(bundle.read_text(encoding="utf-8"))
        return str(data["base_model"]), str(data["adapter"])
    has_weights = (path / "model.safetensors").exists() or any(path.glob("model-*.safetensors"))
    adapter_cfg = path / "adapter_config.json"
    if adapter_cfg.exists() and not has_weights:
        cfg = json.loads(adapter_cfg.read_text(encoding="utf-8"))
        base = cfg.get("base_model_name_or_path") or ""
        if base:
            return str(base), str(path)
    return str(path), None


def save_and_merge(trainer, tokenizer, output_dir: Path, log: Callable[[str], None]) -> str:
    merged_dir = output_dir / "merged"
    merged_dir.mkdir(exist_ok=True)
    if hasattr(trainer.model, "merge_and_unload"):
        adapter_dir = output_dir / "adapter"
        adapter_dir.mkdir(exist_ok=True)
        trainer.model.save_pretrained(str(adapter_dir))
        tokenizer.save_pretrained(str(adapter_dir))
        log("Merging LoRA weights for eval...")
        merged = trainer.model.merge_and_unload()
        try:
            merged.save_pretrained(str(merged_dir))
            tokenizer.save_pretrained(str(merged_dir))
            log(f"Merged model saved to {merged_dir}")
            return str(merged_dir)
        except (NotImplementedError, ValueError, RuntimeError, OSError) as exc:
            # QLoRA + LFM2 cannot serialize 4-bit merged weights; keep a PEFT bundle.
            log(f"Direct merge save failed ({type(exc).__name__}: {exc})")
            log("Writing PEFT bundle (base + adapter) for the next stage...")
            peft_cfg = getattr(trainer.model, "peft_config", None) or {}
            # After merge_and_unload, peft_config may be gone; read adapter config.
            adapter_cfg_path = adapter_dir / "adapter_config.json"
            base_model = ""
            if adapter_cfg_path.exists():
                base_model = json.loads(adapter_cfg_path.read_text(encoding="utf-8")).get(
                    "base_model_name_or_path", ""
                )
            if not base_model and isinstance(peft_cfg, dict) and peft_cfg:
                first = next(iter(peft_cfg.values()))
                base_model = getattr(first, "base_model_name_or_path", "") or ""
            bundle = {
                "schema_version": 1,
                "base_model": base_model,
                "adapter": str(adapter_dir),
            }
            (merged_dir / "peft_bundle.json").write_text(
                json.dumps(bundle, indent=2), encoding="utf-8"
            )
            tokenizer.save_pretrained(str(merged_dir))
            # Also mirror adapter_config into merged for resolve_peft_bundle fallbacks.
            for name in ("adapter_config.json", "adapter_model.safetensors", "README.md"):
                src = adapter_dir / name
                if src.exists():
                    (merged_dir / name).write_bytes(src.read_bytes())
            log(f"PEFT bundle saved to {merged_dir} (base={base_model})")
            return str(merged_dir)

    log("Saving full fine-tuned weights...")
    trainer.model.save_pretrained(str(merged_dir))
    tokenizer.save_pretrained(str(merged_dir))
    log(f"Full model saved to {merged_dir}")
    return str(merged_dir)


def load_raw_dataset(
    dataset_path: str,
    training: TrainingConfig | None = None,
    log: Callable[[str], None] | None = None,
) -> Dataset:
    if dataset_path.startswith("preset://"):
        from py_worker.ml_core.datasets.loader import load_preset_dataset

        preset_id = dataset_path.removeprefix("preset://")
        use_bundled = training.dataset_use_bundled_only if training else False
        return load_preset_dataset(preset_id, log=log, bundled_only=use_bundled)

    path = Path(dataset_path)
    if path.exists():
        if path.suffix == ".jsonl":
            rows = []
            with path.open(encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        rows.append(json.loads(line))
            return _format_sft_dataset(rows)
        if path.suffix == ".json":
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return _format_sft_dataset(data)
            raise ValueError("JSON dataset must be a list of records")

    from py_worker.ml_core.datasets.hf_datasets import load_hf_split, normalize_hf_dataset_id

    repo_id = normalize_hf_dataset_id(dataset_path)
    return _format_sft_dataset(load_hf_split(repo_id, None, "train"))


def _format_sft_dataset(rows) -> Dataset:
    formatted = []
    for row in rows:
        if isinstance(row, dict):
            if "text" in row:
                formatted.append(dict(row))
            elif "messages" in row:
                item = dict(row)
                item["text"] = _messages_to_text(row["messages"])
                formatted.append(item)
            elif "instruction" in row and "output" in row:
                inst = row.get("instruction", "")
                inp = row.get("input", "")
                out = row.get("output", "")
                prompt = f"### Instruction:\n{inst}\n"
                if inp:
                    prompt += f"### Input:\n{inp}\n"
                prompt += f"### Response:\n{out}"
                item = dict(row)
                item["text"] = prompt
                formatted.append(item)
            elif "prompt" in row and "chosen" in row:
                formatted.append(dict(row))
            elif "prompt" in row and "ground_truth" in row:
                # GRPO / RLOO / PPO prompt+reward rows
                formatted.append(dict(row))
            elif "prompt" in row and "response" in row:
                item = dict(row)
                item["text"] = f"{row['prompt']}\n{row['response']}"
                formatted.append(item)
            else:
                item = dict(row)
                item["text"] = json.dumps(row)
                formatted.append(item)
        else:
            formatted.append({"text": str(row)})
    return Dataset.from_list(formatted)


def _messages_to_text(messages: list) -> str:
    parts = []
    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        parts.append(f"{role}: {content}")
    return "\n".join(parts)


def detect_text_field(dataset: Dataset) -> str:
    if "text" in dataset.column_names:
        return "text"
    if "messages" in dataset.column_names:
        return "messages"
    return dataset.column_names[0]
