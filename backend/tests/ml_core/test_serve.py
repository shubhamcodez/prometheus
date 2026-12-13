from __future__ import annotations

import json
from urllib.request import urlopen

from py_worker.ml_core.core.job import ProjectConfig
from py_worker.ml_core.inference.devices import describe_device_offer, select_best_runtime
from py_worker.ml_core.inference.http_server import CallbackBackend, start_builtin_server
from py_worker.ml_core.inference.runner import build_serve_command
from py_worker.ml_core.inference.serve import (
    DEFAULT_SERVE_PORT,
    _load_generation_backend,
    onnx_execution_provider_for_target,
    openvino_device_for_target,
    portable_serve_config,
    prepare_serve_model,
    resolve_launch_command,
    serve_url,
    stop_server,
    uses_cloud_verify,
)
from py_worker.ml_core.inference.specs import InferenceOptimizationConfig
from py_worker.ml_core.quantization.planner import HardwareCapability
from py_worker.ml_core.quantization.specs import DeviceTarget


def test_default_serve_port_is_1234():
    assert DEFAULT_SERVE_PORT == 1234
    assert InferenceOptimizationConfig().serve_port == 1234
    assert serve_url() == "http://127.0.0.1:1234"


def test_serve_commands_bind_port_1234(monkeypatch, tmp_path):
    model = tmp_path / "model-q4.gguf"
    model.write_bytes(b"gguf")
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool",
        lambda name, toolchain_path="", required=False: name,
    )
    llamacpp = build_serve_command(
        str(model),
        str(tmp_path / "out"),
        InferenceOptimizationConfig(engine="llamacpp", target="cpu"),
    )
    assert llamacpp[llamacpp.index("--port") + 1] == "1234"
    vllm = build_serve_command(
        "model",
        "out",
        InferenceOptimizationConfig(engine="vllm", target="nvidia_gpu"),
    )
    assert vllm[vllm.index("--port") + 1] == "1234"


def test_vllm_and_tgi_emit_prefix_caching_flags(monkeypatch):
    monkeypatch.setattr(
        "py_worker.ml_core.inference.runner._resolve_tool",
        lambda name, toolchain_path="", required=False: f"/bin/{name}",
    )
    vllm = build_serve_command(
        "model",
        "out",
        InferenceOptimizationConfig(
            engine="vllm",
            target="nvidia_gpu",
            prefix_caching=True,
            speculative_enabled=False,
        ),
    )
    assert "--enable-prefix-caching" in vllm
    tgi = build_serve_command(
        "model",
        "out",
        InferenceOptimizationConfig(
            engine="tgi",
            target="nvidia_gpu",
            prefix_caching=True,
            speculative_enabled=False,
        ),
    )
    assert "--enable-prefix-caching" in tgi


def test_device_offer_names_detected_hardware_and_best_engine():
    caps = [
        HardwareCapability(DeviceTarget.CPU, True, "Oryon"),
        HardwareCapability(DeviceTarget.QUALCOMM_NPU, True, "Hexagon NPU"),
        HardwareCapability(DeviceTarget.NVIDIA_GPU, False, "missing"),
    ]
    offer = describe_device_offer(capabilities=caps)
    assert offer.title == "Optimize for your device?"
    assert "Hexagon" in offer.message
    assert "1234" in offer.message
    assert offer.choice.recipe.target == DeviceTarget.CPU
    assert "port 1234" in offer.message


