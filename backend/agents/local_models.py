"""Recommend, download (Hugging Face), and load local open-source chat models."""
from __future__ import annotations

import contextvars
import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Optional

from agents.hardware import hardware_snapshot
from agents.lifecycles.model_job import LocalModelJobStatus
from agents.local_endpoint import EXTERNAL_MODEL_ID, normalize_endpoint, probe_endpoint
from config import data_root

# Single-file GGUF where possible (bartowski / HuggingFaceTB). min_vram includes KV + runtime slop.
# Keep a wide size range: tiny/small for weak PCs, mid for typical GPUs, a few large for high-end.
CATALOG: list[dict[str, Any]] = [
    {
        "id": "smollm2-360m-q8",
        "name": "SmolLM2 360M Instruct (Q8)",
        "license": "Apache-2.0",
        "params": "360M",
        "quant": "Q8_0",
        "min_vram_gb": 1.0,
        "size_gb": 0.4,
        "repo_id": "HuggingFaceTB/SmolLM2-360M-Instruct-GGUF",
        "filename_hints": ["q8_0", "Q8_0"],
        "transformers_id": "HuggingFaceTB/SmolLM2-360M-Instruct",
    },
    {
        "id": "llama32-1b-q4",
        "name": "Llama 3.2 1B Instruct (Q4)",
        "license": "Llama 3.2",
        "params": "1B",
        "quant": "Q4_K_M",
        "min_vram_gb": 1.8,
        "size_gb": 0.8,
        "repo_id": "bartowski/Llama-3.2-1B-Instruct-GGUF",
        "filename_hints": ["Q4_K_M"],
        "transformers_id": "meta-llama/Llama-3.2-1B-Instruct",
    },
    {
        "id": "qwen25-1.5b-q4",
        "name": "Qwen2.5 1.5B Instruct (Q4)",
        "license": "Apache-2.0",
        "params": "1.5B",
        "quant": "Q4_K_M",
        "min_vram_gb": 2.2,
        "size_gb": 1.1,
        "repo_id": "bartowski/Qwen2.5-1.5B-Instruct-GGUF",
        "filename_hints": ["Q4_K_M"],
        "transformers_id": "Qwen/Qwen2.5-1.5B-Instruct",
    },
    {
        "id": "smollm2-1.7b-q4",
        "name": "SmolLM2 1.7B Instruct (Q4)",
        "license": "Apache-2.0",
        "params": "1.7B",
        "quant": "Q4_K_M",
        "min_vram_gb": 2.4,
        "size_gb": 1.1,
        "repo_id": "HuggingFaceTB/SmolLM2-1.7B-Instruct-GGUF",
        "filename_hints": ["q4_k_m", "Q4_K_M"],
        "transformers_id": "HuggingFaceTB/SmolLM2-1.7B-Instruct",
    },
    {
        "id": "gemma2-2b-q4",
        "name": "Gemma 2 2B Instruct (Q4)",
        "license": "Gemma",
        "params": "2B",
        "quant": "Q4_K_M",
        "min_vram_gb": 2.8,
        "size_gb": 1.6,
        "repo_id": "bartowski/gemma-2-2b-it-GGUF",
        "filename_hints": ["Q4_K_M"],
        "transformers_id": "google/gemma-2-2b-it",
    },
    {
        "id": "qwen25-3b-q4",
        "name": "Qwen2.5 3B Instruct (Q4)",
        "license": "Apache-2.0",
        "params": "3B",
        "quant": "Q4_K_M",
        "min_vram_gb": 3.6,
        "size_gb": 2.0,
        "repo_id": "bartowski/Qwen2.5-3B-Instruct-GGUF",
        "filename_hints": ["Q4_K_M"],
        "transformers_id": "Qwen/Qwen2.5-3B-Instruct",
    },
    {
        "id": "phi35-mini-q4",
        "name": "Phi-3.5 Mini Instruct (Q4)",
        "license": "MIT",
        "params": "3.8B",
        "quant": "Q4_K_M",
        "min_vram_gb": 4.0,
        "size_gb": 2.5,
        "repo_id": "bartowski/Phi-3.5-mini-instruct-GGUF",
        "filename_hints": ["Q4_K_M"],
        "transformers_id": "microsoft/Phi-3.5-mini-instruct",
    },
    {
        "id": "qwen25-7b-q4",
        "name": "Qwen2.5 7B Instruct (Q4)",
        "license": "Apache-2.0",
        "params": "7B",
        "quant": "Q4_K_M",
        "min_vram_gb": 6.5,
        "size_gb": 4.7,
        "repo_id": "bartowski/Qwen2.5-7B-Instruct-GGUF",
        "filename_hints": ["Q4_K_M"],
        "transformers_id": None,
    },
    {
        "id": "llama31-8b-q4",
        "name": "Llama 3.1 8B Instruct (Q4)",
        "license": "Llama 3.1",
        "params": "8B",
        "quant": "Q4_K_M",
        "min_vram_gb": 7.5,
        "size_gb": 4.9,
        "repo_id": "bartowski/Meta-Llama-3.1-8B-Instruct-GGUF",
        "filename_hints": ["Q4_K_M"],
        "transformers_id": None,
    },
    {
        "id": "qwen25-14b-q4",
        "name": "Qwen2.5 14B Instruct (Q4)",
        "license": "Apache-2.0",
        "params": "14B",
        "quant": "Q4_K_M",
        "min_vram_gb": 11.0,
        "size_gb": 9.0,
        "repo_id": "bartowski/Qwen2.5-14B-Instruct-GGUF",
        "filename_hints": ["Q4_K_M"],
        "transformers_id": None,
    },
    {
        "id": "qwen25-32b-q4",
        "name": "Qwen2.5 32B Instruct (Q4)",
        "license": "Apache-2.0",
        "params": "32B",
        "quant": "Q4_K_M",
        "min_vram_gb": 22.0,
        "size_gb": 20.0,
        "repo_id": "bartowski/Qwen2.5-32B-Instruct-GGUF",
        "filename_hints": ["Q4_K_M"],
        "transformers_id": None,
    },
    {
        "id": "qwen25-72b-q3",
        "name": "Qwen2.5 72B Instruct (Q3)",
        "license": "Apache-2.0",
        "params": "72B",
        "quant": "Q3_K_M",
        "min_vram_gb": 36.0,
        "size_gb": 36.0,
        "repo_id": "bartowski/Qwen2.5-72B-Instruct-GGUF",
        "filename_hints": ["Q3_K_M", "Q3_K_S"],
        "transformers_id": None,
    },
    {
        "id": "qwen3-4b-qairt",
        "name": "Qwen3 4B Instruct (NPU)",
        "license": "Apache-2.0",
        "params": "4B",
        "quant": "qairt",
        "min_vram_gb": 4.0,
        "size_gb": 2.5,
        "repo_id": "ai-hub-models/Qwen3-4B-Instruct-2507",
        "filename_hints": [],
        "transformers_id": None,
        "engine": "geniex",
        "runtime": "qairt",
    },
]


class DownloadCancelled(Exception):
    """Raised from the Hugging Face progress hook when the user cancels."""


_LOCK = threading.Lock()
_GENERATION_COND = threading.Condition()
_GENERATIONS_IN_USE = 0
_GENERATION_WAITERS = 0
_GENERATION_LEASES: list = []
_RUNTIME: dict[str, Any] = {
    "llm": None,
    "backend": None,
    "model_id": None,
    "chat_model": "local",
    "remote_model": "",
}
_JOB: dict[str, Any] = {
    "status": LocalModelJobStatus.IDLE.value,
    "progress": 0,
    "message": "",
    "model_id": "",
    "error": "",
    "cancel_requested": False,
}


def models_dir() -> Path:
    p = data_root() / "models"
    p.mkdir(parents=True, exist_ok=True)
    return p


def hf_cache_dir() -> Path:
    p = models_dir() / "hf-cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


def catalog_entry(model_id: str) -> dict[str, Any] | None:
    mid = (model_id or "").strip()
    for e in CATALOG:
        if e["id"] == mid:
            return e
    return None


def llama_cpp_available() -> bool:
    try:
        import llama_cpp  # noqa: F401

        return True
    except Exception:
        return False


def llama_server_available() -> bool:
    from agents.llama_cpp_bin import available

    return available()


def transformers_available() -> bool:
    try:
        import transformers  # noqa: F401
        import torch  # noqa: F401

        return True
    except Exception:
        return False


def _index_path() -> Path:
    return models_dir() / "index.json"


_INDEX_MAX = 1_000_000


def _read_index() -> dict[str, Any]:
    p = _index_path()
    if not p.exists():
        return {"installed": {}}
    try:
        if p.stat().st_size > _INDEX_MAX:
            return {"installed": {}}
        with p.open("r", encoding="utf-8") as handle:
            text = handle.read(_INDEX_MAX)
            if handle.read(1):
                return {"installed": {}}
        data = json.loads(text)
        if isinstance(data, dict):
            data.setdefault("installed", {})
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"installed": {}}


def _write_index(data: dict[str, Any]) -> None:
    path = _index_path()
    try:
        if path.is_file() and path.stat().st_size > _INDEX_MAX:
            return
    except OSError:
        return
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def installed_record(model_id: str) -> dict[str, Any] | None:
    rec = _read_index().get("installed", {}).get(model_id)
    return rec if isinstance(rec, dict) else None


def is_installed(model_id: str) -> bool:
    rec = installed_record(model_id)
    if not rec:
        return False
    path = rec.get("path")
    return bool(path and Path(path).exists())


def loaded_model_id() -> Optional[str]:
    return _RUNTIME.get("model_id")


def loaded_remote_model() -> str:
    """Model name on an external OpenAI-compatible server, if any."""
    return str(_RUNTIME.get("remote_model") or "").strip()


def runtime_status() -> dict[str, Any]:
    """Whether weights are in memory / llama-server is ready for chat.

    `inference_budget` is the live machine plan (no model load). `launch` is
    the context and layer count from the last successful local load.
    """
    out = _runtime_status()
    out["accelerator"] = _RUNTIME.get("accelerator") or ""
    out["accelerator_label"] = _RUNTIME.get("accelerator_label") or ""
    budget = _RUNTIME.get("inference_budget") if _RUNTIME.get("llm") is not None else None
    if not isinstance(budget, dict):
        try:
            from agents.hardware import inference_budget

            budget = inference_budget(allow_probe=False)
        except Exception:
            budget = None
    if isinstance(budget, dict):
        out["inference_budget"] = dict(budget)
    launch = _RUNTIME.get("launch")
    if isinstance(launch, dict):
        out["launch"] = dict(launch)
    return out


