"""Choose where a local model runs: NPU > TPU > GPU > CPU, for every vendor.

``hardware.py`` lists the devices. This module adds which runtimes this PC
has, maps each device to the backends Prometheus can start, ranks them, and
remembers failures so the next load moves on to the next backend.

Backends and the weights each one loads:

* Qualcomm Hexagon NPU: GenieX (QNN HTP llama.cpp backend), GGUF or an AI Hub
  ``qairt`` bundle. GenieX also drives the Adreno GPU (OpenCL).
* Intel NPU / Arc GPU: OpenVINO Model Server, OpenVINO IR (int4 channel-wise
  for the NPU). Intel GPU on llama.cpp uses SYCL, then Vulkan.
* AMD Ryzen AI NPU: Lemonade Server (ONNX Runtime GenAI + VitisAI EP), an
  AMD hybrid ONNX build. AMD GPU on llama.cpp uses HIP/ROCm, then Vulkan.
* NVIDIA GPU: llama.cpp CUDA, then Vulkan.
* Apple: llama.cpp Metal. The Neural Engine has no LLM engine here.
* Google Edge TPU (Coral): detected and ranked, but it cannot hold a chat
  LLM (8 MB on-chip SRAM, int8 TFLite only), so the chain moves on.
* CPU: llama.cpp CPU build. Always last, always present.

``verified`` marks the paths that have run on real hardware. Everything
else is implemented from the vendor docs and is marked unverified in
Settings and in issues.md.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import platform
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("prometheus.accelerators")

TIERS = ("npu", "tpu", "gpu", "cpu")
FAIL_TTL_SEC = 24 * 3600
_RUNTIME_TTL_SEC = 600
_LOCK = threading.Lock()
_RUNTIME_CACHE: tuple[float, dict[str, Any]] | None = None

# One row per way of running a chat model. ``rank`` orders rows inside a tier.
BACKENDS: dict[str, dict[str, Any]] = {
    "qnn-npu": {
        "label": "Qualcomm Hexagon NPU (GenieX, QNN HTP)",
        "kind": "npu",
        "vendors": ("qualcomm",),
        "engine": "geniex",
        "compute": "npu",
        "artifact": "gguf",
        "formats": ("qairt", "gguf"),
        "platforms": ("win32-arm64", "linux-arm64"),
        "runtime": "geniex",
        "rank": 0,
        "verified": True,
    },
    "qnn-hybrid": {
        "label": "Qualcomm Hexagon NPU + CPU (GenieX hybrid)",
        "kind": "npu",
        "vendors": ("qualcomm",),
        "engine": "geniex",
        "compute": "hybrid",
        "artifact": "gguf",
        "platforms": ("win32-arm64", "linux-arm64"),
        "runtime": "geniex",
        "rank": 1,
        "verified": True,
    },
    "intel-npu-openvino": {
        "label": "Intel NPU (OpenVINO Model Server)",
        "kind": "npu",
        "vendors": ("intel",),
        "engine": "ovms",
        "target_device": "NPU",
        "artifact": "openvino-ir",
        "platforms": ("win32-x64", "linux-x64"),
        "runtime": "ovms",
        "rank": 2,
        "verified": False,
    },
    "amd-npu-ryzenai": {
        "label": "AMD Ryzen AI NPU (Lemonade, ONNX Runtime GenAI + VitisAI)",
        "kind": "npu",
        "vendors": ("amd",),
        "engine": "lemonade",
        "artifact": "onnx-hybrid",
        "platforms": ("win32-x64",),
        "runtime": "lemonade",
        "rank": 3,
        "verified": False,
    },
    "apple-ane": {
        "label": "Apple Neural Engine",
        "kind": "npu",
        "vendors": ("apple",),
        "engine": "none",
        "artifact": "coreml",
        "platforms": ("darwin-arm64",),
        "runtime": "none",
        "rank": 4,
        "verified": False,
        "unusable": "No Core ML LLM engine is bundled; Apple Silicon runs on Metal instead.",
    },
    "edge-tpu": {
        "label": "Google Edge TPU (Coral)",
        "kind": "tpu",
        "vendors": ("google",),
        "engine": "none",
        "artifact": "tflite-edgetpu",
        "platforms": ("win32-x64", "linux-x64", "linux-arm64", "darwin-arm64", "darwin-x64"),
        "runtime": "edgetpu",
        "rank": 0,
        "verified": False,
        "unusable": "The Edge TPU has 8 MB of on-chip memory and runs int8 TFLite models; it cannot hold a chat LLM.",
    },
    "cuda": {
        "label": "NVIDIA GPU (llama.cpp CUDA)",
        "kind": "gpu",
        "vendors": ("nvidia",),
        "engine": "llama_server",
        "artifact": "gguf",
        "assets": {
            "win32-x64": ["win-cuda-12.4-x64", "win-cuda-13", "win-cuda"],
            "linux-x64": ["ubuntu-cuda"],
        },
        "ngl": 99,
        "runtime": "nvidia",
        "discrete_only": True,
        "rank": 0,
        "verified": False,
    },
    "rocm": {
        "label": "AMD GPU (llama.cpp HIP/ROCm)",
        "kind": "gpu",
        "vendors": ("amd",),
        "engine": "llama_server",
        "artifact": "gguf",
        "assets": {"win32-x64": ["win-hip-radeon-x64", "win-hip"], "linux-x64": ["ubuntu-rocm", "ubuntu-hip"]},
        "ngl": 99,
        "runtime": "rocm",
        "rank": 1,
        "verified": False,
    },
    "intel-gpu-openvino": {
        "label": "Intel GPU (OpenVINO Model Server)",
        "kind": "gpu",
        "vendors": ("intel",),
        "engine": "ovms",
        "target_device": "GPU",
        "artifact": "openvino-ir",
        "platforms": ("win32-x64", "linux-x64"),
        "runtime": "ovms",
        "rank": 2,
        "verified": False,
    },
    "sycl": {
        "label": "Intel GPU (llama.cpp SYCL)",
        "kind": "gpu",
        "vendors": ("intel",),
        "engine": "llama_server",
        "artifact": "gguf",
        "assets": {"win32-x64": ["win-sycl-x64"], "linux-x64": ["ubuntu-sycl"]},
        "ngl": 99,
        "runtime": "none",
        "rank": 3,
        "verified": False,
    },
    "vulkan": {
        "label": "GPU (llama.cpp Vulkan)",
        "kind": "gpu",
        "vendors": ("nvidia", "amd", "intel"),
        "engine": "llama_server",
        "artifact": "gguf",
        "assets": {"win32-x64": ["win-vulkan-x64"], "linux-x64": ["ubuntu-vulkan-x64"]},
        "ngl": 99,
        "runtime": "vulkan",
        "rank": 4,
        "verified": False,
    },
    "geniex-gpu": {
        "label": "Qualcomm Adreno GPU (GenieX OpenCL)",
        "kind": "gpu",
        "vendors": ("qualcomm",),
        "engine": "geniex",
        "compute": "gpu",
        "artifact": "gguf",
        "platforms": ("win32-arm64", "linux-arm64"),
        "runtime": "geniex",
        "rank": 5,
        "verified": True,
    },
    "opencl-adreno": {
        "label": "Qualcomm Adreno GPU (llama.cpp OpenCL)",
        "kind": "gpu",
        "vendors": ("qualcomm",),
        "engine": "llama_server",
        "artifact": "gguf",
        "assets": {"win32-arm64": ["win-opencl-adreno-arm64"]},
        "ngl": 99,
        # Stock Adreno OpenCL cannot reserve one ~2 GiB buffer (QA log, build 3).
        "max_model_gb": 1.8,
        "runtime": "none",
        "rank": 6,
        "verified": False,
    },
    "metal": {
        "label": "Apple GPU (llama.cpp Metal)",
        "kind": "gpu",
        "vendors": ("apple",),
        "engine": "llama_server",
        "artifact": "gguf",
        "assets": {"darwin-arm64": ["macos-arm64"]},
        "ngl": 99,
        "runtime": "none",
        "rank": 7,
        "verified": False,
    },
    "cpu": {
        "label": "CPU (llama.cpp)",
        "kind": "cpu",
        "vendors": ("cpu",),
        "engine": "llama_server",
        "artifact": "gguf",
        "assets": {
            "win32-arm64": ["win-cpu-arm64"],
            "win32-x64": ["win-cpu-x64"],
            "linux-x64": ["ubuntu-cpu-x64", "ubuntu-x64"],
            "linux-arm64": ["ubuntu-cpu-arm64", "bin-ubuntu"],
            "darwin-arm64": ["macos-arm64"],
            "darwin-x64": ["macos-x64"],
        },
        "ngl": 0,
        "runtime": "none",
        "rank": 0,
        "verified": True,
    },
}

# Backends that "auto" never picks on its own (manual override only).
MANUAL_ONLY = frozenset({"qnn-hybrid"})


# Builds of catalog models for the non-GGUF engines (Hugging Face repos).
ARTIFACTS: dict[str, dict[str, str]] = {
    "llama32-1b-q4": {"onnx-hybrid": "amd/Llama-3.2-1B-Instruct-awq-g128-int4-asym-fp16-onnx-hybrid"},
    "qwen25-1.5b-q4": {"onnx-hybrid": "amd/Qwen2.5-1.5B-Instruct-awq-uint4-asym-g128-lmhead-g32-fp16-onnx-hybrid"},
    "qwen25-3b-q4": {"onnx-hybrid": "amd/Qwen2.5-3B-Instruct-awq-uint4-asym-g128-lmhead-g32-fp16-onnx-hybrid"},
    "phi35-mini-q4": {
        "openvino-ir": "OpenVINO/Phi-3.5-mini-instruct-int4-cw-ov",
        "onnx-hybrid": "amd/Phi-3.5-mini-instruct-awq-g128-int4-asym-fp16-onnx-hybrid",
    },
    "qwen25-7b-q4": {"onnx-hybrid": "amd/Qwen2.5-7B-Instruct-awq-uint4-asym-g128-lmhead-g32-fp16-onnx-hybrid"},
    "llama31-8b-q4": {"onnx-hybrid": "amd/Llama-3.1-8B-Instruct-awq-asym-uint4-g128-lmhead-onnx-hybrid"},
}


def model_artifacts(entry: dict[str, Any], kind: str = "gguf") -> dict[str, Any]:
    """Weight formats one catalog model has: gguf on disk, qairt bundle, ONNX, OpenVINO IR."""
    out: dict[str, Any] = {}
    if str(entry.get("runtime") or "") == "qairt" or str(entry.get("quant") or "") == "qairt" or kind == "geniex":
        out["qairt"] = str(entry.get("repo_id") or "")
    else:
        out["gguf"] = True
    out.update(ARTIFACTS.get(str(entry.get("id") or ""), {}))
    out.update(entry.get("artifacts") or {})
    return out


def platform_key(os_name: str | None = None, arch: str | None = None) -> str:
    os_name = os_name or sys.platform
    if os_name.startswith("linux"):
        os_name = "linux"
    machine = (arch or platform.machine() or "").lower()
    if machine in ("arm64", "aarch64"):
        machine = "arm64"
    elif machine in ("amd64", "x86_64", "x64"):
        machine = "x64"
    return f"{os_name}-{machine}"


def backend_platforms(backend: dict[str, Any]) -> tuple[str, ...]:
    if backend.get("platforms"):
        return tuple(backend["platforms"])
    return tuple((backend.get("assets") or {}).keys())


# ---------------------------------------------------------------- runtimes


def _which(*names: str) -> str:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return ""


def _sys32(name: str) -> bool:
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    return (Path(root) / "System32" / name).is_file()


def _any_path(*paths: str) -> bool:
    return any(Path(p).exists() for p in paths)


def _ort_providers() -> list[str]:
    if importlib.util.find_spec("onnxruntime") is None:
        return []
    try:
        import onnxruntime  # type: ignore

        return list(onnxruntime.get_available_providers())
    except Exception:
        return []


def probe_runtimes(*, refresh: bool = False) -> dict[str, Any]:
    """Which engines and drivers this PC has. Cheap file and PATH checks only."""
    global _RUNTIME_CACHE
    with _LOCK:
        if not refresh and _RUNTIME_CACHE and time.time() - _RUNTIME_CACHE[0] < _RUNTIME_TTL_SEC:
            return dict(_RUNTIME_CACHE[1])
    win = sys.platform == "win32"
    out: dict[str, Any] = {}
    try:
        from agents.geniex_bin import available as gx_available, supported_platform

        out["geniex"] = bool(supported_platform())
        out["geniex_installed"] = bool(gx_available())
    except Exception:
        out["geniex"] = False
        out["geniex_installed"] = False
    out["nvidia"] = bool(_which("nvidia-smi")) or (win and _sys32("nvcuda.dll")) or _any_path("/dev/nvidiactl")
    out["rocm"] = (
        bool(_which("hipInfo", "rocminfo", "amd-smi"))
        or (win and (_sys32("amdhip64.dll") or _sys32("amdhip64_6.dll") or _sys32("amdhip64_7.dll")))
        or _any_path("/opt/rocm", "/dev/kfd")
    )
    out["vulkan"] = (win and _sys32("vulkan-1.dll")) or _any_path(
        "/usr/lib/x86_64-linux-gnu/libvulkan.so.1", "/usr/lib/aarch64-linux-gnu/libvulkan.so.1", "/usr/lib/libvulkan.so.1"
    )
    out["ovms"] = bool(os.environ.get("PROMETHEUS_OVMS") or _which("ovms"))
    out["lemonade"] = bool(os.environ.get("PROMETHEUS_LEMONADE") or _which("lemonade-server", "lemonade-server-dev"))
    out["edgetpu"] = (win and _sys32("edgetpu.dll")) or _any_path(
        "/usr/lib/x86_64-linux-gnu/libedgetpu.so.1", "/usr/lib/aarch64-linux-gnu/libedgetpu.so.1"
    )
    out["ort_providers"] = _ort_providers()
    out["none"] = True
    with _LOCK:
        _RUNTIME_CACHE = (time.time(), dict(out))
    return out


# ---------------------------------------------------------------- failures


def _state_path() -> Path:
    from config import data_root

    return data_root() / "accelerator-state.json"


def read_state() -> dict[str, Any]:
    try:
        path = _state_path()
        if path.is_file() and path.stat().st_size < 256_000:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _write_state(data: dict[str, Any]) -> None:
    try:
        _state_path().write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        log.debug("could not save accelerator state", exc_info=True)


def record_failure(backend_id: str, error: Any, *, model_id: str = "") -> None:
    text = str(error or "")[-600:]
    log.warning("accelerator %s failed for %s: %s", backend_id, model_id or "model", text)
    with _LOCK:
        data = read_state()
        fails = dict(data.get("failures") or {})
        fails[backend_id] = {"error": text, "at": time.time(), "model_id": model_id}
        data["failures"] = fails
        _write_state(data)


def record_success(backend_id: str, *, model_id: str = "", detail: str = "") -> None:
    log.info("accelerator %s ready for %s %s", backend_id, model_id or "model", detail)
    with _LOCK:
        data = read_state()
        fails = dict(data.get("failures") or {})
        fails.pop(backend_id, None)
        data["failures"] = fails
        data["active"] = {"backend": backend_id, "model_id": model_id, "at": time.time(), "detail": detail}
        _write_state(data)


def clear_failures() -> None:
    with _LOCK:
        data = read_state()
        data["failures"] = {}
        _write_state(data)


def recent_failures(state: dict[str, Any] | None = None, now: float | None = None) -> dict[str, dict[str, Any]]:
    now = time.time() if now is None else now
    fails = (state if state is not None else read_state()).get("failures") or {}
    return {k: v for k, v in fails.items() if isinstance(v, dict) and now - float(v.get("at") or 0) < FAIL_TTL_SEC}


# ---------------------------------------------------------------- ranking


def _device_matches(backend: dict[str, Any], device: dict[str, Any]) -> bool:
    if str(device.get("kind") or "") != backend["kind"]:
        return False
    vendor = str(device.get("vendor") or "").lower()
    if vendor not in backend["vendors"]:
        return False
    if backend.get("discrete_only") and device.get("memory_shared"):
        return False
    return True


def candidates(
    devices: list[dict[str, Any]],
    runtimes: dict[str, Any],
    *,
    plat: str | None = None,
    model_gb: float | None = None,
    artifacts: dict[str, Any] | None = None,
    failures: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Every backend that matches a device here, ranked best first.

    ``artifacts`` lists the weight formats the chosen model has (``gguf`` is
    the catalog default). A row is ``runnable`` only when the platform, the
    runtime, and the weights all fit and it has not failed recently.
    """
    plat = plat or platform_key()
    artifacts = artifacts or {"gguf": True}
    failures = failures or {}
    rows: list[dict[str, Any]] = []
    cpu_device = {"kind": "cpu", "vendor": "cpu", "name": "CPU", "memory_shared": True}
    pool = list(devices or []) + [cpu_device]
    for bid, backend in BACKENDS.items():
        matched = [d for d in pool if _device_matches(backend, d)]
        if not matched:
            continue
        device = sorted(matched, key=lambda d: (bool(d.get("memory_shared")), -(float(d.get("memory_gb") or 0))))[0]
        reasons: list[str] = []
        if plat not in backend_platforms(backend):
            reasons.append(f"not built for {plat}")
        if backend.get("unusable"):
            reasons.append(backend["unusable"])
        runtime = backend.get("runtime") or "none"
        if not runtimes.get(runtime):
            reasons.append(_missing_runtime_text(runtime))
        formats = tuple(backend.get("formats") or (backend.get("artifact") or "gguf",))
        fmt = next((f for f in formats if artifacts.get(f)), formats[0])
        if backend["engine"] != "none" and not artifacts.get(fmt):
            reasons.append(f"this model has no {fmt} build")
        limit = backend.get("max_model_gb")
        if limit and model_gb and model_gb > float(limit):
            reasons.append(f"model is {model_gb:.1f} GB; this backend holds up to {limit} GB")
        fail = failures.get(bid)
        if fail:
            reasons.append("failed recently: " + str(fail.get("error") or "")[:160])
        rows.append(
            {
                "id": bid,
                "label": backend["label"],
                "kind": backend["kind"],
                "vendor": device.get("vendor"),
                "device": device.get("name"),
                "engine": backend["engine"],
                "artifact": fmt,
                "artifact_ref": artifacts.get(fmt) if isinstance(artifacts.get(fmt), str) else None,
                "compute": backend.get("compute"),
                "ngl": backend.get("ngl"),
                "assets": list((backend.get("assets") or {}).get(plat) or []),
                "target_device": backend.get("target_device"),
                "verified": bool(backend.get("verified")),
                "auto": bid not in MANUAL_ONLY,
                "runnable": not reasons,
                "reason": "; ".join(reasons),
                "_order": (TIERS.index(backend["kind"]), bool(device.get("memory_shared")) and backend["kind"] == "gpu", backend["rank"]),
            }
        )
    rows.sort(key=lambda r: r["_order"])
    for r in rows:
        r.pop("_order", None)
    return rows


