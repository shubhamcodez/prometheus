"""Measure what we can for inference upgrade features without large downloads.

Produces concrete numbers for:
- KV-cache VRAM estimates (fp16 vs q8_0 vs k8v4) via planner math
- Speculative argv emission (off / ngram / mtp / draft)
- Flash-attn flag emission (on vs off)
- MoE offload recipe extras
- Mock cloud_verify end-to-end latency (local draft + mocked HTTP)
- Builtin OpenAI-compatible serve round-trip latency (mock backend)

Real tok/s requires a local GGUF/llama-server (or ONNX weights) — reported as N/A when missing.
"""

from __future__ import annotations

import json
import statistics
import tempfile
import time
from pathlib import Path

from finetuner.inference.cloud_verify import (
    build_credentials,
    cloud_verify_rewrite,
    wrap_draft_backend,
)
from finetuner.inference.http_server import CallbackBackend, start_builtin_server
from finetuner.inference.planner import apply_moe_hints, estimate_kv_cache_bytes, recommended_config
from finetuner.inference.runner import build_serve_command
from finetuner.inference.specs import (
    DeviceTarget,
    InferenceEngine,
    InferenceOptimizationConfig,
    KVCacheDType,
)


# Qwen2.5-0.5B-ish architecture (representative small local model).
QWEN05B = {
    "num_hidden_layers": 24,
    "num_attention_heads": 14,
    "num_key_value_heads": 2,
    "hidden_size": 896,
}

# Mixtral-style MoE stub for offload recipe measurement.
MIXTRAL_LIKE = {
    "architectures": ["MixtralForCausalLM"],
    "num_hidden_layers": 32,
    "num_attention_heads": 32,
    "num_key_value_heads": 8,
    "hidden_size": 4096,
    "num_local_experts": 8,
    "num_experts_per_tok": 2,
}


def _ms(fn, rounds: int = 50) -> dict[str, float]:
    samples: list[float] = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return {
        "n": rounds,
        "mean_ms": round(statistics.mean(samples), 3),
        "p50_ms": round(statistics.median(samples), 3),
        "p95_ms": round(sorted(samples)[max(0, int(0.95 * (len(samples) - 1)))], 3),
        "min_ms": round(min(samples), 3),
        "max_ms": round(max(samples), 3),
    }


def bench_kv_estimates() -> dict:
    rows = []
    for ctx in (2048, 8192):
        for dtype in (
            KVCacheDType.FP16.value,
            KVCacheDType.Q8_0.value,
            KVCacheDType.K8V4.value,
            KVCacheDType.Q4_0.value,
        ):
            cfg = InferenceOptimizationConfig(
                engine=InferenceEngine.LLAMACPP.value,
                kv_cache_dtype=dtype,
                max_context=ctx,
                max_batch_size=1,
            )
            nbytes = estimate_kv_cache_bytes(QWEN05B, cfg)
            rows.append(
                {
                    "arch": "qwen2.5-0.5b-like",
                    "kv_dtype": dtype,
                    "max_context": ctx,
                    "kv_bytes": nbytes,
                    "kv_mib": round(nbytes / (1024 * 1024), 2),
                }
            )
    fp16 = next(r for r in rows if r["kv_dtype"] == "fp16" and r["max_context"] == 8192)
    q8 = next(r for r in rows if r["kv_dtype"] == "q8_0" and r["max_context"] == 8192)
    k8v4 = next(r for r in rows if r["kv_dtype"] == "k8v4" and r["max_context"] == 8192)
    return {
        "method": "planner.estimate_kv_cache_bytes (not measured VRAM)",
        "rows": rows,
        "savings_vs_fp16_ctx8192": {
            "q8_0_pct": round(100.0 * (1 - q8["kv_bytes"] / fp16["kv_bytes"]), 1),
            "k8v4_pct": round(100.0 * (1 - k8v4["kv_bytes"] / fp16["kv_bytes"]), 1),
            "fp16_mib": fp16["kv_mib"],
            "q8_0_mib": q8["kv_mib"],
            "k8v4_mib": k8v4["kv_mib"],
        },
    }


