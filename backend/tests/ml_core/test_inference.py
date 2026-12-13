from __future__ import annotations

import json
from pathlib import Path

import pytest

from py_worker.ml_core.core.job import ProjectConfig
from py_worker.ml_core.inference.devices import (
    apply_device_recipe,
    detect_htp_ready,
    DeviceMemory,
    device_memory_snapshot,
    preferred_npu_target,
    recipe_for_target,
    select_best_runtime,
)
from py_worker.ml_core.inference.planner import (
    AcceleratorInventory,
    apply_moe_hints,
    backend_engine_compatibility_error,
    compatible_engines,
    estimate_kv_cache_bytes,
    is_moe_architecture,
    moe_offload_recipe,
    recommended_config,
    runtime_features,
)
from py_worker.ml_core.inference.runner import (
    build_compile_commands,
    build_serve_command,
    detect_source_format,
    optimize_inference_engine,
    resolve_speculative_mode,
    runtime_options,
)
from py_worker.ml_core.inference.specs import (
    InferenceEngine,
    InferenceOptimizationConfig,
    SpeculativeMode,
)
from py_worker.ml_core.quantization.planner import HardwareCapability
from py_worker.ml_core.quantization.specs import DeviceTarget


def test_device_memory_snapshot_marks_present_devices(monkeypatch):
    class _Memory:
        available = 8 * (1024**3)
        total = 16 * (1024**3)

    class _Virtual:
        @staticmethod
        def virtual_memory():
            return _Memory()

    monkeypatch.setitem(__import__("sys").modules, "psutil", _Virtual())
    monkeypatch.setattr(
        "py_worker.ml_core.inference.devices._nvidia_memory_gb",
        lambda: (10.6, 24.0),
    )
    snapshot = device_memory_snapshot(
        [
            HardwareCapability(DeviceTarget.CPU, True, "Oryon"),
            HardwareCapability(DeviceTarget.NVIDIA_GPU, True, "RTX"),
            HardwareCapability(DeviceTarget.AMD_GPU, False, "missing"),
            HardwareCapability(DeviceTarget.QUALCOMM_NPU, True, "Hexagon"),
        ]
    )
    assert snapshot["cpu"] == DeviceMemory(True, 8.0, 16.0)
    assert snapshot["nvidia_gpu"] == DeviceMemory(True, 10.6, 24.0)
    assert snapshot["amd_gpu"] == DeviceMemory(False)
    assert snapshot["qualcomm_npu"].available
    assert snapshot["intel_npu"] == DeviceMemory(False)


def test_engine_target_matrix_rejects_false_portability_claims():
    config = InferenceOptimizationConfig(engine="vllm", target="apple_gpu")
    assert "does not support" in "; ".join(config.validate())
    assert InferenceEngine.VLLM not in compatible_engines(DeviceTarget.APPLE_GPU)
    assert InferenceEngine.LLAMACPP in compatible_engines(DeviceTarget.APPLE_GPU)


def test_quantization_backend_must_match_inference_engine():
    assert backend_engine_compatibility_error("gguf", "llamacpp") is None
    assert backend_engine_compatibility_error("awq", "vllm") is None
    assert "does not consume gguf" in (backend_engine_compatibility_error("gguf", "vllm") or "")


def test_qualcomm_npu_requires_the_qnn_provider_recipe():
    generic = InferenceOptimizationConfig(engine="onnxruntime", target="qualcomm_npu")
    assert any("QNN" in error for error in generic.validate())
    vllm = InferenceOptimizationConfig(engine="vllm", target="qualcomm_npu")
    assert any("QNN" in error or "does not support" in error for error in vllm.validate())
    config = recommended_config(DeviceTarget.QUALCOMM_NPU)
    assert config.engine == "onnxruntime"
    assert config.extra_options["execution_provider"] == "QNNExecutionProvider"
    assert not config.validate()