def _runtime_status() -> dict[str, Any]:
    from agents.lifecycles.model_job import RuntimeHealth, classify_runtime_health

    backend = _RUNTIME.get("backend")
    if backend == "accel_server":
        from agents.accel_servers import server_process_alive

        alive = server_process_alive()
        status = classify_runtime_health(ready=alive, process_alive=alive)
        return {
            "status": status.value,
            "ready": alive,
            "detail": "ok" if alive else "stopped",
            "process_alive": alive,
            "runtime": str((_RUNTIME.get("llm") or {}).get("engine") or "accel_server"),
            "model_id": loaded_model_id() or "",
            "backend": backend,
            "remote_model": _RUNTIME.get("remote_model") or "",
        }
    mid = loaded_model_id() or ""
    if backend == "openai_compat":
        llm = _RUNTIME.get("llm") or {}
        base = ""
        if isinstance(llm, dict):
            base = str(llm.get("base_url") or "")
        ready = bool(base)
        status = classify_runtime_health(ready=ready, process_alive=ready)
        return {
            "status": status.value,
            "ready": ready,
            "detail": base or "idle",
            "process_alive": ready,
            "runtime": "openai_compat",
            "model_id": mid,
            "backend": backend,
            "remote_model": _RUNTIME.get("remote_model") or "",
        }
    if backend == "geniex":
        try:
            from agents.geniex_bin import probe_health

            probe = probe_health()
        except Exception as e:
            probe = {
                "status": RuntimeHealth.IDLE.value,
                "ready": False,
                "detail": str(e),
                "process_alive": False,
                "runtime": "geniex",
            }
        probe = dict(probe)
        probe["model_id"] = mid
        probe["backend"] = "geniex"
        return probe
    if backend == "llama_server" or (backend is None and llama_server_available()):
        try:
            from agents.llama_cpp_bin import probe_health

            probe = probe_health()
        except Exception as e:
            probe = {
                "status": RuntimeHealth.IDLE.value,
                "ready": False,
                "detail": str(e),
                "process_alive": False,
                "runtime": "llama.cpp",
            }
        probe = dict(probe)
        probe["model_id"] = mid
        probe["backend"] = backend or "llama_server"
        return probe
    if _RUNTIME.get("llm") is not None and mid:
        return {
            "status": RuntimeHealth.READY.value,
            "ready": True,
            "detail": "ok",
            "process_alive": True,
            "runtime": backend or "local",
            "model_id": mid,
            "backend": backend,
        }
    return {
        "status": RuntimeHealth.IDLE.value,
        "ready": False,
        "detail": "idle",
        "process_alive": False,
        "runtime": backend or "none",
        "model_id": mid,
        "backend": backend,
    }


def endpoint_status() -> dict[str, Any]:
    """Saved system inference server (Ollama / LM Studio / …), for Settings."""
    try:
        from config import get_local_endpoint, get_local_endpoint_model

        raw = get_local_endpoint()
        model = get_local_endpoint_model()
    except Exception:
        raw, model = "", ""
    base = ""
    if raw:
        try:
            base = normalize_endpoint(raw)
        except ValueError:
            base = ""
    active = (
        _RUNTIME.get("backend") == "openai_compat"
        and loaded_model_id() == EXTERNAL_MODEL_ID
        and bool((_RUNTIME.get("llm") or {}).get("base_url") if isinstance(_RUNTIME.get("llm"), dict) else False)
    )
    return {
        "raw": raw,
        "base_url": base,
        "model": model or (_RUNTIME.get("remote_model") if active else "") or "",
        # Saved+valid is enough to chat; first turn reconnects the OpenAI client.
        "ready": bool(base),
        "models": [],
        "active": active,
    }


def job_status() -> dict[str, Any]:
    with _LOCK:
        out = dict(_JOB)
    out.pop("cancel_requested", None)
    runtime = runtime_status()
    out["runtime"] = runtime
    # Surface in-flight weight loads even when chat kicked them off (not Settings).
    # Never override an explicit remove / download / error with a health flicker.
    from agents.lifecycles.model_job import LocalModelJobStatus, parse_model_job_status

    cur = parse_model_job_status(out.get("status"))
    if (
        cur
        not in (
            LocalModelJobStatus.DOWNLOADING,
            LocalModelJobStatus.ERROR,
            LocalModelJobStatus.REMOVING,
            LocalModelJobStatus.IDLE,
        )
        and runtime.get("status") == LocalModelJobStatus.LOADING.value
    ):
        out["status"] = LocalModelJobStatus.LOADING.value
        if not out.get("message"):
            out["message"] = "Loading model weights into memory…"
        if runtime.get("model_id") and not out.get("model_id"):
            out["model_id"] = runtime["model_id"]
    return out


def _set_job(**kwargs: Any) -> None:
    from agents.lifecycles.model_job import set_model_job_status

    with _LOCK:
        if "status" in kwargs:
            kwargs["status"] = set_model_job_status(
                _JOB.get("status"), kwargs.get("status"), strict=False
            ).value
        _JOB.update(kwargs)


def _cancel_requested() -> bool:
    with _LOCK:
        return bool(_JOB.get("cancel_requested"))


def _catalog_tier(entry: dict[str, Any]) -> str:
    """UI group: small / medium / large from disk size."""
    size = float(entry.get("size_gb") or 0)
    if size <= 2.0:
        return "small"
    if size <= 6.0:
        return "medium"
    return "large"


def _usable_for_device(device: dict[str, Any], hw: dict[str, Any]) -> float:
    if device.get("memory_gb") and not device.get("memory_shared"):
        return float(device["memory_gb"])
    if device.get("memory_gb_estimate"):
        return float(device["memory_gb_estimate"])
    return float(hw.get("usable_memory_gb") or 2.0)


_FIT_NOTE = "does not fit this machine"


def _stated_size_gb(entry: dict[str, Any]) -> float | None:
    try:
        size = float(entry.get("size_gb"))
    except (TypeError, ValueError):
        return None
    if size <= 0:
        return None
    return size


def _plan_reference_gb(plan: dict[str, Any] | None) -> float | None:
    """Stated-size ceiling from a reliable plan. An unreliable plan has none."""
    if not isinstance(plan, dict) or plan.get("reliable") is not True:
        return None
    try:
        ref = float(plan.get("reference_gb"))
    except (TypeError, ValueError):
        return None
    if ref <= 0:
        return None
    return ref


def _plan_context_cap(plan: dict[str, Any] | None) -> int | None:
    """Context ceiling from a reliable plan. The failed-probe window is not a cap."""
    if not isinstance(plan, dict) or plan.get("reliable") is not True:
        return None
    try:
        tokens = int(plan.get("context_tokens") or 0)
    except (TypeError, ValueError):
        return None
    if tokens < 512:
        return None
    return tokens


def _family_max_tokens(entry: dict[str, Any] | None) -> int | None:
    """Family max from the launch table. None when the row names no family.

    A lookup that raises is treated as a missing family. The 4096 fallback
    inside ``model_max_context`` is not a family max.
    """
    try:
        from agents.local_context import family_max_context

        found = family_max_context(entry if isinstance(entry, dict) else None)
    except Exception:
        return None
    if found is None or isinstance(found, bool):
        return None
    try:
        tokens = int(found)
    except (TypeError, ValueError):
        return None
    if tokens < 512:
        return None
    return tokens


def _suggested_context_tokens(plan: dict[str, Any] | None, entry: dict[str, Any] | None) -> int | None:
    """Plan cap, tightened by the suggested row's family max when one exists.

    An unreliable or missing plan returns None so the 2048 probe window is
    not published. A missing family max stays at the plan cap.
    """
    try:
        cap = _plan_context_cap(plan)
    except Exception:
        return None
    if cap is None:
        return None
    family = _family_max_tokens(entry)
    if family is None:
        return cap
    return min(cap, family)


def _load_suggestion_plan(budget: dict[str, Any] | None) -> dict[str, Any] | None:
    """Use a caller-supplied plan, or the cached machine plan. Never probes or loads."""
    if isinstance(budget, dict):
        return budget
    try:
        from agents.hardware import inference_budget

        plan = inference_budget(allow_probe=False)
    except Exception:
        return None
    return plan if isinstance(plan, dict) else None


def advertised_local_context(tokens: int, plan: dict[str, Any] | None = None) -> int:
    """Local window to show. A reliable plan is the ceiling.

    A missing plan, a non-dict, ``reliable: false``, or a lookup that raises
    returns ``tokens``. The 2048-token probe window is not applied. Cloud
    windows do not go through here.
    """
    try:
        window = int(tokens)
    except (TypeError, ValueError):
        return 0
    if isinstance(tokens, bool):
        return 0
    cap = _plan_context_cap(plan if plan is not None else _load_suggestion_plan(None))
    if cap is None or window <= 0:
        return window
    return min(window, cap)


def _best_for_gb(usable_gb: float) -> dict[str, Any]:
    fits = [
        e
        for e in CATALOG
        if e.get("engine") != "geniex" and float(e["min_vram_gb"]) <= usable_gb + 0.05
    ]
    if not fits:
        return CATALOG[0]
    return max(fits, key=lambda e: float(e["min_vram_gb"]))


def _best_within_reference(entries: list[dict[str, Any]], reference_gb: float) -> dict[str, Any] | None:
    """Largest stated size that is still at or under the plan reference."""
    fits: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("engine") == "geniex":
            continue
        size = _stated_size_gb(entry)
        if size is None or size > reference_gb + 1e-9:
            continue
        fits.append(entry)
    if not fits:
        return None
    return max(fits, key=lambda entry: (float(entry["size_gb"]), float(entry.get("min_vram_gb") or 0)))


def _suggest_entry(
    entries: list[dict[str, Any]],
    usable_gb: float,
    plan: dict[str, Any] | None,
) -> dict[str, Any]:
    ref = _plan_reference_gb(plan)
    if ref is not None:
        picked = _best_within_reference(entries, ref)
        if picked is not None:
            return picked
    return _best_for_gb(usable_gb)