def bench_speculative_argv() -> dict:
    model = "dummy.gguf"
    out = "out"
    base = dict(
        engine=InferenceEngine.LLAMACPP.value,
        speculative_tokens=3,
        max_context=4096,
    )
    configs = {
        "spec_off": InferenceOptimizationConfig(**base, speculative_enabled=False),
        "ngram": InferenceOptimizationConfig(
            **base, speculative_enabled=True, speculative_mode="ngram"
        ),
        "ngram_mod": InferenceOptimizationConfig(
            **base,
            speculative_enabled=True,
            speculative_mode="ngram_mod",
        ),
        "mtp": InferenceOptimizationConfig(
            **base, speculative_enabled=True, speculative_mode="mtp"
        ),
        "draft_model": InferenceOptimizationConfig(
            **base,
            speculative_enabled=True,
            speculative_mode="draft_model",
            speculative_draft_model="draft.gguf",
        ),
        "cloud_verify": InferenceOptimizationConfig(
            **base,
            speculative_enabled=True,
            speculative_mode="cloud_verify",
            speculative_cloud_provider="openai",
            speculative_cloud_model="gpt-4.1-mini",
        ),
    }
    result = {}
    for name, cfg in configs.items():
        cmd = build_serve_command(model, out, cfg)
        flags = [t for t in cmd if t.startswith("--spec") or t in {"-md"}]
        # also catch -md value
        joined = " ".join(cmd)
        result[name] = {
            "has_spec_type": "--spec-type" in cmd,
            "spec_flags": flags,
            "cmd_preview": joined[:220],
            "argv_build_ms": _ms(lambda c=cfg: build_serve_command(model, out, c), rounds=200),
        }
    return {"method": "build_serve_command dry argv", "configs": result}


def bench_flash_attn_argv() -> dict:
    model, out = "dummy.gguf", "out"
    on_cfg = InferenceOptimizationConfig(
        engine=InferenceEngine.LLAMACPP.value,
        kv_cache_dtype=KVCacheDType.K8V4.value,
        flash_attention=True,
        extra_options={"flash_attn_mode": "on"},
    )
    off_cfg = InferenceOptimizationConfig(
        engine=InferenceEngine.LLAMACPP.value,
        kv_cache_dtype=KVCacheDType.FP16.value,
        flash_attention=False,
        extra_options={"flash_attn_mode": "off"},
    )
    on_cmd = build_serve_command(model, out, on_cfg)
    off_cmd = build_serve_command(model, out, off_cfg)

    def _fa_pair(cmd: list[str]) -> list[str]:
        out_flags: list[str] = []
        for i, t in enumerate(cmd):
            if t == "--flash-attn" and i + 1 < len(cmd):
                out_flags.extend([t, cmd[i + 1]])
            if t.startswith("--cache-type"):
                out_flags.extend(cmd[i : i + 2])
        return out_flags

    return {
        "method": "argv emission only — no FA kernel timing without CUDA/Vulkan llama-server",
        "fa_on": {"flash_attn_flags": _fa_pair(on_cmd)},
        "fa_off": {"flash_attn_flags": _fa_pair(off_cmd)},
        "real_tok_s": None,
        "note": "Flash-attn on vs off tok/s NOT measurable on this host (no NVIDIA, no llama-server).",
    }