def test_recommendations_choose_runtime_specific_engines():
    assert recommended_config(DeviceTarget.INTEL_NPU).engine == "openvino"
    assert recommended_config(DeviceTarget.NVIDIA_GPU, vllm_available=True).engine == "vllm"
    assert recommended_config(DeviceTarget.NVIDIA_GPU, vllm_available=False).engine == "llamacpp"
    assert recommended_config(DeviceTarget.AMD_GPU).engine == "llamacpp"
    assert recommended_config(DeviceTarget.CPU).engine == "llamacpp"
    tight = recommended_config(DeviceTarget.NVIDIA_GPU, memory_gb=10, vllm_available=True)
    assert tight.kv_cache_dtype == "fp8"
    assert tight.max_context == 4096


def test_adaptive_runtime_skips_hexagon_without_an_htp_package():
    caps = [
        HardwareCapability(DeviceTarget.CPU, True, "Oryon"),
        HardwareCapability(DeviceTarget.QUALCOMM_NPU, True, "Hexagon NPU"),
        HardwareCapability(DeviceTarget.NVIDIA_GPU, False, "missing"),
    ]
    choice = select_best_runtime(caps, htp_ready=False)
    assert choice.recipe.target == DeviceTarget.CPU
    assert choice.recipe.inference.engine == "llamacpp"
    assert any("QNN/HTP" in item for item in choice.skipped)


def test_adaptive_runtime_uses_qnn_when_the_package_is_htp_ready():
    caps = [
        HardwareCapability(DeviceTarget.CPU, True, "Oryon"),
        HardwareCapability(DeviceTarget.QUALCOMM_NPU, True, "Hexagon NPU"),
    ]
    choice = select_best_runtime(caps, htp_ready=True)
    assert choice.recipe.target == DeviceTarget.QUALCOMM_NPU
    assert choice.recipe.inference.engine == "onnxruntime"


def test_adaptive_runtime_prefers_nvidia_when_present():
    caps = [
        HardwareCapability(DeviceTarget.CPU, True, "cpu"),
        HardwareCapability(DeviceTarget.NVIDIA_GPU, True, "RTX"),
        HardwareCapability(DeviceTarget.QUALCOMM_NPU, True, "Hexagon"),
    ]
    choice = select_best_runtime(caps, htp_ready=True, vllm_available=True)
    assert choice.recipe.target == DeviceTarget.NVIDIA_GPU
    assert choice.recipe.inference.engine == "vllm"


def test_detect_htp_ready_requires_a_qnn_context_binary(tmp_path):
    assert detect_htp_ready(str(tmp_path)) is False
    (tmp_path / "genai_config.json").write_text('{"model":{}}', encoding="utf-8")
    assert detect_htp_ready(str(tmp_path)) is False
    (tmp_path / "decoder.bin").write_bytes(b"qnn")
    (tmp_path / "genai_config.json").write_text(
        '{"model":{"decoder":{"session_options":{"provider_options":[{"qnn":{}}]}}}}',
        encoding="utf-8",
    )
    assert detect_htp_ready(str(tmp_path)) is True


def test_device_recipe_applies_npu_and_gpu_targets():
    project = ProjectConfig()
    npu = apply_device_recipe(project, DeviceTarget.QUALCOMM_NPU, run_on_device=True)
    assert npu.inference.engine == "onnxruntime"
    assert npu.quantization.backend == "onnx"
    assert project.inference.extra_options["run_on_device"] is True
    nvidia = recipe_for_target(DeviceTarget.NVIDIA_GPU)
    assert nvidia.inference.target == "nvidia_gpu"
    amd = recipe_for_target(DeviceTarget.AMD_GPU)
    assert amd.inference.extra_options["gpu_backend"] == "vulkan"


def test_preferred_npu_follows_detected_hardware():
    caps = [
        HardwareCapability(DeviceTarget.QUALCOMM_NPU, True, "Hexagon NPU"),
        HardwareCapability(DeviceTarget.INTEL_NPU, False, "missing"),
    ]
    assert preferred_npu_target(caps) == DeviceTarget.QUALCOMM_NPU
    caps = [
        HardwareCapability(DeviceTarget.QUALCOMM_NPU, False, "missing"),
        HardwareCapability(DeviceTarget.INTEL_NPU, True, "OpenVINO NPU"),
    ]
    assert preferred_npu_target(caps) == DeviceTarget.INTEL_NPU