def test_unoptimized_prepare_keeps_portable_cpu_recipe(tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    project = ProjectConfig()
    project.inference.serve_port = 1234
    served, config, _plan = prepare_serve_model(
        str(model), str(tmp_path / "serve"), project, optimize=False
    )
    assert served == str(model)
    assert config.engine == "llamacpp"
    assert config.target == "cpu"
    assert config.extra_options["optimized"] is False
    assert config.serve_port == 1234


def test_optimized_prepare_skips_hexagon_without_htp(monkeypatch, tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    caps = [
        HardwareCapability(DeviceTarget.CPU, True, "Oryon"),
        HardwareCapability(DeviceTarget.QUALCOMM_NPU, True, "Hexagon NPU"),
    ]
    monkeypatch.setattr(
        "py_worker.ml_core.inference.devices.detect_inference_hardware", lambda: caps
    )
    monkeypatch.setattr(
        "py_worker.ml_core.inference.serve.optimize_inference_engine",
        lambda model_path, output_dir, config, log=None: output_dir,
    )
    project = ProjectConfig()
    _served, config, _plan = prepare_serve_model(
        str(model), str(tmp_path / "serve"), project, optimize=True
    )
    assert config.engine == "llamacpp"
    assert config.target == "cpu"
    assert config.extra_options["optimized"] is True


def test_resolve_launch_uses_discovered_llama_server(monkeypatch, tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    server = tmp_path / "llama-server.exe"
    server.write_bytes(b"exe")
    monkeypatch.setattr("py_worker.ml_core.inference.serve.find_llama_server", lambda toolchain="": str(server))
    command = resolve_launch_command(
        str(model),
        str(tmp_path),
        InferenceOptimizationConfig(engine="llamacpp", target="cpu"),
    )
    assert command[0] == str(server)
    assert "--port" in command
    assert command[command.index("--port") + 1] == "1234"


def test_builtin_server_answers_health_and_chat(tmp_path):
    backend = CallbackBackend(lambda prompt, max_tokens: f"echo:{prompt[:8]}", "tiny")
    httpd = start_builtin_server("127.0.0.1", 0, backend)
    host, port = httpd.server_address[:2]
    from threading import Thread

    thread = Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        health = json.loads(urlopen(f"http://{host}:{port}/health", timeout=2).read())
        assert health["status"] == "ok"
        request = urlopen(
            f"http://{host}:{port}/v1/chat/completions",
            data=json.dumps({"messages": [{"role": "user", "content": "hi"}], "max_tokens": 8}).encode(),
            timeout=2,
        )
        payload = json.loads(request.read())
        assert payload["choices"][0]["message"]["content"].startswith("echo:")
    finally:
        httpd.shutdown()
        httpd.server_close()
        stop_server()


def test_portable_config_maps_onnx_to_ort(tmp_path):
    model = tmp_path / "model.onnx"
    model.write_bytes(b"onnx")
    config = portable_serve_config(str(model))
    assert config.engine == "onnxruntime"
    assert config.serve_port == 1234


def test_portable_config_maps_openvino_ir(tmp_path):
    model = tmp_path / "openvino_model.xml"
    model.write_text("<net/>", encoding="utf-8")
    config = portable_serve_config(str(model))
    assert config.engine == "openvino"
    assert config.source_format == "openvino_ir"


def test_openvino_device_mapping_covers_intel_targets():
    assert openvino_device_for_target("cpu") == "CPU"
    assert openvino_device_for_target("intel_gpu") == "GPU"
    assert openvino_device_for_target("intel_npu") == "NPU"


def test_openvino_genai_preferred_over_transformers(monkeypatch, tmp_path):
    model = tmp_path / "openvino_model.xml"
    model.write_text("<net/>", encoding="utf-8")
    calls: list[str] = []

    class FakePipe:
        def generate(self, prompt: str, max_new_tokens: int = 16) -> str:
            return f"ov:{prompt}:{max_new_tokens}"

    class FakeOvGenai:
        @staticmethod
        def LLMPipeline(path: str, device: str):
            calls.append(device)
            return FakePipe()

    monkeypatch.setitem(__import__("sys").modules, "openvino_genai", FakeOvGenai)
    config = InferenceOptimizationConfig(
        engine="openvino",
        target="intel_npu",
        source_format="openvino_ir",
    )
    backend = _load_generation_backend(str(model), config)
    assert calls == ["NPU"]
    assert backend.generate("hi", 4) == "ov:hi:4"
    assert (config.extra_options or {}).get("serve_backend") == "openvino_genai:NPU"


def test_openvino_falls_back_to_transformers_with_warning(monkeypatch, tmp_path):
    import sys
    import types

    model = tmp_path / "openvino_model.xml"
    model.write_text("<net/>", encoding="utf-8")
    # Force openvino_genai import to fail so GenAI path is skipped.
    monkeypatch.setitem(sys.modules, "openvino_genai", None)

    class Tok:
        def __call__(self, prompt, return_tensors="pt"):
            return {"input_ids": type("T", (), {"shape": (1, 1)})()}

        def decode(self, tokens, skip_special_tokens=True):
            return "hf-out"

    class Model:
        def generate(self, **kwargs):
            return [[0, 1]]

    fake_load = types.ModuleType("py_worker.ml_core.inference.load")
    fake_load.load_causal_lm = lambda path: (Model(), Tok())  # type: ignore[attr-defined]
    fake_load.inputs_to_model = lambda model, inputs: inputs  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "py_worker.ml_core.inference.load", fake_load)

    config = InferenceOptimizationConfig(engine="openvino", target="cpu")
    backend = _load_generation_backend(str(model), config)
    assert (config.extra_options or {}).get("serve_backend") == "transformers"
    assert "openvino-genai" in str((config.extra_options or {}).get("serve_backend_warning") or "")
    assert backend.generate("hi", 2) == "hf-out"


def test_onnx_ep_mapping_covers_accelerators():
    assert onnx_execution_provider_for_target("nvidia_gpu") == "CUDAExecutionProvider"
    assert onnx_execution_provider_for_target("qualcomm_npu") == "QNNExecutionProvider"
    assert onnx_execution_provider_for_target("cpu") == "CPUExecutionProvider"


def test_cloud_verify_records_prefix_cache_boundary_note(monkeypatch, tmp_path):
    model = tmp_path / "openvino_model.xml"
    model.write_text("<net/>", encoding="utf-8")

    class FakePipe:
        def generate(self, prompt: str, max_new_tokens: int = 16) -> str:
            return "draft"

    class FakeOvGenai:
        @staticmethod
        def LLMPipeline(path: str, device: str):
            return FakePipe()

    monkeypatch.setitem(__import__("sys").modules, "openvino_genai", FakeOvGenai)
    monkeypatch.setattr(
        "py_worker.ml_core.inference.cloud_verify.cloud_verify_rewrite",
        lambda *args, **kwargs: "verified",
    )
    config = InferenceOptimizationConfig(
        engine="openvino",
        target="cpu",
        speculative_enabled=True,
        speculative_mode="cloud_verify",
        speculative_cloud_provider="openai",
        speculative_cloud_model="gpt-4.1",
        extra_options={"openai_api_key": "sk", "cloud_verify_timeout_s": 15},
    )
    backend = _load_generation_backend(str(model), config)
    note = str((config.extra_options or {}).get("cloud_verify_prefix_note") or "")
    assert "prefix" in note.lower()
    assert backend.generate("hi", 4) == "verified"


def test_cloud_verify_flag_skips_specialist_cli_path():
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="cpu",
        speculative_enabled=True,
        speculative_mode="cloud_verify",
        speculative_cloud_provider="openai",
        speculative_cloud_model="gpt-4.1-mini",
    )
    assert uses_cloud_verify(config)
    assert not uses_cloud_verify(InferenceOptimizationConfig(speculative_enabled=False))


def test_fallback_launch_keeps_prefix_kv_moe_parity(monkeypatch, tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"gguf")
    server = tmp_path / "llama-server.exe"
    server.write_bytes(b"exe")
    monkeypatch.setattr(
        "py_worker.ml_core.inference.serve.find_llama_server", lambda toolchain="": str(server)
    )
    monkeypatch.setattr(
        "py_worker.ml_core.inference.serve.build_serve_command",
        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("force fallback")),
    )
    config = InferenceOptimizationConfig(
        engine="llamacpp",
        target="nvidia_gpu",
        kv_cache_dtype="k8v4",
        flash_attention=True,
        prefix_caching=True,
        speculative_enabled=True,
        speculative_mode="ngram",
        speculative_tokens=3,
        extra_options={
            "gpu_layers": 40,
            "n_cpu_moe": 4,
            "prompt_cache_path": str(tmp_path / "session.cache"),
        },
    )
    command = resolve_launch_command(str(model), str(tmp_path), config)
    assert command[0] == str(server)
    assert "--prompt-cache-all" in command
    assert "--prompt-cache" in command
    assert command[command.index("--prompt-cache") + 1].endswith("session.cache")
    assert command[command.index("--cache-type-k") + 1] == "q8_0"
    assert command[command.index("--n-cpu-moe") + 1] == "4"
    assert command[command.index("--spec-type") + 1] == "ngram-simple"
    assert "-b" in command
    assert "--parallel" in command


