"""Load a causal LM onto the GPU that will actually run it.

A 6 GB card cannot hold LFM2.5-2.6B in bfloat16 (about 5.4 GB of weights).
Those weights load in 4-bit. Unsloth's inference kernels are preferred; the
Hugging Face 4-bit loader is the fallback.
"""

from __future__ import annotations

from pathlib import Path

from py_worker.ml_core.training.common import sanitize_generation_config
from py_worker.ml_core.training.kv_cache import install_kv_dtype_guard


def weights_nbytes(model_path: str) -> int:
    path = Path(model_path)
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.glob("*.safetensors"))


def needs_4bit(model_path: str) -> bool:
    import torch

    if not torch.cuda.is_available():
        return False
    free, _total = torch.cuda.mem_get_info()
    weights = weights_nbytes(model_path)
    if weights <= 0:
        return free < 6 * 2**30
    return free < weights + 768 * 2**20


def inputs_to_model(model, inputs: dict) -> dict:
    device = getattr(model, "device", None)
    if device is None or str(device) == "meta":
        device = next(model.parameters()).device
    return {key: value.to(device) if hasattr(value, "to") else value for key, value in inputs.items()}


def load_causal_lm(model_path: str, *, tokenizer_path: str | None = None, max_seq_length: int = 2048):
    import torch
    from transformers import AutoTokenizer

    install_kv_dtype_guard()
    quant = needs_4bit(model_path)
    model = None
    if quant:
        try:
            from unsloth import FastLanguageModel

            model, _tokenizer = FastLanguageModel.from_pretrained(
                model_name=model_path,
                max_seq_length=max_seq_length,
                load_in_4bit=True,
                dtype=None,
            )
            FastLanguageModel.for_inference(model)
        except Exception:
            model = None
    if model is None:
        from transformers import AutoModelForCausalLM, BitsAndBytesConfig

        kwargs: dict = {"trust_remote_code": True}
        if torch.cuda.is_available():
            compute = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
            if quant:
                kwargs["quantization_config"] = BitsAndBytesConfig(
                    load_in_4bit=True,
                    bnb_4bit_quant_type="nf4",
                    bnb_4bit_compute_dtype=compute,
                    bnb_4bit_use_double_quant=False,
                )
            else:
                kwargs["dtype"] = compute
            kwargs["device_map"] = "auto"
        model = AutoModelForCausalLM.from_pretrained(model_path, **kwargs)
    sanitize_generation_config(model)
    model.eval()
    tokenizer = AutoTokenizer.from_pretrained(tokenizer_path or model_path, trust_remote_code=True)
    return model, tokenizer