def test_runtime_options_use_qnn_for_qualcomm_npu(tmp_path):
    config = recommended_config(DeviceTarget.QUALCOMM_NPU)
    options = runtime_options("model.onnx", str(tmp_path), config)
    assert options["execution_provider"] == "QNNExecutionProvider"
    assert options["backend_path"] == "QnnHtp.dll"


def test_llamacpp_gpu_serve_offloads_layers(monkeypatch, tmp_path):
    model = tmp_path / "model-q4.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: name
    )
    config = recommended_config(DeviceTarget.NVIDIA_GPU, vllm_available=False)
    command = build_serve_command(str(model), str(tmp_path / "out"), config)
    assert "-ngl" in command
    assert command[command.index("-ngl") + 1] == "99"
    assert "--device" in command
    assert command[command.index("--device") + 1] == "cuda"


def test_compile_is_reserved_for_ahead_of_time_engines():
    config = InferenceOptimizationConfig(engine="vllm", target="nvidia_gpu", compile=True)
    assert any("ahead-of-time" in error for error in config.validate())
    ok = InferenceOptimizationConfig(engine="tensorrt_llm", target="nvidia_gpu", compile=True)
    assert not ok.validate()


def test_vllm_serve_command_is_an_argv_array(monkeypatch):
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: f"/bin/{name}"
    )
    config = InferenceOptimizationConfig(
        engine="vllm",
        target="nvidia_gpu",
        max_context=8192,
        max_batch_size=16,
        kv_cache_dtype="fp8",
        prefix_caching=True,
        cuda_graphs=False,
    )
    command = build_serve_command("model", "out", config)
    assert command[:2] == ["/bin/vllm", "serve"]
    assert command[2].endswith("model")
    assert "--max-model-len" in command
    assert "--enable-prefix-caching" in command
    assert "--enforce-eager" in command
    assert "--kv-cache-dtype" in command
    assert all(isinstance(part, str) for part in command)


def test_llamacpp_prompt_cache_path_extra(monkeypatch, tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    cache = tmp_path / "session.cache"
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool",
        lambda name, toolchain_path="", required=False: name,
    )
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        prefix_caching=True,
        flash_attention=False,
        extra_options={"prompt_cache_path": str(cache)},
    )
    command = build_serve_command(str(model), str(tmp_path / "out"), config)
    assert "--prompt-cache-all" in command
    assert command[command.index("--prompt-cache") + 1] == str(cache)


def test_llamacpp_serve_command_uses_gguf_and_cache_flags(monkeypatch, tmp_path):
    model = tmp_path / "model-q4.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: name
    )
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        kv_cache_dtype="q8_0",
        flash_attention=False,
        prefix_caching=True,
    )
    command = build_serve_command(str(model), str(tmp_path / "out"), config)
    assert command[0] == "llama-server"
    assert command[1:3] == ["-m", str(model.resolve())]
    assert "--cache-type-k" in command
    assert "--prompt-cache-all" in command
    assert "-ngl" not in command


def test_tensorrt_compile_command_is_an_argv_array(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: f"/opt/{name}"
    )
    config = InferenceOptimizationConfig(
        engine="tensorrt_llm",
        target="nvidia_gpu",
        compile=True,
        max_context=4096,
        max_batch_size=8,
    )
    commands = build_compile_commands("weights", str(tmp_path), config)
    assert commands[0][:2] == ["/opt/trtllm-build", "--checkpoint_dir"]
    assert commands[0][2].endswith("weights")
    assert "--max_seq_len" in commands[0]
    assert commands[0][commands[0].index("--output_dir") + 1] == str((tmp_path / "engine").resolve())


def test_detect_source_format_prefers_quantization_manifest(tmp_path):
    artifact = tmp_path / "quantized"
    artifact.mkdir()
    (artifact / "quantization_manifest.json").write_text(
        json.dumps({"quantization": {"backend": "gguf"}}),
        encoding="utf-8",
    )
    (artifact / "model-q4.gguf").write_bytes(b"gguf")
    assert detect_source_format(str(artifact)).value == "gguf"


