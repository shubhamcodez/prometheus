from __future__ import annotations

from py_worker.ml_core.quantization.planner import compatible_backends, recommended_config
from py_worker.ml_core.quantization.runner import build_quantization_commands
from py_worker.ml_core.quantization.specs import (
    DeviceTarget,
    QuantizationBackend,
    QuantizationConfig,
)


def test_backend_target_matrix_rejects_false_portability_claims():
    config = QuantizationConfig(backend="openvino", target="apple_gpu", bits=4)
    assert "does not support" in "; ".join(config.validate())
    assert QuantizationBackend.OPENVINO not in compatible_backends(DeviceTarget.APPLE_GPU)
    assert QuantizationBackend.GGUF in compatible_backends(DeviceTarget.APPLE_GPU)


def test_awq_requires_calibration_data():
    config = QuantizationConfig(backend="awq", target="nvidia_gpu", bits=4)
    assert any("calibration" in error for error in config.validate())


def test_recommendations_choose_npu_specific_runtimes():
    assert recommended_config(DeviceTarget.INTEL_NPU).backend == "openvino"
    qualcomm = recommended_config(DeviceTarget.QUALCOMM_NPU)
    assert qualcomm.backend == "onnx"
    assert qualcomm.target == "qualcomm_npu"
    assert qualcomm.extra_options["execution_provider"] == "QNNExecutionProvider"
    assert QuantizationBackend.ONNX in compatible_backends(DeviceTarget.QUALCOMM_NPU)
    assert recommended_config(DeviceTarget.CPU).backend == "gguf"


def test_openvino_command_is_an_argv_array(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "py_worker.ml_core.quantization.runner._resolve_executable", lambda name: f"/bin/{name}"
    )
    config = QuantizationConfig(backend="openvino", target="intel_npu", bits=4)
    commands = build_quantization_commands("model", str(tmp_path), config)
    assert commands[0][:4] == ["/bin/optimum-cli", "export", "openvino", "--model"]
    assert "--weight-format" in commands[0]
    assert commands[0][-1] == str(tmp_path.resolve())


def test_onnx_int8_plan_exports_then_quantizes(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "py_worker.ml_core.quantization.runner._resolve_executable", lambda name: f"/bin/{name}"
    )
    config = QuantizationConfig(backend="onnx", target="cpu", bits=8)
    commands = build_quantization_commands("model", str(tmp_path), config)
    assert len(commands) == 2
    assert commands[0][1:3] == ["export", "onnx"]
    assert commands[1][1:3] == ["onnxruntime", "quantize"]
    assert "--per_channel" in commands[1]


def test_gguf_command_requires_explicit_toolchain(monkeypatch, tmp_path):
    root = tmp_path / "llama cpp"
    root.mkdir()
    (root / "convert_hf_to_gguf.py").write_text("", encoding="utf-8")
    (root / "llama-quantize.exe").write_text("", encoding="utf-8")
    monkeypatch.setattr(
        "py_worker.ml_core.quantization.runner._resolve_executable", lambda name: "python.exe"
    )
    config = QuantizationConfig(backend="gguf", target="cpu", bits=4, llama_cpp_path=str(root))
    commands = build_quantization_commands("model", str(tmp_path / "out"), config)
    assert len(commands) == 2
    assert commands[1][-1] == "Q4_K_M"
    assert all(isinstance(command, list) for command in commands)