def _entry_fits(entry: dict[str, Any], usable_gb: float, plan: dict[str, Any] | None) -> bool:
    ref = _plan_reference_gb(plan)
    if ref is not None:
        size = _stated_size_gb(entry)
        return size is not None and size <= ref + 1e-9
    try:
        need = float(entry.get("min_vram_gb") or 0)
    except (TypeError, ValueError):
        return False
    try:
        room = float(usable_gb)
    except (TypeError, ValueError):
        room = 0.0
    return need <= room + 0.05


def recommend(hw: dict[str, Any] | None = None, *, budget: dict[str, Any] | None = None) -> dict[str, Any]:
    """Catalog suggestion for Settings.

    A reliable plan is the ceiling: the named model stays at or under
    ``reference_gb``. ``suggested_context_tokens`` is
    ``min(context_tokens, family max)`` when that row has a family max in
    the launch table. A missing family max stays at the plan cap. A missing
    or unreliable plan keeps the usable-memory pick and does not publish
    the probe window.
    """
    hw = hw or hardware_snapshot()
    plan = _load_suggestion_plan(budget)
    try:
        usable = float(hw.get("usable_memory_gb") or 2.0)
    except (TypeError, ValueError):
        usable = 2.0
    visible = _visible_catalog(hw)
    limited = _plan_reference_gb(plan) is not None
    suggested = _suggest_entry(visible, usable, plan)
    per_device: list[dict[str, Any]] = []
    for d in hw.get("devices") or []:
        ug = _usable_for_device(d, hw)
        best = suggested if limited else _best_for_gb(ug)
        per_device.append(
            {
                **d,
                "usable_gb": ug,
                "suggested_model_id": best["id"],
                "suggested_name": best["name"],
            }
        )
    if not per_device:
        per_device.append(
            {
                "kind": "cpu",
                "vendor": "cpu",
                "name": "System RAM (CPU)",
                "memory_gb": hw.get("system_ram_gb"),
                "memory_shared": True,
                "usable_gb": usable,
                "suggested_model_id": suggested["id"],
                "suggested_name": suggested["name"],
                "source": "fallback",
            }
        )
    payload: dict[str, Any] = {
        "hardware": hw,
        "suggested_model_id": suggested["id"],
        "suggested_name": suggested["name"],
        "devices": per_device,
        "backends": {
            "llama_cpp": llama_cpp_available(),
            "llama_server": llama_server_available(),
            "transformers": transformers_available(),
            "geniex": _geniex_available(hw),
        },
        "catalog": [_public_entry(e, usable, plan) for e in visible],
        "accelerators": _safe_accelerator_plan(hw),
        "loaded_model_id": loaded_model_id(),
        "runtime": runtime_status(),
        "job": job_status(),
        "endpoint": endpoint_status(),
    }
    window = _suggested_context_tokens(plan, suggested)
    if window is not None:
        payload["suggested_context_tokens"] = window
    return _mark_recommended(payload)


def _safe_accelerator_plan(hw: dict[str, Any]) -> dict[str, Any]:
    try:
        return accelerator_plan(hw=hw)
    except Exception as exc:
        logging.getLogger("prometheus.models").exception("accelerator plan failed")
        return {"error": str(exc), "candidates": [], "order": [], "chosen": "cpu", "options": []}


def _public_entry(
    e: dict[str, Any],
    usable_gb: float,
    plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fits = _entry_fits(e, usable_gb, plan)
    out = {
        "id": e["id"],
        "name": e["name"],
        "license": e["license"],
        "params": e["params"],
        "quant": e["quant"],
        "min_vram_gb": e["min_vram_gb"],
        "size_gb": e["size_gb"],
        "tier": _catalog_tier(e),
        "repo_id": e["repo_id"],
        "huggingface_url": f"https://huggingface.co/{e['repo_id']}",
        "fits": fits,
        "installed": is_installed(e["id"]),
        "loaded": loaded_model_id() == e["id"],
        "recommended": False,
    }
    if not fits:
        out["fit_note"] = _FIT_NOTE
    return out


def _mark_recommended(payload: dict[str, Any]) -> dict[str, Any]:
    sid = payload.get("suggested_model_id")
    for e in payload.get("catalog") or []:
        e["recommended"] = e.get("id") == sid
    return payload


def public_status() -> dict[str, Any]:
    return _mark_recommended(recommend())


def _pick_gguf_file(repo_id: str, hints: list[str], token: Optional[str]) -> str:
    from huggingface_hub import list_repo_files

    files = list_repo_files(repo_id, token=token)
    ggufs = [f for f in files if f.lower().endswith(".gguf") and "00001-of" not in f.lower()]
    if not ggufs:
        ggufs = [f for f in files if f.lower().endswith(".gguf")]
    if not ggufs:
        raise FileNotFoundError(f"No GGUF files in {repo_id}")
    for hint in hints:
        h = hint.lower()
        matches = [f for f in ggufs if h in f.lower() and "0000" not in Path(f).name.lower()]
        if matches:
            matches.sort(key=len)
            return matches[0]
    ggufs.sort(key=len)
    return ggufs[0]


def _hf_token() -> Optional[str]:
    import os

    t = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or "").strip()
    return t or None


def _prepare_hub_download() -> None:
    """A windowed install has no console. tqdm and hf-xet then raise Errno 22."""
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    import huggingface_hub.constants as constants

    constants.HF_HUB_DISABLE_XET = True
    constants.HF_HUB_DISABLE_PROGRESS_BARS = True
    from huggingface_hub.utils import disable_progress_bars

    disable_progress_bars()


def _make_hub_progress_class():
    """Build a quiet tqdm.std subclass (not HF's) so downloads stay iterable."""
    from tqdm.std import tqdm as std_tqdm

    devnull = open(os.devnull, "w", encoding="utf-8")

    class HubProgress(std_tqdm):
        """Quiet tqdm that drives the in-app download bar.

        Subclass tqdm.std — not huggingface_hub.utils.tqdm — so HF's
        `_create_progress_bar` does not inject disable=True after
        disable_progress_bars() (that freezes n at 0 and breaks iteration).
        """

        monitor_interval = 0

        def __init__(self, *args, **kwargs):
            kwargs = dict(kwargs)
            kwargs.setdefault("file", devnull)
            kwargs["disable"] = False
            kwargs.setdefault("leave", False)
            kwargs.setdefault("dynamic_ncols", False)
            kwargs.setdefault("mininterval", 0.25)
            super().__init__(*args, **kwargs)
            self._bucket = -1
            self._touch()

        def update(self, n=1):
            if _cancel_requested():
                raise DownloadCancelled("Download canceled.")
            result = super().update(n)
            self._touch()
            if _cancel_requested():
                raise DownloadCancelled("Download canceled.")
            return result

        def _touch(self):
            if _cancel_requested():
                raise DownloadCancelled("Download canceled.")
            try:
                total = float(self.total or 0)
            except (TypeError, ValueError):
                total = 0.0
            try:
                received = max(0, int(self.n or 0))
            except (TypeError, ValueError):
                received = 0
            size = max(0, int(total))
            pct = 0 if size <= 0 else min(100, int(100 * min(1.0, received / size)))
            desc = str(getattr(self, "desc", None) or "model")
            label = desc if len(desc) <= 48 else desc[:45] + "…"
            _set_job(
                progress=pct,
                message=f"Downloading {label}",
                received=received,
                total=size,
            )
            bucket = pct // 10
            if bucket != self._bucket:
                self._bucket = bucket
                logging.getLogger("prometheus.models").info("download %s %s%%", label, pct)

    return HubProgress


_HubProgress = _make_hub_progress_class()


def _download_gguf(entry: dict[str, Any]) -> str:
    from huggingface_hub import hf_hub_download

    _prepare_hub_download()
    token = _hf_token()
    filename = _pick_gguf_file(entry["repo_id"], entry.get("filename_hints") or [], token)
    logging.getLogger("prometheus.models").info(
        "download start %s from %s", filename, entry["repo_id"]
    )
    _set_job(message=f"Downloading {filename} from {entry['repo_id']}", progress=2)
    path = hf_hub_download(
        repo_id=entry["repo_id"],
        filename=filename,
        cache_dir=str(hf_cache_dir()),
        token=token,
        tqdm_class=_HubProgress,
    )
    return path


def _download_transformers(entry: dict[str, Any]) -> str:
    from huggingface_hub import snapshot_download

    tid = entry.get("transformers_id")
    if not tid:
        raise ValueError("No transformers repo for this model")
    _prepare_hub_download()
    dest = models_dir() / "transformers" / entry["id"]
    dest.mkdir(parents=True, exist_ok=True)
    logging.getLogger("prometheus.models").info("download start %s", tid)
    _set_job(message=f"Downloading {tid} (safetensors)", progress=2)
    snapshot_download(
        repo_id=tid,
        cache_dir=str(hf_cache_dir()),
        local_dir=str(dest),
        token=_hf_token(),
        tqdm_class=_HubProgress,
        allow_patterns=[
            "*.json",
            "*.safetensors",
            "*.model",
            "tokenizer.*",
            "*.txt",
            "*.jinja",
        ],
    )
    return str(dest)


def _visible_catalog(hw: dict[str, Any]) -> list[dict[str, Any]]:
    from agents.geniex_bin import hexagon_present

    show_npu = hexagon_present(list(hw.get("devices") or []))
    return [e for e in CATALOG if e.get("engine") != "geniex" or show_npu]


def _geniex_available(hw: dict[str, Any]) -> bool:
    from agents.geniex_bin import available, wants_geniex

    return wants_geniex(list(hw.get("devices") or [])) and available()


def _download_geniex(entry: dict[str, Any]) -> str:
    from agents.geniex_bin import model_request, pull, wants_geniex

    if not wants_geniex():
        raise RuntimeError("This NPU model runs only on a Snapdragon Hexagon NPU.")
    spec = model_request(entry, None)
    _set_job(message=f"Downloading {spec['name']} for the NPU", progress=2)
    name = pull(spec)
    stamp = models_dir() / "geniex" / "pulled" / f"{entry['id']}.json"
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(
        json.dumps({"api_model": name, "runtime": spec.get("runtime") or "qairt"}),
        encoding="utf-8",
    )
    return str(stamp)