def test_optimize_writes_plan_without_compiling(tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "num_hidden_layers": 2,
                "num_attention_heads": 4,
                "num_key_value_heads": 2,
                "hidden_size": 64,
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "engine"
    config = InferenceOptimizationConfig(engine="llamacpp", target="cpu", compile=False)
    result = optimize_inference_engine(str(model), str(output), config)
    plan = json.loads((output / "inference_plan.json").read_text(encoding="utf-8"))
    assert result == str(output.resolve())
    assert plan["engine"] == "llamacpp"
    assert plan["compiled"] is False
    assert plan["serve_command"][0] == "llama-server"
    assert plan["source_format"] == "gguf"
    assert "device_bind" in plan


def test_run_on_device_fails_when_accelerator_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner.detect_inference_hardware",
        lambda: [HardwareCapability(DeviceTarget.NVIDIA_GPU, False, "missing")],
    )
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    config = recommended_config(DeviceTarget.NVIDIA_GPU, vllm_available=False)
    config.extra_options = {**(config.extra_options or {}), "run_on_device": True}
    with pytest.raises(RuntimeError, match="not present"):
        optimize_inference_engine(str(model), str(tmp_path / "out"), config)


def test_vllm_rejects_gguf_artifacts(tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    config = InferenceOptimizationConfig(engine="vllm", target="nvidia_gpu")
    with pytest.raises(ValueError, match="does not consume gguf"):
        optimize_inference_engine(str(model), str(tmp_path / "out"), config)


def test_llamacpp_rejects_raw_huggingface_weights(tmp_path):
    model = tmp_path / "hf"
    model.mkdir()
    (model / "config.json").write_text('{"model_type":"llama"}', encoding="utf-8")
    config = InferenceOptimizationConfig(engine="llamacpp", target="cpu")
    with pytest.raises(ValueError, match="requires a GGUF artifact"):
        optimize_inference_engine(str(model), str(tmp_path / "out"), config)


def test_optimize_action_uses_the_selected_model(monkeypatch, tmp_path):
    from py_worker.ml_core.core.actions import ActionKind
    from py_worker.ml_core.core.job import ProjectConfig
    from py_worker.ml_core.core.runner import ActionContext, execute_action

    seen: list[str] = []

    def fake_optimize(model_path, output_dir, config, log=None):
        seen.append(model_path)
        destination = Path(output_dir)
        destination.mkdir(parents=True, exist_ok=True)
        return str(destination)

    monkeypatch.setattr("py_worker.ml_core.inference.runner.optimize_inference_engine", fake_optimize)
    output = execute_action(
        ActionContext(
            "run",
            tmp_path,
            "/quantized",
            "",
            ProjectConfig(),
            ActionKind.OPTIMIZE,
        )
    )
    assert seen == ["/quantized"]
    assert "inference_engine" in output.artifacts


def test_runtime_features_detect_tensor_parallel_and_related_methods():
    one = AcceleratorInventory(1, "cuda", 24.0, ("RTX 4090",))
    many = AcceleratorInventory(4, "cuda", 80.0, ("A100", "A100", "A100", "A100"))

    blocked = runtime_features("vllm", "nvidia_gpu", one)
    assert blocked.tensor_parallel.supported
    assert not blocked.tensor_parallel.available
    assert blocked.tensor_parallel.value == 1
    assert "2+" in blocked.tensor_parallel.reason
    assert blocked.cuda_graphs.available
    assert blocked.gpu_memory_fraction.available
    assert not blocked.flash_attention.supported

    ready = runtime_features("vllm", "nvidia_gpu", many)
    assert ready.tensor_parallel.available
    assert ready.tensor_parallel.value == 4

    cpu = runtime_features("llamacpp", "cpu", many)
    assert not cpu.tensor_parallel.supported
    assert not cpu.cuda_graphs.supported
    assert cpu.prefix_caching.available
    assert not cpu.flash_attention.available


def test_recommended_vllm_uses_detected_gpu_count(monkeypatch):
    monkeypatch.setattr(
        "py_worker.ml_core.inference.planner.detect_accelerator_inventory",
        lambda: AcceleratorInventory(2, "cuda", 48.0, ("A6000", "A6000")),
    )
    config = recommended_config(DeviceTarget.NVIDIA_GPU, vllm_available=True)
    assert config.tensor_parallel == 2
    assert config.engine == "vllm"


def test_kv_cache_estimate_scales_with_batch_and_context():
    architecture = {
        "num_hidden_layers": 2,
        "num_attention_heads": 4,
        "num_key_value_heads": 2,
        "hidden_size": 64,
    }
    small = InferenceOptimizationConfig(max_context=256, max_batch_size=1, kv_cache_dtype="fp16")
    large = InferenceOptimizationConfig(max_context=512, max_batch_size=2, kv_cache_dtype="fp16")
    assert estimate_kv_cache_bytes(architecture, large) == 4 * estimate_kv_cache_bytes(architecture, small)


def test_speculative_toggle_requires_mode_and_round_trips():
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode=SpeculativeMode.OFF.value,
    )
    assert any("mode other than" in error for error in config.validate())
    ok = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode=SpeculativeMode.NGRAM.value,
        speculative_tokens=4,
    )
    assert not ok.validate()
    restored = InferenceOptimizationConfig.from_dict(ok.to_dict())
    assert restored.speculative_enabled is True
    assert restored.speculative_mode == "ngram"
    assert restored.speculative_tokens == 4


