from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Callable

from py_worker.ml_core.core.artifacts import atomic_write_json
from py_worker.ml_core.quantization.specs import QuantizationBackend, QuantizationConfig


def _resolve_executable(name: str) -> str:
    executable = shutil.which(name)
    if executable is None:
        raise RuntimeError(f"Required executable {name!r} was not found on PATH")
    return executable


def build_quantization_commands(
    model_path: str, output_dir: str, config: QuantizationConfig
) -> list[list[str]]:
    """Build argv arrays (never shell strings) for a validated conversion plan."""
    config.require_valid()
    model = str(Path(model_path).resolve())
    output = str(Path(output_dir).resolve())
    backend = QuantizationBackend(config.backend)

    if backend == QuantizationBackend.OPENVINO:
        command = [
            _resolve_executable("optimum-cli"),
            "export",
            "openvino",
            "--model",
            model,
            "--weight-format",
            f"int{config.bits}",
            "--group-size",
            str(config.group_size),
        ]
        command.append("--sym" if config.scheme == "symmetric" else "--asym")
        if config.calibration_dataset:
            command.extend(["--dataset", config.calibration_dataset])
        command.append(output)
        return [command]

    if backend == QuantizationBackend.ONNX:
        intermediate = str(Path(output) / "fp32")
        quantized = str(Path(output) / "quantized")
        return [
            [
                _resolve_executable("optimum-cli"),
                "export",
                "onnx",
                "--model",
                model,
                "--task",
                "text-generation-with-past",
                intermediate,
            ],
            [
                _resolve_executable("optimum-cli"),
                "onnxruntime",
                "quantize",
                "--onnx_model",
                intermediate,
                "--avx2",
                "--per_channel",
                "-o",
                quantized,
            ],
        ]

    if backend == QuantizationBackend.GGUF:
        root = Path(config.llama_cpp_path).expanduser().resolve() if config.llama_cpp_path else None
        converter = root / "convert_hf_to_gguf.py" if root else None
        quantizer_names = ["llama-quantize.exe", "llama-quantize"]
        quantizer = next(
            (str(root / name) for name in quantizer_names if root and (root / name).exists()),
            None,
        ) or next((shutil.which(name) for name in quantizer_names if shutil.which(name)), None)
        imatrix_names = ["llama-imatrix.exe", "llama-imatrix"]
        imatrix_tool = next(
            (str(root / name) for name in imatrix_names if root and (root / name).exists()),
            None,
        ) or next((shutil.which(name) for name in imatrix_names if shutil.which(name)), None)
        if converter is None or not converter.exists():
            raise RuntimeError(
                "GGUF conversion requires llama_cpp_path containing convert_hf_to_gguf.py"
            )
        if quantizer is None:
            raise RuntimeError("llama-quantize was not found in llama_cpp_path or PATH")
        intermediate = str(Path(output) / "model-f16.gguf")
        quant_type = config.resolved_gguf_quant_type()
        final = str(Path(output) / f"model-{quant_type.lower()}.gguf")
        python = _resolve_executable("python")
        commands: list[list[str]] = [
            [python, str(converter), model, "--outfile", intermediate, "--outtype", "f16"],
        ]
        imatrix_path = str(Path(output) / "imatrix.gguf")
        quantize_argv = [quantizer]
        if config.use_imatrix:
            if imatrix_tool is None:
                raise RuntimeError("llama-imatrix was not found in llama_cpp_path or PATH")
            imatrix_argv = [
                imatrix_tool,
                "-m",
                intermediate,
                "-f",
                str(Path(config.calibration_dataset).expanduser().resolve()),
                "-o",
                imatrix_path,
            ]
            extras = config.extra_options or {}
            chunks = extras.get("imatrix_chunks")
            if chunks is None and config.calibration_dataset:
                # Heuristic: cap calibration passes for huge files so Deploy stays responsive.
                try:
                    calib_bytes = Path(config.calibration_dataset).expanduser().stat().st_size
                except OSError:
                    calib_bytes = 0
                if calib_bytes > 2_000_000:
                    chunks = 64
                elif calib_bytes > 500_000:
                    chunks = 128
            if chunks is not None:
                imatrix_argv.extend(["--chunks", str(int(chunks))])
            imatrix_argv.append("--no-ppl")
            # Optional process flags for faster / quieter calibration runs.
            if extras.get("imatrix_process"):
                imatrix_argv.extend(["--process-output", str(extras["imatrix_process"])])
            commands.append(imatrix_argv)
            quantize_argv.extend(["--imatrix", imatrix_path])
            # Keep imatrix importance threshold opt-in for aggressive I-quants.
            importance = extras.get("imatrix_importance")
            if importance is not None:
                quantize_argv.extend(["--importance-threshold", str(importance)])
        if config.leave_output_tensor:
            quantize_argv.append("--leave-output-tensor")
        # Keep embeddings at higher precision for I-quants (common quality recipe).
        if quant_type.upper().startswith("IQ"):
            quantize_argv.extend(["--token-embedding-type", "q8_0"])
            # Output tensor can stay f16 via leave-output-tensor; also allow explicit override.
            output_type = (config.extra_options or {}).get("output_tensor_type")
            if output_type and not config.leave_output_tensor:
                quantize_argv.extend(["--output-tensor-type", str(output_type)])
        quantize_argv.extend([intermediate, final, quant_type])
        commands.append(quantize_argv)
        return commands

    if backend == QuantizationBackend.AWQ:
        return []
    raise AssertionError(backend)


def quantize_model(
    model_path: str,
    output_dir: str,
    config: QuantizationConfig,
    log: Callable[[str], None] | None = None,
) -> str:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    if QuantizationBackend(config.backend) == QuantizationBackend.AWQ:
        return _quantize_awq(model_path, output, config, log)
    commands = build_quantization_commands(model_path, str(output), config)
    for command in commands:
        if log:
            log(f"Running quantization step: {Path(command[0]).name}")
        subprocess.run(command, check=True, text=True)
    manifest = {
        "schema_version": 1,
        "source_model": str(Path(model_path).resolve()),
        "output_dir": str(output.resolve()),
        "quantization": config.to_dict(),
        "commands": [[Path(cmd[0]).name, *cmd[1:]] for cmd in commands],
    }
    atomic_write_json(output / "quantization_manifest.json", manifest)
    return str(output.resolve())


def _quantize_awq(
    model_path: str,
    output: Path,
    config: QuantizationConfig,
    log: Callable[[str], None] | None,
) -> str:
    try:
        from awq import AutoAWQForCausalLM
        from transformers import AutoTokenizer
    except ImportError as exc:
        raise RuntimeError("AWQ requires the optional 'llm-awq' package") from exc
    if log:
        log("Loading model for activation-aware weight quantization...")
    tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
    model = AutoAWQForCausalLM.from_pretrained(model_path, trust_remote_code=True)
    quant_config = {
        "w_bit": config.bits,
        "q_group_size": config.group_size,
        "zero_point": config.scheme == "asymmetric",
        "version": "GEMM",
    }
    model.quantize(tokenizer, quant_config=quant_config, calib_data=config.calibration_dataset)
    model.save_quantized(str(output), safetensors=True, shard_size="4GB")
    tokenizer.save_pretrained(str(output))
    atomic_write_json(
        output / "quantization_manifest.json",
        {
            "schema_version": 1,
            "source_model": str(Path(model_path).resolve()),
            "output_dir": str(output.resolve()),
            "quantization": config.to_dict(),
        },
    )
    return str(output.resolve())
