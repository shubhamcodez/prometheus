from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Callable

from py_worker.ml_core.core.artifacts import atomic_write_json
from py_worker.ml_core.inference.planner import (
    apply_moe_hints,
    detect_inference_hardware,
    estimate_kv_cache_bytes,
)
from py_worker.ml_core.inference.specs import (
    InferenceEngine,
    InferenceOptimizationConfig,
    KVCacheDType,
    SourceFormat,
    SpeculativeMode,
    get_engine_spec,
)
from py_worker.ml_core.quantization.specs import DeviceTarget


def detect_source_format(model_path: str) -> SourceFormat:
    path = Path(model_path)
    if path.is_file():
        suffix = path.suffix.lower()
        if suffix == ".gguf":
            return SourceFormat.GGUF
        if suffix == ".onnx":
            return SourceFormat.ONNX
        if suffix == ".xml":
            return SourceFormat.OPENVINO_IR
        return SourceFormat.HF

    manifest = path / "quantization_manifest.json"
    if manifest.exists():
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            backend = str(payload.get("quantization", {}).get("backend", ""))
        except (OSError, json.JSONDecodeError, TypeError):
            backend = ""
        mapping = {
            "gguf": SourceFormat.GGUF,
            "openvino": SourceFormat.OPENVINO_IR,
            "onnx": SourceFormat.ONNX,
            "awq": SourceFormat.AWQ,
        }
        if backend in mapping:
            return mapping[backend]

    if any(path.glob("*.gguf")):
        return SourceFormat.GGUF
    if (path / "openvino_model.xml").exists() or any(path.glob("*.xml")):
        return SourceFormat.OPENVINO_IR
    if any(path.glob("*.onnx")):
        return SourceFormat.ONNX
    if (path / "quant_config.json").exists() or (path / "quantization_config.json").exists():
        return SourceFormat.AWQ
    return SourceFormat.HF


def _read_architecture(model_path: str) -> dict[str, Any] | None:
    path = Path(model_path)
    candidates = [path / "config.json"] if path.is_dir() else [path.with_name("config.json")]
    for candidate in candidates:
        if not candidate.exists():
            continue
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None
    return None


def _resolve_tool(name: str, toolchain_path: str = "", required: bool = False) -> str:
    names = [name]
    if not name.endswith(".exe"):
        names.append(f"{name}.exe")
    root = Path(toolchain_path).expanduser().resolve() if toolchain_path else None
    if root:
        for candidate in names:
            located = root / candidate
            if located.exists():
                return str(located)
    for candidate in names:
        found = shutil.which(candidate)
        if found:
            return found
    if required:
        raise RuntimeError(f"Required executable {name!r} was not found in toolchain_path or PATH")
    return name


def _model_file(model_path: str, pattern: str) -> str:
    path = Path(model_path)
    if path.is_file():
        return str(path.resolve())
    matches = sorted(path.glob(pattern))
    if matches:
        return str(matches[0].resolve())
    return str(path.resolve())


def append_llamacpp_runtime_flags(
    command: list[str],
    config: InferenceOptimizationConfig,
    *,
    architecture: dict[str, Any] | None = None,
    include_batch: bool = True,
) -> list[str]:
    """Append llama-server runtime flags shared by optimized and fallback launch paths.

    Keeps FA / KV / MoE / prefix-cache / speculative argv in lockstep so the
    discover-llama-server fallback cannot silently drop optimizations.
    """
    target = DeviceTarget(config.target)
    extras = config.extra_options or {}
    if include_batch:
        command.extend(
            [
                "-c",
                str(config.max_context),
                "-b",
                str(max(config.max_batch_size, 1) * 64),
                "--parallel",
                str(config.max_batch_size),
            ]
        )
    gpu_layers = extras.get("gpu_layers")
    if target != DeviceTarget.CPU:
        command.extend(["-ngl", str(int(gpu_layers) if gpu_layers is not None else 99)])
    if extras.get("gpu_backend"):
        command.extend(["--device", str(extras["gpu_backend"])])
    n_cpu_moe = extras.get("n_cpu_moe")
    if n_cpu_moe is not None and int(n_cpu_moe) > 0:
        command.extend(["--n-cpu-moe", str(int(n_cpu_moe))])
    elif extras.get("cpu_moe"):
        command.append("--cpu-moe")
    # Quantized V cache needs flash-attn; force on for k8v4 / q4_0 KV.
    needs_fa = config.kv_cache_dtype in {
        KVCacheDType.K8V4.value,
        KVCacheDType.Q4_0.value,
    }
    fa_mode = str(extras.get("flash_attn_mode") or "")
    if needs_fa:
        command.extend(["--flash-attn", "on"])
    elif fa_mode in {"on", "off", "auto"}:
        command.extend(["--flash-attn", fa_mode])
    elif config.flash_attention:
        # Vulkan/unknown drivers: prefer auto; CUDA/Metal keep on.
        backend = str(extras.get("gpu_backend") or "")
        if backend == "vulkan":
            command.extend(["--flash-attn", "auto"])
        else:
            command.extend(["--flash-attn", "on"])
    command.extend(_llamacpp_kv_cache_flags(config.kv_cache_dtype))
    if config.prefix_caching:
        command.append("--prompt-cache-all")
        cache_file = extras.get("prompt_cache_path")
        if cache_file:
            command.extend(["--prompt-cache", str(cache_file)])
    command.extend(_llamacpp_speculative_flags(config, architecture))
    return command


