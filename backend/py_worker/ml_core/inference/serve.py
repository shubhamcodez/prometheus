"""Launch the selected engine on a fixed local port (default 1234)."""

from __future__ import annotations

import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from py_worker.ml_core.core.lifecycle import ServePhase, new_serve
from py_worker.ml_core.core.paths import app_data_dir
from py_worker.ml_core.inference.devices import apply_best_runtime
from py_worker.ml_core.inference.http_server import CallbackBackend, GenerationBackend, start_builtin_server
from py_worker.ml_core.inference.runner import (
    append_llamacpp_runtime_flags,
    build_serve_command,
    detect_source_format,
    optimize_inference_engine,
)
from py_worker.ml_core.inference.specs import (
    InferenceEngine,
    InferenceOptimizationConfig,
    SourceFormat,
    SpeculativeMode,
    get_engine_spec,
)
from py_worker.ml_core.quantization.specs import DeviceTarget

DEFAULT_SERVE_PORT = 1234
DEFAULT_SERVE_HOST = "127.0.0.1"


@dataclass
class ServeStatus:
    url: str
    port: int
    engine: str
    target: str
    optimized: bool
    backend: str
    model_path: str
    pid: int | None = None
    detail: str = ""


@dataclass
class _LiveServer:
    status: ServeStatus
    process: subprocess.Popen[str] | None = None
    httpd: Any = None
    thread: threading.Thread | None = None
    log: Callable[[str], None] = field(default=lambda _message: None)


_LIVE: _LiveServer | None = None
_PHASE = new_serve(ServePhase.STOPPED)


def serve_url(port: int = DEFAULT_SERVE_PORT) -> str:
    return f"http://{DEFAULT_SERVE_HOST}:{port}"


def current_server() -> ServeStatus | None:
    return _LIVE.status if _LIVE else None


def serve_phase() -> ServePhase:
    return _PHASE.state


def portable_serve_config(
    model_path: str, base: InferenceOptimizationConfig | None = None
) -> InferenceOptimizationConfig:
    """Unoptimized serve: keep the artifact as-is and use a portable engine."""
    source = detect_source_format(model_path)
    port = base.serve_port if base else DEFAULT_SERVE_PORT
    toolchain = base.toolchain_path if base else ""
    extras = dict(base.extra_options or {}) if base else {}
    extras["optimized"] = False
    if source == SourceFormat.ONNX:
        # The loader uses the Hexagon NPU whenever one is enumerated; only pin CPU
        # when there is no NPU to use (an explicit user EP in extras is preserved).
        from py_worker.ml_core.inference.qnn_npu import qnn_npu_enumerated

        if qnn_npu_enumerated():
            extras.setdefault("prefer_npu", True)
        else:
            extras.setdefault("execution_provider", "CPUExecutionProvider")
        return InferenceOptimizationConfig(
            engine=InferenceEngine.ONNXRUNTIME.value,
            target=DeviceTarget.CPU.value,
            source_format=SourceFormat.ONNX.value,
            serve_port=port,
            toolchain_path=toolchain,
            extra_options=extras,
        )
    if source == SourceFormat.OPENVINO_IR:
        return InferenceOptimizationConfig(
            engine=InferenceEngine.OPENVINO.value,
            target=DeviceTarget.CPU.value,
            source_format=SourceFormat.OPENVINO_IR.value,
            serve_port=port,
            toolchain_path=toolchain,
            extra_options=extras,
        )
    source_format = (
        SourceFormat.GGUF.value if source == SourceFormat.GGUF else SourceFormat.HF.value
    )
    return InferenceOptimizationConfig(
        engine=InferenceEngine.LLAMACPP.value,
        target=DeviceTarget.CPU.value,
        source_format=source_format,
        serve_port=port,
        toolchain_path=toolchain,
        extra_options=extras,
    )


def find_llama_server(toolchain_path: str = "") -> str:
    names = ("llama-server.exe", "llama-server")
    root = Path(toolchain_path).expanduser().resolve() if toolchain_path else None
    if root:
        for name in names:
            candidate = root / name
            if candidate.exists():
                return str(candidate)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    bench = app_data_dir() / "bench"
    if bench.is_dir():
        matches = sorted(bench.rglob("llama-server.exe")) + sorted(bench.rglob("llama-server"))
        if matches:
            return str(matches[0])
    return ""