def bench_moe_offload() -> dict:
    rows = {}
    for label, mem_gb in (("tight_8gb", 8.0), ("mid_16gb", 16.0), ("roomy_48gb", 48.0)):
        cfg = InferenceOptimizationConfig(engine=InferenceEngine.LLAMACPP.value)
        apply_moe_hints(cfg, MIXTRAL_LIKE, mem_gb)
        extras = dict(cfg.extra_options or {})
        cmd = build_serve_command("moe.gguf", "out", cfg)
        moe_pairs = []
        for i, t in enumerate(cmd):
            if "moe" in t:
                moe_pairs.append(cmd[i : i + 2] if i + 1 < len(cmd) and not cmd[i + 1].startswith("-") else [t])
        rows[label] = {
            "memory_gb": mem_gb,
            "extras": {k: extras[k] for k in extras if "moe" in k.lower()},
            "moe_argv": moe_pairs,
        }
    # draft MoE
    draft = InferenceOptimizationConfig(
        engine=InferenceEngine.LLAMACPP.value,
        speculative_enabled=True,
        speculative_mode="draft_model",
        speculative_draft_model="draft-moe.gguf",
        extra_options={"spec_draft_n_cpu_moe": 16},
    )
    draft_cmd = build_serve_command("target.gguf", "out", draft)
    rows["draft_spec_n_cpu_moe"] = {
        "argv_has": "--spec-draft-n-cpu-moe" in draft_cmd,
        "value": draft_cmd[draft_cmd.index("--spec-draft-n-cpu-moe") + 1]
        if "--spec-draft-n-cpu-moe" in draft_cmd
        else None,
    }
    return {"method": "apply_moe_hints + argv", "rows": rows, "real_tok_s": None}


def bench_cloud_verify_mock() -> dict:
    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            # Simulate a small network body
            return json.dumps(
                {"choices": [{"message": {"content": "verified: the answer is 42"}}]}
            ).encode()

    def opener(request, timeout=120):
        # Inject ~2ms artificial cloud delay to model RTT floor without real network.
        time.sleep(0.002)
        return _Resp()

    draft = CallbackBackend(lambda prompt, n: f"draft for: {prompt[:40]}", model_id="local-draft")
    creds = build_credentials("openai", "gpt-4.1-mini", openai_api_key="sk-mock")
    wrapped = wrap_draft_backend(draft, creds, opener=opener, timeout_s=5.0)

    def once():
        return wrapped.generate("What is the meaning of life?", 64)

    # Also time rewrite alone
    def rewrite_only():
        return cloud_verify_rewrite(
            "prompt", "draft text here", creds, opener=opener, timeout_s=5.0
        )

    return {
        "method": "MOCK cloud HTTP (2ms injected sleep) + local CallbackBackend draft — NOT real API",
        "api_keys_present": False,
        "e2e_generate": _ms(once, rounds=30),
        "rewrite_only": _ms(rewrite_only, rounds=30),
        "sample_output": once(),
    }