def test_select_best_runtime_still_used_by_offer():
    caps = [HardwareCapability(DeviceTarget.CPU, True, "cpu")]
    choice = select_best_runtime(caps)
    offer = describe_device_offer(capabilities=caps)
    assert offer.choice.recipe.inference.engine == choice.recipe.inference.engine


def test_onnx_dir_without_context_binary_selects_npu_when_enumerated(monkeypatch, tmp_path):
    (tmp_path / "model.onnx").write_bytes(b"onnx")
    caps = [
        HardwareCapability(DeviceTarget.CPU, True, "Oryon"),
        HardwareCapability(DeviceTarget.QUALCOMM_NPU, True, "Hexagon NPU"),
    ]
    monkeypatch.setattr("py_worker.ml_core.inference.qnn_npu.qnn_npu_enumerated", lambda: True)
    choice = select_best_runtime(caps, model_path=str(tmp_path))
    assert choice.recipe.target == DeviceTarget.QUALCOMM_NPU
    assert choice.recipe.inference.extra_options["htp_context_binary"] is False
    monkeypatch.setattr("py_worker.ml_core.inference.qnn_npu.qnn_npu_enumerated", lambda: False)
    assert select_best_runtime(caps, model_path=str(tmp_path)).recipe.target == DeviceTarget.CPU