def _tool_exists(command: list[str]) -> bool:
    if not command:
        return False
    binary = Path(command[0])
    return binary.exists() or shutil.which(command[0]) is not None


def resolve_launch_command(
    model_path: str, output_dir: str, config: InferenceOptimizationConfig
) -> list[str]:
    """Return a specialist CLI argv when one can actually be executed."""
    try:
        command = build_serve_command(model_path, output_dir, config)
    except (ValueError, AssertionError):
        command = []
    if command and _tool_exists(command):
        return command
    source = detect_source_format(model_path)
    if source == SourceFormat.GGUF or config.engine == InferenceEngine.LLAMACPP.value:
        server = find_llama_server(config.toolchain_path)
        if server:
            model = Path(model_path)
            weights = str(model.resolve())
            if model.is_dir():
                matches = sorted(model.glob("*.gguf"))
                if matches:
                    weights = str(matches[0].resolve())
            if Path(weights).suffix.lower() == ".gguf":
                # Full parity with build_serve_command via shared runtime flag helper.
                command = [server, "-m", weights]
                append_llamacpp_runtime_flags(command, config)
                command.extend(
                    ["--host", DEFAULT_SERVE_HOST, "--port", str(config.serve_port)]
                )
                return command
    return []


def _maybe_convert(
    model_path: str,
    output_dir: Path,
    project_config: Any,
    log: Callable[[str], None],
) -> str:
    source = detect_source_format(model_path)
    spec = get_engine_spec(project_config.inference.engine)
    needs_gguf = spec.engine == InferenceEngine.LLAMACPP and source == SourceFormat.HF
    needs_ov = spec.engine == InferenceEngine.OPENVINO and source == SourceFormat.HF
    if not (needs_gguf or needs_ov):
        if source in spec.source_formats:
            return model_path
        if spec.engine == InferenceEngine.LLAMACPP and source == SourceFormat.GGUF:
            return model_path
    try:
        from py_worker.ml_core.quantization.runner import quantize_model

        converted = quantize_model(
            model_path,
            str(output_dir / "quantize"),
            project_config.quantization,
            log,
        )
        log(f"Converted {source.value} weights for {spec.name}: {converted}")
        return converted
    except Exception as exc:
        log(f"Could not convert for {spec.name}: {exc}")
        return model_path


def prepare_serve_model(
    model_path: str,
    output_dir: str,
    project_config: Any,
    *,
    optimize: bool,
    log: Callable[[str], None] | None = None,
) -> tuple[str, InferenceOptimizationConfig, str]:
    """Apply the device recipe when asked; otherwise keep a portable serve config."""
    logger = log or (lambda _message: None)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    if optimize:
        choice = apply_best_runtime(project_config, model_path=model_path, run_on_device=True)
        logger(choice.reason)
        for skipped in choice.skipped:
            logger(skipped)
        served_model = _maybe_convert(model_path, output, project_config, logger)
        config = project_config.inference
        config.serve_port = config.serve_port or DEFAULT_SERVE_PORT
        extras = dict(config.extra_options or {})
        extras["optimized"] = True
        config.extra_options = extras
        try:
            plan_dir = optimize_inference_engine(served_model, str(output / "optimize"), config, logger)
        except ValueError as exc:
            logger(f"Device plan skipped ({exc}); serving the original weights without that step")
            served_model = model_path
            config = portable_serve_config(model_path, config)
            plan_dir = str(output.resolve())
        return served_model, config, plan_dir
    config = portable_serve_config(model_path, project_config.inference)
    project_config.inference = config
    return model_path, config, str(output.resolve())


def uses_cloud_verify(config: InferenceOptimizationConfig) -> bool:
    return bool(
        config.speculative_enabled
        and config.speculative_mode == SpeculativeMode.CLOUD_VERIFY.value
    )


def _cloud_credentials_from_config(config: InferenceOptimizationConfig):
    from py_worker.ml_core.inference.cloud_verify import build_credentials

    extras = config.extra_options or {}
    return build_credentials(
        config.speculative_cloud_provider,
        config.speculative_cloud_model,
        openai_api_key=str(extras.get("openai_api_key") or ""),
        anthropic_api_key=str(extras.get("anthropic_api_key") or ""),
        xai_api_key=str(extras.get("xai_api_key") or ""),
    )