def build_serve_command(
    model_path: str, output_dir: str, config: InferenceOptimizationConfig
) -> list[str]:
    """Build a serve argv array (never a shell string) for a validated engine plan."""
    config.require_valid()
    engine = InferenceEngine(config.engine)
    spec = get_engine_spec(engine)
    if not spec.has_serve_cli:
        return []
    model = str(Path(model_path).resolve())

    if engine == InferenceEngine.LLAMACPP:
        server = _resolve_tool("llama-server", config.toolchain_path)
        command = [server, "-m", _model_file(model, "*.gguf")]
        append_llamacpp_runtime_flags(
            command, config, architecture=_read_architecture(model_path)
        )
        command.extend(["--host", "127.0.0.1", "--port", str(config.serve_port)])
        return command

    if engine == InferenceEngine.VLLM:
        command = [
            _resolve_tool("vllm", config.toolchain_path),
            "serve",
            model,
            "--host",
            "127.0.0.1",
            "--port",
            str(config.serve_port),
            "--max-model-len",
            str(config.max_context),
            "--max-num-seqs",
            str(config.max_batch_size),
            "--tensor-parallel-size",
            str(config.tensor_parallel),
            "--gpu-memory-utilization",
            str(config.gpu_memory_utilization),
        ]
        if config.kv_cache_dtype != "auto":
            command.extend(["--kv-cache-dtype", config.kv_cache_dtype])
        if config.prefix_caching:
            command.append("--enable-prefix-caching")
        if not config.cuda_graphs:
            command.append("--enforce-eager")
        if _speculative_active(config) and config.speculative_mode != SpeculativeMode.CLOUD_VERIFY.value:
            tokens = config.speculative_tokens or 3
            command.extend(["--num-speculative-tokens", str(tokens)])
        return command

    if engine == InferenceEngine.TENSORRT_LLM:
        return [
            _resolve_tool("trtllm-serve", config.toolchain_path),
            str(Path(output_dir).resolve() / "engine"),
            "--host",
            "127.0.0.1",
            "--port",
            str(config.serve_port),
            "--max_batch_size",
            str(config.max_batch_size),
        ]

    if engine == InferenceEngine.TGI:
        command = [
            _resolve_tool("text-generation-launcher", config.toolchain_path),
            "--model-id",
            model,
            "--hostname",
            "127.0.0.1",
            "--port",
            str(config.serve_port),
            "--max-total-tokens",
            str(config.max_context),
            "--max-concurrent-requests",
            str(config.max_batch_size),
        ]
        if config.tensor_parallel > 1:
            command.extend(["--num-shard", str(config.tensor_parallel)])
        if config.prefix_caching:
            command.append("--enable-prefix-caching")
        if _speculative_active(config) and config.speculative_mode != SpeculativeMode.CLOUD_VERIFY.value:
            tokens = config.speculative_tokens or 3
            command.extend(["--speculate", str(tokens)])
        return command

    raise AssertionError(engine)


def _speculative_active(config: InferenceOptimizationConfig) -> bool:
    if not config.speculative_enabled:
        return False
    return config.speculative_mode != SpeculativeMode.OFF.value