def test_qnn_session_failure_falls_back_to_cpu_with_warning(monkeypatch, tmp_path):
    import sys
    import types

    import py_worker.ml_core.inference.qnn_npu as qnn_npu

    (tmp_path / "model.onnx").write_bytes(b"onnx")
    (tmp_path / "genai_config.json").write_text("{}", encoding="utf-8")

    class FakeModel:
        device_type = "CPU"

        def __init__(self, arg):
            pass

    class FakeConfig:
        def __init__(self, path):
            pass

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    class FakeGeneratorParams:
        def __init__(self, model):
            pass

        def set_search_options(self, **kwargs):
            pass

    class FakeGenerator:
        def __init__(self, model, params):
            self.done = False

        def append_tokens(self, tokens):
            pass

        def is_done(self):
            return True

        def generate_next_token(self):
            pass

        def get_sequence(self, index):
            return [1]

    fake = types.ModuleType("onnxruntime_genai")
    fake.Config = FakeConfig
    fake.Model = FakeModel
    fake.Tokenizer = lambda model: types.SimpleNamespace(
        encode=lambda text: [1], decode=lambda ids: "cpu-out"
    )
    fake.GeneratorParams = FakeGeneratorParams
    fake.Generator = FakeGenerator
    monkeypatch.setitem(sys.modules, "onnxruntime_genai", fake)
    monkeypatch.setattr(qnn_npu, "find_qnn_npu_device", lambda **kwargs: object())

    def boom(*args, **kwargs):
        raise RuntimeError("no HTP")

    monkeypatch.setattr(qnn_npu, "open_qnn_session", boom)
    loaded = qnn_npu.load_onnx_model(str(tmp_path))
    assert loaded.device == "cpu"
    assert loaded.npu_requested is True
    assert any("no HTP" in warning for warning in loaded.warnings)
    assert loaded.generate("hi", 2) == "cpu-out"