def test_cloud_verify_mode_requires_provider_and_model():
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode=SpeculativeMode.CLOUD_VERIFY.value,
    )
    errors = "; ".join(config.validate())
    assert "speculative_cloud_provider" in errors
    assert "speculative_cloud_model" in errors
    ready = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode=SpeculativeMode.CLOUD_VERIFY.value,
        speculative_cloud_provider="openai",
        speculative_cloud_model="gpt-4.1",
    )
    assert not ready.validate()


def test_llamacpp_speculative_ngram_flags(monkeypatch, tmp_path):
    model = tmp_path / "model-q4.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: name
    )
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode="ngram",
        speculative_tokens=5,
        flash_attention=False,
        prefix_caching=False,
    )
    command = build_serve_command(str(model), str(tmp_path / "out"), config)
    assert "--spec-type" in command
    assert command[command.index("--spec-type") + 1] == "ngram-simple"
    assert "--spec-draft-n-max" in command
    assert command[command.index("--spec-draft-n-max") + 1] == "5"


def test_llamacpp_speculative_mtp_and_draft_model_flags(monkeypatch, tmp_path):
    model = tmp_path / "model-q4.gguf"
    model.write_bytes(b"gguf")
    draft = tmp_path / "draft.gguf"
    draft.write_bytes(b"gguf")
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: name
    )
    mtp = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode="mtp",
        speculative_tokens=3,
        flash_attention=False,
        prefix_caching=False,
    )
    mtp_cmd = build_serve_command(str(model), str(tmp_path / "out"), mtp)
    assert mtp_cmd[mtp_cmd.index("--spec-type") + 1] == "draft-mtp"
    draft_cfg = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode="draft_model",
        speculative_draft_model=str(draft),
        speculative_tokens=4,
        flash_attention=False,
        prefix_caching=False,
    )
    draft_cmd = build_serve_command(str(model), str(tmp_path / "out"), draft_cfg)
    assert draft_cmd[draft_cmd.index("--spec-type") + 1] == "draft-simple"
    assert draft_cmd[draft_cmd.index("--spec-draft-model") + 1] == str(draft)
    draft_moe = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode="draft_model",
        speculative_draft_model=str(draft),
        speculative_tokens=4,
        flash_attention=False,
        prefix_caching=False,
        extra_options={"spec_draft_n_cpu_moe": 2},
    )
    draft_moe_cmd = build_serve_command(str(model), str(tmp_path / "out"), draft_moe)
    assert draft_moe_cmd[draft_moe_cmd.index("--spec-draft-n-cpu-moe") + 1] == "2"