def _missing_runtime_text(runtime: str) -> str:
    return {
        "geniex": "GenieX runs on Windows/Linux ARM64 only",
        "nvidia": "NVIDIA driver not found",
        "rocm": "AMD HIP/ROCm runtime not found",
        "vulkan": "Vulkan loader not found",
        "ovms": "OpenVINO Model Server (ovms) is not installed",
        "lemonade": "Lemonade Server (Ryzen AI) is not installed",
        "edgetpu": "Edge TPU runtime not installed",
    }.get(runtime, f"{runtime} runtime missing")


def get_override() -> str:
    try:
        from config import _merged_config

        value = str(((_merged_config().get("models") or {}).get("local_accelerator")) or "auto").strip()
    except Exception:
        value = "auto"
    return value if value in BACKENDS else "auto"


def set_override(value: str) -> str:
    text = (value or "auto").strip()
    if text != "auto" and text not in BACKENDS:
        raise ValueError(f"Unknown accelerator: {text}")
    from config import _load_settings_for_update, _write_merged_yaml

    raw = _load_settings_for_update()
    if raw is None:
        raise RuntimeError("Settings file could not be read.")
    models = dict(raw.get("models") or {})
    models["local_accelerator"] = None if text == "auto" else text
    raw["models"] = models
    _write_merged_yaml(raw)
    if text != "auto":
        # A manual pick is a fresh try even if it failed before.
        with _LOCK:
            data = read_state()
            fails = dict(data.get("failures") or {})
            fails.pop(text, None)
            data["failures"] = fails
            _write_state(data)
    return text