def _finish_download_job(entry: dict[str, Any]) -> None:
    if _cancel_requested():
        _set_job(
            status=LocalModelJobStatus.CANCELLED.value,
            progress=100,
            message=f"Downloaded {entry['name']} (load skipped)",
            model_id=entry["id"],
            error="",
            cancel_requested=False,
        )
        return
    load_model(entry["id"])
    logging.getLogger("prometheus.models").info("download ready %s", entry["name"])
    _set_job(
        status=LocalModelJobStatus.READY.value,
        progress=100,
        message=f"Ready: {entry['name']}",
        model_id=entry["id"],
        error="",
        cancel_requested=False,
    )


def _choose_download_kind(entry: dict[str, Any]) -> str:
    """Prefer GGUF for catalog rows. Do not fall back to safetensors when the
    optional ``llama_cpp`` Python package is missing — llama-server can be
    downloaded (F19 / system-overview caveat #1).
    """
    if entry.get("engine") == "geniex":
        return "geniex"
    # Catalog GGUF repos always win over transformers snapshots.
    if entry.get("repo_id"):
        return "gguf"
    if llama_server_available() or llama_cpp_available():
        return "gguf"
    if entry.get("transformers_id") and transformers_available() and float(entry.get("min_vram_gb") or 0) <= 6.5:
        return "transformers"
    return "gguf"


def download_model(model_id: str) -> dict[str, Any]:
    entry = catalog_entry(model_id)
    if not entry:
        raise ValueError(f"Unknown model: {model_id}")
    from agents.lifecycles.model_job import LocalModelJobStatus, parse_model_job_status

    with _LOCK:
        cur = parse_model_job_status(_JOB.get("status"))
        if cur in (LocalModelJobStatus.DOWNLOADING, LocalModelJobStatus.LOADING):
            raise RuntimeError("A download or load is already running.")
    _set_job(
        status=LocalModelJobStatus.DOWNLOADING.value,
        progress=0,
        received=0,
        total=0,
        message=f"Starting {entry['name']}",
        model_id=entry["id"],
        error="",
        cancel_requested=False,
    )
    t = threading.Thread(target=_download_worker, args=(entry,), daemon=True)
    t.start()
    return job_status()


def cancel_download() -> dict[str, Any]:
    """Ask the in-flight download/load worker to stop."""
    from agents.lifecycles.model_job import LocalModelJobStatus, parse_model_job_status

    with _LOCK:
        status = parse_model_job_status(_JOB.get("status"))
        if status not in (LocalModelJobStatus.DOWNLOADING, LocalModelJobStatus.LOADING):
            out = dict(_JOB)
            out.pop("cancel_requested", None)
            return {**out, "ok": False, "error": "Nothing to cancel."}
        _JOB["cancel_requested"] = True
        _JOB["message"] = "Canceling…"
    return {**job_status(), "ok": True}


def _unlink_with_retries(path: Path, *, kind: str, attempts: int = 8) -> bool:
    """Delete model files; retry briefly while Windows releases a mmap lock."""
    for i in range(max(1, attempts)):
        try:
            if kind == "transformers" and path.is_dir():
                shutil.rmtree(path, ignore_errors=False)
            elif path.is_file():
                path.unlink(missing_ok=True)
            elif path.is_dir():
                shutil.rmtree(path, ignore_errors=False)
            if not path.exists():
                return True
        except OSError as e:
            logging.getLogger("prometheus.models").warning(
                "delete file attempt %s failed: %s", i + 1, e
            )
        time.sleep(0.25 * (i + 1))
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass
    return not path.exists()


def delete_model(model_id: str) -> dict[str, Any]:
    """Remove an installed local model from the index and delete its files when possible."""
    mid = (model_id or "").strip()
    entry = catalog_entry(mid)
    if not entry:
        raise ValueError(f"Unknown model: {mid}")
    rec = installed_record(mid)
    if not rec:
        raise FileNotFoundError(f"{entry['name']} is not downloaded.")
    from agents.lifecycles.model_job import LocalModelJobStatus, parse_model_job_status

    with _LOCK:
        cur = parse_model_job_status(_JOB.get("status"))
        if (
            cur in (LocalModelJobStatus.DOWNLOADING, LocalModelJobStatus.LOADING)
            and _JOB.get("model_id") == mid
        ):
            raise RuntimeError("Cancel the download first, or wait for it to finish.")
    _set_job(
        status=LocalModelJobStatus.REMOVING.value,
        progress=0,
        received=0,
        total=0,
        message=f"Removing {entry['name']}…",
        model_id=mid,
        error="",
        cancel_requested=False,
    )
    # Drop the index first so Settings stops listing it while files are cleared.
    path = rec.get("path") or ""
    kind = rec.get("kind") or "gguf"
    idx = _read_index()
    installed = idx.setdefault("installed", {})
    installed.pop(mid, None)
    _write_index(idx)
    if loaded_model_id() == mid:
        with _LOCK:
            old = _RUNTIME.get("llm")
            _RUNTIME.update(
                {
                    "llm": None,
                    "backend": None,
                    "model_id": None,
                    "chat_model": "local",
                }
            )
        _close_old(old, force=True)
        # Give Windows a moment to release the GGUF mmap before unlink.
        time.sleep(0.2)
    removed = False
    if kind == "geniex":
        try:
            from agents.geniex_bin import remove_model

            remove_model(str(rec.get("repo_id") or ""))
        except Exception:
            pass
    if path:
        removed = _unlink_with_retries(Path(path), kind=kind)
        if not removed:
            logging.getLogger("prometheus.models").warning(
                "deleted index for %s but file still present: %s", mid, path
            )
    _set_job(
        status=LocalModelJobStatus.IDLE.value,
        progress=0,
        received=0,
        total=0,
        message="",
        model_id="",
        error="",
        cancel_requested=False,
    )
    logging.getLogger("prometheus.models").info("deleted local model %s", mid)
    return {"ok": True, "model_id": mid, "removed_files": removed, **public_status()}


def _download_worker(entry: dict[str, Any]) -> None:
    try:
        if _cancel_requested():
            raise DownloadCancelled("Download canceled.")
        kind = _choose_download_kind(entry)
        if kind == "geniex":
            path = _download_geniex(entry)
        elif kind == "transformers":
            path = _download_transformers(entry)
        else:
            path = _download_gguf(entry)
        if _cancel_requested():
            raise DownloadCancelled("Download canceled.")
        # F19: refuse to activate a wrong weight format (e.g. safetensors for GGUF).
        file_sha = ""
        if kind == "gguf":
            from agents.model_manifest import (
                FormatMismatchError,
                ModelManifest,
                reject_wrong_format_for_catalog,
                sha256_file,
                write_manifest,
            )

            try:
                reject_wrong_format_for_catalog(entry, path)
            except FormatMismatchError as exc:
                raise RuntimeError(str(exc)) from exc
            file_sha = sha256_file(path)
            manifest = ModelManifest(
                model_id=entry["id"],
                revision=str(entry.get("quant") or ""),
                weight_format="gguf",
                quantization=str(entry.get("quant") or ""),
                expected_vram_gb=float(entry.get("min_vram_gb") or 0),
                backend="llama_server",
                sha256=file_sha,
                size_bytes=Path(path).stat().st_size if Path(path).is_file() else 0,
                license=str(entry.get("license") or ""),
                path=str(path),
                activated=True,
            )
            write_manifest(models_dir() / "manifests" / f"{entry['id']}.json", manifest)
        idx = _read_index()
        idx["installed"][entry["id"]] = {
            "id": entry["id"],
            "path": path,
            "kind": kind,
            "repo_id": entry["repo_id"] if kind in ("gguf", "geniex") else entry.get("transformers_id"),
            "downloaded_at": time.time(),
            "sha256": file_sha,
        }
        _write_index(idx)
        _set_job(status=LocalModelJobStatus.LOADING.value, progress=100, message="Download finished — preparing the model")
        if _cancel_requested():
            raise DownloadCancelled("Download canceled.")
        if kind == "geniex":
            _finish_download_job(entry)
            return
        try:
            from agents.llama_cpp_bin import ensure_binary

            def _on_runtime(message, received=None, total=None, progress=None):
                if _cancel_requested():
                    raise DownloadCancelled("Download canceled.")
                logging.getLogger("prometheus.models").info("%s", message)
                fields = {"message": message, "progress": 100 if progress is None else progress}
                if received is not None:
                    fields["received"] = received
                if total is not None:
                    fields["total"] = total
                _set_job(**fields)

            ensure_binary(_on_runtime)
        except DownloadCancelled:
            raise
        except Exception as e:
            logging.getLogger("prometheus.models").exception("llama.cpp download failed")
            _set_job(message=f"Runtime download skipped: {e}")
        if _cancel_requested():
            _set_job(
                status=LocalModelJobStatus.CANCELLED.value,
                progress=100,
                message=f"Downloaded {entry['name']} (load skipped)",
                model_id=entry["id"],
                error="",
                cancel_requested=False,
            )
            return
        load_model(entry["id"])
        logging.getLogger("prometheus.models").info("download ready %s", entry["name"])
        _set_job(
            status=LocalModelJobStatus.READY.value,
            progress=100,
            message=f"Ready: {entry['name']}",
            model_id=entry["id"],
            error="",
            cancel_requested=False,
        )
    except DownloadCancelled:
        logging.getLogger("prometheus.models").info("download canceled %s", entry.get("id"))
        _set_job(
            status=LocalModelJobStatus.CANCELLED.value,
            message="Download canceled.",
            error="",
            cancel_requested=False,
        )
    except Exception as e:
        logging.getLogger("prometheus.models").exception("model download failed")
        detail = f"{type(e).__name__}: {e}"
        _set_job(status=LocalModelJobStatus.ERROR.value, message=detail, error=detail, cancel_requested=False)


def _n_gpu_layers() -> int:
    """In-process layer count. -1 means all layers; 0 means CPU.

    nvidia-smi alone is not a full offload. The count comes from the budget
    for an unknown file size, which stays on CPU until a real size is passed
    through plan_local_launch.
    """
    try:
        from agents.hardware import inference_budget, plan_local_launch

        launch = plan_local_launch(inference_budget(allow_probe=False))
        ngl = int(launch.get("ngl") or 0)
    except Exception:
        return 0
    if ngl >= 99:
        return -1
    return max(0, ngl)


