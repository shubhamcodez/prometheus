"""Shared Qualcomm Hexagon (QNN/HTP) loading for ONNX / ONNX-GenAI models.

One copy of the HTP option block and one loader, used by ``serve.py``, the device
picker in ``devices.py``, the ONNX compile/probe step in ``runner.py``, and
``scripts/probe_genai_npu.py``.

Order of attempts when a QNN NPU device is enumerated:

1. Build an ``onnxruntime_genai.Config`` with the QNN provider + HTP options and ask
   for the NPU hardware device type. If genai reports ``device_type == 'NPU'`` it is used.
2. Otherwise bind an ``onnxruntime.InferenceSession`` to the NPU device with
   ``SessionOptions.add_provider_for_devices`` (this is the bind that works on
   onnxruntime_genai 0.16 / onnxruntime_qnn 2.7). If ``get_providers()`` leads with
   ``QNNExecutionProvider`` a greedy KV-cache decode loop runs on that session.
3. If either NPU step throws or does not bind, fall back to genai on CPU and record a warning.

Limitation: onnxruntime_genai 0.16 ``Config`` has no ``add_provider_for_devices`` and
keeps reporting ``model.device_type == 'CPU'`` even with the QNN options above. The
request is still made (step 1).

NPU execution is only claimed from ORT *node placement*, never from a provider list:

* The QNN EP (HTP) needs static shapes. With the model's dynamic ``batch_size`` /
  ``sequence_length`` / ``past_sequence_length`` dims every ``MatMulNBits`` stays on the CPU EP
  (QNN logs "Unsupported nodes"), so the session is created with
  ``add_free_dimension_override_by_name`` pinning batch=1, seq=1 and a fixed KV length.
* Decode then steps one token at a time over a fixed-size, right-padded KV cache
  (``GroupQueryAttention`` reads the valid length from ``attention_mask``).
* The session is opened with ORT profiling, one warm-up decode step is run and the profile is
  ended (which stops profiling). ``device == "npu"`` is set only when QNN fused nodes ran and
  no ``MatMul*`` / ``Gemm`` node ran on the CPU EP; otherwise the loader falls back to genai CPU.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

QNN_EP = "QNNExecutionProvider"
HTP_PERFORMANCE_MODE = "burst"
DEFAULT_STATIC_PAST = 256  # fixed KV-cache length of the NPU decode session
MATMUL_OPS = {"MatMul", "Gemm", "MatMulNBits", "MatMulInteger", "FusedMatMul", "Conv"}

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"checked": False, "device": None, "error": ""}


def htp_provider_options(backend_path: str | None = None) -> dict[str, str]:
    """The HTP option block shared by every QNN session / genai config."""
    if backend_path is None:
        import onnxruntime_qnn as qnn

        backend_path = qnn.get_qnn_htp_path()
    return {
        "backend_path": str(backend_path),
        "htp_performance_mode": HTP_PERFORMANCE_MODE,
        "enable_htp_fp16_precision": "1",
    }


def register_qnn_provider() -> None:
    """Register the QNN plugin EP library with onnxruntime and (if present) genai."""
    import onnxruntime as ort
    import onnxruntime_qnn as qnn

    library = qnn.get_library_path()
    try:
        ort.register_execution_provider_library(QNN_EP, library)
    except Exception:
        # Already registered in this process is fine; enumeration below is the real check.
        pass
    try:
        import onnxruntime_genai as og

        if hasattr(og, "register_execution_provider_library"):
            og.register_execution_provider_library(QNN_EP, library)
    except Exception:
        pass


def find_qnn_npu_device(*, refresh: bool = False) -> Any | None:
    """Return the enumerated QNN NPU OrtEpDevice, or None. Cached per process."""
    with _LOCK:
        if _STATE["checked"] and not refresh:
            return _STATE["device"]
        _STATE.update(checked=True, device=None, error="")
        try:
            import onnxruntime as ort

            register_qnn_provider()
            _STATE["device"] = next(
                (
                    device
                    for device in ort.get_ep_devices()
                    if device.ep_name == QNN_EP
                    and device.device.type == ort.OrtHardwareDeviceType.NPU
                ),
                None,
            )
        except Exception as exc:
            _STATE["error"] = f"{type(exc).__name__}: {exc}"
        return _STATE["device"]


def qnn_npu_enumerated() -> bool:
    return find_qnn_npu_device() is not None


def qnn_enumeration_error() -> str:
    return str(_STATE.get("error") or "")


def reset_qnn_cache() -> None:
    with _LOCK:
        _STATE.update(checked=False, device=None, error="")


def onnx_model_file(model_path: str) -> Path | None:
    """The .onnx file for a path that is an .onnx file or a folder containing one."""
    path = Path(model_path)
    if path.is_file():
        return path if path.suffix.lower() == ".onnx" else None
    if path.is_dir():
        return next(iter(sorted(path.glob("*.onnx"))), None)
    return None


def has_context_binary(model_path: str) -> bool:
    """Preference hint only: a QNN context-binary package. Never required to choose the NPU."""
    from py_worker.ml_core.inference.devices import detect_htp_ready

    return detect_htp_ready(model_path)


def static_dim_overrides(past_len: int) -> dict[str, int]:
    """Free-dimension names used by ONNX-GenAI exports, pinned for single-token static decode."""
    return {
        "batch_size": 1,
        "sequence_length": 1,
        "past_sequence_length": int(past_len),
        "total_sequence_length": int(past_len) + 1,
    }


def context_cache_path(onnx_path: str | Path, static_past: int | None) -> Path:
    """Where the compiled HTP context model for this ONNX file + static shape lives."""
    import hashlib

    onnx_path = Path(onnx_path)
    stat = onnx_path.stat()
    key = hashlib.sha1(
        f"{onnx_path.resolve()}|{stat.st_size}|{int(stat.st_mtime)}|{static_past}".encode()
    ).hexdigest()[:12]
    root = Path(os.environ.get("FINETUNER_QNN_CTX_DIR") or (Path.home() / ".finetuner" / "qnn_ctx"))
    return root / f"{onnx_path.parent.name}_{key}" / "model_ctx.onnx"


def open_qnn_session(
    onnx_path: str | Path,
    *,
    session_options: Any = None,
    device: Any = None,
    static_past: int | None = None,
    profile_prefix: str | Path | None = None,
    context_cache: bool = False,
):
    """Create an ORT InferenceSession bound to the QNN NPU device (raises on failure).

    ``static_past`` pins the dynamic dims (see :func:`static_dim_overrides`) so the QNN EP can
    take the MatMul subgraphs. ``profile_prefix`` turns on ORT profiling for placement evidence.
    """
    import onnxruntime as ort

    device = device or find_qnn_npu_device()
    if device is None:
        raise RuntimeError(
            "No QNN NPU device is enumerated" + (f" ({qnn_enumeration_error()})" if qnn_enumeration_error() else "")
        )
    options = session_options or ort.SessionOptions()
    options.log_severity_level = 3
    if static_past:
        for name, value in static_dim_overrides(static_past).items():
            options.add_free_dimension_override_by_name(name, value)
    if profile_prefix:
        options.enable_profiling = True
        options.profile_file_prefix = str(profile_prefix)
    source = Path(onnx_path)
    if context_cache:
        # Compiling the HTP graph takes ~45 s; the context binary reloads in ~1 s.
        ctx = context_cache_path(onnx_path, static_past)
        if ctx.is_file():
            source = ctx
        else:
            ctx.parent.mkdir(parents=True, exist_ok=True)
            options.add_session_config_entry("ep.context_enable", "1")
            options.add_session_config_entry("ep.context_file_path", str(ctx))
            options.add_session_config_entry("ep.context_embed_mode", "0")
    options.add_provider_for_devices([device], htp_provider_options())
    return ort.InferenceSession(str(source), sess_options=options)


def summarize_placement(profile_path: str | Path) -> dict[str, Any]:
    """Per-EP node execution tally from an ORT profile (the evidence for NPU execution)."""
    events = json.loads(Path(profile_path).read_text(encoding="utf-8"))
    nodes: dict[str, int] = {}
    cpu_ops: dict[str, int] = {}
    time_us: dict[str, int] = {}
    for event in events:
        if event.get("cat") != "Node" or not str(event.get("name", "")).endswith("_kernel_time"):
            continue
        args = event.get("args", {})
        provider = str(args.get("provider", "?"))
        nodes[provider] = nodes.get(provider, 0) + 1
        time_us[provider] = time_us.get(provider, 0) + int(event.get("dur", 0))
        if provider == "CPUExecutionProvider":
            op = str(args.get("op_name", "?"))
            cpu_ops[op] = cpu_ops.get(op, 0) + 1
    qnn_nodes = nodes.get(QNN_EP, 0)
    cpu_matmul = sum(count for op, count in cpu_ops.items() if op in MATMUL_OPS)
    return {
        "node_events_by_provider": nodes,
        "kernel_time_us_by_provider": time_us,
        "cpu_ops": cpu_ops,
        "qnn_nodes": qnn_nodes,
        "cpu_matmul_nodes": cpu_matmul,
        "on_npu": qnn_nodes > 0 and cpu_matmul == 0,
    }


def session_uses_qnn(session: Any) -> bool:
    providers = list(session.get_providers())
    return bool(providers) and providers[0] == QNN_EP


def build_genai_qnn_config(model_dir: str | Path, device: Any = None):
    """genai Config requesting the QNN provider with the HTP options on the NPU."""
    import onnxruntime_genai as og

    config = og.Config(str(model_dir))
    config.clear_providers()
    config.append_provider("qnn")
    for key, value in htp_provider_options().items():
        config.set_provider_option("qnn", key, value)
    if hasattr(config, "set_decoder_provider_options_hardware_device_type"):
        config.set_decoder_provider_options_hardware_device_type("qnn", "npu")
    # Forward-compat: newer genai builds may accept the same device bind as ORT sessions.
    if device is not None and hasattr(config, "add_provider_for_devices"):
        config.add_provider_for_devices([device], htp_provider_options())
    return config


@dataclass
class OnnxLoad:
    """Result of loading an ONNX / ONNX-GenAI model."""

    generate: Callable[[str, int], str]
    runtime: str  # "onnxruntime_genai" | "onnxruntime_session"
    device: str  # what the evidence says ran it: "npu" or "cpu"
    providers: list[str] = field(default_factory=list)
    genai_device_type: str = ""
    npu_enumerated: bool = False
    npu_requested: bool = False
    context_binary: bool = False
    warnings: list[str] = field(default_factory=list)
    model: Any = None
    tokenizer: Any = None
    placement: dict[str, Any] = field(default_factory=dict)
    static_past: int = 0

    def evidence(self) -> str:
        return (
            f"runtime={self.runtime} device={self.device} providers={self.providers} "
            f"genai_device_type={self.genai_device_type or 'n/a'} "
            f"npu_enumerated={self.npu_enumerated} context_binary_hint={self.context_binary} "
            f"qnn_nodes={self.placement.get('qnn_nodes', 'n/a')} "
            f"cpu_matmul_nodes={self.placement.get('cpu_matmul_nodes', 'n/a')}"
        )


class _TokenizerAdapter:
    def __init__(self, encode: Callable[[str], list[int]], decode: Callable[[list[int]], str]) -> None:
        self.encode = encode
        self.decode = decode


def _make_tokenizer(model_dir: Path, genai_model: Any) -> tuple[_TokenizerAdapter, bool]:
    """Prefer the standalone tokenizers lib so the genai model can be released.

    Returns (adapter, needs_genai_model).
    """
    tokenizer_json = model_dir / "tokenizer.json"
    if tokenizer_json.is_file():
        try:
            from tokenizers import Tokenizer

            tok = Tokenizer.from_file(str(tokenizer_json))
            return (
                _TokenizerAdapter(
                    lambda text: list(tok.encode(text, add_special_tokens=False).ids),
                    lambda ids: tok.decode(list(ids), skip_special_tokens=True),
                ),
                False,
            )
        except Exception:
            pass
    import onnxruntime_genai as og

    tok = og.Tokenizer(genai_model)
    return (
        _TokenizerAdapter(
            lambda text: list(tok.encode(text)),
            lambda ids: tok.decode(list(ids)),
        ),
        True,
    )


def _eos_ids(model_dir: Path) -> set[int]:
    import json

    try:
        payload = json.loads((model_dir / "genai_config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    eos = payload.get("model", {}).get("eos_token_id", [])
    if isinstance(eos, int):
        return {eos}
    return {int(item) for item in eos}


def _session_generate_fn(
    session: Any,
    model_dir: Path,
    tokenizer: _TokenizerAdapter,
    *,
    static_past: int | None = None,
) -> Callable[[str, int], str]:
    """Greedy KV-cache decode on an ORT session (used when it is the session that binds the NPU).

    With ``static_past`` the session has fixed shapes (seq=1, KV length ``static_past``): the
    prompt is fed one token at a time and the cache stays right-padded, with ``attention_mask``
    marking the valid prefix (``GroupQueryAttention`` derives its valid length from it).
    """
    import numpy as np

    # Read-only reuse of the NPU trainer's genai_config reader; training code is untouched.
    from py_worker.ml_core.training.npu.runtime import load_spec

    spec = load_spec(model_dir)
    eos = _eos_ids(model_dir)
    input_types = {item.name: item.type for item in session.get_inputs()}
    cache_dtype = np.float16 if "float16" in input_types.get(spec.past_key % 0, "") else np.float32
    output_names = {item.name for item in session.get_outputs()}
    present_key = "present.%d.key"
    present_value = "present.%d.value"
    if present_key % 0 not in output_names:
        present_key = present_key.replace("present", "present_key_values")
        present_value = present_value.replace("present", "present_key_values")
    fetch = [spec.logits_name]
    for layer in range(spec.num_layers):
        fetch.extend([present_key % layer, present_value % layer])
    lock = threading.Lock()

    def _fresh_cache(length: int) -> dict[str, Any]:
        empty = np.zeros((1, spec.num_kv_heads, length, spec.head_dim), dtype=cache_dtype)
        cache = {}
        for layer in range(spec.num_layers):
            cache[spec.past_key % layer] = empty
            cache[spec.past_value % layer] = empty
        return cache

    def generate_static(prompt: str, max_tokens: int) -> str:
        assert static_past is not None
        ids = tokenizer.encode(prompt)
        if not ids:
            return ""
        budget = max(1, int(max_tokens))
        ids = ids[-max(1, static_past - 1) :]  # keep the tail of an over-long prompt
        past = _fresh_cache(static_past)
        generated: list[int] = []
        valid = 0  # tokens whose K/V are in the cache
        pending = list(ids)
        while valid < static_past:
            token = pending.pop(0)
            mask = np.zeros((1, static_past + 1), dtype=np.int64)
            mask[0, : valid + 1] = 1
            feeds = {
                spec.input_ids_name: np.asarray([[token]], dtype=np.int64),
                spec.attention_mask_name: mask,
                **past,
            }
            outputs = session.run(fetch, feeds)
            valid += 1
            for layer in range(spec.num_layers):
                # present is static_past+1 long; the new K/V sits at index ``valid - 1``.
                past[spec.past_key % layer] = outputs[1 + 2 * layer][:, :, :static_past, :]
                past[spec.past_value % layer] = outputs[2 + 2 * layer][:, :, :static_past, :]
            if pending:
                continue  # still prefilling the prompt
            next_id = int(np.argmax(outputs[0][0, -1]))
            if next_id in eos:
                break
            generated.append(next_id)
            if len(generated) >= budget:
                break
            pending.append(next_id)
        return tokenizer.decode(generated)

    def generate_dynamic(prompt: str, max_tokens: int) -> str:
        ids = tokenizer.encode(prompt)
        if not ids:
            return ""
        past = _fresh_cache(0)
        generated: list[int] = []
        step_ids = np.asarray([ids], dtype=np.int64)
        total = len(ids)
        for _ in range(max(1, int(max_tokens))):
            feeds = {
                spec.input_ids_name: step_ids,
                spec.attention_mask_name: np.ones((1, total), dtype=np.int64),
                **past,
            }
            outputs = session.run(fetch, feeds)
            next_id = int(np.argmax(outputs[0][0, -1]))
            if next_id in eos:
                break
            generated.append(next_id)
            for layer in range(spec.num_layers):
                past[spec.past_key % layer] = outputs[1 + 2 * layer]
                past[spec.past_value % layer] = outputs[2 + 2 * layer]
            step_ids = np.asarray([[next_id]], dtype=np.int64)
            total += 1
        return tokenizer.decode(generated)

    inner = generate_static if static_past else generate_dynamic

    def generate(prompt: str, max_tokens: int) -> str:
        with lock:
            return inner(prompt, max_tokens)

    return generate


def _genai_generate_fn(og: Any, model: Any, tokenizer: Any) -> Callable[[str, int], str]:
    def generate(prompt: str, max_tokens: int) -> str:
        params = og.GeneratorParams(model)
        params.set_search_options(max_length=max_tokens)
        generator = og.Generator(model, params)
        generator.append_tokens(tokenizer.encode(prompt))
        while not generator.is_done():
            generator.generate_next_token()
        return tokenizer.decode(generator.get_sequence(0))

    return generate


def load_onnx_model(
    model_path: str,
    *,
    prefer_npu: bool = True,
    log: Callable[[str], None] | None = None,
) -> OnnxLoad:
    """Load an ONNX-GenAI model, using the QNN NPU when one is enumerated.

    Raises only when even the CPU load fails. NPU failures become ``warnings``.
    """
    import onnxruntime_genai as og

    logger = log or (lambda _message: None)
    path = Path(model_path)
    model_dir = path.parent if path.is_file() else path
    warnings: list[str] = []
    npu = find_qnn_npu_device() if prefer_npu else None
    if prefer_npu and npu is None and qnn_enumeration_error():
        warnings.append(f"QNN NPU enumeration failed: {qnn_enumeration_error()}")
    hint = has_context_binary(str(model_dir))
    genai_model: Any = None
    genai_type = ""

    def _result(**kwargs: Any) -> OnnxLoad:
        return OnnxLoad(
            npu_enumerated=npu is not None,
            npu_requested=prefer_npu and npu is not None,
            context_binary=hint,
            warnings=warnings,
            genai_device_type=genai_type,
            **kwargs,
        )

    if npu is not None:
        # 1. genai Config with the HTP options.
        try:
            genai_model = og.Model(build_genai_qnn_config(model_dir, npu))
            genai_type = str(getattr(genai_model, "device_type", "") or "")
            logger(f"genai QNN config requested; model.device_type={genai_type or 'unknown'}")
            if "NPU" in genai_type.upper():
                tokenizer = og.Tokenizer(genai_model)
                return _result(
                    generate=_genai_generate_fn(og, genai_model, tokenizer),
                    runtime="onnxruntime_genai",
                    device="npu",
                    providers=[],  # genai does not expose a provider list; device_type is the evidence
                    model=genai_model,
                    tokenizer=tokenizer,
                )
            warnings.append(
                f"onnxruntime-genai reported device_type={genai_type or 'unknown'} for the QNN config; "
                "binding the NPU through an ORT session instead"
            )
        except Exception as exc:
            genai_model = None
            warnings.append(f"genai QNN config failed ({type(exc).__name__}: {exc})")

        # 2. ORT session bound with add_provider_for_devices, static shapes, placement-verified.
        onnx_file = onnx_model_file(model_path)
        if onnx_file is not None and (model_dir / "genai_config.json").is_file():
            session = None
            try:
                static_past = int(
                    os.environ.get("FINETUNER_NPU_STATIC_PAST", "") or DEFAULT_STATIC_PAST
                )
                keep_profile = os.environ.get("FINETUNER_NPU_PROFILE_DIR", "").strip()
                profile_dir = Path(keep_profile) if keep_profile else Path(tempfile.mkdtemp(prefix="qnn_prof_"))
                profile_dir.mkdir(parents=True, exist_ok=True)
                session = open_qnn_session(
                    onnx_file,
                    device=npu,
                    static_past=static_past,
                    profile_prefix=profile_dir / "ort_profile",
                    context_cache=os.environ.get("FINETUNER_QNN_CONTEXT_CACHE", "1") != "0",
                )
                providers = list(session.get_providers())
                if session_uses_qnn(session):
                    tokenizer, needs_genai = _make_tokenizer(model_dir, genai_model)
                    generate = _session_generate_fn(session, model_dir, tokenizer, static_past=static_past)
                    # One warm-up decode step under the profiler, then end profiling (stops it).
                    generate("Hello", 1)
                    profile_file = Path(session.end_profiling())
                    placement = summarize_placement(profile_file)
                    placement["profile_file"] = str(profile_file)
                    placement["static_past"] = static_past
                    if not keep_profile:
                        profile_file.unlink(missing_ok=True)
                    logger(
                        f"QNN session providers={providers} qnn_nodes={placement['qnn_nodes']} "
                        f"cpu_matmul_nodes={placement['cpu_matmul_nodes']}"
                    )
                    if placement["on_npu"]:
                        keep = genai_model if needs_genai else None
                        return _result(
                            generate=generate,
                            runtime="onnxruntime_session",
                            device="npu",
                            providers=providers,
                            model=(session, keep),
                            tokenizer=tokenizer,
                            placement=placement,
                            static_past=static_past,
                        )
                    warnings.append(
                        "QNN session bound but nodes did not run on the NPU "
                        f"(qnn_nodes={placement['qnn_nodes']}, cpu_matmul_nodes={placement['cpu_matmul_nodes']}, "
                        f"cpu_ops={placement['cpu_ops']}); using CPU"
                    )
                else:
                    warnings.append(f"NPU session did not bind QNN (providers={providers}); using CPU")
            except Exception as exc:
                warnings.append(
                    f"QNN NPU session creation failed ({type(exc).__name__}: {exc}); falling back to CPU"
                )
            session = None
        else:
            warnings.append("No .onnx file plus genai_config.json to bind; falling back to CPU")

    # 3. CPU genai (reuse the model from step 1 when it already loaded on CPU).
    if genai_model is None:
        genai_model = og.Model(str(model_dir))
        genai_type = str(getattr(genai_model, "device_type", "") or genai_type)
    tokenizer = og.Tokenizer(genai_model)
    for warning in warnings:
        logger(f"warning: {warning}")
    return _result(
        generate=_genai_generate_fn(og, genai_model, tokenizer),
        runtime="onnxruntime_genai",
        device="cpu",
        providers=[],  # genai does not expose a provider list; device_type is the evidence
        model=genai_model,
        tokenizer=tokenizer,
    )