def bench_builtin_serve_mock() -> dict:
    # Mock "generation" that pretends to emit N tokens at a fixed compute cost.
    tokens_out = 32
    per_token_s = 0.0015  # 1.5 ms/token synthetic compute

    def gen(prompt: str, max_tokens: int) -> str:
        n = min(max_tokens, tokens_out)
        time.sleep(n * per_token_s)
        return " ".join(["ok"] * n)

    backend = CallbackBackend(gen, model_id="mock-qwen")
    with tempfile.TemporaryDirectory() as tmp:
        # Prefer start_openai_server if available; else measure backend alone.
        try:
            import threading

            server = start_builtin_server("127.0.0.1", 0, backend)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            import urllib.request

            def hit():
                payload = json.dumps(
                    {
                        "model": "mock-qwen",
                        "messages": [{"role": "user", "content": "hi"}],
                        "max_tokens": tokens_out,
                    }
                ).encode()
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/v1/chat/completions",
                    data=payload,
                    headers={"content-type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    body = json.loads(resp.read().decode())
                return body

            lat = _ms(hit, rounds=20)
            sample = hit()
            server.shutdown()
            # Effective tok/s from wall time
            mean_s = lat["mean_ms"] / 1000.0
            tok_s = round(tokens_out / mean_s, 2) if mean_s > 0 else None
            return {
                "method": "builtin OpenAI HTTP + synthetic backend (NOT real model)",
                "tokens_out": tokens_out,
                "injected_per_token_ms": per_token_s * 1000,
                "latency": lat,
                "effective_tok_s": tok_s,
                "sample_keys": list(sample.keys()) if isinstance(sample, dict) else None,
            }
        except Exception as exc:  # noqa: BLE001
            lat = _ms(lambda: gen("hi", tokens_out), rounds=20)
            mean_s = lat["mean_ms"] / 1000.0
            return {
                "method": "backend-only fallback",
                "error": str(exc),
                "latency": lat,
                "effective_tok_s": round(tokens_out / mean_s, 2) if mean_s > 0 else None,
            }


def inventory() -> dict:
    home = Path.home()
    ggufs = list(home.glob("**/*.gguf"))[:20] if False else []  # skip expensive walk
    # Check known locations only
    candidates = []
    for root in [
        Path("D:/finetuner/models"),
        home / ".finetuner",
        home / ".cache" / "huggingface" / "hub",
    ]:
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.suffix.lower() in {".gguf", ".onnx", ".safetensors"} and p.is_file():
                candidates.append({"path": str(p), "mb": round(p.stat().st_size / 1e6, 2)})
                if len(candidates) >= 30:
                    break
    return {
        "gguf_or_weight_files": candidates,
        "torch": _try_import("torch"),
        "llama_cpp": _try_import("llama_cpp"),
        "onnxruntime": _try_import("onnxruntime"),
        "openvino": _try_import("openvino"),
        "nvidia_smi": _which("nvidia-smi"),
        "llama_server": _which("llama-server"),
        "llama_bench": _which("llama-bench"),
        "api_keys": {
            k: bool(__import__("os").environ.get(k))
            for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "XAI_API_KEY")
        },
    }


def _try_import(name: str) -> str:
    try:
        mod = __import__(name)
        return getattr(mod, "__version__", "present")
    except Exception as exc:  # noqa: BLE001
        return f"missing ({exc.__class__.__name__})"


def _which(name: str) -> str | None:
    import shutil

    return shutil.which(name)


def main() -> None:
    report = {
        "host": {
            "platform": __import__("platform").platform(),
            "machine": __import__("platform").machine(),
        },
        "inventory": inventory(),
        "kv_cache": bench_kv_estimates(),
        "speculative": bench_speculative_argv(),
        "flash_attn": bench_flash_attn_argv(),
        "moe": bench_moe_offload(),
        "cloud_verify_mock": bench_cloud_verify_mock(),
        "builtin_serve_mock": bench_builtin_serve_mock(),
        "real_model_tok_s": {
            "speculative_on_vs_off": None,
            "kv_fp16_vs_q8_vs_k8v4": None,
            "flash_attn_on_vs_off": None,
            "moe_offload": None,
            "cloud_verify_real_api": None,
            "reason": "No GGUF/ONNX weights, no llama-server, no torch/CUDA, no API keys on this host.",
        },
    }
    # recommended defaults snapshot
    rec = recommended_config(DeviceTarget.NVIDIA_GPU, 12.0, vllm_available=False)
    report["recommended_nvidia_12gb"] = {
        "engine": rec.engine,
        "kv_cache_dtype": rec.kv_cache_dtype,
        "flash_attention": rec.flash_attention,
        "extra_options": dict(rec.extra_options or {}),
    }
    rec_roomy = recommended_config(DeviceTarget.NVIDIA_GPU, 24.0, vllm_available=False)
    report["recommended_nvidia_24gb"] = {
        "engine": rec_roomy.engine,
        "kv_cache_dtype": rec_roomy.kv_cache_dtype,
        "flash_attention": rec_roomy.flash_attention,
        "extra_options": dict(rec_roomy.extra_options or {}),
    }
    out = Path(__file__).resolve().parent / "bench_inference_upgrades_results.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"\nWrote {out}", flush=True)


if __name__ == "__main__":
    main()