def test_llamacpp_recommendation_prefers_q8_or_k8v4_not_q4():
    roomy = recommended_config(DeviceTarget.NVIDIA_GPU, memory_gb=24, vllm_available=False)
    assert roomy.kv_cache_dtype == "q8_0"
    assert (roomy.extra_options or {}).get("flash_attn_mode") == "on"
    tight = recommended_config(DeviceTarget.NVIDIA_GPU, memory_gb=10, vllm_available=False)
    assert tight.kv_cache_dtype == "k8v4"
    assert tight.flash_attention is True
    cpu = recommended_config(DeviceTarget.CPU)
    assert cpu.kv_cache_dtype == "q8_0"
    amd = recommended_config(DeviceTarget.AMD_GPU, memory_gb=16)
    assert (amd.extra_options or {}).get("flash_attn_mode") == "auto"
    from py_worker.ml_core.inference.planner import recommend_for_target

    notes = recommend_for_target(DeviceTarget.NVIDIA_GPU, 10.0, architecture=None).notes
    assert any("K8V4" in note for note in notes)


def test_moe_detection_and_n_cpu_moe_serve_flags(monkeypatch, tmp_path):
    architecture = {
        "model_type": "qwen2_moe",
        "num_hidden_layers": 24,
        "num_experts": 64,
        "num_experts_per_tok": 4,
    }
    assert is_moe_architecture(architecture)
    assert is_moe_architecture({"architectures": ["MixtralForCausalLM"], "num_hidden_layers": 32})
    assert not is_moe_architecture({"model_type": "llama", "num_hidden_layers": 32})
    tight = moe_offload_recipe(architecture, 10.0)
    assert tight["n_cpu_moe"] >= 2
    assert tight["moe_experts"] == 64
    extreme = moe_offload_recipe(architecture, 6.0)
    assert extreme.get("cpu_moe") is True
    assert extreme.get("n_cpu_moe", 0) == 0
    roomy = moe_offload_recipe(architecture, 48.0)
    assert roomy["n_cpu_moe"] == 0
    model = tmp_path / "moe.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: name
    )
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="nvidia_gpu",
        flash_attention=True,
        prefix_caching=False,
        extra_options={"gpu_backend": "cuda", "gpu_layers": 99, "n_cpu_moe": 8},
    )
    command = build_serve_command(str(model), str(tmp_path / "out"), config)
    assert "--n-cpu-moe" in command
    assert command[command.index("--n-cpu-moe") + 1] == "8"
    extreme_cfg = InferenceOptimizationConfig(
        engine="llamacpp",
        target="nvidia_gpu",
        flash_attention=True,
        prefix_caching=False,
        extra_options={"gpu_backend": "cuda", "gpu_layers": 8, "cpu_moe": True},
    )
    extreme_cmd = build_serve_command(str(model), str(tmp_path / "out"), extreme_cfg)
    assert "--cpu-moe" in extreme_cmd
    assert "--n-cpu-moe" not in extreme_cmd
    apply_moe_hints(config, architecture, 10.0)
    assert config.extra_options["moe"] is True


def test_q4_kv_requires_flash_attention():
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        kv_cache_dtype="q4_0",
        flash_attention=False,
    )
    assert any("flash_attention" in error for error in config.validate())


def test_experimental_backends_are_stubs_not_engines():
    from py_worker.ml_core.inference.experimental_backends import (
        EXPERIMENTAL_BACKENDS,
        get_experimental_backend,
    )

    assert {item.id for item in EXPERIMENTAL_BACKENDS} == {"bitnet", "mlx"}
    bitnet = get_experimental_backend("bitnet")
    assert bitnet is not None and bitnet.status == "stub"
    assert "llamacpp" in bitnet.preferred_alternative
    mlx = get_experimental_backend("mlx")
    assert mlx is not None and "Metal" in mlx.reason


def test_resolve_speculative_auto_prefers_mtp_then_ngram():
    base = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode="auto",
    )
    assert resolve_speculative_mode(base) == SpeculativeMode.NGRAM
    mtp_arch = {"num_nextn_predict_layers": 2}
    assert resolve_speculative_mode(base, mtp_arch) == SpeculativeMode.MTP
    moe_arch = {"model_type": "qwen2_moe", "num_experts": 64, "num_hidden_layers": 24}
    assert resolve_speculative_mode(base, moe_arch) == SpeculativeMode.NGRAM_MOD
    with_draft = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode="auto",
        speculative_draft_model="draft.gguf",
    )
    assert resolve_speculative_mode(with_draft) == SpeculativeMode.DRAFT_MODEL