def _llamacpp_kv_cache_flags(kv_cache_dtype: str) -> list[str]:
    if kv_cache_dtype in {"auto", "fp16", ""}:
        return []
    if kv_cache_dtype == KVCacheDType.K8V4.value:
        return ["--cache-type-k", "q8_0", "--cache-type-v", "q4_0"]
    return ["--cache-type-k", kv_cache_dtype, "--cache-type-v", kv_cache_dtype]


def resolve_speculative_mode(
    config: InferenceOptimizationConfig,
    architecture: dict[str, Any] | None = None,
) -> SpeculativeMode:
    """Resolve auto speculative mode from draft path / MTP heads / n-gram fallback."""
    if not _speculative_active(config):
        return SpeculativeMode.OFF
    mode = SpeculativeMode(config.speculative_mode)
    if mode != SpeculativeMode.AUTO:
        return mode
    if config.speculative_draft_model:
        return SpeculativeMode.DRAFT_MODEL
    if architecture:
        for key in ("num_nextn_predict_layers", "mtp_num_layers", "num_draft_layers"):
            value = architecture.get(key)
            if isinstance(value, int) and value > 0:
                return SpeculativeMode.MTP
        model_type = str(architecture.get("model_type") or "").lower()
        if "mtp" in model_type:
            return SpeculativeMode.MTP
        # MoE benefits from longer ngram-mod drafts (llama.cpp speculative docs).
        from py_worker.ml_core.inference.planner import is_moe_architecture

        if is_moe_architecture(architecture):
            return SpeculativeMode.NGRAM_MOD
    return SpeculativeMode.NGRAM