def openvino_device_for_target(target: str) -> str:
    """Map Inferna DeviceTarget values to OpenVINO GenAI device strings."""
    mapping = {
        DeviceTarget.CPU.value: "CPU",
        DeviceTarget.INTEL_GPU.value: "GPU",
        DeviceTarget.INTEL_NPU.value: "NPU",
        DeviceTarget.AUTO.value: "CPU",
    }
    return mapping.get(target, "CPU")


def onnx_execution_provider_for_target(target: str) -> str:
    """Prefer a device-appropriate ONNX Runtime EP when serving ONNX artifacts."""
    mapping = {
        DeviceTarget.NVIDIA_GPU.value: "CUDAExecutionProvider",
        DeviceTarget.AMD_GPU.value: "ROCMExecutionProvider",
        DeviceTarget.QUALCOMM_NPU.value: "QNNExecutionProvider",
        DeviceTarget.INTEL_GPU.value: "OpenVINOExecutionProvider",
        DeviceTarget.INTEL_NPU.value: "OpenVINOExecutionProvider",
        DeviceTarget.APPLE_GPU.value: "CoreMLExecutionProvider",
        DeviceTarget.CPU.value: "CPUExecutionProvider",
    }
    return mapping.get(target, "CPUExecutionProvider")


def _load_generation_backend(model_path: str, config: InferenceOptimizationConfig) -> GenerationBackend:
    source = detect_source_format(model_path)
    extras = dict(config.extra_options or {})

    def _transformers() -> GenerationBackend:
        from py_worker.ml_core.inference.load import inputs_to_model, load_causal_lm

        model, tokenizer = load_causal_lm(model_path)
        model_id = Path(model_path).name

        def generate(prompt: str, max_tokens: int) -> str:
            inputs = inputs_to_model(model, tokenizer(prompt, return_tensors="pt"))
            output = model.generate(**inputs, max_new_tokens=max_tokens)
            new_tokens = output[0][inputs["input_ids"].shape[-1] :]
            return tokenizer.decode(new_tokens, skip_special_tokens=True)

        return CallbackBackend(generate, model_id)

    def _openvino_genai() -> GenerationBackend | None:
        try:
            import openvino_genai as ov_genai
        except ImportError:
            return None
        device = str(extras.get("openvino_device") or openvino_device_for_target(config.target))
        try:
            pipe = ov_genai.LLMPipeline(model_path, device)

            def generate(prompt: str, max_tokens: int) -> str:
                return str(pipe.generate(prompt, max_new_tokens=max_tokens))

            backend = CallbackBackend(generate, Path(model_path).name)
            extras["serve_backend"] = f"openvino_genai:{device}"
            config.extra_options = extras
            return backend
        except Exception:
            return None

    backend: GenerationBackend | None = None
    if source == SourceFormat.OPENVINO_IR:
        backend = _openvino_genai()
    elif source == SourceFormat.ONNX:
        preferred_ep = str(
            extras.get("execution_provider")
            or onnx_execution_provider_for_target(config.target)
        )
        extras["preferred_onnx_ep"] = preferred_ep
        try:
            from py_worker.ml_core.inference.qnn_npu import load_onnx_model

            # NPU unless the user pinned another EP / accelerator or turned it off.
            prefer_npu = (
                extras.get("prefer_npu", True) is not False
                and not extras.get("force_cpu")
                and config.target
                in {DeviceTarget.QUALCOMM_NPU.value, DeviceTarget.CPU.value, DeviceTarget.AUTO.value}
            )
            loaded = load_onnx_model(model_path, prefer_npu=prefer_npu)
            backend = CallbackBackend(loaded.generate, Path(model_path).name)
            extras["serve_backend"] = f"{loaded.runtime}:{loaded.device}"
            extras["onnx_device"] = loaded.device
            extras["onnx_providers"] = list(loaded.providers)
            extras["onnx_genai_device_type"] = loaded.genai_device_type
            extras["onnx_npu_enumerated"] = loaded.npu_enumerated
            extras["onnx_context_binary_hint"] = loaded.context_binary
            if loaded.warnings:
                extras["serve_backend_warning"] = "; ".join(loaded.warnings)
            config.extra_options = extras
        except Exception:
            backend = None
            extras["serve_backend_warning"] = (
                f"onnxruntime-genai unavailable; preferred EP was {preferred_ep}"
            )
            config.extra_options = extras

    if backend is None:
        try:
            backend = _transformers()
            extras["serve_backend"] = "transformers"
            if source in {SourceFormat.OPENVINO_IR, SourceFormat.ONNX}:
                extras["serve_backend_warning"] = (
                    f"Fell back to transformers for {source.value}; "
                    "install openvino-genai or onnxruntime-genai for native serve"
                )
            config.extra_options = extras
        except Exception as exc:
            raise RuntimeError(
                "No serve backend is available for this artifact. Install transformers "
                "for Hugging Face weights, openvino-genai for OpenVINO IR, "
                "onnxruntime-genai for ONNX, or add llama-server and a GGUF file."
            ) from exc

    if uses_cloud_verify(config):
        from py_worker.ml_core.inference.cloud_verify import wrap_draft_backend

        # Prefix cache on the local draft still helps repeated system prompts;
        # cloud verify itself is not KV-prefix-cached across the API boundary.
        extras["cloud_verify_prefix_note"] = (
            "Local draft may use prefix/prompt cache; cloud verify/rewrite is not prefix-cached"
        )
        config.extra_options = extras
        timeout = float(extras.get("cloud_verify_timeout_s") or 120)
        return wrap_draft_backend(
            backend,
            _cloud_credentials_from_config(config),
            timeout_s=timeout,
        )
    return backend