def test_gguf_iq4_xs_and_imatrix_pipeline(monkeypatch, tmp_path):
    root = tmp_path / "llama"
    root.mkdir()
    (root / "convert_hf_to_gguf.py").write_text("", encoding="utf-8")
    (root / "llama-quantize.exe").write_text("", encoding="utf-8")
    (root / "llama-imatrix.exe").write_text("", encoding="utf-8")
    calib = tmp_path / "calib.txt"
    calib.write_text("calibration text", encoding="utf-8")
    monkeypatch.setattr(
        "py_worker.ml_core.quantization.runner._resolve_executable", lambda name: "python.exe"
    )
    config = QuantizationConfig(
        backend="gguf",
        target="cpu",
        bits=4,
        quant_type="IQ4_XS",
        use_imatrix=True,
        calibration_dataset=str(calib),
        llama_cpp_path=str(root),
    )
    assert not config.validate()
    commands = build_quantization_commands("model", str(tmp_path / "out"), config)
    assert len(commands) == 3
    assert "llama-imatrix" in commands[1][0] or commands[1][0].endswith("llama-imatrix.exe")
    assert "--no-ppl" in commands[1]
    assert "--imatrix" in commands[2]
    assert "--leave-output-tensor" in commands[2]
    assert "--token-embedding-type" in commands[2]
    assert commands[2][commands[2].index("--token-embedding-type") + 1] == "q8_0"
    assert commands[2][-1] == "IQ4_XS"
    assert commands[2][-2].endswith("model-iq4_xs.gguf")


def test_imatrix_requires_calibration():
    config = QuantizationConfig(backend="gguf", target="cpu", bits=4, use_imatrix=True)
    assert any("calibration" in error for error in config.validate())


def test_tight_memory_recommends_iq4_xs():
    from py_worker.ml_core.quantization.planner import recommended_config
    from py_worker.ml_core.quantization.specs import DeviceTarget

    extreme = recommended_config(DeviceTarget.CPU, memory_gb=4)
    assert extreme.quant_type == "IQ3_XXS"
    assert extreme.bits == 3
    tight = recommended_config(DeviceTarget.CPU, memory_gb=8)
    assert tight.quant_type == "IQ4_XS"
    roomy = recommended_config(DeviceTarget.CPU, memory_gb=32)
    assert roomy.quant_type == "Q4_K_M"


def test_imatrix_importance_threshold_extra(monkeypatch, tmp_path):
    root = tmp_path / "llama"
    root.mkdir()
    (root / "convert_hf_to_gguf.py").write_text("", encoding="utf-8")
    (root / "llama-quantize.exe").write_text("", encoding="utf-8")
    (root / "llama-imatrix.exe").write_text("", encoding="utf-8")
    calib = tmp_path / "calib.txt"
    calib.write_text("hi", encoding="utf-8")
    monkeypatch.setattr(
        "py_worker.ml_core.quantization.runner._resolve_executable", lambda name: "python.exe"
    )
    config = QuantizationConfig(
        backend="gguf",
        target="cpu",
        bits=3,
        quant_type="IQ3_XXS",
        use_imatrix=True,
        calibration_dataset=str(calib),
        llama_cpp_path=str(root),
        extra_options={"imatrix_importance": 0.01},
    )
    commands = build_quantization_commands("model", str(tmp_path / "out"), config)
    assert "--importance-threshold" in commands[2]
    assert commands[2][commands[2].index("--importance-threshold") + 1] == "0.01"
    assert commands[2][-1] == "IQ3_XXS"


def test_imatrix_auto_chunks_for_large_calibration(monkeypatch, tmp_path):
    root = tmp_path / "llama"
    root.mkdir()
    (root / "convert_hf_to_gguf.py").write_text("", encoding="utf-8")
    (root / "llama-quantize.exe").write_text("", encoding="utf-8")
    (root / "llama-imatrix.exe").write_text("", encoding="utf-8")
    calib = tmp_path / "calib.txt"
    calib.write_bytes(b"x" * 2_500_000)
    monkeypatch.setattr(
        "py_worker.ml_core.quantization.runner._resolve_executable", lambda name: "python.exe"
    )
    config = QuantizationConfig(
        backend="gguf",
        target="cpu",
        bits=4,
        quant_type="IQ4_XS",
        use_imatrix=True,
        calibration_dataset=str(calib),
        llama_cpp_path=str(root),
    )
    commands = build_quantization_commands("model", str(tmp_path / "out"), config)
    assert "--chunks" in commands[1]
    assert commands[1][commands[1].index("--chunks") + 1] == "64"