def _llamacpp_speculative_flags(
    config: InferenceOptimizationConfig,
    architecture: dict[str, Any] | None = None,
) -> list[str]:
    """Map Inferna speculative settings to llama-server --spec-type argv."""
    mode = resolve_speculative_mode(config, architecture)
    if mode in {SpeculativeMode.OFF, SpeculativeMode.CLOUD_VERIFY}:
        # Cloud draft-then-verify is handled by the built-in proxy, not llama-server flags.
        return []
    flags: list[str] = []
    extras = config.extra_options or {}
    if mode == SpeculativeMode.NGRAM:
        flags.extend(["--spec-type", "ngram-simple"])
        tokens = config.speculative_tokens or 3
        flags.extend(["--spec-draft-n-max", str(tokens)])
        size_n = extras.get("spec_ngram_size_n")
        if size_n is not None:
            flags.extend(["--spec-ngram-simple-size-n", str(int(size_n))])
    elif mode == SpeculativeMode.NGRAM_MOD:
        # ngram-mod (llama.cpp PR #19164): longer drafts, better on MoE.
        flags.extend(["--spec-type", "ngram-mod"])
        n_max = config.speculative_tokens or int(extras.get("spec_ngram_mod_n_max") or 64)
        n_min = int(extras.get("spec_ngram_mod_n_min") or max(8, n_max // 2))
        n_match = int(extras.get("spec_ngram_mod_n_match") or 24)
        flags.extend(
            [
                "--spec-ngram-mod-n-min",
                str(n_min),
                "--spec-ngram-mod-n-max",
                str(n_max),
                "--spec-ngram-mod-n-match",
                str(n_match),
            ]
        )
    elif mode == SpeculativeMode.MTP:
        flags.extend(["--spec-type", "draft-mtp"])
        tokens = config.speculative_tokens or 3
        flags.extend(["--spec-draft-n-max", str(tokens)])
    elif mode == SpeculativeMode.DRAFT_MODEL:
        flags.extend(["--spec-type", "draft-simple"])
        if config.speculative_draft_model:
            flags.extend(["--spec-draft-model", config.speculative_draft_model])
        tokens = config.speculative_tokens or 3
        flags.extend(["--spec-draft-n-max", str(tokens)])
        # Optional draft-side MoE CPU offload (llama-server --spec-draft-n-cpu-moe).
        draft_n_cpu_moe = extras.get("spec_draft_n_cpu_moe")
        if draft_n_cpu_moe is not None and int(draft_n_cpu_moe) > 0:
            flags.extend(["--spec-draft-n-cpu-moe", str(int(draft_n_cpu_moe))])
        elif extras.get("spec_draft_cpu_moe"):
            flags.append("--spec-draft-cpu-moe")
    return flags


def build_compile_commands(
    model_path: str, output_dir: str, config: InferenceOptimizationConfig
) -> list[list[str]]:
    """Build compile argv arrays. Empty when compilation is in-process or not required."""
    config.require_valid()
    engine = InferenceEngine(config.engine)
    model = str(Path(model_path).resolve())
    output = Path(output_dir).resolve()

    if engine == InferenceEngine.TENSORRT_LLM:
        builder = _resolve_tool("trtllm-build", config.toolchain_path, required=config.compile)
        command = [
            builder,
            "--checkpoint_dir",
            model,
            "--output_dir",
            str(output / "engine"),
            "--max_batch_size",
            str(config.max_batch_size),
            "--max_seq_len",
            str(config.max_context),
        ]
        if config.flash_attention:
            command.extend(["--gpt_attention_plugin", "auto"])
        if config.kv_cache_dtype == "int8":
            command.extend(["--paged_kv_cache", "enable"])
        if config.kv_cache_dtype == "fp8":
            command.extend(["--use_fp8_context_fmha", "enable"])
        return [command]
    return []


def runtime_options(
    model_path: str, output_dir: str, config: InferenceOptimizationConfig
) -> dict[str, Any]:
    engine = InferenceEngine(config.engine)
    target = DeviceTarget(config.target)
    output = str(Path(output_dir).resolve())
    if engine == InferenceEngine.OPENVINO:
        device = {
            DeviceTarget.CPU: "CPU",
            DeviceTarget.INTEL_GPU: "GPU",
            DeviceTarget.INTEL_NPU: "NPU",
        }[target]
        return {
            "device": device,
            "CACHE_DIR": str(Path(output) / "ov_cache"),
            "PERFORMANCE_HINT": "THROUGHPUT" if config.max_batch_size > 1 else "LATENCY",
            "INFERENCE_NUM_THREADS": 0,
            "KV_CACHE_PRECISION": config.kv_cache_dtype,
        }
    if engine == InferenceEngine.ONNXRUNTIME:
        extras = config.extra_options or {}
        provider = {
            DeviceTarget.CPU: "CPUExecutionProvider",
            DeviceTarget.NVIDIA_GPU: "CUDAExecutionProvider",
            DeviceTarget.AMD_GPU: extras.get("execution_provider", "DmlExecutionProvider"),
            DeviceTarget.QUALCOMM_NPU: "QNNExecutionProvider",
        }.get(target, extras.get("execution_provider", "CPUExecutionProvider"))
        provider = str(extras.get("execution_provider") or provider)
        options = {
            "execution_provider": provider,
            "graph_optimization_level": "ORT_ENABLE_ALL",
            "enable_mem_pattern": True,
            "enable_cpu_mem_arena": provider == "CPUExecutionProvider",
            "session_cache": str(Path(output) / "ort_cache"),
        }
        if provider == "QNNExecutionProvider":
            options.update(
                {
                    "backend_path": extras.get("backend_path", "QnnHtp.dll"),
                    "qnn_backend": extras.get("qnn_backend", "htp"),
                    "htp_performance_mode": extras.get("htp_performance_mode", "burst"),
                    "htp_graph_finalization_optimization_mode": extras.get(
                        "htp_graph_finalization_optimization_mode", "3"
                    ),
                }
            )
        return options
    return {
        "engine": engine.value,
        "target": target.value,
        "max_context": config.max_context,
        "max_batch_size": config.max_batch_size,
    }


def _compile_openvino(
    model_path: str,
    output: Path,
    config: InferenceOptimizationConfig,
    log: Callable[[str], None] | None,
) -> None:
    try:
        import openvino as ov
    except ImportError as exc:
        raise RuntimeError("OpenVINO compilation requires the optional 'openvino' package") from exc
    options = runtime_options(model_path, str(output), config)
    cache_dir = Path(options["CACHE_DIR"])
    cache_dir.mkdir(parents=True, exist_ok=True)
    xml = Path(_model_file(model_path, "*.xml"))
    if log:
        log(f"Compiling OpenVINO model for {options['device']}...")
    core = ov.Core()
    core.set_property({"CACHE_DIR": str(cache_dir)})
    model = core.read_model(str(xml))
    compiled = core.compile_model(model, options["device"])
    atomic_write_json(
        output / "compiled_engine.json",
        {
            "schema_version": 1,
            "runtime": "openvino",
            "device": options["device"],
            "inputs": [item.get_any_name() for item in compiled.inputs],
            "cache_dir": str(cache_dir),
        },
    )


def _compile_onnxruntime(
    model_path: str,
    output: Path,
    config: InferenceOptimizationConfig,
    log: Callable[[str], None] | None,
) -> None:
    try:
        import onnxruntime
    except ImportError as exc:
        raise RuntimeError("ONNX Runtime optimization requires the optional 'onnxruntime' package") from exc
    options = runtime_options(model_path, str(output), config)
    session_options = onnxruntime.SessionOptions()
    session_options.graph_optimization_level = onnxruntime.GraphOptimizationLevel.ORT_ENABLE_ALL
    session_options.enable_mem_pattern = True
    optimized = output / "optimized.onnx"
    session_options.optimized_model_filepath = str(optimized)
    provider = str(options["execution_provider"])
    if provider == "QNNExecutionProvider":
        # QNN is a plugin EP: bind it to the enumerated NPU device (shared helper).
        from py_worker.ml_core.inference.qnn_npu import open_qnn_session, session_uses_qnn

        if log:
            log("Binding the ONNX model to the Qualcomm NPU through a QNN session...")
        session = open_qnn_session(_model_file(model_path, "*.onnx"))
        providers = list(session.get_providers())
        if not session_uses_qnn(session):
            raise RuntimeError(f"QNN session did not bind the NPU (providers: {providers})")
        atomic_write_json(
            output / "compiled_engine.json",
            {
                "schema_version": 1,
                "runtime": "onnxruntime",
                "execution_provider": provider,
                "providers": providers,
            },
        )
        return
    available = list(onnxruntime.get_available_providers())
    if provider not in available:
        raise RuntimeError(
            f"{provider} is not in this ONNX Runtime build "
            f"(available: {', '.join(available) or 'none'})"
        )
    provider_options = _onnx_provider_options(options)
    if log:
        log(f"Applying ONNX Runtime graph optimizations on {provider}...")
    onnxruntime.InferenceSession(
        _model_file(model_path, "*.onnx"),
        sess_options=session_options,
        providers=[(provider, provider_options)] if provider_options else [provider],
    )
    atomic_write_json(
        output / "compiled_engine.json",
        {
            "schema_version": 1,
            "runtime": "onnxruntime",
            "execution_provider": options["execution_provider"],
            "optimized_model": str(optimized),
        },
    )


def _onnx_provider_options(options: dict[str, Any]) -> dict[str, str]:
    if options.get("execution_provider") != "QNNExecutionProvider":
        return {}
    return {
        "backend_path": str(options.get("backend_path", "QnnHtp.dll")),
        "htp_performance_mode": str(options.get("htp_performance_mode", "burst")),
        "htp_graph_finalization_optimization_mode": str(
            options.get("htp_graph_finalization_optimization_mode", "3")
        ),
    }


def probe_device_bind(config: InferenceOptimizationConfig) -> dict[str, Any]:
    """Record whether the selected accelerator is present and bindable."""
    target = DeviceTarget(config.target)
    extras = config.extra_options or {}
    capabilities = {item.target: item for item in detect_inference_hardware()}
    capability = capabilities.get(target)
    available = bool(capability and capability.available)
    detail = capability.detail if capability else f"{target.value} not detected"
    providers: list[str] = []
    try:
        import onnxruntime

        providers = list(onnxruntime.get_available_providers())
    except Exception:
        providers = []
    required_provider = extras.get("execution_provider")
    if required_provider == "QNNExecutionProvider" and available:
        # Plugin EP: it appears in get_available_providers() only after registration.
        from py_worker.ml_core.inference.qnn_npu import qnn_npu_enumerated

        if qnn_npu_enumerated() and required_provider not in providers:
            providers.append(required_provider)
    provider_ready = required_provider is None or required_provider in providers
    bound = available and (
        InferenceEngine(config.engine) != InferenceEngine.ONNXRUNTIME or provider_ready
    )
    error = ""
    if not available:
        error = f"{target.value.replace('_', ' ')} is not present on this machine ({detail})"
    elif required_provider and not provider_ready:
        error = (
            f"{target.value.replace('_', ' ')} is present ({detail}) but {required_provider} "
            f"is not in this ONNX Runtime build. Available providers: "
            f"{', '.join(providers) or 'none'}."
        )
    return {
        "target": target.value,
        "available": available,
        "bound": bound,
        "detail": detail,
        "execution_provider": required_provider,
        "available_providers": providers,
        "error": error,
    }


def optimize_inference_engine(
    model_path: str,
    output_dir: str,
    config: InferenceOptimizationConfig,
    log: Callable[[str], None] | None = None,
) -> str:
    config.require_valid()
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    source = (
        SourceFormat(config.source_format)
        if config.source_format != SourceFormat.AUTO.value
        else detect_source_format(model_path)
    )
    spec = get_engine_spec(config.engine)
    if source not in spec.source_formats:
        raise ValueError(
            f"{spec.name} does not consume {source.value} artifacts; "
            f"use {', '.join(item.value for item in spec.source_formats)}"
        )
    if spec.engine == InferenceEngine.LLAMACPP and source == SourceFormat.HF:
        raise ValueError(
            "llama.cpp serving requires a GGUF artifact; run a GGUF quantization stage first"
        )
    if spec.engine == InferenceEngine.OPENVINO and source == SourceFormat.HF:
        raise ValueError(
            "OpenVINO serving requires an OpenVINO IR artifact; run an OpenVINO quantization stage first"
        )

    serve = build_serve_command(model_path, str(output), config)
    compile_commands = build_compile_commands(model_path, str(output), config)
    architecture = _read_architecture(model_path)
    inventory = None
    try:
        from py_worker.ml_core.inference.planner import detect_accelerator_inventory

        inventory = detect_accelerator_inventory()
    except Exception:
        inventory = None
    memory_gb = inventory.memory_gb if inventory else None
    apply_moe_hints(config, architecture, memory_gb)
    kv_bytes = estimate_kv_cache_bytes(architecture, config)
    compiled = False

    if config.compile:
        engine = InferenceEngine(config.engine)
        if engine == InferenceEngine.OPENVINO:
            _compile_openvino(model_path, output, config, log)
            compiled = True
        elif engine == InferenceEngine.ONNXRUNTIME:
            _compile_onnxruntime(model_path, output, config, log)
            compiled = True
        elif compile_commands:
            import subprocess

            for command in compile_commands:
                if log:
                    log(f"Running inference compile step: {Path(command[0]).name}")
                subprocess.run(command, check=True, text=True)
            compiled = True

    plan = {
        "schema_version": 1,
        "source_model": str(Path(model_path).resolve()),
        "source_format": source.value,
        "output_dir": str(output.resolve()),
        "engine": spec.engine.value,
        "engine_name": spec.name,
        "target": config.target,
        "optimization": config.to_dict(),
        "runtime_options": runtime_options(model_path, str(output), config),
        "serve_command": [Path(serve[0]).name, *serve[1:]] if serve else [],
        "serve_url": f"http://127.0.0.1:{config.serve_port}",
        "serve_port": config.serve_port,
        "compile_commands": [
            [Path(command[0]).name, *command[1:]] for command in compile_commands
        ],
        "compiled": compiled,
        "device_bind": {},
        "recommended": {
            "kv_cache_bytes_estimate": kv_bytes,
            "notes": [
                spec.description,
                *(
                    [f"Estimated KV-cache working set: {kv_bytes / (1024 ** 3):.2f} GiB"]
                    if kv_bytes
                    else []
                ),
            ],
        },
    }
    bind = probe_device_bind(config)
    plan["device_bind"] = bind
    if bind["detail"]:
        plan["recommended"]["notes"].append(f"Device: {bind['detail']}")
    destination = output / "inference_plan.json"
    atomic_write_json(destination, plan)
    if log:
        log(f"Inference engine plan saved to {destination}")
        if bind["error"]:
            log(bind["error"])
    extras = config.extra_options or {}
    if extras.get("run_on_device") and not bind["bound"]:
        raise RuntimeError(bind["error"] or f"Could not bind {config.target}")
    return str(output.resolve())