def _wait_for_port(port: int, timeout: float = 60.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((DEFAULT_SERVE_HOST, port), timeout=0.4):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def _pump_process_output(process: subprocess.Popen[str], log: Callable[[str], None]) -> None:
    assert process.stdout is not None
    for line in process.stdout:
        log(line.rstrip())


def stop_server() -> None:
    global _LIVE
    live = _LIVE
    _LIVE = None
    if _PHASE.state != ServePhase.STOPPED:
        # STARTING / SERVING / FAILED → STOPPED
        if _PHASE.can(ServePhase.STOPPED):
            _PHASE.transition(ServePhase.STOPPED)
        else:
            _PHASE.force(ServePhase.STOPPED)
    if live is None:
        return
    if live.httpd is not None:
        try:
            live.httpd.shutdown()
            live.httpd.server_close()
        except Exception:
            pass
    if live.process is not None and live.process.poll() is None:
        live.process.terminate()
        try:
            live.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            live.process.kill()
    if live.thread is not None and live.thread.is_alive():
        live.thread.join(timeout=2)


def inject_cloud_api_keys(config: InferenceOptimizationConfig, project_config: Any) -> None:
    """Copy in-memory API keys into inference extras for the cloud_verify serve path."""
    if not uses_cloud_verify(config):
        return
    extras = dict(config.extra_options or {})
    extras["openai_api_key"] = getattr(project_config, "openai_api_key", "") or ""
    extras["anthropic_api_key"] = getattr(project_config, "anthropic_api_key", "") or ""
    extras["xai_api_key"] = getattr(project_config, "xai_api_key", "") or ""
    config.extra_options = extras


def start_bound_server(
    model_path: str,
    output_dir: str,
    config: InferenceOptimizationConfig,
    *,
    optimized: bool,
    log: Callable[[str], None] | None = None,
) -> ServeStatus:
    """Bind an already-chosen recipe on the configured serve port."""
    global _LIVE
    logger = log or (lambda _message: None)
    stop_server()
    _PHASE.transition(ServePhase.STARTING)
    port = config.serve_port or DEFAULT_SERVE_PORT
    # Cloud verify needs the built-in proxy so the draft can be rewritten remotely.
    command = [] if uses_cloud_verify(config) else resolve_launch_command(model_path, output_dir, config)
    try:
        if command:
            logger(f"Serving with {Path(command[0]).name} on {serve_url(port)}")
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                shell=False,
                creationflags=_creationflags(),
            )
            pump = threading.Thread(target=_pump_process_output, args=(process, logger), daemon=True)
            pump.start()
            if process.poll() is not None or not _wait_for_port(port, timeout=90):
                output = ""
                if process.stdout is not None:
                    try:
                        output = process.stdout.read()
                    except Exception:
                        output = ""
                if process.poll() is None:
                    process.terminate()
                raise RuntimeError(
                    f"Serve process exited before binding {serve_url(port)}. {output}".strip()
                )
            status = ServeStatus(
                url=serve_url(port),
                port=port,
                engine=config.engine,
                target=config.target,
                optimized=optimized,
                backend=Path(command[0]).name,
                model_path=model_path,
                pid=process.pid,
                detail=" ".join(
                    Path(part).name if index == 0 else part for index, part in enumerate(command)
                ),
            )
            _LIVE = _LiveServer(status=status, process=process, thread=pump, log=logger)
            _PHASE.transition(ServePhase.SERVING)
            logger(f"Model is serving at {status.url}")
            return status

        logger(f"No specialist CLI; starting built-in server on {serve_url(port)}")
        backend = _load_generation_backend(model_path, config)
        httpd = start_builtin_server(DEFAULT_SERVE_HOST, port, backend)

        def _serve() -> None:
            with httpd:
                httpd.serve_forever()

        thread = threading.Thread(target=_serve, daemon=True)
        thread.start()
        if not _wait_for_port(port, timeout=10):
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:
                pass
            raise RuntimeError(f"Built-in server did not bind {serve_url(port)}")
        status = ServeStatus(
            url=serve_url(port),
            port=port,
            engine=config.engine,
            target=config.target,
            optimized=optimized,
            backend="builtin",
            model_path=model_path,
            detail="OpenAI-compatible /v1/chat/completions",
        )
        _LIVE = _LiveServer(status=status, httpd=httpd, thread=thread, log=logger)
        _PHASE.transition(ServePhase.SERVING)
        logger(f"Model is serving at {status.url}")
        return status
    except Exception:
        if _PHASE.state == ServePhase.STARTING:
            _PHASE.transition(ServePhase.FAILED)
            _PHASE.transition(ServePhase.STOPPED)
        raise