def plan(
    hw: dict[str, Any] | None = None,
    *,
    override: str | None = None,
    model_gb: float | None = None,
    artifacts: dict[str, Any] | None = None,
    runtimes: dict[str, Any] | None = None,
    plat: str | None = None,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ranked candidates plus the load order (override first, CPU last)."""
    if hw is None:
        from agents.hardware import hardware_snapshot

        hw = hardware_snapshot(refresh=False)
    runtimes = runtimes if runtimes is not None else probe_runtimes()
    state = state if state is not None else read_state()
    override = get_override() if override is None else (override or "auto")
    failures = recent_failures(state)
    if override != "auto":
        failures = {k: v for k, v in failures.items() if k != override}
    rows = candidates(
        list(hw.get("devices") or []),
        runtimes,
        plat=plat,
        model_gb=model_gb,
        artifacts=artifacts,
        failures=failures,
    )
    order = [r for r in rows if r["runnable"] and r["auto"]]
    note = ""
    if override != "auto":
        pick = next((r for r in rows if r["id"] == override), None)
        if pick and pick["runnable"]:
            order = [pick] + [r for r in order if r["id"] != override]
        else:
            why = pick["reason"] if pick else "no matching device on this PC"
            note = f"{BACKENDS[override]['label']} cannot run here ({why}); using automatic choice."
    if not any(r["id"] == "cpu" for r in order):
        cpu = next((r for r in rows if r["id"] == "cpu"), None)
        if cpu and cpu["runnable"]:
            order.append(cpu)
    active = (state.get("active") or {}) if isinstance(state, dict) else {}
    return {
        "platform": plat or platform_key(),
        "override": override,
        "override_note": note,
        "chosen": order[0]["id"] if order else "cpu",
        "chosen_label": order[0]["label"] if order else BACKENDS["cpu"]["label"],
        "order": [r["id"] for r in order],
        "candidates": rows,
        "active": active,
        "runtimes": {k: v for k, v in runtimes.items() if k != "none"},
        "options": [{"id": "auto", "label": "Automatic (best available)"}]
        + [{"id": r["id"], "label": r["label"], "runnable": r["runnable"], "reason": r["reason"]} for r in rows],
    }


def run_chain(
    order: list[dict[str, Any]],
    attempt: Callable[[dict[str, Any]], Any],
    *,
    model_id: str = "",
) -> tuple[dict[str, Any], Any]:
    """Try each backend in order. A failure is logged, remembered, and skipped."""
    errors: list[str] = []
    for row in order:
        try:
            result = attempt(row)
        except Exception as exc:  # noqa: BLE001 - every failure falls through
            record_failure(row["id"], f"{type(exc).__name__}: {exc}", model_id=model_id)
            errors.append(f"{row['id']}: {exc}")
            continue
        record_success(row["id"], model_id=model_id)
        return row, result
    raise RuntimeError("No local accelerator could load this model. " + " | ".join(errors)[-1500:])