def test_llamacpp_ngram_mod_flags(monkeypatch, tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: name
    )
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode="ngram_mod",
        speculative_tokens=48,
        flash_attention=False,
        prefix_caching=False,
    )
    command = build_serve_command(str(model), str(tmp_path / "out"), config)
    assert command[command.index("--spec-type") + 1] == "ngram-mod"
    assert command[command.index("--spec-ngram-mod-n-max") + 1] == "48"
    assert "--spec-ngram-mod-n-min" in command
    assert "--spec-ngram-mod-n-match" in command


def test_apply_device_recipe_attaches_moe_hints(tmp_path):
    from py_worker.ml_core.core.job import ProjectConfig
    from py_worker.ml_core.inference.devices import apply_device_recipe

    model = tmp_path / "moe"
    model.mkdir()
    (model / "config.json").write_text(
        json.dumps(
            {
                "model_type": "mixtral",
                "num_hidden_layers": 16,
                "num_local_experts": 8,
                "num_experts_per_tok": 2,
            }
        ),
        encoding="utf-8",
    )
    project = ProjectConfig()
    recipe = apply_device_recipe(
        project, DeviceTarget.NVIDIA_GPU, memory_gb=10, model_path=str(model)
    )
    assert recipe.inference.extra_options.get("moe") is True
    assert int(recipe.inference.extra_options.get("n_cpu_moe") or 0) >= 2


def test_apply_moe_hints_adds_draft_offload_when_speculative():
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="nvidia_gpu",
        speculative_enabled=True,
        speculative_mode="draft_model",
        speculative_draft_model="draft.gguf",
    )
    architecture = {
        "model_type": "mixtral",
        "num_hidden_layers": 16,
        "num_local_experts": 8,
    }
    apply_moe_hints(config, architecture, 12.0)
    assert int(config.extra_options.get("spec_draft_n_cpu_moe") or 0) >= 1
    assert "draft MoE" in str(config.extra_options.get("moe_note") or "")


def test_vulkan_flash_attention_uses_auto_mode(monkeypatch, tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: name
    )
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="amd_gpu",
        flash_attention=True,
        prefix_caching=False,
        extra_options={"gpu_backend": "vulkan", "gpu_layers": 99},
    )
    command = build_serve_command(str(model), str(tmp_path / "out"), config)
    assert command[command.index("--flash-attn") + 1] == "auto"


def test_llamacpp_k8v4_emits_asymmetric_cache_flags(monkeypatch, tmp_path):
    model = tmp_path / "model-q4.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: name
    )
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        kv_cache_dtype="k8v4",
        flash_attention=True,
        prefix_caching=False,
    )
    command = build_serve_command(str(model), str(tmp_path / "out"), config)
    assert command[command.index("--cache-type-k") + 1] == "q8_0"
    assert command[command.index("--cache-type-v") + 1] == "q4_0"


def test_vllm_speculative_tokens_when_enabled(monkeypatch):
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool", lambda name, toolchain_path="", required=False: f"/bin/{name}"
    )
    config = InferenceOptimizationConfig(
        engine="vllm",
        target="nvidia_gpu",
        speculative_enabled=True,
        speculative_mode="auto",
        speculative_tokens=4,
        prefix_caching=False,
        cuda_graphs=True,
    )
    command = build_serve_command("model", "out", config)
    assert "--num-speculative-tokens" in command
    assert command[command.index("--num-speculative-tokens") + 1] == "4"


def test_runtime_features_enable_speculative_for_llamacpp():
    features = runtime_features("llamacpp", "cpu", AcceleratorInventory(0, "", None))
    assert features.speculative.supported
    assert features.speculative.available


def test_api_keys_are_not_persisted_in_project_config_dict():
    project = ProjectConfig(
        openai_api_key="sk-test",
        anthropic_api_key="ant-test",
        xai_api_key="xai-test",
    )
    payload = project.to_dict()
    assert "openai_api_key" not in payload
    assert "anthropic_api_key" not in payload
    assert "xai_api_key" not in payload
    assert "hf_token" not in payload