def shutil_which_nvidia() -> bool:
    import shutil

    return bool(shutil.which("nvidia-smi"))


def _geniex_api_model(entry: dict[str, Any], path: str) -> str:
    stamp = Path(path) if path else None
    if stamp is not None and stamp.is_file() and stamp.suffix == ".json":
        try:
            data = json.loads(stamp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            name = str(data.get("api_model") or "").strip()
            if name:
                return name
    from agents.geniex_bin import model_request, pull

    installed = path if path and not str(path).endswith(".json") else None
    return pull(model_request(entry, installed))


def _public_launch(launch: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in launch.items() if key != "budget"}


def _prepare_local_launch(entry: dict[str, Any], path: str, row: dict[str, Any] | None) -> dict[str, Any]:
    """Context and GPU layers for one installed file, capped by the machine budget."""
    from agents.hardware import clamp_gpu_layers, inference_budget, plan_local_launch

    budget = inference_budget()
    model_path = path if str(path).lower().endswith(".gguf") else None
    launch = plan_local_launch(
        budget,
        model_gb=_model_gb(entry, path),
        model_path=model_path,
        entry=entry,
    )
    env = os.environ.get("PROMETHEUS_LOCAL_NCTX", "").strip()
    if env.isdigit() and int(env) >= 512:
        launch["n_ctx"] = int(env)
    requested = None if row is None else row.get("ngl")
    if requested is not None:
        launch["ngl"] = clamp_gpu_layers(int(launch["ngl"]), int(requested))
    launch["budget"] = budget
    return launch


def _remember_launch(launch: dict[str, Any], applied: dict[str, Any] | None = None) -> None:
    _RUNTIME["inference_budget"] = dict(launch.get("budget") or {})
    if applied:
        _RUNTIME["launch"] = dict(applied)
    else:
        _RUNTIME["launch"] = _public_launch(launch)


def _load_geniex(entry: dict[str, Any], path: str, *, required: bool, compute: str = "npu") -> bool:
    """Start GenieX for this model. A GGUF falls back to llama-server when this returns False."""
    from agents.geniex_bin import set_active_model, start_server, wants_geniex

    if not required and not wants_geniex():
        return False
    try:
        name = _geniex_api_model(entry, path)
        from agents.local_context import local_context_tokens

        nctx = local_context_tokens(entry)
        budget: dict[str, Any] | None = None
        env = os.environ.get("PROMETHEUS_LOCAL_NCTX", "").strip()
        if not (env.isdigit() and int(env) >= 512):
            try:
                from agents.hardware import inference_budget

                budget = inference_budget()
                nctx = min(int(nctx), int(budget["context_tokens"]))
            except Exception:
                budget = None
                nctx = min(int(nctx), 4096)
        base = start_server(compute, nctx=nctx)
        set_active_model(name)
    except Exception:
        if required:
            raise
        logging.getLogger("prometheus.models").exception("geniex load failed; using llama-server")
        return False
    with _LOCK:
        old = _RUNTIME.get("llm")
        same_server = isinstance(old, dict) and old.get("engine") == "geniex"
        _RUNTIME.update(
            {
                "llm": {"base_url": base, "engine": "geniex"},
                "backend": "geniex",
                "model_id": entry["id"],
                "chat_model": entry["name"],
                "remote_model": name,
            }
        )
        if budget:
            _RUNTIME["inference_budget"] = dict(budget)
            _RUNTIME["launch"] = {
                "n_ctx": int(nctx),
                "ngl": 0,
                "n_parallel": 1,
                "device": budget.get("device") or "npu",
                "runtime": "geniex",
            }
    if not same_server:
        _close_old(old)
    return True


def _load_llama_server(entry: dict[str, Any], path: str, row: dict[str, Any] | None = None) -> None:
    """llama-server with the build the accelerator row asked for (CUDA, HIP, SYCL, Vulkan, Metal, CPU)."""
    from agents import llama_cpp_bin

    assets = list((row or {}).get("assets") or [])
    llama_cpp_bin.use_assets(assets or None)
    launch = _prepare_local_launch(entry, path, row)
    try:
        _set_job(message=f"Loading {entry['name']} into memory ({(row or {}).get('label') or 'llama.cpp'})")
        base = llama_cpp_bin.start_server(path, int(launch["n_ctx"]), ngl=int(launch["ngl"]))
    except Exception:
        if (row or {}).get("id") == "cpu" and llama_cpp_available():
            _load_llama_cpp_inprocess(entry, path)
            return
        raise
    applied: dict[str, Any] = {}
    try:
        applied = llama_cpp_bin.last_launch()
    except Exception:
        applied = {}
    with _LOCK:
        old = _RUNTIME.get("llm")
        _RUNTIME.update(
            {
                "llm": {"base_url": base},
                "backend": "llama_server",
                "model_id": entry["id"],
                "chat_model": entry["name"],
            }
        )
        _remember_launch(launch, applied or None)
    if not (isinstance(old, dict) and old.get("base_url") == base and not old.get("engine")):
        _close_old(old)


def _load_llama_cpp_inprocess(entry: dict[str, Any], path: str) -> None:
    from llama_cpp import Llama

    launch = _prepare_local_launch(entry, path, None)
    ngl = int(launch["ngl"])
    if ngl >= 99:
        ngl = -1
    llm = Llama(model_path=path, n_ctx=int(launch["n_ctx"]), n_gpu_layers=ngl, verbose=False)
    with _LOCK:
        old = _RUNTIME.get("llm")
        _RUNTIME.update({"llm": llm, "backend": "llama_cpp", "model_id": entry["id"], "chat_model": entry["name"]})
        _remember_launch(launch)
    _close_old(old)


def _load_accel_server(entry: dict[str, Any], row: dict[str, Any]) -> None:
    from agents import accel_servers

    base, name = accel_servers.start(
        row["engine"], str(row.get("artifact_ref") or ""), target_device=str(row.get("target_device") or "NPU")
    )
    with _LOCK:
        old = _RUNTIME.get("llm")
        _RUNTIME.update(
            {
                "llm": {"base_url": base, "engine": row["engine"]},
                "backend": "accel_server",
                "model_id": entry["id"],
                "chat_model": entry["name"],
                "remote_model": name,
            }
        )
    _close_old(old)


def _model_gb(entry: dict[str, Any], path: str) -> float:
    try:
        p = Path(path)
        if p.is_file() and p.suffix.lower() == ".gguf":
            return p.resolve().stat().st_size / (1024 ** 3)
    except OSError:
        pass
    return float(entry.get("size_gb") or 0)


def accelerator_plan(model_id: str | None = None, hw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ranked accelerators for one model (default: the loaded or configured one)."""
    from agents import accelerators

    mid = (model_id or loaded_model_id() or "").strip()
    if not mid:
        try:
            from config import get_local_model_id

            mid = get_local_model_id()
        except Exception:
            mid = ""
    entry = catalog_entry(mid) if mid else None
    rec = installed_record(mid) if mid else None
    kind = str((rec or {}).get("kind") or "gguf")
    path = str((rec or {}).get("path") or "")
    model_gb = _model_gb(entry, path) if entry else None
    artifacts = accelerators.model_artifacts(entry, kind) if entry else None
    out = accelerators.plan(hw, model_gb=model_gb, artifacts=artifacts)
    out["model_id"] = mid
    out["running"] = _RUNTIME.get("accelerator") or ""
    out["running_label"] = _RUNTIME.get("accelerator_label") or ""
    return out


def _load_on_best_accelerator(entry: dict[str, Any], path: str, kind: str) -> None:
    """NPU > TPU > GPU > CPU. Each failure is logged and the next backend is tried."""
    from agents import accelerators

    plan = accelerator_plan(entry["id"])
    if plan.get("override_note"):
        logging.getLogger("prometheus.models").warning(plan["override_note"])
    rows = {r["id"]: r for r in plan["candidates"]}
    order = [rows[i] for i in plan["order"] if i in rows]
    logging.getLogger("prometheus.models").info(
        "accelerator order for %s: %s", entry["id"], " > ".join(r["id"] for r in order) or "(none)"
    )

    def attempt(row: dict[str, Any]) -> None:
        engine = row["engine"]
        _set_job(message=f"Loading {entry['name']} on {row['label']}")
        if engine == "geniex":
            _load_geniex(entry, path, required=True, compute=str(row.get("compute") or "npu"))
        elif engine == "llama_server":
            if kind != "gguf":
                raise RuntimeError("llama.cpp needs a GGUF file")
            _load_llama_server(entry, path, row)
        elif engine in ("ovms", "lemonade"):
            _load_accel_server(entry, row)
        else:
            raise RuntimeError(row.get("reason") or f"{row['id']} cannot run chat models")

    row, _ = accelerators.run_chain(order, attempt, model_id=entry["id"])
    with _LOCK:
        _RUNTIME["accelerator"] = row["id"]
        _RUNTIME["accelerator_label"] = row["label"]


def _store_installed_gguf(entry: dict[str, Any], path: str) -> None:
    idx = _read_index()
    installed = idx.setdefault("installed", {})
    installed[entry["id"]] = {
        "id": entry["id"],
        "path": path,
        "kind": "gguf",
        "repo_id": entry["repo_id"],
        "downloaded_at": time.time(),
        "sha256": "",
    }
    _write_index(idx)


def _resolve_load_files(entry: dict[str, Any], rec: dict[str, Any]) -> tuple[str, str]:
    """Catalog models run from a GGUF. A safetensors snapshot is not a torch install."""
    path = str(rec.get("path") or "")
    kind = str(rec.get("kind") or "gguf")
    if kind in ("gguf", "geniex") or entry.get("engine") == "geniex":
        return path, kind
    if entry.get("repo_id"):
        path = _download_gguf(entry)
        _store_installed_gguf(entry, path)
        return path, "gguf"
    raise RuntimeError(
        "These files are a Hugging Face snapshot. Prometheus runs a GGUF file for this model."
    )


def load_model(model_id: str) -> dict[str, Any]:
    entry = catalog_entry(model_id)
    if not entry:
        raise ValueError(f"Unknown model: {model_id}")
    rec = installed_record(model_id)
    if not rec or not Path(rec.get("path") or "").exists():
        raise FileNotFoundError(f"{entry['name']} is not downloaded yet.")
    path, kind = _resolve_load_files(entry, rec)
    if kind == "gguf":
        from agents.model_manifest import FormatMismatchError, reject_wrong_format_for_catalog

        try:
            reject_wrong_format_for_catalog(entry, path)
        except FormatMismatchError as exc:
            raise RuntimeError(str(exc)) from exc
        expected_sha = str(rec.get("sha256") or "").strip()
        if expected_sha:
            from agents.model_manifest import IntegrityError, verify_checksum

            try:
                verify_checksum(path, expected_sha)
            except IntegrityError as exc:
                raise RuntimeError(str(exc)) from exc
    _set_job(
        status=LocalModelJobStatus.LOADING.value,
        progress=0,
        received=0,
        total=0,
        message=f"Loading {entry['name']} into memory…",
        model_id=entry["id"],
        error="",
        cancel_requested=False,
    )
    try:
        if kind in ("gguf", "geniex") or entry.get("engine") == "geniex":
            _load_on_best_accelerator(entry, path, kind)
        elif not transformers_available():
            raise RuntimeError(
                "These files are a Hugging Face snapshot. Prometheus runs a GGUF file for this model."
            )
        else:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            tok = AutoTokenizer.from_pretrained(path, trust_remote_code=False)
            model = AutoModelForCausalLM.from_pretrained(
                path,
                trust_remote_code=False,
                torch_dtype=torch.float32,
                low_cpu_mem_usage=True,
            )
            model.eval()
            with _LOCK:
                old = _RUNTIME.get("llm")
                _RUNTIME.update(
                    {
                        "llm": {"model": model, "tok": tok},
                        "backend": "transformers",
                        "model_id": entry["id"],
                        "chat_model": entry["name"],
                    }
                )
            _close_old(old)
    except Exception as e:
        _set_job(
            status=LocalModelJobStatus.ERROR.value,
            message=str(e),
            error=str(e),
            model_id=entry["id"],
            cancel_requested=False,
        )
        raise
    try:
        from agents.models.local_client import refresh_chat_model_label

        refresh_chat_model_label()
    except Exception:
        pass
    _set_job(
        status=LocalModelJobStatus.READY.value,
        progress=100,
        message=f"Ready: {entry['name']}",
        model_id=entry["id"],
        error="",
        cancel_requested=False,
    )
    return {
        "ok": True,
        "model_id": entry["id"],
        "backend": _RUNTIME["backend"],
        "name": entry["name"],
        "runtime": runtime_status(),
    }


def _close_old(old: Any, *, force: bool = False) -> None:
    if old is None:
        return
    try:
        if hasattr(old, "close"):
            old.close()
        elif isinstance(old, dict) and old.get("base_url"):
            if old.get("external"):
                return
            if old.get("engine") == "geniex":
                from agents.geniex_bin import stop_server
            elif old.get("engine") in ("ovms", "lemonade"):
                from agents.accel_servers import stop_server
            else:
                from agents.llama_cpp_bin import stop_server

            stop_server(force=force)
        elif isinstance(old, dict) and old.get("model") is not None:
            del old["model"]
    except Exception:
        pass


def connect_endpoint(raw: str, *, model: str | None = None) -> dict[str, Any]:
    """Point local chat at an OpenAI-compatible loopback server and persist the setting."""
    from config import set_llm_provider, set_local_endpoint, set_local_model_id

    probed = probe_endpoint(raw, model=model)
    base = probed["base_url"]
    remote = str(probed.get("model") or "").strip()
    with _LOCK:
        old = _RUNTIME.get("llm")
        _RUNTIME.update(
            {
                "llm": {"base_url": base, "external": True},
                "backend": "openai_compat",
                "model_id": EXTERNAL_MODEL_ID,
                "chat_model": remote or "local-server",
                "remote_model": remote,
            }
        )
    _close_old(old)
    set_local_endpoint(probed.get("raw") or raw, remote or None)
    set_local_model_id(EXTERNAL_MODEL_ID)
    set_llm_provider("local")
    try:
        from agents.models.local_client import refresh_chat_model_label

        refresh_chat_model_label()
    except Exception:
        pass
    _set_job(
        status=LocalModelJobStatus.READY.value,
        progress=100,
        message=f"Ready: local server ({base})",
        model_id=EXTERNAL_MODEL_ID,
        error="",
        cancel_requested=False,
    )
    return {
        "ok": True,
        "model_id": EXTERNAL_MODEL_ID,
        "backend": "openai_compat",
        "name": remote or "local-server",
        "endpoint": {**probed, "active": True, "ready": True},
        "runtime": runtime_status(),
    }


def clear_endpoint(*, switch_provider: bool = True) -> dict[str, Any]:
    """Forget the saved system inference server and drop its runtime handle."""
    from config import get_local_model_id, set_llm_provider, set_local_endpoint, set_local_model_id

    with _LOCK:
        old = _RUNTIME.get("llm")
        was_external = _RUNTIME.get("backend") == "openai_compat"
        if was_external:
            _RUNTIME.update(
                {
                    "llm": None,
                    "backend": None,
                    "model_id": None,
                    "chat_model": "local",
                    "remote_model": "",
                }
            )
    if was_external:
        _close_old(old)
    set_local_endpoint(None, None)
    if get_local_model_id() == EXTERNAL_MODEL_ID:
        set_local_model_id("")
        if switch_provider:
            set_llm_provider("openai")
    try:
        from agents.models.local_client import refresh_chat_model_label

        refresh_chat_model_label()
    except Exception:
        pass
    return {"ok": True, "endpoint": endpoint_status()}


def _note_backend_crash(what: str) -> None:
    """The running backend died: remember it so the reload falls through to the next one."""
    bid = str(_RUNTIME.get("accelerator") or "")
    if not bid:
        return
    tail = ""
    try:
        if _RUNTIME.get("backend") == "geniex":
            from agents.geniex_bin import last_server_error_tail

            tail = last_server_error_tail(400)
        elif _RUNTIME.get("backend") == "llama_server":
            from agents.llama_cpp_bin import last_server_error_tail

            tail = last_server_error_tail(400)
    except Exception:
        tail = ""
    from agents.accelerators import record_failure

    record_failure(bid, f"{what}. {tail}".strip(), model_id=loaded_model_id() or "")
    with _LOCK:
        _RUNTIME["accelerator"] = ""


def _runtime_launch_ngl() -> int | None:
    launch_state = _RUNTIME.get("launch")
    if not isinstance(launch_state, dict) or "ngl" not in launch_state:
        return None
    raw = launch_state.get("ngl")
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _shrink_owned_llama_server(model_id: str) -> None:
    """Restart an owned llama-server when its record is above the current budget.

    The comparison is the context ``_launch_from_budget`` would use, including
    ``PROMETHEUS_LOCAL_NCTX``. A missing record, a dead process, or a context
    at or below that budget returns without stopping anything. An unreliable
    plan is not a smaller budget unless that env override set the context.
    ``inference_budget`` is called with ``allow_probe=False``.
    """
    from agents.llama_cpp_bin import (
        _launch_from_budget,
        _owned_launch_context,
        last_launch,
        start_server,
    )

    recorded = _owned_launch_context()
    if recorded is None:
        return
    rec = installed_record(model_id) if model_id else None
    path = str((rec or {}).get("path") or "")
    if not path or not Path(path).is_file():
        return
    ngl = _runtime_launch_ngl()
    try:
        planned = _launch_from_budget(path, recorded, ngl)
    except Exception:
        return
    if not isinstance(planned, dict):
        return
    raw_ctx = planned.get("n_ctx")
    if isinstance(raw_ctx, bool):
        return
    try:
        ctx = int(raw_ctx)
    except (TypeError, ValueError):
        return
    if ctx <= 0 or recorded <= ctx:
        return
    budget = planned.get("budget")
    reliable = isinstance(budget, dict) and budget.get("reliable") is True
    env = os.environ.get("PROMETHEUS_LOCAL_NCTX", "").strip()
    env_set = bool(env.isdigit() and int(env) >= 512)
    if not reliable and not env_set:
        return
    base = start_server(path, ctx, ngl=ngl)
    applied: dict[str, Any] = {}
    try:
        applied = last_launch()
    except Exception:
        applied = {}
    with _LOCK:
        llm = _RUNTIME.get("llm")
        if isinstance(llm, dict) and base:
            llm["base_url"] = base
        if isinstance(applied, dict) and applied.get("n_ctx"):
            _remember_launch(planned, applied)
        else:
            _remember_launch(planned)


def ensure_ready(model_id: Optional[str] = None) -> None:
    mid = (model_id or loaded_model_id() or "").strip()
    if not mid:
        try:
            from config import get_local_model_id

            mid = (get_local_model_id() or "").strip()
        except Exception:
            mid = ""
    if mid == EXTERNAL_MODEL_ID or (not mid and _endpoint_configured()):
        _ensure_endpoint_ready()
        return
    if mid and loaded_model_id() == mid and _RUNTIME.get("llm") is not None:
        if _RUNTIME.get("backend") == "geniex":
            from agents.geniex_bin import server_process_alive, wait_until_ready

            if server_process_alive() and wait_until_ready(timeout_sec=2.0):
                return
            _note_backend_crash("GenieX server exited")
        elif _RUNTIME.get("backend") == "llama_server":
            from agents.llama_cpp_bin import (
                LLAMA_PORT,
                _health_ready,
                server_process_alive,
                wait_until_ready,
            )

            if server_process_alive() and wait_until_ready(timeout_sec=2.0):
                # Owned and healthy: shrink when the record is above the budget,
                # then return. A fitting or unproven record keeps this return.
                _shrink_owned_llama_server(mid)
                return
            if not server_process_alive():
                # A server this process did not start can still be the loaded model.
                # Reloading it drops the browser turn.
                healthy, _detail = _health_ready(f"http://127.0.0.1:{LLAMA_PORT}")
                if healthy:
                    return
                _note_backend_crash("llama-server exited")
            # Stale handle (process died or still loading) — reload.
        elif _RUNTIME.get("backend") == "accel_server":
            from agents.accel_servers import server_process_alive

            if server_process_alive():
                return
            _note_backend_crash("accelerator server exited")
        elif _RUNTIME.get("backend") == "openai_compat":
            _ensure_endpoint_ready()
            return
        else:
            return
    if not mid:
        mid = public_status().get("suggested_model_id") or CATALOG[0]["id"]
    if not is_installed(mid):
        raise RuntimeError(f"Local model {mid} is not downloaded. Use Settings → Download.")
    load_model(mid)


def _endpoint_configured() -> bool:
    try:
        from config import get_local_endpoint

        return bool(get_local_endpoint())
    except Exception:
        return False


def _ensure_endpoint_ready() -> None:
    from config import get_local_endpoint, get_local_endpoint_model

    raw = get_local_endpoint()
    if not raw:
        raise RuntimeError(
            "No local inference server is configured. "
            "Enter a localhost URL or port in Settings (Ollama, LM Studio, …)."
        )
    base = normalize_endpoint(raw)
    remote = get_local_endpoint_model()
    llm = _RUNTIME.get("llm")
    if (
        _RUNTIME.get("backend") == "openai_compat"
        and isinstance(llm, dict)
        and llm.get("base_url") == base
        and loaded_model_id() == EXTERNAL_MODEL_ID
    ):
        if remote and not _RUNTIME.get("remote_model"):
            _RUNTIME["remote_model"] = remote
        return
    connect_endpoint(raw, model=remote or None)


def _generation_cancelled() -> bool:
    try:
        from agents.run_control import current_run_id, is_cancelled

        rid = current_run_id()
        return bool(rid and is_cancelled(rid))
    except Exception:
        return False


def _is_model_loading_error(exc: BaseException) -> bool:
    text = str(exc or "").lower()
    return "loading model" in text or (
        "503" in text and ("unavailable" in text or "loading" in text)
    )


def _cap_generation_tokens(requested: int) -> int:
    """Fit one local reply to the active window. Does not load a model."""
    backend = str(_RUNTIME.get("backend") or "")
    if backend in ("", "llama_server", "llama_cpp"):
        from agents.llama_cpp_bin import completion_max_tokens

        return completion_max_tokens(requested)
    provider = "npu" if backend == "geniex" else "local"
    from memory.task_brief import clamp_local_new_tokens

    limited = clamp_local_new_tokens(requested, provider=provider)
    try:
        value = int(limited)
    except (TypeError, ValueError):
        return requested
    try:
        asked = int(requested)
    except (TypeError, ValueError):
        return value
    if value > asked:
        return asked
    return value


def _planned_local_slots() -> int:
    """How many local generations may overlap. No probe and no model load.

    The count is the current plan's ``max_concurrent_local_slots`` with
    ``allow_probe=False``. A missing plan or a count below 1 is one slot.
    """
    try:
        from agents.hardware import inference_budget

        budget = inference_budget(allow_probe=False)
    except Exception:
        return 1
    if not isinstance(budget, dict):
        return 1
    raw = budget.get("max_concurrent_local_slots", 1)
    if isinstance(raw, bool) or raw is None:
        return 1
    try:
        slots = int(raw)
    except (TypeError, ValueError):
        return 1
    if slots < 1:
        return 1
    return slots


# The generator thread's lease. Stop looks up the lease by run id, not this var.
_ACTIVE_LEASE: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "prometheus_local_generation_lease",
    default=None,
)


# Stop waits this long for the HTTP read to leave after close().
# The poll is the NPU abort's 0.02s wait. Two seconds is long enough for
# close() to unblock a socket read, and short enough that a read which
# never sets the flag cannot hang Stop. It is not a model-load wait.
_HTTP_ABORT_JOIN_SEC = 2.0


class _HttpAbort:
    """Close one completion's HTTP client and stream, then wait until the read leaves.

    Closing the client drops that request's socket. It does not stop the
    shared llama-server process and does not start another one. ``__call__``
    does not return until ``read_left`` is set, or until
    ``_HTTP_ABORT_JOIN_SEC`` expires. No done flag means return when
    ``close()`` returns, which is what the NPU close loop calls.
    """

    def __init__(self, client: Any, read_left: threading.Event | None = None) -> None:
        self.client = client
        self.stream: Any = None
        self.fired = False
        self._read_left = read_left

    def arm_stream(self, stream: Any) -> None:
        self.stream = stream

    def disarm_stream(self) -> None:
        self.stream = None

    def __call__(self) -> None:
        self._close_handles()
        self._wait_for_read()

    def _close_handles(self) -> None:
        for obj in (self.stream, self.client):
            if obj is None:
                continue
            close = getattr(obj, "close", None)
            if not callable(close):
                continue
            self.fired = True
            try:
                close()
            except Exception:
                pass

    def _wait_for_read(self) -> None:
        left = self._read_left
        if left is None or left.is_set():
            return
        deadline = time.monotonic() + _HTTP_ABORT_JOIN_SEC
        while not left.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            left.wait(min(0.02, remaining))


class _InProcessAbort:
    """Wait until an in-process completion leaves, or until the join bound.

    There is no socket to close and no server to stop. Stop calls this.
    The ``with`` block sets ``left`` when that body returns, including when
    the stream loop sees ``_generation_cancelled`` and returns. A body that
    never returns still loses the slot at ``_HTTP_ABORT_JOIN_SEC``. The wait
    is the same loop ``_HttpAbort._wait_for_read`` uses. This class does not
    change that one.
    """

    def __init__(self) -> None:
        self.left = threading.Event()
        self.fired = False
        self.bound = False

    def __enter__(self) -> "_InProcessAbort":
        self.bound = _bind_http_abort(self)
        if not self.bound:
            self.left.set()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.left.set()
        if self.bound:
            _unbind_http_abort(self)
        return False

    def __call__(self) -> None:
        self.fired = True
        left = self.left
        if left.is_set():
            return
        deadline = time.monotonic() + _HTTP_ABORT_JOIN_SEC
        while not left.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            left.wait(min(0.02, remaining))


class _GenerationLease:
    """One held local slot. Stop and generator close both release it once.

    ``abort`` closes the HTTP read for this lease, or waits for an in-process
    body. Stop calls it. A normal finish clears it first, so the shared
    server is not touched.
    """

    def __init__(self, run_id: str | None) -> None:
        self.run_id = run_id
        self.released = False
        self.abort: Any = None


def _current_generation_run_id() -> str | None:
    try:
        from agents.run_control import current_run_id

        rid = current_run_id()
    except Exception:
        return None
    text = str(rid or "").strip()
    return text or None


class LocalGenerationBusy(Exception):
    """Every planned local slot is already taken.

    The caller asked not to wait. The holder keeps its lease, and no server
    is started.
    """


def _acquire_local_generation_slot(*, wait: bool = True) -> _GenerationLease | None:
    """Wait until a planned slot is free. None when this run is already stopped.

    Does not start or stop a server. A stopped waiter leaves without a slot.
    ``wait=False`` returns None when every slot is taken. It does not count a
    waiter and does not cancel the holder.
    """
    global _GENERATIONS_IN_USE, _GENERATION_WAITERS
    with _GENERATION_COND:
        while _GENERATIONS_IN_USE >= _planned_local_slots():
            if _generation_cancelled():
                return None
            if not wait:
                return None
            _GENERATION_WAITERS += 1
            try:
                _GENERATION_COND.wait()
            finally:
                _GENERATION_WAITERS -= 1
        if _generation_cancelled():
            return None
        _GENERATIONS_IN_USE += 1
        lease = _GenerationLease(_current_generation_run_id())
        _GENERATION_LEASES.append(lease)
        return lease


def _release_generation_lease_locked(lease: _GenerationLease) -> None:
    global _GENERATIONS_IN_USE
    if lease.released:
        return
    lease.released = True
    try:
        _GENERATION_LEASES.remove(lease)
    except ValueError:
        pass
    if _GENERATIONS_IN_USE > 0:
        _GENERATIONS_IN_USE -= 1


def _release_local_generation_slot(lease: _GenerationLease) -> None:
    """Return one slot once. The shared llama-server stays up."""
    with _GENERATION_COND:
        _release_generation_lease_locked(lease)
        _GENERATION_COND.notify_all()


def _bind_http_abort(abort: _HttpAbort) -> bool:
    """Attach ``abort`` to this thread's lease. False when Stop already released it.

    No lease means this call is not under ``generate_chat``. It proceeds and
    there is nothing for Stop to close.
    """
    lease = _ACTIVE_LEASE.get()
    if lease is None:
        return True
    with _GENERATION_COND:
        if lease.released:
            return False
        lease.abort = abort
        return True


def _unbind_http_abort(abort: _HttpAbort) -> None:
    lease = _ACTIVE_LEASE.get()
    if lease is None:
        return
    with _GENERATION_COND:
        if lease.abort is abort:
            lease.abort = None


def release_local_generation_for_run(run_id: str | None) -> None:
    """Return slots held by a stopped run and wake that run's abort.

    The abort runs before the slot is returned. It waits until the HTTP read
    or the in-process body leaves, or until the join bound, and it runs
    outside the slot lock. It does not stop the shared server and it does not
    close a different run's client. A run that holds nothing still wakes
    waiters; the slot count stays put. An empty run id does nothing.
    """
    if not run_id:
        return
    aborts: list[Any] = []
    with _GENERATION_COND:
        matched = [lease for lease in _GENERATION_LEASES if lease.run_id == run_id]
        for lease in matched:
            abort = lease.abort
            lease.abort = None
            if abort is not None:
                aborts.append(abort)
    for abort in aborts:
        try:
            abort()
        except Exception:
            pass
    with _GENERATION_COND:
        matched = [lease for lease in _GENERATION_LEASES if lease.run_id == run_id]
        for lease in matched:
            _release_generation_lease_locked(lease)
        _GENERATION_COND.notify_all()


class _LocalGenerationSlot:
    """Held for the whole ``generate_chat`` generator, including its yields.

    Stop waits until that lease's HTTP read or in-process body leaves, or
    until the join bound. Then it returns the slot. A later close releases
    the slot only once. The slot is not held after this generator exits.
    """

    def __init__(self, *, wait: bool = True) -> None:
        self._wait = wait
        self._lease: _GenerationLease | None = None
        self._token: contextvars.Token[Any] | None = None

    def __enter__(self) -> "_LocalGenerationSlot":
        self._lease = _acquire_local_generation_slot(wait=self._wait)
        self._token = _ACTIVE_LEASE.set(self._lease)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        lease = self._lease
        self._lease = None
        token = self._token
        self._token = None
        try:
            if lease is not None:
                _release_local_generation_slot(lease)
        finally:
            if token is not None:
                _ACTIVE_LEASE.reset(token)
        return False

    @property
    def held(self) -> bool:
        return self._lease is not None


def _llama_cpp_stream_deltas(llm: Any, messages: list[dict[str, str]], max_tokens: int):
    """Yield llama.cpp content deltas. Return when this run is cancelled.

    ``stream=True`` yields each delta. ``stream=False`` joins them and yields
    that string once. Both use this loop, so Stop is seen between chunks.
    """
    it = llm.create_chat_completion(
        messages=messages, max_tokens=max_tokens, stream=True
    )
    for chunk in it:
        if _generation_cancelled():
            return
        delta = (
            ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content")
            or ""
        )
        if delta:
            yield delta


def _transformers_stop_when_cancelled(input_ids, scores, **kwargs) -> bool:
    """Stop ``model.generate`` when this run is cancelled.

    Passed as ``stopping_criteria=[this]``. A member is called as
    ``criteria(input_ids, scores) -> bool``. True means stop. ``**kwargs``
    is accepted so a caller that forwards extra keywords still reaches this
    check. ``input_ids`` and ``scores`` are unused; cancel is the only signal.

    This checkout does not have the transformers package. This callable is
    not a ``StoppingCriteria``, and it is not wrapped in a
    ``StoppingCriteriaList``. The keyword ``stopping_criteria`` was not
    checked against an installed copy. The return is a Python bool, not a
    per-row boolean tensor.
    """
    del input_ids, scores, kwargs
    return _generation_cancelled()


def generate_chat(
    messages: list[dict[str, str]],
    *,
    max_tokens: int = 1024,
    stream: bool = False,
    wait: bool = True,
):
    """One local completion, limited to the current plan's slot count.

    The default waits while every slot is already inside this function.
    ``wait=False`` raises ``LocalGenerationBusy`` when every slot is taken.
    That path does not cancel the holder. Stop closes that run's HTTP read,
    or waits for an in-process body, and returns the slot once it leaves or
    when the join bound expires. A stopped waiter leaves without
    taking a slot. Cloud clients do not enter here, and this wait does not
    start or stop the shared server.
    """
    with _LocalGenerationSlot(wait=wait) as slot:
        if not slot.held:
            if not wait:
                raise LocalGenerationBusy("local generation slot is busy")
            return
        yield from _generate_chat_body(
            messages, max_tokens=max_tokens, stream=stream
        )


def _generate_chat_body(
    messages: list[dict[str, str]],
    *,
    max_tokens: int = 1024,
    stream: bool = False,
):
    max_tokens = _cap_generation_tokens(max_tokens)
    if _RUNTIME.get("llm") is None:
        ensure_ready()
    if _generation_cancelled():
        return
    backend = _RUNTIME.get("backend")
    llm = _RUNTIME.get("llm")
    clean = []
    for m in messages:
        role = (m.get("role") or "user").strip().lower()
        if role not in ("system", "user", "assistant"):
            role = "user"
        content = m.get("content")
        if isinstance(content, list):
            content = " ".join(
                str(p.get("text") or "") for p in content if isinstance(p, dict)
            )
        clean.append({"role": role, "content": str(content or "").strip() or " "})

    if backend in ("llama_server", "openai_compat", "geniex", "accel_server"):
        from openai import OpenAI

        if not isinstance(llm, dict) or not llm.get("base_url"):
            ensure_ready()
            llm = _RUNTIME.get("llm")
        if not isinstance(llm, dict) or not llm.get("base_url"):
            raise RuntimeError("No local model is loaded.")

        chat_model = "local"
        request_extra: dict[str, Any] = {}
        if backend in ("openai_compat", "geniex", "accel_server"):
            chat_model = (
                (_RUNTIME.get("remote_model") or "").strip()
                or "local"
            )
        if backend == "geniex":
            request_extra = {"extra_body": {"enable_think": False}}
            from agents.geniex_bin import server_process_alive, wait_until_ready

            if not server_process_alive() or not wait_until_ready(timeout_sec=60.0):
                ensure_ready()
                llm = _RUNTIME.get("llm")
                if not llm or not wait_until_ready(timeout_sec=30.0):
                    raise RuntimeError(
                        "GenieX is still starting. Wait until Settings shows the NPU model ready, then retry."
                    )
        elif backend == "llama_server":
            from agents.llama_cpp_bin import (
                active_runtime_label,
                server_process_alive,
                wait_until_ready,
            )

            # First token can race the load; wait rather than surfacing a raw 503.
            # A healthy server still goes through ensure_ready so a smaller budget
            # can restart the process this sidecar owns.
            # Only advertise LOADING/READY when the server is not already warm —
            # flipping the job on every turn made the UI show
            # "Loading model weights into memory…" for each chat message.
            mid = loaded_model_id() or ""
            already_warm = bool(
                server_process_alive() and wait_until_ready(timeout_sec=2.0)
            )
            if not already_warm:
                _set_job(
                    status=LocalModelJobStatus.LOADING.value,
                    message="Loading model weights into memory…",
                    model_id=mid,
                    error="",
                )
            ensure_ready()
            llm = _RUNTIME.get("llm")
            if not server_process_alive() or not wait_until_ready(timeout_sec=240.0):
                if not llm or not wait_until_ready(timeout_sec=120.0):
                    from agents.llama_cpp_bin import last_server_error_tail

                    tail = (last_server_error_tail(400) or "").strip()
                    hint = f" Detail: {tail}" if tail else ""
                    _set_job(
                        status=LocalModelJobStatus.ERROR.value,
                        message="Local model failed to become ready",
                        error="load timeout",
                        model_id=mid,
                    )
                    raise RuntimeError(
                        "Local model is still loading or failed to start "
                        f"(runtime={active_runtime_label()}). First load on CPU can take "
                        "one to a few minutes; try again, or pick a smaller model in Settings."
                        f"{hint}"
                    )
            if not already_warm:
                _set_job(
                    status=LocalModelJobStatus.READY.value,
                    progress=100,
                    message="Model ready",
                    model_id=loaded_model_id() or mid,
                    error="",
                )

        client = OpenAI(api_key="local", base_url=llm["base_url"])
        # Every HTTP backend waits until this read leaves or the join bound expires.
        # GenieX uses _NpuHttpAbort and the same _HTTP_ABORT_JOIN_SEC bound.
        read_left = threading.Event()
        if backend == "geniex":
            from agents.models.npu_client import _NpuHttpAbort

            abort = _NpuHttpAbort(client, read_left)
        else:
            abort = _HttpAbort(client, read_left)
        if not _bind_http_abort(abort):
            # Stop already returned this lease. Do not open another read.
            read_left.set()
            abort()
            return
        last_exc: BaseException | None = None
        try:
            for attempt in range(40):
                if abort.fired or _generation_cancelled():
                    return
                try:
                    if stream:
                        stream_obj = client.chat.completions.create(
                            model=chat_model,
                            messages=clean,
                            max_tokens=max_tokens,
                            stream=True,
                            **request_extra,
                        )
                        abort.arm_stream(stream_obj)
                        try:
                            for chunk in stream_obj:
                                if _generation_cancelled():
                                    return
                                delta = (
                                    chunk.choices[0].delta.content
                                    if chunk.choices
                                    else None
                                )
                                if delta:
                                    yield delta
                            return
                        finally:
                            abort.disarm_stream()
                    resp = client.chat.completions.create(
                        model=chat_model,
                        messages=clean,
                        max_tokens=max_tokens,
                        **request_extra,
                    )
                    yield (resp.choices[0].message.content or "").strip()
                    return
                except Exception as exc:
                    if abort.fired or _generation_cancelled():
                        return
                    last_exc = exc
                    if _is_model_loading_error(exc) and attempt < 39:
                        time.sleep(1.0)
                        continue
                    break
        finally:
            # A poll can leave the read before Stop takes the lease. Close
            # once here as well. A normal finish is not a cancel, so this
            # does not drop the server. Stop is still inside abort() until
            # this read sets read_left, or until the join bound.
            read_left.set()
            if _generation_cancelled():
                try:
                    abort()
                except Exception:
                    pass
            _unbind_http_abort(abort)
        if last_exc is not None and _is_model_loading_error(last_exc):
            label = "local server"
            if backend == "geniex":
                label = "geniex"
            elif backend == "llama_server":
                from agents.llama_cpp_bin import active_runtime_label

                label = active_runtime_label()
            raise RuntimeError(
                "Local model was still loading when the reply started "
                f"(runtime={label}). Wait until Settings shows it ready, then retry."
            ) from last_exc
        if last_exc is not None:
            raise last_exc
        return

    # No socket on these backends. Stop waits until this block leaves, or
    # until the same join bound the HTTP abort uses.
    if backend == "llama_cpp":
        with _InProcessAbort() as abort:
            if not abort.bound:
                return
            if stream:
                yield from _llama_cpp_stream_deltas(llm, clean, max_tokens)
                return
            # One joined reply. Cancel between chunks returns before this yield,
            # so a one-shot create_chat_completion cannot keep the slot.
            text = "".join(_llama_cpp_stream_deltas(llm, clean, max_tokens))
            if _generation_cancelled():
                return
            yield text
            return

    if backend == "transformers":
        with _InProcessAbort() as abort:
            if not abort.bound:
                return
            import torch

            tok = llm["tok"]
            model = llm["model"]
            prompt = tok.apply_chat_template(
                clean, tokenize=False, add_generation_prompt=True
            )
            inputs = tok(prompt, return_tensors="pt")
            with torch.no_grad():
                ids = model.generate(
                    **inputs,
                    max_new_tokens=max_tokens,
                    do_sample=False,
                    pad_token_id=tok.eos_token_id,
                    stopping_criteria=[_transformers_stop_when_cancelled],
                )
            gen = ids[0][inputs["input_ids"].shape[1] :]
            text = tok.decode(gen, skip_special_tokens=True)
            # Cancel during generate returns before this yield for both
            # stream flags. Do not yield an empty string.
            if _generation_cancelled():
                return
            yield text
            return

    raise RuntimeError("No local model is loaded.")