def launch_inference_server(
    model_path: str,
    output_dir: str,
    project_config: Any,
    *,
    optimize: bool = False,
    log: Callable[[str], None] | None = None,
) -> ServeStatus:
    """Prepare (optional optimize) and bind the model on the configured serve port."""
    logger = log or (lambda _message: None)
    served_model, config, plan_dir = prepare_serve_model(
        model_path,
        output_dir,
        project_config,
        optimize=optimize,
        log=logger,
    )
    inject_cloud_api_keys(config, project_config)
    if uses_cloud_verify(config):
        logger(
            "Speculative cloud verify enabled: local draft + "
            f"{config.speculative_cloud_provider}:{config.speculative_cloud_model}"
        )
    return start_bound_server(
        served_model, plan_dir, config, optimized=optimize, log=logger
    )


def launch_from_plan(
    plan_dir: str,
    project_config: Any,
    *,
    log: Callable[[str], None] | None = None,
) -> ServeStatus:
    """Start serving from an existing optimize plan without re-planning."""
    import json

    logger = log or (lambda _message: None)
    root = Path(plan_dir)
    plan_path = root / "inference_plan.json" if root.is_dir() else root
    if not plan_path.exists():
        raise FileNotFoundError(f"No inference plan at {plan_path}")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    model_path = str(plan.get("source_model") or "")
    if not model_path:
        raise ValueError("inference plan is missing source_model")
    if plan.get("optimization"):
        restored = InferenceOptimizationConfig.from_dict(plan["optimization"])
        restored.serve_port = (
            int(plan.get("serve_port") or project_config.inference.serve_port)
            or DEFAULT_SERVE_PORT
        )
        project_config.inference = restored
    extras = dict(project_config.inference.extra_options or {})
    extras["optimized"] = True
    project_config.inference.extra_options = extras
    return start_bound_server(
        model_path,
        str(plan_path.parent),
        project_config.inference,
        optimized=True,
        log=logger,
    )


def resolved_model_path(model: Any) -> str:
    from py_worker.ml_core.core.job import ModelSource
    from py_worker.ml_core.core.model_catalog import find_downloaded_model

    if getattr(model, "source", None) == ModelSource.LOCAL:
        return str(model.identifier)
    if getattr(model, "output_path", ""):
        return str(model.output_path)
    return find_downloaded_model(model.identifier) or ""


# Silence unused-import noise if Windows needs the module later.
def _creationflags() -> int:
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return 0
