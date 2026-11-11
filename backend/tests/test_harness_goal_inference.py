"""Inference budget: hypothetical machines, probe failure, and no model load."""
from __future__ import annotations

import contextvars
import inspect
import os
import statistics
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agents.hardware import (
    INFERENCE_BUDGET_KEYS,
    inference_budget,
    plan_inference_budget,
    plan_local_launch,
    read_gguf_hint,
)
from agents.llama_cpp_bin import build_server_args, resolve_server_offload

_NVIDIA_6 = {
    "kind": "gpu",
    "vendor": "nvidia",
    "name": "NVIDIA GeForce RTX 3060 Laptop GPU",
    "memory_gb": 6.0,
    "memory_shared": False,
    "source": "nvidia-smi",
}
_NVIDIA_24 = {
    "kind": "gpu",
    "vendor": "nvidia",
    "name": "NVIDIA GeForce RTX 4090",
    "memory_gb": 24.0,
    "memory_shared": False,
    "source": "nvidia-smi",
}
_QWEN7 = {
    "id": "qwen25-7b-q4",
    "repo_id": "bartowski/Qwen2.5-7B-Instruct-GGUF",
    "size_gb": 4.7,
}
_SMALL = {
    "id": "qwen25-3b-q4",
    "repo_id": "bartowski/Qwen2.5-3B-Instruct-GGUF",
    "size_gb": 2.0,
}


def _cuda_plan(**kwargs):
    fields = {"runtimes": {"cuda": True}}
    fields.update(kwargs)
    return plan_inference_budget(**fields)


class InferenceBudgetTests(unittest.TestCase):
    def test_required_keys_and_types(self):
        budget = _cuda_plan(ram_gb=16, devices=[_NVIDIA_6], free_ram_gb=6)
        for key in INFERENCE_BUDGET_KEYS:
            self.assertIn(key, budget)
        self.assertIsInstance(budget["device"], str)
        self.assertIsInstance(budget["runtime"], str)
        self.assertIsInstance(budget["max_concurrent_local_slots"], int)
        self.assertIsInstance(budget["context_tokens"], int)
        self.assertIsInstance(budget["headroom_mb"], int)
        self.assertIsInstance(budget["notes"], str)
        self.assertIsInstance(budget["reliable"], bool)
        self.assertTrue(budget["vram_mb"] is None or isinstance(budget["vram_mb"], int))
        self.assertTrue(budget["ram_mb"] is None or isinstance(budget["ram_mb"], int))

    def test_16gb_ram_6gb_vram_is_a_small_model_plan(self):
        budget = _cuda_plan(ram_gb=16, devices=[dict(_NVIDIA_6)], free_ram_gb=6)
        self.assertTrue(budget["reliable"])
        self.assertEqual(budget["device"], "cuda")
        self.assertEqual(budget["runtime"], "llama.cpp-cuda")
        self.assertEqual(budget["max_concurrent_local_slots"], 1)
        self.assertEqual(budget["context_tokens"], 8192)
        self.assertEqual(budget["vram_mb"], 6144)
        self.assertEqual(budget["ram_mb"], 16384)
        self.assertEqual(budget["headroom_mb"], 4096)
        self.assertLessEqual(budget["reference_gb"], 3.0)
        self.assertIn("3B", budget["notes"])
        self.assertIn("4B", budget["notes"])
        self.assertNotIn("32B", budget["notes"])
        self.assertNotIn("full quality parity", budget["notes"].lower())
        heavy = plan_local_launch(budget, model_gb=4.7, entry=_QWEN7)
        small = plan_local_launch(budget, model_gb=2.0, entry=_SMALL)
        self.assertGreater(heavy["ngl"], 0)
        self.assertLess(heavy["ngl"], 99)
        self.assertFalse(heavy["full_gpu"])
        self.assertEqual(heavy["n_parallel"], 1)
        self.assertLessEqual(heavy["n_ctx"], 8192)
        self.assertEqual(small["ngl"], 99)
        self.assertTrue(small["full_gpu"])
        args = build_server_args(
            "llama-server",
            "model.gguf",
            n_ctx=heavy["n_ctx"],
            n_parallel=heavy["n_parallel"],
            threads=4,
            ngl=heavy["ngl"],
            cache_k=heavy["cache_k"],
            cache_v=heavy["cache_v"],
            flash_attn=heavy["flash_attn"],
        )
        self.assertEqual(args[args.index("-ngl") + 1], str(heavy["ngl"]))
        self.assertNotEqual(args[args.index("-ngl") + 1], "99")
        self.assertEqual(args[args.index("-np") + 1], "1")
        self.assertEqual(args[args.index("-c") + 1], str(heavy["n_ctx"]))
        self.assertIn("--flash-attn", args)
        self.assertEqual(args[args.index("--cache-type-k") + 1], "q8_0")

    def test_snapdragon_class_stays_on_cpu_until_geniex_exists(self):
        devices = [
            {
                "kind": "gpu",
                "vendor": "qualcomm",
                "name": "Qualcomm(R) Adreno(TM) X1-85 GPU",
                "memory_gb": None,
                "memory_shared": True,
            },
            {
                "kind": "npu",
                "vendor": "qualcomm",
                "name": "Snapdragon(R) X Elite - Qualcomm(R) Hexagon(TM) NPU",
                "memory_shared": True,
            },
        ]
        cpu = plan_inference_budget(ram_gb=31.57, devices=devices, runtimes={"geniex": False}, free_ram_gb=12)
        self.assertEqual(cpu["device"], "cpu")
        self.assertEqual(cpu["runtime"], "llama.cpp-cpu")
        self.assertEqual(cpu["max_concurrent_local_slots"], 1)
        self.assertEqual(cpu["context_tokens"], 8192)
        self.assertGreaterEqual(cpu["reference_gb"], 4.0)
        self.assertIn("Adreno", cpu["notes"])
        self.assertIn("GenieX", cpu["notes"])
        launch = plan_local_launch(cpu, model_gb=4.9)
        self.assertEqual(launch["ngl"], 0)
        self.assertLessEqual(launch["n_ctx"], 8192)

    def test_cpu_only_plan(self):
        import agents.hardware as hw

        budget = plan_inference_budget(ram_gb=16, devices=[], runtimes={}, free_ram_gb=6)
        self.assertTrue(budget["reliable"])
        self.assertEqual(budget["device"], "cpu")
        self.assertEqual(budget["runtime"], "llama.cpp-cpu")
        self.assertIsNone(budget["vram_mb"])
        self.assertEqual(budget["max_concurrent_local_slots"], 1)
        self.assertEqual(budget["context_tokens"], 4096)
        self.assertEqual(budget["reference_gb"], 2.5)
        self.assertEqual(budget["ram_mb"], 16384)
        self.assertEqual(budget["headroom_mb"], 4096)
        self.assertGreaterEqual(budget["headroom_mb"], 3072)
        self.assertIn("a 3B-4B Q4 model", budget["notes"])
        self.assertNotIn("3072", budget["notes"])
        weights = 2.5 * 1024.0
        kib = hw._kv_kib(2.5, hw._kv_mode_for("cpu", None, 16384))
        safety = hw._safety_for("cpu")
        kv = hw._kv_mib(4096, 1, kib, safety)
        need = budget["headroom_mb"] + weights + kv + 768
        self.assertEqual(kib, 73.5)
        self.assertEqual(safety, 1.25)
        self.assertEqual(weights, 2560.0)
        self.assertEqual(kv, 367.5)
        self.assertEqual(need, 7791.5)
        self.assertLessEqual(need, budget["ram_mb"])
        self.assertTrue(
            hw._weights_fit(
                device="cpu",
                weights_mb=weights,
                kv_mb=kv,
                usable_mb=None,
                ram_mb=16384,
                headroom_mb=4096,
            )
        )
        kv_8192 = hw._kv_mib(8192, 1, kib, safety)
        need_8192 = budget["headroom_mb"] + weights + kv_8192 + 768
        self.assertEqual(kv_8192, 735.0)
        self.assertEqual(need_8192, 8159.0)
        self.assertTrue(
            hw._weights_fit(
                device="cpu",
                weights_mb=weights,
                kv_mb=kv_8192,
                usable_mb=None,
                ram_mb=16384,
                headroom_mb=4096,
            )
        )
        self.assertEqual(hw._useful_cap("cpu", 2.5, 16384), 4096)
        launch = plan_local_launch(budget, model_gb=2.0, entry=_SMALL)
        self.assertEqual(launch["ngl"], 0)
        self.assertEqual(launch["n_parallel"], 1)
        self.assertLessEqual(launch["n_ctx"], 4096)
        self.assertEqual(launch["device"], "cpu")

        pressed = plan_inference_budget(ram_gb=16, devices=[], runtimes={}, free_ram_gb=2)
        self.assertEqual(pressed["device"], "cpu")
        self.assertEqual(pressed["runtime"], "llama.cpp-cpu")
        self.assertTrue(pressed["reliable"])
        self.assertEqual(pressed["context_tokens"], 4096)
        self.assertLessEqual(pressed["context_tokens"], 4096)
        self.assertEqual(pressed["reference_gb"], 2.0)
        self.assertEqual(pressed["ram_mb"], 16384)
        self.assertEqual(pressed["headroom_mb"], 4096)
        self.assertIn("2048", pressed["notes"])
        self.assertIn("3072", pressed["notes"])
        self.assertIn("a 3B-4B Q4 model", pressed["notes"])
        self.assertTrue(
            hw._weights_fit(
                device="cpu",
                weights_mb=weights,
                kv_mb=kv,
                usable_mb=None,
                ram_mb=16384,
                headroom_mb=4096,
            )
        )

        tight = plan_inference_budget(ram_gb=4, devices=[], runtimes={}, free_ram_gb=2)
        self.assertEqual(tight["device"], "cpu")
        self.assertEqual(tight["reference_gb"], 0.8)
        self.assertLessEqual(tight["reference_gb"], 2.0)
        self.assertEqual(tight["ram_mb"], 4096)
        self.assertEqual(tight["headroom_mb"], 1024)
        tight_kv = hw._kv_mib(4096, 1, kib, safety)
        tight_need = tight["headroom_mb"] + weights + tight_kv + 768
        self.assertEqual(tight_kv, 367.5)
        self.assertEqual(tight_need, 4719.5)
        self.assertGreater(tight_need, tight["ram_mb"])
        self.assertFalse(
            hw._weights_fit(
                device="cpu",
                weights_mb=weights,
                kv_mb=tight_kv,
                usable_mb=None,
                ram_mb=tight["ram_mb"],
                headroom_mb=tight["headroom_mb"],
            )
        )
        tight_kv_2048 = hw._kv_mib(2048, 1, kib, safety)
        tight_need_2048 = tight["headroom_mb"] + weights + tight_kv_2048 + 768
        self.assertEqual(tight_kv_2048, 183.75)
        self.assertEqual(tight_need_2048, 4535.75)
        self.assertGreater(tight_need_2048, tight["ram_mb"])
        self.assertFalse(
            hw._weights_fit(
                device="cpu",
                weights_mb=weights,
                kv_mb=tight_kv_2048,
                usable_mb=None,
                ram_mb=tight["ram_mb"],
                headroom_mb=tight["headroom_mb"],
            )
        )

    def test_high_memory_gpu_plan(self):
        budget = _cuda_plan(ram_gb=64, devices=[dict(_NVIDIA_24)], free_ram_gb=48)
        self.assertTrue(budget["reliable"])
        self.assertEqual(budget["device"], "cuda")
        self.assertEqual(budget["runtime"], "llama.cpp-cuda")
        self.assertGreaterEqual(budget["max_concurrent_local_slots"], 2)
        self.assertGreaterEqual(budget["context_tokens"], 16384)
        self.assertGreaterEqual(budget["reference_gb"], 8.0)
        self.assertEqual(budget["vram_mb"], 24576)
        self.assertEqual(budget["ram_mb"], 65536)
        launch = plan_local_launch(
            budget,
            model_gb=4.9,
            entry={"id": "llama31-8b-q4", "repo_id": "Meta-Llama-3.1-8B", "size_gb": 4.9},
        )
        self.assertEqual(launch["ngl"], 99)
        self.assertTrue(launch["full_gpu"])
        self.assertGreaterEqual(launch["n_ctx"], 8192)

    def test_low_free_ram_shrinks_a_large_machine(self):
        budget = _cuda_plan(ram_gb=64, devices=[dict(_NVIDIA_24)], free_ram_gb=1.0)
        self.assertTrue(budget["reliable"])
        self.assertEqual(budget["device"], "cuda")
        self.assertEqual(budget["max_concurrent_local_slots"], 1)
        self.assertLessEqual(budget["context_tokens"], 4096)
        self.assertLessEqual(budget["reference_gb"], 3.0)
        self.assertIn("3072", budget["notes"])

    def test_unverified_nvidia_stays_on_cpu(self):
        budget = plan_inference_budget(
            ram_gb=32,
            devices=[dict(_NVIDIA_24)],
            runtimes={"cuda": False, "vulkan": True},
            free_ram_gb=16,
        )
        self.assertEqual(budget["device"], "cpu")
        self.assertIn("CUDA is not selected", budget["notes"])

    def test_amd_vulkan_is_not_rocm(self):
        budget = plan_inference_budget(
            ram_gb=32,
            devices=[
                {
                    "kind": "gpu",
                    "vendor": "amd",
                    "name": "AMD Radeon RX 7800 XT",
                    "memory_gb": 16.0,
                    "memory_shared": False,
                }
            ],
            runtimes={"rocm": False, "vulkan": True},
            free_ram_gb=12,
        )
        self.assertEqual(budget["device"], "vulkan")
        self.assertEqual(budget["runtime"], "llama.cpp-vulkan")
        self.assertNotIn("rocm", budget["runtime"])

    def test_intel_npu_is_not_a_gguf_accelerator(self):
        budget = plan_inference_budget(
            ram_gb=16,
            devices=[{"kind": "npu", "vendor": "intel", "name": "Intel(R) AI Boost", "memory_shared": True}],
            runtimes={},
            free_ram_gb=6,
        )
        self.assertEqual(budget["device"], "cpu")
        self.assertEqual(budget["max_concurrent_local_slots"], 1)
        self.assertIn("Intel NPU", budget["notes"])

    def test_qualcomm_geniex_is_one_short_sequence(self):
        budget = plan_inference_budget(
            ram_gb=16,
            devices=[{"kind": "npu", "vendor": "qualcomm", "name": "Hexagon NPU", "memory_shared": True}],
            runtimes={"geniex": True},
            free_ram_gb=6,
        )
        self.assertEqual(budget["device"], "npu")
        self.assertEqual(budget["runtime"], "geniex")
        self.assertEqual(budget["max_concurrent_local_slots"], 1)
        self.assertLessEqual(budget["context_tokens"], 4096)
        launch = plan_local_launch(budget, model_gb=2.5)
        self.assertEqual(launch["ngl"], 0)
        self.assertEqual(launch["device"], "npu")

    def test_probe_failure_is_conservative(self):
        budget = plan_inference_budget(probe_ok=False, probe_error="nvidia-smi timed out")
        self.assertFalse(budget["reliable"])
        self.assertEqual(budget["max_concurrent_local_slots"], 1)
        self.assertEqual(budget["device"], "cpu")
        self.assertLessEqual(budget["context_tokens"], 2048)
        self.assertIn("nvidia-smi timed out", budget["notes"])
        for key in INFERENCE_BUDGET_KEYS:
            self.assertIn(key, budget)

    def test_planner_is_pure_and_repeatable(self):
        def boom(*_args, **_kwargs):
            raise AssertionError("planner touched the machine")

        samples = []
        with (
            patch("agents.hardware.detect_hardware", side_effect=boom),
            patch("agents.hardware._run", side_effect=boom),
            patch("agents.hardware.subprocess.run", side_effect=boom),
        ):
            for _ in range(40):
                started = time.perf_counter()
                budget = _cuda_plan(ram_gb=16, devices=[dict(_NVIDIA_6)], free_ram_gb=6)
                samples.append((time.perf_counter() - started) * 1_000_000)
        again = _cuda_plan(ram_gb=16, devices=[dict(_NVIDIA_6)], free_ram_gb=6)
        self.assertEqual(budget, again)
        median = statistics.median(samples)
        print(
            "planner_us min={:.1f} median={:.1f} max={:.1f}".format(
                min(samples), median, max(samples)
            )
        )
        self.assertLess(median, 5_000)

    def test_inference_budget_does_not_load_a_model(self):
        import agents.hardware as hw

        source = inspect.getsource(hw.inference_budget)
        self.assertNotIn("load_model", source)
        self.assertNotIn("start_server", source)
        self.assertNotIn("Llama", source)
        snap = {
            "probe": "ready",
            "system_ram_gb": 16.0,
            "devices": [dict(_NVIDIA_6)],
        }
        with (
            patch("agents.hardware.hardware_snapshot", return_value=snap),
            patch("agents.hardware._available_ram_gb", return_value=6.0),
            patch("agents.hardware._verified_runtimes", return_value={"cuda": True}),
            patch("agents.llama_cpp_bin.start_server", side_effect=AssertionError("start_server")),
            patch("agents.llama_cpp_bin.ensure_binary", side_effect=AssertionError("ensure_binary")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            budget = inference_budget(allow_probe=False)
        self.assertEqual(budget["device"], "cuda")
        self.assertEqual(budget["max_concurrent_local_slots"], 1)
        self.assertTrue(budget["reliable"])

    def test_live_budget_returns_schema_without_loading(self):
        import agents.hardware as hw
        from config import data_root

        path = data_root() / "hardware.json"
        before = path.read_bytes() if path.is_file() else None
        old_cache, old_at = hw._CACHE, hw._CACHE_AT
        try:
            with (
                patch("agents.llama_cpp_bin.start_server", side_effect=AssertionError("start_server")),
                patch("agents.llama_cpp_bin.ensure_binary", side_effect=AssertionError("ensure_binary")),
                patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            ):
                started = time.perf_counter()
                budget = inference_budget()
                elapsed = time.perf_counter() - started
            print(f"live_budget_s {elapsed:.3f} device={budget['device']} reliable={budget['reliable']}")
            for key in INFERENCE_BUDGET_KEYS:
                self.assertIn(key, budget)
            self.assertIsInstance(budget["reliable"], bool)
            self.assertEqual(budget["max_concurrent_local_slots"] >= 1, True)
            self.assertGreaterEqual(budget["context_tokens"], 2048)
            if not budget["reliable"]:
                self.assertEqual(budget["max_concurrent_local_slots"], 1)
                self.assertTrue(budget["notes"])
        finally:
            hw._CACHE, hw._CACHE_AT = old_cache, old_at
            if before is None:
                if path.is_file():
                    path.unlink()
            else:
                path.write_bytes(before)

    def test_gguf_header_sets_layers_without_mapping_weights(self):
        def kv(key: bytes, value: int) -> bytes:
            return struct.pack("<Q", len(key)) + key + struct.pack("<I", 4) + struct.pack("<I", value)

        blob = b"".join(
            [
                b"GGUF",
                struct.pack("<I", 3),
                struct.pack("<Q", 0),
                struct.pack("<Q", 2),
                kv(b"llama.block_count", 40),
                kv(b"llama.expert_count", 8),
            ]
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tiny.gguf"
            path.write_bytes(blob)
            hint = read_gguf_hint(path)
            self.assertEqual(hint.get("block_count"), 40)
            self.assertEqual(hint.get("expert_count"), 8)
            budget = _cuda_plan(ram_gb=16, devices=[dict(_NVIDIA_6)], free_ram_gb=6)
            launch = plan_local_launch(budget, model_gb=4.7, model_path=str(path), entry=_QWEN7)
        self.assertEqual(launch["layers"], 40)
        self.assertEqual(launch["ngl"], 0)
        self.assertIn("experts", launch["notes"].lower())
        self.assertEqual(read_gguf_hint(path.parent / "missing.gguf"), {})

    def test_unknown_binary_cannot_invent_gpu_layers(self):
        self.assertEqual(resolve_server_offload("win-cpu-x64.zip", "llama-server.exe", 99, 99), 0)
        self.assertEqual(resolve_server_offload("win-opencl-adreno-arm64.zip", "llama-server.exe", 99, 24), 0)
        self.assertEqual(resolve_server_offload("mystery.zip", "llama-server.exe", None, 99), 0)
        self.assertEqual(resolve_server_offload("win-cuda-12.4-x64.zip", "llama-server.exe", 99, 24), 24)
        self.assertEqual(resolve_server_offload("win-cuda-12.4-x64.zip", "llama-server.exe", 99, 99), 99)
        self.assertEqual(resolve_server_offload("win-cuda-12.4-x64.zip", "llama-server.exe", 0, 99), 0)


def _hw(usable_gb: float, ram_gb: float, devices: list[dict]) -> dict:
    return {
        "usable_memory_gb": usable_gb,
        "system_ram_gb": ram_gb,
        "devices": devices,
        "has_gpu": any(d.get("kind") == "gpu" for d in devices),
        "has_npu": any(d.get("kind") == "npu" for d in devices),
    }


def _suggest(hw: dict, budget):
    """The Settings suggestion. A passed plan is the ceiling. No model load."""
    from agents.local_models import recommend

    with (
        patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        patch("agents.llama_cpp_bin.start_server", side_effect=AssertionError("start_server")),
        patch("agents.llama_cpp_bin.ensure_binary", side_effect=AssertionError("ensure_binary")),
    ):
        return recommend(hw, budget=budget)


def _row(payload: dict, model_id: str) -> dict:
    return next(row for row in payload["catalog"] if row["id"] == model_id)


class CatalogSuggestionTests(unittest.TestCase):
    """recommend() is the name Settings shows. It follows plan_inference_budget."""

    def test_6gb_plan_keeps_the_fit_at_the_reference_and_context(self):
        from agents.local_models import _visible_catalog, advertised_local_context
        from agents.models.effort import capability

        budget = _cuda_plan(ram_gb=16, devices=[dict(_NVIDIA_6)], free_ram_gb=6)
        self.assertEqual(budget["context_tokens"], 8192)
        self.assertLessEqual(budget["reference_gb"], 2.5)
        hw = _hw(6.0, 16, [dict(_NVIDIA_6)])
        payload = _suggest(hw, budget)
        self.assertEqual(
            [row["id"] for row in payload["catalog"]],
            [row["id"] for row in _visible_catalog(hw)],
        )
        suggested = _row(payload, payload["suggested_model_id"])
        self.assertEqual(payload["suggested_model_id"], "phi35-mini-q4")
        self.assertEqual(suggested["size_gb"], 2.5)
        self.assertTrue(suggested["fits"])
        self.assertTrue(suggested["recommended"])
        self.assertLessEqual(suggested["size_gb"], budget["reference_gb"])
        self.assertEqual(
            suggested["size_gb"],
            max(row["size_gb"] for row in payload["catalog"] if row["fits"]),
        )
        from agents.local_context import family_max_context
        from agents.local_models import catalog_entry

        family = family_max_context(catalog_entry(payload["suggested_model_id"]))
        self.assertEqual(family, 4096)
        self.assertLess(family, budget["context_tokens"])
        self.assertEqual(payload["suggested_context_tokens"], min(budget["context_tokens"], family))
        self.assertNotEqual(payload["suggested_context_tokens"], 8192)
        self.assertLessEqual(payload["suggested_context_tokens"], budget["context_tokens"])
        self.assertEqual(advertised_local_context(16384, budget), 8192)
        self.assertEqual(advertised_local_context(4096, budget), 4096)
        for device in payload["devices"]:
            named = _row(payload, device["suggested_model_id"])
            self.assertLessEqual(named["size_gb"], budget["reference_gb"])
        for model_id in ("qwen25-7b-q4", "llama31-8b-q4", "qwen25-14b-q4", "qwen25-32b-q4", "qwen25-72b-q3"):
            row = _row(payload, model_id)
            self.assertGreater(row["size_gb"], budget["reference_gb"])
            self.assertFalse(row["fits"])
            self.assertFalse(row["recommended"])
            self.assertEqual(row["fit_note"], "does not fit this machine")
        with patch("agents.hardware.inference_budget", return_value=budget):
            self.assertEqual(capability("openai")["context_tokens"], 1_050_000)
            self.assertEqual(capability("xai")["context_tokens"], 500_000)
            self.assertEqual(capability("anthropic")["context_tokens"], 1_000_000)
            self.assertEqual(capability("deepseek")["context_tokens"], 1_048_576)
            self.assertEqual(capability("glm")["context_tokens"], 1_000_000)
            self.assertEqual(capability("kimi")["context_tokens"], 1_048_576)
            self.assertLessEqual(capability("local")["context_tokens"], 8192)

    def test_cpu_plan_does_not_suggest_above_the_reference(self):
        budget = plan_inference_budget(ram_gb=16, devices=[], runtimes={}, free_ram_gb=6)
        self.assertEqual(budget["context_tokens"], 4096)
        self.assertEqual(budget["reference_gb"], 2.5)
        self.assertEqual(budget["ram_mb"], 16384)
        self.assertEqual(budget["headroom_mb"], 4096)
        self.assertTrue(budget["reliable"])
        self.assertIn("a 3B-4B Q4 model", budget["notes"])
        weights = 2.5 * 1024.0
        kv = 367.5
        need = budget["headroom_mb"] + weights + kv + 768
        self.assertEqual(weights, 2560.0)
        self.assertEqual(need, 7791.5)
        self.assertLessEqual(need, budget["ram_mb"])
        # 8.5 GB usable is the old catalog ceiling. It used to name an 8B file.
        hw = _hw(
            8.5,
            16,
            [
                {
                    "kind": "gpu",
                    "vendor": "intel",
                    "name": "Intel UHD Graphics",
                    "memory_gb": None,
                    "memory_shared": True,
                    "memory_gb_estimate": 4.0,
                }
            ],
        )
        payload = _suggest(hw, budget)
        suggested = _row(payload, payload["suggested_model_id"])
        self.assertEqual(payload["suggested_model_id"], "phi35-mini-q4")
        self.assertEqual(suggested["size_gb"], 2.5)
        self.assertTrue(suggested["fits"])
        self.assertLessEqual(suggested["size_gb"], budget["reference_gb"])
        self.assertEqual(suggested["size_gb"], budget["reference_gb"])
        three = _row(payload, "qwen25-3b-q4")
        self.assertEqual(three["size_gb"], 2.0)
        self.assertTrue(three["fits"])
        self.assertLess(three["size_gb"], suggested["size_gb"])
        self.assertNotEqual(payload["suggested_model_id"], "llama31-8b-q4")
        self.assertNotEqual(payload["suggested_model_id"], "qwen25-7b-q4")
        from agents.local_context import family_max_context
        from agents.local_models import catalog_entry

        self.assertEqual(family_max_context(catalog_entry("phi35-mini-q4")), 4096)
        self.assertEqual(payload["suggested_context_tokens"], 4096)
        self.assertLessEqual(payload["suggested_context_tokens"], budget["context_tokens"])
        llama = _row(payload, "llama31-8b-q4")
        self.assertEqual(llama["size_gb"], 4.9)
        self.assertGreater(llama["size_gb"], budget["reference_gb"])
        self.assertFalse(llama["fits"])
        self.assertEqual(llama["fit_note"], "does not fit this machine")
        seven = _row(payload, "qwen25-7b-q4")
        self.assertEqual(seven["size_gb"], 4.7)
        self.assertGreater(seven["size_gb"], budget["reference_gb"])
        self.assertFalse(seven["fits"])
        self.assertEqual(seven["fit_note"], "does not fit this machine")
        self.assertGreater(len(payload["catalog"]), 5)
        for device in payload["devices"]:
            named = _row(payload, device["suggested_model_id"])
            self.assertLessEqual(named["size_gb"], budget["reference_gb"])

    def test_24gb_plan_can_name_a_larger_fit_than_the_6gb_plan(self):
        small_budget = _cuda_plan(ram_gb=16, devices=[dict(_NVIDIA_6)], free_ram_gb=6)
        big_budget = _cuda_plan(ram_gb=64, devices=[dict(_NVIDIA_24)], free_ram_gb=48)
        small = _suggest(_hw(6.0, 16, [dict(_NVIDIA_6)]), small_budget)
        big = _suggest(_hw(24.0, 64, [dict(_NVIDIA_24)]), big_budget)
        small_row = _row(small, small["suggested_model_id"])
        big_row = _row(big, big["suggested_model_id"])
        self.assertEqual(big["suggested_model_id"], "qwen25-14b-q4")
        self.assertEqual(big_row["size_gb"], 9.0)
        self.assertGreater(big_row["size_gb"], small_row["size_gb"])
        self.assertLessEqual(big_row["size_gb"], big_budget["reference_gb"])
        self.assertTrue(big_row["fits"])
        from agents.local_context import family_max_context
        from agents.local_models import catalog_entry

        family = family_max_context(catalog_entry(big["suggested_model_id"]))
        self.assertGreater(family, 16384)
        self.assertEqual(big_budget["context_tokens"], 16384)
        self.assertEqual(big["suggested_context_tokens"], 16384)
        self.assertLessEqual(big["suggested_context_tokens"], big_budget["context_tokens"])
        heavy = _row(big, "qwen25-32b-q4")
        self.assertGreater(heavy["size_gb"], big_budget["reference_gb"])
        self.assertFalse(heavy["fits"])
        self.assertEqual(heavy["fit_note"], "does not fit this machine")
        self.assertIn("qwen25-72b-q3", {row["id"] for row in big["catalog"]})

    def test_unreliable_plan_does_not_throw_or_claim_a_gpu_fit(self):
        from agents.local_models import advertised_local_context, recommend

        failed = plan_inference_budget(probe_ok=False, probe_error="disk")
        self.assertFalse(failed["reliable"])
        self.assertEqual(failed["context_tokens"], 2048)
        self.assertIsNone(failed["reference_gb"])
        hw = _hw(24.0, 64, [dict(_NVIDIA_24)])
        payload = _suggest(hw, failed)
        self.assertGreater(len(payload["catalog"]), 5)
        self.assertIn("qwen25-72b-q3", {row["id"] for row in payload["catalog"]})
        self.assertIn("smollm2-360m-q8", {row["id"] for row in payload["catalog"]})
        self.assertNotIn("suggested_context_tokens", payload)
        self.assertNotIn("full_gpu", payload)
        self.assertNotEqual(payload.get("suggested_context_tokens"), 2048)
        from agents.local_context import family_max_context
        from agents.local_models import catalog_entry

        family = family_max_context(catalog_entry(payload["suggested_model_id"]))
        self.assertIsNotNone(family)
        self.assertGreater(family, 2048)
        self.assertNotEqual(payload.get("suggested_context_tokens"), family)
        suggested = _row(payload, payload["suggested_model_id"])
        self.assertEqual(payload["suggested_model_id"], "qwen25-32b-q4")
        self.assertEqual(suggested["size_gb"], 20.0)
        self.assertGreater(suggested["size_gb"], 2.5)
        self.assertGreater(sum(1 for row in payload["catalog"] if row["fits"]), 1)
        for row in payload["catalog"]:
            note = str(row.get("fit_note") or "")
            self.assertNotIn("2048", note)
            self.assertNotIn("GPU fit", note)
            self.assertNotIn("gpu is active", note.lower())
        self.assertEqual(advertised_local_context(16384, failed), 16384)
        self.assertNotEqual(advertised_local_context(16384, failed), 2048)
        with patch("agents.hardware.inference_budget", side_effect=RuntimeError("probe down")):
            self.assertEqual(advertised_local_context(1800), 1800)
            raised = recommend(hw)
        self.assertGreater(len(raised["catalog"]), 5)
        self.assertTrue(raised.get("suggested_name"))
        self.assertNotIn("suggested_context_tokens", raised)
        self.assertNotEqual(raised.get("suggested_context_tokens"), 2048)

    def test_suggested_context_follows_the_family_max(self):
        from agents.local_context import family_max_context
        from agents.local_models import catalog_entry
        from agents.models.effort import capability

        small_budget = _cuda_plan(ram_gb=16, devices=[dict(_NVIDIA_6)], free_ram_gb=6)
        wide_budget = _cuda_plan(ram_gb=64, devices=[dict(_NVIDIA_24)], free_ram_gb=48)
        self.assertEqual(small_budget["context_tokens"], 8192)
        self.assertEqual(wide_budget["context_tokens"], 16384)
        small = _suggest(_hw(6.0, 16, [dict(_NVIDIA_6)]), small_budget)
        wide = _suggest(_hw(24.0, 64, [dict(_NVIDIA_24)]), wide_budget)
        small_entry = catalog_entry(small["suggested_model_id"])
        wide_entry = catalog_entry(wide["suggested_model_id"])
        small_family = family_max_context(small_entry)
        wide_family = family_max_context(wide_entry)
        self.assertEqual(small["suggested_model_id"], "phi35-mini-q4")
        self.assertEqual(small_family, 4096)
        self.assertLess(small_family, 8192)
        self.assertEqual(small["suggested_context_tokens"], min(8192, small_family))
        self.assertNotEqual(small["suggested_context_tokens"], 8192)
        self.assertGreater(wide_family, 16384)
        self.assertEqual(wide["suggested_context_tokens"], 16384)
        self.assertNotEqual(wide["suggested_context_tokens"], wide_family)

        failed = plan_inference_budget(probe_ok=False, probe_error="disk")
        failed_pick = _suggest(_hw(24.0, 64, [dict(_NVIDIA_24)]), failed)
        self.assertNotIn("suggested_context_tokens", failed_pick)
        self.assertNotEqual(failed_pick.get("suggested_context_tokens"), 2048)

        mystery = {
            "id": "custom-arch-q4",
            "name": "Custom Arch (Q4)",
            "license": "Apache-2.0",
            "params": "2B",
            "quant": "Q4_K_M",
            "min_vram_gb": 2.0,
            "size_gb": 1.2,
            "repo_id": "example/custom-arch-gguf",
            "filename_hints": ["Q4_K_M"],
        }
        self.assertIsNone(family_max_context(mystery))
        with patch("agents.local_models._visible_catalog", return_value=[mystery]):
            missing_family = _suggest(_hw(6.0, 16, [dict(_NVIDIA_6)]), small_budget)
            with patch("agents.local_context.family_max_context", side_effect=RuntimeError("table")):
                raised_family = _suggest(_hw(6.0, 16, [dict(_NVIDIA_6)]), small_budget)
                raised_probe = _suggest(_hw(24.0, 64, [dict(_NVIDIA_24)]), failed)
        self.assertEqual(missing_family["suggested_model_id"], "custom-arch-q4")
        self.assertEqual(missing_family["suggested_context_tokens"], 8192)
        self.assertNotEqual(missing_family["suggested_context_tokens"], 4096)
        self.assertEqual(raised_family["suggested_context_tokens"], small_budget["context_tokens"])
        self.assertNotIn("suggested_context_tokens", raised_probe)
        self.assertNotEqual(raised_probe.get("suggested_context_tokens"), 2048)

        with patch("agents.hardware.inference_budget", return_value=small_budget):
            self.assertEqual(capability("openai")["context_tokens"], 1_050_000)
            self.assertEqual(capability("xai")["context_tokens"], 500_000)
            self.assertEqual(capability("anthropic")["context_tokens"], 1_000_000)
            self.assertEqual(capability("deepseek")["context_tokens"], 1_048_576)
            self.assertEqual(capability("glm")["context_tokens"], 1_000_000)
            self.assertEqual(capability("kimi")["context_tokens"], 1_048_576)
            self.assertLessEqual(capability("local")["context_tokens"], 8192)


class _AliveProcess:
    def poll(self):
        return None


class OwnedServerContextTests(unittest.TestCase):
    """Reuse compares the launch record with the context this call would start."""

    def setUp(self):
        import agents.llama_cpp_bin as binmod

        self.bin = binmod
        self._proc = binmod._PROC
        self._launch = dict(binmod._LAST_LAUNCH)
        self._variant = binmod._VARIANT
        binmod._VARIANT = None

    def tearDown(self):
        self.bin._PROC = self._proc
        self.bin._LAST_LAUNCH = self._launch
        self.bin._VARIANT = self._variant

    def _run(self, *, owned, recorded, wanted, health=(True, "ok"), wait_result=None):
        binmod = self.bin
        events = []
        binmod._PROC = _AliveProcess() if owned else None
        if recorded is None:
            binmod._LAST_LAUNCH = {}
        else:
            binmod._LAST_LAUNCH = {"n_ctx": recorded, "ngl": 0, "n_parallel": 1, "retry": ""}

        def stop(*_args, **_kwargs):
            events.append("stop")
            binmod._PROC = None

        def attempt(args, exe, timeout_sec, retry):
            events.append(list(args))
            return f"http://127.0.0.1:{binmod.LLAMA_PORT}/v1"

        def budget(_path, _n_ctx, _ngl):
            events.append(("budget", wanted))
            return {
                "n_ctx": wanted,
                "ngl": 0,
                "n_parallel": 1,
                "cache_k": None,
                "cache_v": None,
                "flash_attn": None,
            }

        def ready(_base):
            events.append(("health", health))
            return health

        def wait(*_args, **_kwargs):
            events.append("wait")
            if wait_result is None:
                raise AssertionError("wait_until_ready")
            return wait_result

        def ensure():
            events.append("ensure")
            return Path("llama-server-cpu")

        def marker():
            return {"asset": "win-cpu-x64", "exe": "llama-server-cpu"}

        with (
            patch.object(binmod, "stop_server", stop),
            patch.object(binmod, "_attempt_server", attempt),
            patch.object(binmod, "_launch_from_budget", budget),
            patch.object(binmod, "_health_ready", ready),
            patch.object(binmod, "wait_until_ready", wait),
            patch.object(binmod, "ensure_binary", ensure),
            patch.object(binmod, "_read_marker", marker),
            patch("agents.hardware.inference_budget", side_effect=AssertionError("inference_budget")),
        ):
            url = binmod.start_server("model.gguf", n_ctx=wanted)
        return url, events

    def _context_flag(self, events):
        launched = [item for item in events if isinstance(item, list)]
        self.assertEqual(len(launched), 1)
        args = launched[0]
        self.assertIn("-c", args)
        return args[args.index("-c") + 1]

    def test_a_larger_owned_context_restarts_at_the_new_budget(self):
        for health in ((True, "ok"), (False, "loading")):
            with self.subTest(health=health):
                url, events = self._run(owned=True, recorded=8192, wanted=4096, health=health)
                self.assertTrue(url.endswith("/v1"))
                self.assertIn(("budget", 4096), events)
                self.assertEqual(self._context_flag(events), "4096")
                self.assertNotEqual(self._context_flag(events), "8192")
                self.assertIn("stop", events)
                self.assertLess(events.index("stop"), events.index("ensure"))
                self.assertNotIn("wait", events)

    def test_a_fitting_owned_context_keeps_the_server(self):
        cases = ((4096, 8192), (4096, 4096), (8192, 8192), (2048, 4096))
        for recorded, wanted in cases:
            with self.subTest(recorded=recorded, wanted=wanted):
                url, events = self._run(owned=True, recorded=recorded, wanted=wanted)
                self.assertTrue(url.endswith("/v1"))
                self.assertIn(("budget", wanted), events)
                self.assertNotIn("stop", events)
                self.assertNotIn("ensure", events)
                self.assertNotIn("wait", events)
                self.assertEqual([item for item in events if isinstance(item, list)], [])

    def test_a_loading_owned_server_that_fits_is_not_reloaded(self):
        url, events = self._run(
            owned=True,
            recorded=4096,
            wanted=8192,
            health=(False, "loading"),
            wait_result=True,
        )
        self.assertTrue(url.endswith("/v1"))
        self.assertIn("wait", events)
        self.assertNotIn("stop", events)
        self.assertNotIn("ensure", events)
        self.assertEqual([item for item in events if isinstance(item, list)], [])

    def test_an_external_server_is_not_stopped_to_shrink_context(self):
        url, events = self._run(owned=False, recorded=8192, wanted=4096)
        self.assertTrue(url.endswith("/v1"))
        self.assertIn(("budget", 4096), events)
        self.assertNotIn("stop", events)
        self.assertNotIn("ensure", events)
        self.assertEqual([item for item in events if isinstance(item, list)], [])

        url, events = self._run(
            owned=False,
            recorded=8192,
            wanted=4096,
            health=(False, "loading"),
            wait_result=True,
        )
        self.assertTrue(url.endswith("/v1"))
        self.assertIn("wait", events)
        self.assertNotIn("stop", events)
        self.assertNotIn("ensure", events)

    def test_an_owned_server_without_a_proven_context_stays(self):
        for recorded in (None, 0):
            with self.subTest(recorded=recorded):
                url, events = self._run(owned=True, recorded=recorded, wanted=4096)
                self.assertTrue(url.endswith("/v1"))
                self.assertNotIn("stop", events)
                self.assertNotIn("ensure", events)
                self.assertEqual([item for item in events if isinstance(item, list)], [])


class EnsureReadyOwnedContextTests(unittest.TestCase):
    """A healthy owned llama-server shrinks from ensure_ready when the budget drops."""

    def setUp(self):
        import agents.llama_cpp_bin as binmod
        import agents.local_models as lm

        self.bin = binmod
        self.lm = lm
        self._proc = binmod._PROC
        self._launch = dict(binmod._LAST_LAUNCH)
        self._variant = binmod._VARIANT
        self._runtime = dict(lm._RUNTIME)
        self._job = dict(lm._JOB)
        self._env = os.environ.get("PROMETHEUS_LOCAL_NCTX")
        binmod._VARIANT = None
        self._dir = tempfile.TemporaryDirectory()
        self.path = str(Path(self._dir.name) / "weights.bin")
        Path(self.path).write_bytes(b"not-a-gguf")

    def tearDown(self):
        self.bin._PROC = self._proc
        self.bin._LAST_LAUNCH = self._launch
        self.bin._VARIANT = self._variant
        self.lm._RUNTIME.clear()
        self.lm._RUNTIME.update(self._runtime)
        self.lm._JOB.clear()
        self.lm._JOB.update(self._job)
        if self._env is None:
            os.environ.pop("PROMETHEUS_LOCAL_NCTX", None)
        else:
            os.environ["PROMETHEUS_LOCAL_NCTX"] = self._env
        self._dir.cleanup()

    def _run(
        self,
        *,
        owned,
        recorded,
        context_tokens,
        reliable=True,
        ngl=0,
        env=None,
        chat=False,
        fall_through=False,
    ):
        lm = self.lm
        binmod = self.bin
        events = []
        probes = []
        binmod._PROC = _AliveProcess() if owned else None
        if recorded is None:
            binmod._LAST_LAUNCH = {}
        else:
            binmod._LAST_LAUNCH = {"n_ctx": recorded, "ngl": ngl, "n_parallel": 1, "retry": ""}
        lm._RUNTIME.clear()
        lm._RUNTIME.update(
            {
                "llm": {"base_url": f"http://127.0.0.1:{binmod.LLAMA_PORT}/v1"},
                "backend": "llama_server",
                "model_id": "owned-ctx",
                "chat_model": "Owned",
                "remote_model": "",
                "launch": {"n_ctx": recorded or 0, "ngl": ngl},
            }
        )
        if env is None:
            os.environ.pop("PROMETHEUS_LOCAL_NCTX", None)
        else:
            os.environ["PROMETHEUS_LOCAL_NCTX"] = str(env)

        def budget(*, allow_probe=True):
            probes.append(allow_probe)
            if allow_probe:
                raise AssertionError(f"hardware probe allow_probe={allow_probe}")
            return {
                "context_tokens": context_tokens,
                "reliable": reliable,
                "device": "cpu",
                "runtime": "llama.cpp-cpu",
                "max_concurrent_local_slots": 1,
                "vram_mb": None,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "notes": "",
                "profile": "test",
                "kv_cache": "q8_k",
                "offload": "none",
                "reference_gb": 2.0,
            }

        def plan(budget_row, **_kwargs):
            events.append(("plan", budget_row.get("context_tokens"), budget_row.get("reliable")))
            return {
                "n_ctx": int(budget_row["context_tokens"]),
                "ngl": 0,
                "n_parallel": 1,
                "cache_k": None,
                "cache_v": None,
                "flash_attn": None,
                "budget": dict(budget_row),
            }

        def started(model_path, n_ctx=4096, *, ngl=None):
            events.append(("start", str(model_path), int(n_ctx), ngl))
            return f"http://127.0.0.1:{binmod.LLAMA_PORT}/v1"

        def stop(*_args, **_kwargs):
            events.append("stop")
            raise AssertionError("stop_server")

        def loaded(*_args, **_kwargs):
            events.append("load_model")
            if fall_through:
                return {"ok": True}
            raise AssertionError("load_model")

        def ready(*_args, **_kwargs):
            events.append("ready")
            return True

        def installed(_mid):
            return {"path": self.path, "kind": "gguf"}

        class _Msg:
            content = "ok"

        class _Choice:
            message = _Msg()

        class _Resp:
            choices = [_Choice()]

        class _Completions:
            def create(self, **_kwargs):
                events.append("completion")
                return _Resp()

        class _Chat:
            completions = _Completions()

        class _Client:
            def __init__(self, *args, **kwargs):
                self.chat = _Chat()

        patches = [
            patch.object(binmod, "stop_server", stop),
            patch.object(binmod, "start_server", started),
            patch.object(binmod, "ensure_binary", side_effect=AssertionError("ensure_binary")),
            patch.object(binmod, "wait_until_ready", ready),
            patch("agents.hardware.inference_budget", budget),
            patch("agents.hardware.plan_local_launch", plan),
            patch.object(lm, "load_model", loaded),
            patch.object(lm, "installed_record", installed),
            patch.object(lm, "is_installed", return_value=True),
        ]
        if chat:
            patches.append(patch.object(lm, "_generation_cancelled", return_value=False))
            patches.append(patch("openai.OpenAI", _Client))
        from contextlib import ExitStack

        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            if chat:
                text = "".join(
                    lm.generate_chat([{"role": "user", "content": "hi"}], max_tokens=32)
                )
                events.append(("reply", text))
            else:
                lm.ensure_ready("owned-ctx")
        return events, probes

    def _starts(self, events):
        return [item for item in events if isinstance(item, tuple) and item[0] == "start"]

    def test_a_larger_owned_context_restarts_through_start_server(self):
        events, probes = self._run(owned=True, recorded=8192, context_tokens=4096, ngl=4)
        starts = self._starts(events)
        self.assertEqual(len(starts), 1)
        _kind, path, n_ctx, ngl = starts[0]
        self.assertEqual(path, self.path)
        self.assertEqual(n_ctx, 4096)
        self.assertNotEqual(n_ctx, 8192)
        self.assertEqual(ngl, 4)
        self.assertNotIn("stop", events)
        self.assertNotIn("load_model", events)
        self.assertEqual(probes, [False])
        self.assertTrue(all(probe is False for probe in probes))

    def test_a_fitting_owned_context_keeps_the_early_return(self):
        cases = ((4096, 8192), (4096, 4096), (8192, 8192), (2048, 4096))
        for recorded, wanted in cases:
            with self.subTest(recorded=recorded, wanted=wanted):
                events, probes = self._run(owned=True, recorded=recorded, context_tokens=wanted)
                self.assertEqual(self._starts(events), [])
                self.assertNotIn("stop", events)
                self.assertNotIn("load_model", events)
                self.assertEqual(probes, [False])

    def test_an_explicit_context_override_is_the_budget(self):
        events, probes = self._run(
            owned=True, recorded=8192, context_tokens=8192, env=4096, ngl=4
        )
        starts = self._starts(events)
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0][2], 4096)
        self.assertNotEqual(starts[0][2], 8192)
        self.assertEqual(probes, [False])

        events, probes = self._run(
            owned=True, recorded=8192, context_tokens=4096, env=16384
        )
        self.assertEqual(self._starts(events), [])
        self.assertNotIn("stop", events)
        self.assertEqual(probes, [False])

    def test_an_owned_server_without_a_proven_context_stays(self):
        for recorded in (None, 0):
            with self.subTest(recorded=recorded):
                events, probes = self._run(owned=True, recorded=recorded, context_tokens=4096)
                self.assertEqual(self._starts(events), [])
                self.assertNotIn("stop", events)
                self.assertNotIn("load_model", events)
                self.assertEqual(probes, [])

    def test_an_unreliable_plan_does_not_restart_the_server(self):
        events, probes = self._run(
            owned=True, recorded=8192, context_tokens=2048, reliable=False
        )
        self.assertEqual(self._starts(events), [])
        self.assertNotIn("stop", events)
        self.assertNotIn("load_model", events)
        self.assertEqual(probes, [False])

        events, probes = self._run(
            owned=True, recorded=8192, context_tokens=8192, reliable=False, env=4096
        )
        starts = self._starts(events)
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0][2], 4096)
        self.assertEqual(probes, [False])

    def test_an_external_server_is_not_stopped_to_shrink_context(self):
        events, probes = self._run(
            owned=False,
            recorded=8192,
            context_tokens=4096,
            fall_through=True,
        )
        self.assertEqual(self._starts(events), [])
        self.assertNotIn("stop", events)
        self.assertEqual(probes, [])

    def test_a_missing_weight_file_does_not_stop_the_server(self):
        Path(self.path).unlink()
        events, probes = self._run(owned=True, recorded=8192, context_tokens=4096)
        self.assertEqual(self._starts(events), [])
        self.assertNotIn("stop", events)
        self.assertNotIn("load_model", events)
        self.assertEqual(probes, [])

    def test_a_healthy_chat_restarts_an_owned_server_above_the_budget(self):
        events, probes = self._run(
            owned=True, recorded=8192, context_tokens=4096, ngl=4, chat=True
        )
        starts = self._starts(events)
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0][2], 4096)
        self.assertNotEqual(starts[0][2], 8192)
        self.assertEqual(starts[0][3], 4)
        self.assertNotIn("stop", events)
        self.assertNotIn("load_model", events)
        self.assertIn(("reply", "ok"), events)
        self.assertIn("completion", events)
        self.assertTrue(probes)
        self.assertTrue(all(probe is False for probe in probes))

    def test_a_healthy_chat_keeps_an_owned_server_that_fits(self):
        events, probes = self._run(
            owned=True, recorded=4096, context_tokens=8192, chat=True
        )
        self.assertEqual(self._starts(events), [])
        self.assertNotIn("stop", events)
        self.assertNotIn("load_model", events)
        self.assertIn(("reply", "ok"), events)
        self.assertTrue(probes)
        self.assertTrue(all(probe is False for probe in probes))


class LocalGenerationSlotTests(unittest.TestCase):
    """Overlapping generate_chat calls stay inside the plan's slot count.

    Fakes only. No GGUF and no llama-server process. A budget probe
    (allow_probe true) raises.
    """

    def setUp(self):
        import agents.llama_cpp_bin as binmod
        import agents.local_models as lm

        self.bin = binmod
        self.lm = lm
        self._reset_slots()
        self._proc = binmod._PROC
        self._launch = dict(binmod._LAST_LAUNCH)
        self._runtime = dict(lm._RUNTIME)
        self._job = dict(lm._JOB)
        self._env = os.environ.get("PROMETHEUS_LOCAL_NCTX")
        os.environ.pop("PROMETHEUS_LOCAL_NCTX", None)
        self._dir = tempfile.TemporaryDirectory()
        self.path = str(Path(self._dir.name) / "weights.bin")
        Path(self.path).write_bytes(b"not-a-gguf")
        self._alive = _AliveProcess()
        binmod._PROC = self._alive
        binmod._LAST_LAUNCH = {"n_ctx": 4096, "ngl": 0, "n_parallel": 1, "retry": ""}
        lm._RUNTIME.clear()
        lm._RUNTIME.update(
            {
                "llm": {"base_url": f"http://127.0.0.1:{binmod.LLAMA_PORT}/v1"},
                "backend": "llama_server",
                "model_id": "owned-ctx",
                "chat_model": "Owned",
                "remote_model": "",
                "launch": {"n_ctx": 4096, "ngl": 0},
            }
        )

    def tearDown(self):
        self.bin._PROC = self._proc
        self.bin._LAST_LAUNCH = self._launch
        self.lm._RUNTIME.clear()
        self.lm._RUNTIME.update(self._runtime)
        self.lm._JOB.clear()
        self.lm._JOB.update(self._job)
        if self._env is None:
            os.environ.pop("PROMETHEUS_LOCAL_NCTX", None)
        else:
            os.environ["PROMETHEUS_LOCAL_NCTX"] = self._env
        self._dir.cleanup()
        self._reset_slots()

    def _reset_slots(self):
        lm = self.lm
        with lm._GENERATION_COND:
            lm._GENERATIONS_IN_USE = 0
            lm._GENERATION_WAITERS = 0
            for lease in list(lm._GENERATION_LEASES):
                lease.released = True
            lm._GENERATION_LEASES.clear()
            lm._GENERATION_COND.notify_all()

    def _counts(self):
        with self.lm._GENERATION_COND:
            return (self.lm._GENERATIONS_IN_USE, self.lm._GENERATION_WAITERS)

    def _poll(self, pred, timeout=4.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if pred():
                return True
            time.sleep(0.01)
        return False

    def _open(
        self,
        *,
        slots,
        fail_budget=False,
        boom=False,
        blocker=None,
        patch_cancel=True,
        client_factory=None,
    ):
        from contextlib import ExitStack

        lm = self.lm
        binmod = self.bin
        probes = []
        starts = []
        stops = []
        loads = []
        side = []
        state = {"calls": 0, "inside": 0, "max": 0, "overlapped": False}
        state_lock = threading.Lock()
        release = threading.Event()
        first_inside = threading.Event()

        def budget(*, allow_probe=True):
            probes.append(bool(allow_probe))
            if fail_budget:
                raise RuntimeError("snapshot missing")
            if allow_probe:
                raise AssertionError(f"hardware probe allow_probe={allow_probe}")
            return {
                "context_tokens": 8192,
                "reliable": True,
                "device": "cpu",
                "runtime": "llama.cpp-cpu",
                "max_concurrent_local_slots": slots,
                "vram_mb": None,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "notes": "",
                "profile": "test",
                "kv_cache": "q8_k",
                "offload": "none",
                "reference_gb": 2.0,
            }

        def plan(budget_row, **_kwargs):
            return {
                "n_ctx": int(budget_row.get("context_tokens") or 4096),
                "ngl": 0,
                "n_parallel": 1,
                "cache_k": None,
                "cache_v": None,
                "flash_attn": None,
                "budget": dict(budget_row) if isinstance(budget_row, dict) else {},
            }

        def started(*_args, **_kwargs):
            starts.append("start")
            return f"http://127.0.0.1:{binmod.LLAMA_PORT}/v1"

        def stopped(*_args, **_kwargs):
            stops.append("stop")

        def loaded(*_args, **_kwargs):
            loads.append("load")
            return {"ok": True}

        def refused(*_args, **_kwargs):
            side.append("spawn")
            raise AssertionError("spawn")

        def create(**kwargs):
            with state_lock:
                state["calls"] += 1
                state["inside"] += 1
                state["max"] = max(state["max"], state["inside"])
                if state["inside"] > 1:
                    state["overlapped"] = True
                if state["inside"] == 1:
                    first_inside.set()
                call_no = state["calls"]
            try:
                if boom and call_no == 1:
                    raise RuntimeError("boom")
                if blocker is not None:
                    blocker(call_no)
                elif not release.wait(8):
                    raise TimeoutError("generation was not released")
                if kwargs.get("stream"):
                    chunk = SimpleNamespace(
                        choices=[SimpleNamespace(delta=SimpleNamespace(content="ok"))]
                    )
                    return iter([chunk])
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]
                )
            finally:
                with state_lock:
                    state["inside"] -= 1

        class _Client:
            def __init__(self, *args, **kwargs):
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))

        stack = ExitStack()
        try:
            stack.enter_context(patch.object(binmod, "stop_server", stopped))
            stack.enter_context(patch.object(binmod, "start_server", started))
            stack.enter_context(patch.object(binmod, "ensure_binary", lambda *_a, **_k: None))
            stack.enter_context(patch.object(binmod, "wait_until_ready", lambda **_k: True))
            stack.enter_context(patch("tools.win_subprocess.popen_hidden", refused))
            stack.enter_context(patch("agents.hardware.inference_budget", budget))
            stack.enter_context(patch("agents.hardware.plan_local_launch", plan))
            stack.enter_context(patch.object(lm, "load_model", loaded))
            stack.enter_context(
                patch.object(lm, "installed_record", lambda _mid: {"path": self.path, "kind": "gguf"})
            )
            stack.enter_context(patch.object(lm, "is_installed", lambda _mid: True))
            if patch_cancel:
                stack.enter_context(patch.object(lm, "_generation_cancelled", lambda: False))
            stack.enter_context(patch("openai.OpenAI", client_factory or _Client))
        except Exception:
            stack.close()
            raise
        return SimpleNamespace(
            probes=probes,
            starts=starts,
            stops=stops,
            loads=loads,
            side=side,
            state=state,
            state_lock=state_lock,
            release=release,
            first_inside=first_inside,
            stack=stack,
        )

    def _close(self, box, threads):
        box.release.set()
        for thread in threads:
            thread.join(4)
        alive = [thread for thread in threads if thread.is_alive()]
        if alive:
            self._reset_slots()
            for thread in alive:
                thread.join(2)
        box.stack.close()

    def _exercise(self, *, slots, threads, cap, fail_budget=False, stream=True):
        box = self._open(slots=slots, fail_budget=fail_budget)
        errors = []
        results = []
        workers = []

        def run():
            try:
                text = "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=32,
                        stream=stream,
                    )
                )
                results.append(text)
            except Exception as exc:
                errors.append(exc)

        try:
            for _ in range(threads):
                worker = threading.Thread(target=run, daemon=True)
                workers.append(worker)
                worker.start()

            def ready():
                used, waiting = self._counts()
                with box.state_lock:
                    inside = box.state["inside"]
                    peak = box.state["max"]
                return used == cap and waiting >= threads - cap and inside == cap and peak == cap

            if not self._poll(ready):
                used, waiting = self._counts()
                raise AssertionError(
                    "generations were not bounded: "
                    f"counts={(used, waiting)} state={dict(box.state)} "
                    f"starts={list(box.starts)} stops={list(box.stops)} errors={errors}"
                )
            used, waiting = self._counts()
            with box.state_lock:
                snapshot = {
                    "used": used,
                    "waiting": waiting,
                    "inside": box.state["inside"],
                    "max": box.state["max"],
                    "overlapped": box.state["overlapped"],
                    "held_starts": list(box.starts),
                    "held_stops": list(box.stops),
                    "held_loads": list(box.loads),
                    "held_side": list(box.side),
                }
            box.release.set()
            for worker in workers:
                worker.join(4)
            with box.state_lock:
                snapshot["final_max"] = box.state["max"]
                snapshot["calls"] = box.state["calls"]
            snapshot["errors"] = list(errors)
            snapshot["results"] = list(results)
            snapshot["starts"] = list(box.starts)
            snapshot["stops"] = list(box.stops)
            snapshot["loads"] = list(box.loads)
            snapshot["side"] = list(box.side)
            snapshot["probes"] = list(box.probes)
            snapshot["final_counts"] = self._counts()
            snapshot["proc_same"] = self.bin._PROC is self._alive
            snapshot["alive"] = any(worker.is_alive() for worker in workers)
            return snapshot
        finally:
            self._close(box, workers)

    def test_the_slot_count_is_the_plan_without_a_probe(self):
        samples = (
            (1, 1),
            (2, 2),
            (4, 4),
            (0, 1),
            (-2, 1),
            (None, 1),
            (True, 1),
            (False, 1),
            ("nope", 1),
        )
        for raw, expected in samples:
            with self.subTest(raw=raw):
                probes = []

                def budget(*, allow_probe=True, value=raw):
                    probes.append(allow_probe)
                    if allow_probe:
                        raise AssertionError("probe")
                    return {"max_concurrent_local_slots": value}

                with patch("agents.hardware.inference_budget", budget):
                    self.assertEqual(self.lm._planned_local_slots(), expected)
                self.assertEqual(probes, [False])

        probes = []

        def broken(*, allow_probe=True):
            probes.append(allow_probe)
            raise RuntimeError("snapshot missing")

        with patch("agents.hardware.inference_budget", broken):
            self.assertEqual(self.lm._planned_local_slots(), 1)
        self.assertEqual(probes, [False])

        def not_a_plan(*, allow_probe=True):
            if allow_probe:
                raise AssertionError("probe")
            return None

        with patch("agents.hardware.inference_budget", not_a_plan):
            self.assertEqual(self.lm._planned_local_slots(), 1)

    def test_one_slot_keeps_the_second_generation_waiting(self):
        from agents.models.local_client import generate_chat as client_generate

        self.assertIs(client_generate, self.lm.generate_chat)
        done = self._exercise(slots=1, threads=2, cap=1, stream=True)
        self.assertEqual(done["used"], 1)
        self.assertGreaterEqual(done["waiting"], 1)
        self.assertEqual(done["inside"], 1)
        self.assertEqual(done["max"], 1)
        self.assertFalse(done["overlapped"])
        self.assertEqual(done["held_starts"], [])
        self.assertEqual(done["held_stops"], [])
        self.assertEqual(done["held_loads"], [])
        self.assertEqual(done["held_side"], [])
        self.assertEqual(done["errors"], [])
        self.assertFalse(done["alive"])
        self.assertCountEqual(done["results"], ["ok", "ok"])
        self.assertEqual(done["calls"], 2)
        self.assertEqual(done["final_max"], 1)
        self.assertEqual(done["starts"], [])
        self.assertEqual(done["stops"], [])
        self.assertEqual(done["loads"], [])
        self.assertEqual(done["side"], [])
        self.assertEqual(done["final_counts"], (0, 0))
        self.assertTrue(done["proc_same"])
        self.assertTrue(done["probes"])
        self.assertTrue(all(item is False for item in done["probes"]))

    def test_two_slots_let_two_generations_overlap(self):
        done = self._exercise(slots=2, threads=3, cap=2, stream=False)
        self.assertEqual(done["used"], 2)
        self.assertGreaterEqual(done["waiting"], 1)
        self.assertEqual(done["inside"], 2)
        self.assertEqual(done["max"], 2)
        self.assertTrue(done["overlapped"])
        self.assertEqual(done["held_starts"], [])
        self.assertEqual(done["held_stops"], [])
        self.assertEqual(done["held_loads"], [])
        self.assertEqual(done["held_side"], [])
        self.assertEqual(done["errors"], [])
        self.assertFalse(done["alive"])
        self.assertCountEqual(done["results"], ["ok", "ok", "ok"])
        self.assertEqual(done["calls"], 3)
        self.assertEqual(done["final_max"], 2)
        self.assertEqual(done["starts"], [])
        self.assertEqual(done["stops"], [])
        self.assertEqual(done["loads"], [])
        self.assertEqual(done["final_counts"], (0, 0))
        self.assertTrue(done["proc_same"])
        self.assertTrue(done["probes"])
        self.assertTrue(all(item is False for item in done["probes"]))

    def test_a_missing_plan_still_allows_one_generation(self):
        done = self._exercise(slots=2, threads=2, cap=1, fail_budget=True, stream=True)
        self.assertEqual(done["used"], 1)
        self.assertGreaterEqual(done["waiting"], 1)
        self.assertEqual(done["max"], 1)
        self.assertFalse(done["overlapped"])
        self.assertEqual(done["errors"], [])
        self.assertCountEqual(done["results"], ["ok", "ok"])
        self.assertEqual(done["final_max"], 1)
        self.assertEqual(done["starts"], [])
        self.assertEqual(done["stops"], [])
        self.assertEqual(done["loads"], [])
        self.assertEqual(done["side"], [])
        self.assertEqual(done["final_counts"], (0, 0))
        self.assertTrue(done["proc_same"])
        self.assertTrue(done["probes"])
        self.assertTrue(all(item is False for item in done["probes"]))

    def test_a_failed_generation_releases_the_slot(self):
        box = self._open(slots=1, boom=True)
        workers = []
        try:
            with self.assertRaises(RuntimeError):
                "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=32,
                        stream=False,
                    )
                )
            self.assertEqual(self._counts(), (0, 0))
            self.assertEqual(box.starts, [])
            self.assertEqual(box.stops, [])
            self.assertEqual(box.loads, [])
            self.assertEqual(box.side, [])
            self.assertIs(self.bin._PROC, self._alive)
            box.release.set()
            holder = {}

            def second():
                try:
                    holder["text"] = "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=False,
                        )
                    )
                except Exception as exc:
                    holder["err"] = exc

            worker = threading.Thread(target=second, daemon=True)
            workers.append(worker)
            worker.start()
            worker.join(3)
            self.assertFalse(worker.is_alive(), "slot stayed held after the failed generation")
            self.assertNotIn("err", holder)
            self.assertEqual(holder.get("text"), "ok")
            self.assertEqual(self._counts(), (0, 0))
            self.assertEqual(box.starts, [])
            self.assertEqual(box.stops, [])
            self.assertTrue(box.probes)
            self.assertTrue(all(item is False for item in box.probes))
        finally:
            self._close(box, workers)

    def test_a_cloud_chat_does_not_take_a_local_slot(self):
        from agents.models.openai_client import chat as cloud_chat

        box = self._open(slots=1)
        workers = []
        seen = {}
        test = self

        class _Cloud:
            def __init__(self, *args, **kwargs):
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

            def create(self, **kwargs):
                seen["used"], seen["waiting"] = test._counts()
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="cloud"))]
                )

        def one_cloud():
            try:
                seen["text"] = cloud_chat("k", "hi")
                seen.pop("err", None)
            except Exception as exc:
                seen["err"] = exc

        try:
            with patch("agents.models.openai_client.OpenAI", _Cloud):
                idle = threading.Thread(target=one_cloud, daemon=True)
                workers.append(idle)
                idle.start()
                idle.join(5)
                self.assertFalse(idle.is_alive(), "cloud chat did not return")
                self.assertNotIn("err", seen)
                self.assertEqual(seen.get("text"), "cloud")
                self.assertEqual(seen.get("used"), 0)
                self.assertEqual(self._counts(), (0, 0))

                holder = {}

                def local():
                    try:
                        holder["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=32,
                                stream=True,
                            )
                        )
                    except Exception as exc:
                        holder["err"] = exc

                local_thread = threading.Thread(target=local, daemon=True)
                workers.append(local_thread)
                local_thread.start()
                self.assertTrue(box.first_inside.wait(5), "local generation did not enter")
                seen.clear()
                busy = threading.Thread(target=one_cloud, daemon=True)
                workers.append(busy)
                busy.start()
                busy.join(5)
                self.assertFalse(busy.is_alive(), "cloud chat waited on the local slot")
                self.assertNotIn("err", seen)
                self.assertEqual(seen.get("text"), "cloud")
                self.assertEqual(seen.get("used"), 1)
                self.assertEqual(self._counts()[0], 1)
                with box.state_lock:
                    self.assertEqual(box.state["inside"], 1)
                    self.assertEqual(box.state["calls"], 1)
                    self.assertEqual(box.state["max"], 1)
                self.assertEqual(box.starts, [])
                self.assertEqual(box.stops, [])
                self.assertEqual(box.loads, [])
                self.assertEqual(box.side, [])
                self.assertTrue(local_thread.is_alive())
            self.assertTrue(box.probes)
            self.assertTrue(all(item is False for item in box.probes))
        finally:
            self._close(box, workers)

    def test_stop_releases_the_slot_while_the_generator_stays_open(self):
        """User Stop returns the holder's slot without closing the generator."""
        from agents.models.openai_client import chat as cloud_chat
        from agents.run_control import cancel_run, current_run_id, set_current_ids, start_run

        holder_gate = threading.Event()
        waiter_gate = threading.Event()
        waiter_entered = threading.Event()
        holder = {}
        waiter = {}
        wakes = []
        cloud = {}

        def blocker(call_no):
            if call_no == 1:
                if not holder_gate.wait(5):
                    raise TimeoutError("holder gate")
                return
            waiter_entered.set()
            if not waiter_gate.wait(5):
                raise TimeoutError("waiter gate")

        def run_holder():
            def body():
                rec = start_run(chat_id="slot-holder")
                holder["run_id"] = rec["run_id"]
                try:
                    holder["text"] = "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=True,
                        )
                    )
                except Exception as exc:
                    holder["err"] = exc

            contextvars.Context().run(body)
            holder["after"] = current_run_id()

        def run_waiter():
            try:
                waiter["text"] = "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=32,
                        stream=True,
                    )
                )
            except Exception as exc:
                waiter["err"] = exc

        original_wait = self.lm._GENERATION_COND.wait

        def tracing_wait(timeout=None):
            result = original_wait(timeout)
            wakes.append(self.lm._GENERATIONS_IN_USE)
            return result

        box = self._open(slots=1, blocker=blocker)
        workers = []
        try:
            self.lm._GENERATION_COND.wait = tracing_wait
            holder_thread = threading.Thread(target=run_holder, daemon=True)
            workers.append(holder_thread)
            holder_thread.start()
            self.assertTrue(box.first_inside.wait(5), "holder did not enter the completion")
            self.assertIn("run_id", holder)
            self.assertEqual(self._counts()[0], 1)

            waiter_thread = threading.Thread(target=run_waiter, daemon=True)
            workers.append(waiter_thread)
            waiter_thread.start()
            self.assertTrue(
                self._poll(lambda: self._counts()[1] >= 1),
                "second generation did not wait",
            )
            used, waiting = self._counts()
            self.assertEqual(used, 1)
            self.assertGreaterEqual(waiting, 1)
            with box.state_lock:
                self.assertEqual(box.state["calls"], 1)
                self.assertEqual(box.state["inside"], 1)

            class _Cloud:
                def __init__(self, *args, **kwargs):
                    self.chat = SimpleNamespace(
                        completions=SimpleNamespace(create=self.create)
                    )

                def create(self, **kwargs):
                    cloud["used"], cloud["waiting"] = self_test._counts()
                    return SimpleNamespace(
                        choices=[
                            SimpleNamespace(message=SimpleNamespace(content="cloud"))
                        ]
                    )

            self_test = self
            with patch("agents.models.openai_client.OpenAI", _Cloud):
                self.assertEqual(cloud_chat("k", "hi"), "cloud")
            self.assertEqual(cloud.get("used"), 1)
            self.assertGreaterEqual(cloud.get("waiting"), 1)
            self.assertEqual(self._counts()[0], 1)
            with box.state_lock:
                self.assertEqual(box.state["calls"], 1)

            other = start_run(chat_id="slot-other")
            cancel_run(other["run_id"], "user_stop")
            self.assertFalse(
                self._poll(lambda: 0 in wakes or waiter_entered.is_set(), timeout=0.2),
                "cancelling a different run released the holder",
            )
            self.assertEqual(self._counts()[0], 1)
            self.assertTrue(holder_thread.is_alive())
            self.assertTrue(waiter_thread.is_alive())
            with box.state_lock:
                self.assertEqual(box.state["calls"], 1)

            stopped = cancel_run(holder["run_id"], "user_stop")
            self.assertIsNotNone(stopped)
            self.assertEqual(stopped.get("stop_reason"), "user_stop")
            self.assertTrue(
                self._poll(lambda: 0 in wakes, timeout=2),
                f"in-use count did not return to 0: wakes={wakes} counts={self._counts()}",
            )
            self.assertTrue(waiter_entered.wait(2), "waiter did not enter after stop")
            self.assertTrue(
                holder_thread.is_alive(),
                "stop closed the holder generator",
            )
            self.assertEqual(self._counts()[0], 1)
            with box.state_lock:
                self.assertEqual(box.state["inside"], 2)
                self.assertEqual(box.state["calls"], 2)
                self.assertEqual(box.state["max"], 2)
            self.assertEqual(box.starts, [])
            self.assertEqual(box.stops, [])
            self.assertEqual(box.loads, [])
            self.assertEqual(box.side, [])
            self.assertIs(self.bin._PROC, self._alive)

            holder_gate.set()
            self.assertTrue(
                self._poll(lambda: not holder_thread.is_alive(), timeout=3),
                "holder did not finish",
            )
            self.assertNotIn("err", holder)
            self.assertEqual(holder.get("text"), "ok")
            self.assertIsNone(holder.get("after"))
            self.assertEqual(self._counts()[0], 1)
            self.assertTrue(waiter_thread.is_alive())
            with box.state_lock:
                self.assertEqual(box.state["inside"], 1)

            waiter_gate.set()
            self.assertTrue(
                self._poll(lambda: not waiter_thread.is_alive(), timeout=3),
                "waiter hung after the slot was free",
            )
            self.assertNotIn("err", waiter)
            self.assertEqual(waiter.get("text"), "ok")
            self.assertEqual(self._counts(), (0, 0))
            self.assertEqual(box.starts, [])
            self.assertEqual(box.stops, [])
            self.assertEqual(box.loads, [])
            self.assertEqual(box.side, [])
            self.assertIs(self.bin._PROC, self._alive)
            self.assertTrue(box.probes)
            self.assertTrue(all(item is False for item in box.probes))
        finally:
            holder_gate.set()
            waiter_gate.set()
            self.lm._GENERATION_COND.wait = original_wait
            set_current_ids(run_id="")
            self._close(box, workers)

    def test_a_cancelled_waiter_stops_without_taking_the_slot(self):
        from agents.run_control import cancel_run, set_current_ids, start_run

        holder_gate = threading.Event()
        holder_inside = threading.Event()
        holder = {}
        waiter = {}

        def blocker(call_no):
            if call_no == 1:
                holder_inside.set()
                if not holder_gate.wait(5):
                    raise TimeoutError("holder gate")
                return
            waiter["entered"] = call_no

        def run_holder():
            def body():
                rec = start_run(chat_id="slot-holder-stop")
                holder["run_id"] = rec["run_id"]
                try:
                    holder["text"] = "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=False,
                        )
                    )
                except Exception as exc:
                    holder["err"] = exc

            contextvars.Context().run(body)

        def run_waiter():
            def body():
                rec = start_run(chat_id="slot-waiter-stop")
                waiter["run_id"] = rec["run_id"]
                waiter["started"].set()
                try:
                    waiter["text"] = "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=False,
                        )
                    )
                except Exception as exc:
                    waiter["err"] = exc

            contextvars.Context().run(body)

        waiter["started"] = threading.Event()
        box = self._open(slots=1, blocker=blocker, patch_cancel=False)
        workers = []
        try:
            holder_thread = threading.Thread(target=run_holder, daemon=True)
            workers.append(holder_thread)
            holder_thread.start()
            self.assertTrue(holder_inside.wait(5), "holder did not enter")
            self.assertEqual(self._counts()[0], 1)

            waiter_thread = threading.Thread(target=run_waiter, daemon=True)
            workers.append(waiter_thread)
            waiter_thread.start()
            self.assertTrue(
                self._poll(
                    lambda: bool(waiter.get("run_id")) and self._counts()[1] >= 1
                ),
                "waiter did not wait on the slot",
            )
            stopped = cancel_run(waiter["run_id"], "user_stop")
            self.assertIsNotNone(stopped)
            self.assertTrue(
                self._poll(lambda: not waiter_thread.is_alive(), timeout=2),
                "cancelled waiter stayed blocked",
            )
            self.assertNotIn("err", waiter)
            self.assertEqual(waiter.get("text"), "")
            self.assertNotIn("entered", waiter)
            self.assertEqual(self._counts()[0], 1)
            self.assertTrue(holder_thread.is_alive())
            with box.state_lock:
                self.assertEqual(box.state["calls"], 1)
                self.assertEqual(box.state["inside"], 1)
                self.assertEqual(box.state["max"], 1)
            self.assertEqual(box.starts, [])
            self.assertEqual(box.stops, [])
            self.assertEqual(box.loads, [])
            self.assertEqual(box.side, [])
            self.assertIs(self.bin._PROC, self._alive)

            holder_gate.set()
            holder_thread.join(3)
            self.assertFalse(holder_thread.is_alive(), "holder hung")
            self.assertNotIn("err", holder)
            self.assertEqual(holder.get("text"), "ok")
            self.assertEqual(self._counts(), (0, 0))
            self.assertEqual(box.starts, [])
            self.assertEqual(box.stops, [])
            self.assertTrue(box.probes)
            self.assertTrue(all(item is False for item in box.probes))
        finally:
            holder_gate.set()
            set_current_ids(run_id="")
            self._close(box, workers)

    def test_stop_aborts_the_inflight_http_read(self):
        """Stop closes that run's HTTP read. The waiter is then the only live one."""
        from agents.models.openai_client import chat as cloud_chat
        from agents.run_control import cancel_run, set_current_ids, start_run

        live = []
        live_lock = threading.Lock()
        max_live = [0]
        clients = []
        holder = {}
        waiter = {}
        chunk = SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content="ok"))]
        )

        def add_live(client):
            with live_lock:
                if client not in live:
                    live.append(client)
                max_live[0] = max(max_live[0], len(live))

        def drop_live(client):
            with live_lock:
                if client in live:
                    live.remove(client)

        class _Stream:
            def __init__(self, owner):
                self.owner = owner
                self.closed = False
                self._wake = threading.Event()

            def close(self):
                self.closed = True
                drop_live(self.owner)
                self._wake.set()

            def unblock(self):
                self._wake.set()

            def __iter__(self):
                add_live(self.owner)
                self.owner.entered.set()
                try:
                    if not self._wake.wait(5):
                        raise TimeoutError("http read stayed open")
                    if self.closed:
                        return
                    yield chunk
                finally:
                    drop_live(self.owner)
                    self.owner.finished.set()

        class _Client:
            def __init__(self, *args, **kwargs):
                self.entered = threading.Event()
                self.finished = threading.Event()
                self.closed = False
                self.stream = None
                self.chat = SimpleNamespace(
                    completions=SimpleNamespace(create=self._create)
                )
                with live_lock:
                    clients.append(self)

            def close(self):
                self.closed = True
                stream = self.stream
                if stream is not None:
                    stream.close()

            def unblock(self):
                stream = self.stream
                if stream is not None:
                    stream.unblock()

            def _create(self, **kwargs):
                self.stream = _Stream(self)
                return self.stream

        def run_holder():
            def body():
                rec = start_run(chat_id="http-abort-holder")
                holder["run_id"] = rec["run_id"]
                try:
                    holder["text"] = "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=True,
                        )
                    )
                except Exception as exc:
                    holder["err"] = exc

            contextvars.Context().run(body)

        def run_waiter():
            try:
                waiter["text"] = "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=32,
                        stream=True,
                    )
                )
            except Exception as exc:
                waiter["err"] = exc

        box = self._open(slots=1, client_factory=_Client, patch_cancel=True)
        workers = []
        try:
            holder_thread = threading.Thread(target=run_holder, daemon=True)
            workers.append(holder_thread)
            holder_thread.start()
            self.assertTrue(
                self._poll(lambda: bool(clients) and clients[0].entered.is_set()),
                "holder did not enter the read",
            )
            holder_client = clients[0]
            self.assertEqual(self._counts()[0], 1)
            with live_lock:
                self.assertEqual(list(live), [holder_client])
            self.assertFalse(holder_client.closed)
            self.assertIsNotNone(holder_client.stream)
            self.assertFalse(holder_client.stream.closed)

            waiter_thread = threading.Thread(target=run_waiter, daemon=True)
            workers.append(waiter_thread)
            waiter_thread.start()
            self.assertTrue(
                self._poll(lambda: self._counts()[1] >= 1),
                "second generation did not wait",
            )
            with live_lock:
                self.assertEqual(list(clients), [holder_client])
                self.assertEqual(list(live), [holder_client])

            other = start_run(chat_id="http-abort-other")
            cancel_run(other["run_id"], "user_stop")
            self.assertFalse(holder_client.closed)
            self.assertFalse(holder_client.stream.closed)
            self.assertFalse(holder_client.finished.is_set())
            with live_lock:
                self.assertEqual(list(live), [holder_client])
            self.assertEqual(self._counts()[0], 1)
            self.assertTrue(holder_thread.is_alive())
            self.assertEqual(box.starts, [])
            self.assertEqual(box.stops, [])

            stopped = cancel_run(holder["run_id"], "user_stop")
            self.assertIsNotNone(stopped)
            self.assertEqual(stopped.get("stop_reason"), "user_stop")
            self.assertTrue(holder_client.closed, "stop did not close the holder client")
            self.assertTrue(
                holder_client.stream.closed,
                "stop did not close the holder HTTP read",
            )
            self.assertTrue(holder_client.finished.wait(2), "closed read did not end")
            self.assertTrue(
                self._poll(lambda: len(clients) >= 2 and clients[1].entered.is_set()),
                "waiter did not become the next read",
            )
            waiter_client = clients[1]
            self.assertTrue(waiter_client.entered.is_set())
            self.assertFalse(waiter_client.finished.is_set())
            self.assertFalse(waiter_client.closed)
            self.assertIsNotNone(waiter_client.stream)
            self.assertFalse(waiter_client.stream.closed)
            with live_lock:
                self.assertEqual(list(live), [waiter_client])
                self.assertEqual(max_live[0], 1)
            self.assertEqual(self._counts()[0], 1)
            self.assertTrue(
                self._poll(lambda: not holder_thread.is_alive(), timeout=2),
                "holder stayed in the closed read",
            )
            self.assertNotIn("err", holder)
            self.assertEqual(holder.get("text"), "")
            self.assertTrue(waiter_thread.is_alive())
            self.assertEqual(box.starts, [])
            self.assertEqual(box.stops, [])
            self.assertEqual(box.loads, [])
            self.assertEqual(box.side, [])
            self.assertIs(self.bin._PROC, self._alive)

            class _Cloud:
                def __init__(self, *args, **kwargs):
                    self.chat = SimpleNamespace(
                        completions=SimpleNamespace(create=self.create)
                    )

                def create(self, **kwargs):
                    cloud["used"] = self_test._counts()[0]
                    with live_lock:
                        cloud["live"] = list(live)
                    return SimpleNamespace(
                        choices=[
                            SimpleNamespace(message=SimpleNamespace(content="cloud"))
                        ]
                    )

            self_test = self
            cloud = {}
            with patch("agents.models.openai_client.OpenAI", _Cloud):
                self.assertEqual(cloud_chat("k", "hi"), "cloud")
            self.assertEqual(cloud.get("used"), 1)
            self.assertEqual(cloud.get("live"), [waiter_client])
            self.assertFalse(waiter_client.closed)
            self.assertEqual(self._counts()[0], 1)
            with live_lock:
                self.assertEqual(len(clients), 2)

            waiter_client.unblock()
            self.assertTrue(
                self._poll(lambda: not waiter_thread.is_alive(), timeout=3),
                "waiter hung after its read was released",
            )
            self.assertNotIn("err", waiter)
            self.assertEqual(waiter.get("text"), "ok")
            self.assertFalse(waiter_client.closed)
            self.assertFalse(waiter_client.stream.closed)
            self.assertEqual(self._counts(), (0, 0))
            self.assertEqual(box.starts, [])
            self.assertEqual(box.stops, [])
            self.assertEqual(box.loads, [])
            self.assertEqual(box.side, [])
            self.assertIs(self.bin._PROC, self._alive)
            self.assertTrue(box.probes)
            self.assertTrue(all(item is False for item in box.probes))
        finally:
            for client in list(clients):
                client.unblock()
            set_current_ids(run_id="")
            self._close(box, workers)

    def _assert_server_untouched(self, box):
        self.assertEqual(box.starts, [])
        self.assertEqual(box.stops, [])
        self.assertEqual(box.loads, [])
        self.assertEqual(box.side, [])
        self.assertIs(self.bin._PROC, self._alive)
        self.assertTrue(box.probes)
        self.assertTrue(all(item is False for item in box.probes))

    def _side_stack(self, provider, cloud=None):
        from contextlib import ExitStack

        stack = ExitStack()
        stack.enter_context(patch("config.get_llm_provider", return_value=provider))
        stack.enter_context(patch("config.get_llm_api_key", return_value="k"))
        stack.enter_context(
            patch("config.get_composer_predictions", return_value={"enabled": True})
        )
        stack.enter_context(
            patch(
                "memory.chat_log.recent_dialogue_turns",
                return_value=[
                    {"role": "user", "content": "Fix the flaky login test"},
                    {"role": "assistant", "content": "I patched the race."},
                ],
            )
        )
        if cloud is not None:
            stack.enter_context(patch("agents.models.openai_client.OpenAI", cloud))
        return stack

    def _spawn(self, fn):
        box = {}

        def run():
            started = time.monotonic()
            try:
                box["out"] = fn()
            except Exception as exc:
                box["err"] = exc
            box["dt"] = time.monotonic() - started

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return box, thread

    def _assert_returned(self, box, thread, expected):
        self.assertFalse(thread.is_alive(), box)
        self.assertNotIn("err", box, box)
        self.assertLess(box.get("dt", 99), 3, box)
        self.assertEqual(box.get("out"), expected, box)

    def test_a_busy_slot_returns_no_suggestion_and_a_chat_still_waits(self):
        """Ghost and composer return empty while a chat holds the only slot.

        The chat call still queues. The holder is not cancelled and no
        server is started.
        """
        from tools.composer_predict import predict_next_message
        from tools.inline_complete import complete_inline

        box = self._open(slots=1)
        workers = []
        holder = {}
        cancels = []

        def run_holder():
            try:
                holder["text"] = "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=32,
                        stream=False,
                    )
                )
            except Exception as exc:
                holder["err"] = exc

        def _cancel(*args, **kwargs):
            cancels.append(args)

        try:
            holder_thread = threading.Thread(target=run_holder, daemon=True)
            workers.append(holder_thread)
            holder_thread.start()
            self.assertTrue(box.first_inside.wait(5), "holder did not enter the completion")
            self.assertEqual(self._counts(), (1, 0))

            with patch("agents.run_control.cancel_run", _cancel):
                busy_box, busy_thread = self._spawn(
                    lambda: "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )
                )
                workers.append(busy_thread)
                busy_thread.join(3)
                self.assertFalse(busy_thread.is_alive(), busy_box)
                self.assertIsInstance(busy_box.get("err"), self.lm.LocalGenerationBusy)
                self.assertEqual(self._counts(), (1, 0))
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 1)
                    self.assertEqual(box.state["max"], 1)

                with self._side_stack("local"):
                    inline_box, inline_thread = self._spawn(
                        lambda: complete_inline(
                            "src/a.py", "def add(", "):\n    pass", "python"
                        )
                    )
                    composer_box, composer_thread = self._spawn(
                        lambda: predict_next_message("c1")
                    )
                    workers.extend((inline_thread, composer_thread))
                    inline_thread.join(3)
                    composer_thread.join(3)
                    self._assert_returned(
                        inline_box, inline_thread, {"ok": True, "completion": ""}
                    )
                    self._assert_returned(
                        composer_box,
                        composer_thread,
                        {"ok": True, "suggestion": ""},
                    )
            self.assertEqual(cancels, [])
            self.assertEqual(self._counts(), (1, 0))
            self.assertTrue(holder_thread.is_alive())
            self.assertNotIn("text", holder)
            self.assertNotIn("err", holder)
            with box.state_lock:
                self.assertEqual(box.state["calls"], 1)
                self.assertFalse(box.state["overlapped"])

            waiter = {}

            def run_waiter():
                try:
                    waiter["text"] = "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=False,
                        )
                    )
                except Exception as exc:
                    waiter["err"] = exc

            waiter_thread = threading.Thread(target=run_waiter, daemon=True)
            workers.append(waiter_thread)
            waiter_thread.start()
            self.assertTrue(
                self._poll(lambda: self._counts()[1] >= 1),
                "chat generation did not wait",
            )
            self.assertEqual(self._counts()[0], 1)
            with box.state_lock:
                self.assertEqual(box.state["calls"], 1)
            self.assertTrue(holder_thread.is_alive())
            self._assert_server_untouched(box)

            box.release.set()
            holder_thread.join(4)
            waiter_thread.join(4)
            self.assertFalse(holder_thread.is_alive())
            self.assertFalse(waiter_thread.is_alive())
            self.assertNotIn("err", holder)
            self.assertNotIn("err", waiter)
            self.assertEqual(holder.get("text"), "ok")
            self.assertEqual(waiter.get("text"), "ok")
            self.assertEqual(self._counts(), (0, 0))
            with box.state_lock:
                self.assertEqual(box.state["calls"], 2)
                self.assertEqual(box.state["max"], 1)
            self._assert_server_untouched(box)
        finally:
            self._close(box, workers)

    def test_a_free_inline_completion_holds_the_slot(self):
        """A free ghost completion still takes the slot until its read ends."""
        from tools.inline_complete import complete_inline

        box = self._open(slots=1)
        workers = []
        waiter = {}
        try:
            with self._side_stack("local"):
                inline_box, inline_thread = self._spawn(
                    lambda: complete_inline(
                        "src/a.py", "def add(", "):\n    pass", "python"
                    )
                )
                workers.append(inline_thread)
                self.assertTrue(
                    box.first_inside.wait(5),
                    f"inline did not take the free slot: {inline_box}",
                )
                self.assertTrue(inline_thread.is_alive())
                self.assertEqual(self._counts(), (1, 0))
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 1)

                def run_waiter():
                    try:
                        waiter["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=32,
                                stream=False,
                            )
                        )
                    except Exception as exc:
                        waiter["err"] = exc

                waiter_thread = threading.Thread(target=run_waiter, daemon=True)
                workers.append(waiter_thread)
                waiter_thread.start()
                self.assertTrue(
                    self._poll(lambda: self._counts()[1] >= 1),
                    "chat did not wait for the inline completion",
                )
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 1)
                    self.assertEqual(box.state["max"], 1)
                self._assert_server_untouched(box)
                box.release.set()
                inline_thread.join(4)
                waiter_thread.join(4)
            self.assertFalse(inline_thread.is_alive(), inline_box)
            self.assertNotIn("err", inline_box, inline_box)
            self.assertEqual(inline_box.get("out"), {"ok": True, "completion": "ok"})
            self.assertNotIn("err", waiter)
            self.assertEqual(waiter.get("text"), "ok")
            self.assertEqual(self._counts(), (0, 0))
            with box.state_lock:
                self.assertEqual(box.state["calls"], 2)
                self.assertEqual(box.state["max"], 1)
            self._assert_server_untouched(box)
        finally:
            self._close(box, workers)

    def test_a_free_slot_completes_inline_and_composer(self):
        from tools.composer_predict import predict_next_message
        from tools.inline_complete import complete_inline

        box = self._open(slots=1, blocker=lambda _call: None)
        try:
            with self._side_stack("local"):
                inline = complete_inline("src/a.py", "def add(", "):\n    pass", "python")
                self.assertEqual(self._counts(), (0, 0))
                composer = predict_next_message("c1")
                self.assertEqual(self._counts(), (0, 0))
            self.assertEqual(inline, {"ok": True, "completion": "ok"})
            self.assertEqual(composer, {"ok": True, "suggestion": "ok"})
            with box.state_lock:
                self.assertEqual(box.state["calls"], 2)
                self.assertEqual(box.state["max"], 1)
                self.assertFalse(box.state["overlapped"])
            self._assert_server_untouched(box)
        finally:
            self._close(box, [])

    def test_a_second_slot_still_completes_while_one_is_held(self):
        from tools.composer_predict import predict_next_message
        from tools.inline_complete import complete_inline

        gate = threading.Event()

        def blocker(call_no):
            if call_no == 1 and not gate.wait(5):
                raise TimeoutError("holder")

        box = self._open(slots=2, blocker=blocker)
        workers = []
        holder = {}
        try:
            def run_holder():
                try:
                    holder["text"] = "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=False,
                        )
                    )
                except Exception as exc:
                    holder["err"] = exc

            holder_thread = threading.Thread(target=run_holder, daemon=True)
            workers.append(holder_thread)
            holder_thread.start()
            self.assertTrue(box.first_inside.wait(5), "holder did not enter")
            self.assertEqual(self._counts(), (1, 0))
            with self._side_stack("local"):
                inline_box, inline_thread = self._spawn(
                    lambda: complete_inline(
                        "src/a.py", "def add(", "):\n    pass", "python"
                    )
                )
                workers.append(inline_thread)
                inline_thread.join(3)
                self._assert_returned(
                    inline_box, inline_thread, {"ok": True, "completion": "ok"}
                )
                self.assertEqual(self._counts(), (1, 0))
                composer_box, composer_thread = self._spawn(
                    lambda: predict_next_message("c1")
                )
                workers.append(composer_thread)
                composer_thread.join(3)
                self._assert_returned(
                    composer_box, composer_thread, {"ok": True, "suggestion": "ok"}
                )
            self.assertEqual(self._counts(), (1, 0))
            self.assertTrue(holder_thread.is_alive())
            self.assertNotIn("text", holder)
            with box.state_lock:
                self.assertEqual(box.state["calls"], 3)
                self.assertGreaterEqual(box.state["max"], 2)
                self.assertTrue(box.state["overlapped"])
            self._assert_server_untouched(box)
            gate.set()
            holder_thread.join(4)
            self.assertNotIn("err", holder)
            self.assertEqual(holder.get("text"), "ok")
            self.assertEqual(self._counts(), (0, 0))
            self._assert_server_untouched(box)
        finally:
            gate.set()
            self._close(box, workers)

    def test_a_cloud_provider_still_suggests_while_the_local_slot_is_busy(self):
        from tools.composer_predict import predict_next_message
        from tools.inline_complete import complete_inline

        seen = []

        class _Cloud:
            def __init__(self, *args, **kwargs):
                self.chat = SimpleNamespace(
                    completions=SimpleNamespace(create=self.create)
                )

            def create(self, **kwargs):
                seen.append(dict(kwargs))
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(content="Run the tests next")
                        )
                    ]
                )

        box = self._open(slots=1)
        workers = []
        holder = {}
        try:
            def run_holder():
                try:
                    holder["text"] = "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=False,
                        )
                    )
                except Exception as exc:
                    holder["err"] = exc

            holder_thread = threading.Thread(target=run_holder, daemon=True)
            workers.append(holder_thread)
            holder_thread.start()
            self.assertTrue(box.first_inside.wait(5), "holder did not enter")
            with self._side_stack("openai", cloud=_Cloud):
                inline_box, inline_thread = self._spawn(
                    lambda: complete_inline(
                        "src/a.py", "def add(", "):\n    pass", "python"
                    )
                )
                composer_box, composer_thread = self._spawn(
                    lambda: predict_next_message("c1")
                )
                workers.extend((inline_thread, composer_thread))
                inline_thread.join(3)
                composer_thread.join(3)
                self._assert_returned(
                    inline_box,
                    inline_thread,
                    {"ok": True, "completion": "Run the tests next"},
                )
                self._assert_returned(
                    composer_box,
                    composer_thread,
                    {"ok": True, "suggestion": "Run the tests next"},
                )
            self.assertEqual(len(seen), 2)
            self.assertTrue(all("wait_for_slot" not in item for item in seen))
            self.assertTrue(any("timeout" in item for item in seen))
            self.assertEqual(self._counts(), (1, 0))
            self.assertTrue(holder_thread.is_alive())
            with box.state_lock:
                self.assertEqual(box.state["calls"], 1)
                self.assertEqual(box.state["max"], 1)
            self._assert_server_untouched(box)
            box.release.set()
            holder_thread.join(4)
            self.assertEqual(holder.get("text"), "ok")
            self.assertEqual(self._counts(), (0, 0))
        finally:
            self._close(box, workers)

    def test_chat_swe_and_the_no_tool_skill_still_wait_for_the_slot(self):
        from agents.models.local_client import chat as local_chat
        from agents.models.local_client import chat_stream as local_stream
        from agents.skill_subagent import _follow_skill_text
        from agents.swe_loop import _llm_json
        from benchmarks.humaneval_solver import complete_function

        wait = inspect.signature(self.lm.generate_chat).parameters["wait"]
        self.assertIs(wait.default, True)
        for fn in (
            local_chat,
            local_stream,
            _llm_json,
            _follow_skill_text,
            complete_function,
        ):
            self.assertNotIn("wait_for_slot", inspect.getsource(fn), fn.__name__)

    def test_npu_completion_takes_the_local_generation_lease(self):
        """An NPU completion waits on the same lease generate_chat holds.

        completion_or_none and npu_runtime.generate stay outside until the
        slot is free. The lease covers both calls and is released on error.
        """
        import agents.geniex_bin as geniex
        import agents.npu_runtime as npu_runtime
        from agents.models.npu_client import _Completions

        create_source = inspect.getsource(_Completions.create)
        self.assertLess(create_source.find("_LocalGenerationSlot"), create_source.find("completion_or_none"))
        self.assertLess(create_source.find("_LocalGenerationSlot"), create_source.find("npu_runtime"))
        self.assertNotIn("generate_chat", create_source)
        self.assertNotIn("generate_chat", inspect.getsource(geniex.completion_or_none))
        self.assertNotIn("_acquire_local_generation_slot", inspect.getsource(geniex.completion_or_none))
        self.assertNotIn("generate_chat", inspect.getsource(npu_runtime.generate))
        self.assertNotIn("_acquire_local_generation_slot", inspect.getsource(npu_runtime.generate))
        self.assertNotIn("_LocalGenerationSlot", inspect.getsource(npu_runtime.generate))

        box = self._open(slots=1)
        workers = []
        io_calls = []
        release_completion = threading.Event()
        release_generate = threading.Event()
        entered_completion = threading.Event()
        entered_generate = threading.Event()
        phase = {}

        def refuse(*_args, **_kwargs):
            io_calls.append("io")
            raise AssertionError("npu completion performed io")

        def completion_or_none(messages, *, max_tokens):
            phase["completion_in_use"] = self._counts()
            phase["completion_lease"] = id(self.lm._ACTIVE_LEASE.get())
            phase["completion_calls"] = phase.get("completion_calls", 0) + 1
            entered_completion.set()
            if not release_completion.wait(5):
                raise TimeoutError("completion was not released")
            return None

        def generate(messages, *, max_new_tokens=256):
            phase["generate_in_use"] = self._counts()
            phase["generate_lease"] = id(self.lm._ACTIVE_LEASE.get())
            phase["generate_calls"] = phase.get("generate_calls", 0) + 1
            entered_generate.set()
            if not release_generate.wait(5):
                raise TimeoutError("generate was not released")
            return "stub-onnx"

        def npu_create():
            return _Completions().create(
                messages=[{"role": "user", "content": "hi"}],
                max_tokens=32,
            )

        try:
            self.assertEqual(self.lm._planned_local_slots(), 1)
            holder = {}

            def run_holder():
                try:
                    holder["text"] = "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=False,
                        )
                    )
                except Exception as exc:
                    holder["err"] = exc

            holder_thread = threading.Thread(target=run_holder, daemon=True)
            workers.append(holder_thread)
            with (
                patch("agents.geniex_bin.completion_or_none", completion_or_none),
                patch("agents.npu_runtime.generate", generate),
                patch("agents.geniex_bin.probe_health", refuse),
                patch("agents.geniex_bin.start_server", refuse),
                patch("httpx.Client", refuse),
                patch("agents.npu_runtime._sessions", refuse),
            ):
                holder_thread.start()
                self.assertTrue(box.first_inside.wait(5), "holder did not enter the completion")
                self.assertEqual(self._counts(), (1, 0))
                npu_box, npu_thread = self._spawn(npu_create)
                workers.append(npu_thread)

                def waiting_outside():
                    return (
                        self._counts() == (1, 1)
                        and not entered_completion.is_set()
                        and not entered_generate.is_set()
                        and holder_thread.is_alive()
                        and npu_thread.is_alive()
                    )

                self.assertTrue(
                    self._poll(waiting_outside),
                    f"npu entered while the lease was held: counts={self._counts()} phase={dict(phase)}",
                )
                self.assertEqual(phase.get("completion_calls", 0), 0)
                self.assertEqual(phase.get("generate_calls", 0), 0)
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 1)

                box.release.set()
                self.assertTrue(entered_completion.wait(5), "npu did not take the lease after it was free")
                holder_thread.join(4)
                self.assertFalse(holder_thread.is_alive(), holder)
                self.assertNotIn("err", holder)
                self.assertEqual(holder.get("text"), "ok")
                self.assertEqual(phase.get("completion_in_use"), (1, 0))
                self.assertEqual(phase.get("completion_calls"), 1)
                self.assertFalse(entered_generate.is_set())
                self.assertTrue(npu_thread.is_alive())
                self.assertIsNotNone(phase.get("completion_lease"))

                busy_box, busy_thread = self._spawn(
                    lambda: "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )
                )
                workers.append(busy_thread)
                busy_thread.join(3)
                self.assertFalse(busy_thread.is_alive(), busy_box)
                self.assertIsInstance(busy_box.get("err"), self.lm.LocalGenerationBusy)
                self.assertEqual(self._counts(), (1, 0))
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 1)
                    self.assertEqual(box.state["max"], 1)

                waiter = {}

                def run_waiter():
                    try:
                        waiter["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=32,
                                stream=False,
                            )
                        )
                    except Exception as exc:
                        waiter["err"] = exc

                waiter_thread = threading.Thread(target=run_waiter, daemon=True)
                workers.append(waiter_thread)
                waiter_thread.start()
                self.assertTrue(
                    self._poll(lambda: self._counts()[1] >= 1 and not entered_generate.is_set()),
                    "chat did not wait for the npu completion",
                )
                self.assertEqual(self._counts()[0], 1)
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 1)

                release_completion.set()
                self.assertTrue(entered_generate.wait(5), "onnx fallback did not run under the same lease")
                self.assertEqual(phase.get("generate_in_use"), (1, 1))
                self.assertEqual(phase.get("generate_lease"), phase.get("completion_lease"))
                self.assertEqual(phase.get("generate_calls"), 1)
                self.assertEqual(self._counts()[0], 1)
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 1)
                    self.assertFalse(box.state["overlapped"])

                release_generate.set()
                npu_thread.join(4)
                waiter_thread.join(4)
                self.assertFalse(npu_thread.is_alive(), npu_box)
                self.assertFalse(waiter_thread.is_alive(), waiter)
                self.assertNotIn("err", npu_box, npu_box)
                self.assertNotIn("err", waiter)
                self.assertEqual(npu_box.get("out").choices[0].message.content, "stub-onnx")
                self.assertEqual(waiter.get("text"), "ok")
                self.assertEqual(self._counts(), (0, 0))
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 2)
                    self.assertEqual(box.state["max"], 1)
                    self.assertFalse(box.state["overlapped"])
                self.assertEqual(io_calls, [])

                def text_completion(messages, *, max_tokens):
                    phase["text_in_use"] = self._counts()
                    return "stub-geniex"

                def generate_forbidden(*_args, **_kwargs):
                    raise AssertionError("generate")

                with (
                    patch("agents.geniex_bin.completion_or_none", text_completion),
                    patch("agents.npu_runtime.generate", generate_forbidden),
                ):
                    text_out = npu_create()
                self.assertEqual(text_out.choices[0].message.content, "stub-geniex")
                self.assertEqual(phase.get("text_in_use"), (1, 0))
                self.assertEqual(self._counts(), (0, 0))

                def failing_completion(messages, *, max_tokens):
                    phase["fail_in_use"] = self._counts()
                    raise RuntimeError("geniex failed")

                with (
                    patch("agents.geniex_bin.completion_or_none", failing_completion),
                    patch("agents.npu_runtime.generate", generate_forbidden),
                ):
                    with self.assertRaises(RuntimeError):
                        npu_create()
                self.assertEqual(phase.get("fail_in_use"), (1, 0))
                self.assertEqual(self._counts(), (0, 0))

                def none_completion(messages, *, max_tokens):
                    return None

                def failing_generate(messages, *, max_new_tokens=256):
                    phase["onnx_fail_in_use"] = self._counts()
                    raise RuntimeError("onnx failed")

                with (
                    patch("agents.geniex_bin.completion_or_none", none_completion),
                    patch("agents.npu_runtime.generate", failing_generate),
                ):
                    with self.assertRaises(RuntimeError):
                        npu_create()
                self.assertEqual(phase.get("onnx_fail_in_use"), (1, 0))
                self.assertEqual(self._counts(), (0, 0))
                self.assertEqual(
                    "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=False,
                        )
                    ),
                    "ok",
                )
                self.assertEqual(self._counts(), (0, 0))

                calls = {"completion": 0, "generate": 0}

                def counting_completion(messages, *, max_tokens):
                    calls["completion"] += 1
                    return "should-not-run"

                def counting_generate(messages, *, max_new_tokens=256):
                    calls["generate"] += 1
                    return "should-not-run"

                with (
                    patch.object(self.lm, "_generation_cancelled", lambda: True),
                    patch("agents.geniex_bin.completion_or_none", counting_completion),
                    patch("agents.npu_runtime.generate", counting_generate),
                ):
                    cancelled = npu_create()
                self.assertEqual(cancelled.choices[0].message.content, "")
                self.assertEqual(calls, {"completion": 0, "generate": 0})
                self.assertEqual(self._counts(), (0, 0))

            self._assert_server_untouched(box)
        finally:
            release_completion.set()
            release_generate.set()
            box.release.set()
            self._close(box, workers)

    def test_stop_keeps_the_slot_until_the_npu_read_leaves(self):
        """Stop must not hand the slot to another chat while the NPU read is inside.

        The stand-in for completion_or_none blocks until this test releases
        it and records a close from the lease abort. A normal finish, with
        no Stop, still returns that text and leaves the in-use count at 0.
        """
        from agents.models.npu_client import _Completions
        from agents.run_control import set_current_ids, start_run

        box = self._open(slots=1)
        # The llama stand-in returns as soon as it is entered. The NPU
        # stand-in has its own gate, so this does not release that read.
        box.release.set()
        workers = []
        release_read = threading.Event()
        geniex_leave = threading.Event()
        entered = threading.Event()
        saw_close = threading.Event()
        phase = {"inside": False, "calls": 0}
        holder = {}
        io_calls = []

        def refuse(*_args, **_kwargs):
            io_calls.append("io")
            raise AssertionError("npu stop measurement performed io")

        def completion_or_none(messages, *, max_tokens):
            phase["calls"] += 1
            phase["inside"] = True
            lease = self.lm._ACTIVE_LEASE.get()
            abort = getattr(lease, "abort", None) if lease is not None else None
            client = getattr(abort, "client", None)
            phase["lease_run"] = getattr(lease, "run_id", None)
            phase["entry_counts"] = self._counts()
            entered.set()
            try:
                while not release_read.is_set():
                    fired = bool(getattr(abort, "fired", False))
                    closed = bool(getattr(client, "closed", False))
                    current = getattr(abort, "client", None)
                    current_closed = bool(getattr(current, "closed", False))
                    if fired or closed or current_closed:
                        phase["saw_close"] = True
                        phase["close_counts"] = self._counts()
                        saw_close.set()
                    phase["last_counts"] = self._counts()
                    release_read.wait(0.01)
                return "stub-text"
            finally:
                phase["inside"] = False
                phase["left_counts"] = self._counts()

        def npu_create():
            def body():
                rec = start_run(chat_id="npu-stop-read")
                holder["run_id"] = rec["run_id"]
                try:
                    holder["out"] = _Completions().create(
                        messages=[{"role": "user", "content": "hi"}],
                        max_tokens=32,
                    )
                except Exception as exc:
                    holder["err"] = exc

            contextvars.Context().run(body)

        try:
            self.assertEqual(self.lm._planned_local_slots(), 1)
            with (
                patch("agents.geniex_bin.completion_or_none", completion_or_none),
                patch("agents.npu_runtime.generate", side_effect=AssertionError("generate")),
                patch("agents.geniex_bin.probe_health", refuse),
                patch("agents.geniex_bin.start_server", refuse),
                patch("httpx.Client", refuse),
                patch("agents.npu_runtime._sessions", refuse),
            ):
                npu_thread = threading.Thread(target=npu_create, daemon=True)
                workers.append(npu_thread)
                npu_thread.start()
                self.assertTrue(entered.wait(5), "npu read did not start")
                self.assertEqual(phase.get("entry_counts"), (1, 0))
                self.assertEqual(phase.get("lease_run"), holder.get("run_id"))
                self.assertTrue(phase["inside"])
                self.assertEqual(self._counts(), (1, 0))

                self.lm.release_local_generation_for_run("not-this-run")
                self.assertFalse(saw_close.is_set(), "a different run closed the npu read")
                self.assertEqual(self._counts(), (1, 0))
                self.assertTrue(npu_thread.is_alive())

                def run_stop():
                    self.lm.release_local_generation_for_run(holder["run_id"])

                stop_thread = threading.Thread(target=run_stop, daemon=True)
                workers.append(stop_thread)
                stop_thread.start()
                self._poll(
                    lambda: saw_close.is_set() or not stop_thread.is_alive(),
                    timeout=1.5,
                )
                snap_counts = self._counts()
                snap_inside = phase["inside"]

                def side_chat():
                    return "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )

                side_box, side_thread = self._spawn(side_chat)
                workers.append(side_thread)
                side_thread.join(2)
                with box.state_lock:
                    side_calls = box.state["calls"]
                self.assertTrue(
                    stop_thread.is_alive()
                    and snap_inside
                    and snap_counts == (1, 0)
                    and side_calls == 0
                    and isinstance(side_box.get("err"), self.lm.LocalGenerationBusy),
                    "stop freed the slot while completion_or_none was inside: "
                    f"inside={snap_inside} counts={snap_counts} "
                    f"stop_alive={stop_thread.is_alive()} saw_close={phase.get('saw_close')} "
                    f"close_counts={phase.get('close_counts')} last_counts={phase.get('last_counts')} "
                    f"side_calls={side_calls} side_alive={side_thread.is_alive()} "
                    f"side_err={side_box.get('err')!r} side_out={side_box.get('out')!r}",
                )
                self.assertTrue(phase.get("saw_close"), "stop did not close the geniex read")
                self.assertTrue(npu_thread.is_alive(), "the read left before the test released it")
                self.assertEqual(self._counts(), (1, 0))
                self.assertEqual(io_calls, [])

                release_read.set()
                npu_thread.join(4)
                stop_thread.join(4)
                self.assertFalse(npu_thread.is_alive(), holder)
                self.assertFalse(stop_thread.is_alive(), "stop stayed blocked after the read left")
                self.assertNotIn("err", holder, holder)
                self.assertEqual(holder["out"].choices[0].message.content, "stub-text")
                self.assertEqual(self._counts(), (0, 0))
                self.assertFalse(side_thread.is_alive(), side_box)
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 0)
                    self.assertEqual(box.state["max"], 0)

                def text_completion(messages, *, max_tokens):
                    lease = self.lm._ACTIVE_LEASE.get()
                    phase["normal_in_use"] = self._counts()
                    phase["normal_abort"] = getattr(lease, "abort", None)
                    phase["normal_fired"] = bool(
                        getattr(phase["normal_abort"], "fired", False)
                    )
                    return "stub-text"

                with (
                    patch("agents.geniex_bin.completion_or_none", text_completion),
                    patch("agents.npu_runtime.generate", side_effect=AssertionError("generate")),
                ):
                    normal = _Completions().create(
                        messages=[{"role": "user", "content": "hi"}],
                        max_tokens=32,
                    )
                self.assertEqual(normal.choices[0].message.content, "stub-text")
                self.assertEqual(phase.get("normal_in_use"), (1, 0))
                self.assertIsNotNone(phase.get("normal_abort"))
                self.assertFalse(phase.get("normal_fired"))
                self.assertEqual(self._counts(), (0, 0))
                self.assertEqual(
                    "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "after"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    ),
                    "ok",
                )
                self.assertEqual(self._counts(), (0, 0))
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 1)
                    self.assertEqual(box.state["max"], 1)
                    self.assertFalse(box.state["overlapped"])
                self.assertEqual(io_calls, [])

            # The real completion arms the lease abort's client. Stop closes
            # that client, and the slot stays taken until this read leaves.
            geniex_clients = []

            class _GeniexClient:
                def __init__(self, *args, **kwargs):
                    self.closed = False
                    self.entered = threading.Event()
                    self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
                    geniex_clients.append(self)

                def close(self):
                    self.closed = True

                def _create(self, **_kwargs):
                    self.entered.set()
                    if not geniex_leave.wait(5):
                        raise TimeoutError("geniex read")
                    if self.closed:
                        raise RuntimeError("client closed")
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="geniex-text"))]
                    )

            geniex_holder = {}

            def run_geniex():
                def body():
                    rec = start_run(chat_id="npu-geniex-read")
                    geniex_holder["run_id"] = rec["run_id"]
                    try:
                        geniex_holder["out"] = _Completions().create(
                            messages=[{"role": "user", "content": "hi"}],
                            max_tokens=32,
                        )
                    except Exception as exc:
                        geniex_holder["err"] = exc

                contextvars.Context().run(body)

            with (
                patch("openai.OpenAI", _GeniexClient),
                patch("agents.geniex_bin.active_model", lambda: "phi-test"),
                patch("agents.geniex_bin.probe_health", lambda: {"ready": True}),
                patch("agents.npu_runtime.generate", side_effect=AssertionError("generate")),
                patch("agents.geniex_bin.start_server", refuse),
                patch("httpx.Client", refuse),
            ):
                geniex_thread = threading.Thread(target=run_geniex, daemon=True)
                workers.append(geniex_thread)
                geniex_thread.start()
                self.assertTrue(
                    self._poll(
                        lambda: bool(geniex_clients) and geniex_clients[0].entered.is_set()
                    ),
                    "geniex client did not enter the read",
                )
                live = geniex_clients[0]
                self.assertFalse(live.closed)
                self.assertEqual(self._counts(), (1, 0))
                held = [lease for lease in self.lm._GENERATION_LEASES if not lease.released]
                self.assertEqual(len(held), 1)
                self.assertIs(held[0].read_abort.client, live)
                with box.state_lock:
                    calls_before = box.state["calls"]

                def stop_geniex():
                    self.lm.release_local_generation_for_run(geniex_holder["run_id"])

                geniex_stop = threading.Thread(target=stop_geniex, daemon=True)
                workers.append(geniex_stop)
                geniex_stop.start()
                self.assertTrue(
                    self._poll(lambda: live.closed, timeout=2),
                    "stop did not close the geniex client",
                )
                self.assertTrue(geniex_thread.is_alive(), "the geniex read left before the test released it")
                self.assertTrue(geniex_stop.is_alive(), "stop returned the slot before the geniex read left")
                self.assertEqual(self._counts(), (1, 0))
                busy_box, busy_thread = self._spawn(
                    lambda: "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )
                )
                workers.append(busy_thread)
                busy_thread.join(2)
                self.assertIsInstance(busy_box.get("err"), self.lm.LocalGenerationBusy)
                with box.state_lock:
                    self.assertEqual(box.state["calls"], calls_before)
                self.assertEqual(io_calls, [])

                geniex_leave.set()
                geniex_thread.join(4)
                geniex_stop.join(4)
                self.assertFalse(geniex_thread.is_alive(), geniex_holder)
                self.assertFalse(geniex_stop.is_alive(), "stop stayed blocked after the geniex read left")
                self.assertNotIn("err", geniex_holder, geniex_holder)
                self.assertEqual(geniex_holder["out"].choices[0].message.content, "")
                self.assertEqual(self._counts(), (0, 0))
                self.assertTrue(live.closed)

            self._assert_server_untouched(box)
        finally:
            release_read.set()
            geniex_leave.set()
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, workers)

    def test_stop_keeps_the_slot_until_the_geniex_chat_read_leaves(self):
        """Stop must not hand the slot to another chat while generate_chat's GenieX read is inside.

        The stand-in is the OpenAI client ``generate_chat`` builds for backend
        ``geniex``. It blocks until this test releases it and records whether
        Stop closed that client. A normal finish, with no Stop, still returns
        that text and leaves the in-use count at 0.
        """
        from agents.run_control import set_current_ids, start_run

        release_read = threading.Event()
        saw_close = threading.Event()
        call_lock = threading.Lock()
        clients = []
        phase = {"inside": False, "calls": 0, "side_calls": 0}
        holder = {}
        io_calls = []
        host = self

        def refuse(*_args, **_kwargs):
            io_calls.append("io")
            raise AssertionError("geniex chat measurement performed io")

        class _GeniexChatClient:
            def __init__(self, *args, **kwargs):
                self.closed = False
                self.entered = threading.Event()
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
                clients.append(self)

            def close(self):
                self.closed = True

            def _create(self, **kwargs):
                with call_lock:
                    phase["calls"] += 1
                    call_no = phase["calls"]
                if call_no != 1:
                    phase["side_calls"] = phase.get("side_calls", 0) + 1
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]
                    )
                phase["extra_body"] = kwargs.get("extra_body")
                phase["inside"] = True
                lease = host.lm._ACTIVE_LEASE.get()
                abort = getattr(lease, "abort", None) if lease is not None else None
                phase["abort_type"] = type(abort).__name__ if abort is not None else None
                phase["lease_run"] = getattr(lease, "run_id", None)
                phase["entry_counts"] = host._counts()
                self.entered.set()
                deadline = time.monotonic() + 8
                try:
                    while not release_read.is_set():
                        if time.monotonic() > deadline:
                            raise TimeoutError("geniex chat read")
                        fired = bool(getattr(abort, "fired", False))
                        if fired or self.closed:
                            phase["saw_close"] = True
                            phase["close_counts"] = host._counts()
                            saw_close.set()
                        phase["last_counts"] = host._counts()
                        release_read.wait(0.01)
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="stub-text"))]
                    )
                finally:
                    phase["inside"] = False
                    phase["left_counts"] = host._counts()

        box = self._open(slots=1, client_factory=_GeniexChatClient)
        # The side chat, if it obtains the slot, is a later create on this
        # same client and returns immediately. The first read has its own gate.
        workers = []
        try:
            self.lm._RUNTIME["backend"] = "geniex"
            self.lm._RUNTIME["remote_model"] = "phi-test"
            self.assertEqual(self.lm._planned_local_slots(), 1)

            def run_holder():
                def body():
                    rec = start_run(chat_id="geniex-chat-read")
                    holder["run_id"] = rec["run_id"]
                    try:
                        holder["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=32,
                                stream=False,
                            )
                        )
                    except Exception as exc:
                        holder["err"] = exc

                contextvars.Context().run(body)

            with (
                patch("agents.geniex_bin.server_process_alive", lambda: True),
                patch("agents.geniex_bin.wait_until_ready", lambda **_k: True),
                patch("agents.geniex_bin.start_server", refuse),
                patch("agents.geniex_bin.stop_server", refuse),
                patch("agents.geniex_bin.probe_health", refuse),
                patch("agents.geniex_bin.pull", refuse),
                patch.object(self.lm, "ensure_ready", refuse),
                patch("httpx.Client", refuse),
                patch("agents.npu_runtime.generate", refuse),
                patch("agents.npu_runtime._sessions", refuse),
            ):
                holder_thread = threading.Thread(target=run_holder, daemon=True)
                workers.append(holder_thread)
                holder_thread.start()
                self.assertTrue(
                    self._poll(lambda: bool(clients) and clients[0].entered.is_set()),
                    "geniex chat read did not start",
                )
                self.assertEqual(phase.get("entry_counts"), (1, 0))
                self.assertEqual(phase.get("lease_run"), holder.get("run_id"))
                self.assertEqual(phase.get("extra_body"), {"enable_think": False})
                self.assertTrue(phase["inside"])
                self.assertEqual(self._counts(), (1, 0))
                self.assertFalse(clients[0].closed)
                self.assertEqual(io_calls, [])

                self.lm.release_local_generation_for_run("not-this-run")
                self.assertFalse(saw_close.is_set(), "a different run closed the geniex chat read")
                self.assertEqual(self._counts(), (1, 0))
                self.assertTrue(holder_thread.is_alive())

                def run_stop():
                    self.lm.release_local_generation_for_run(holder["run_id"])

                stop_thread = threading.Thread(target=run_stop, daemon=True)
                workers.append(stop_thread)
                stop_thread.start()
                held_samples = {"n": 0}

                def stop_settled():
                    if not phase["inside"]:
                        return True
                    if saw_close.is_set() and stop_thread.is_alive() and self._counts() == (1, 0):
                        held_samples["n"] += 1
                        return held_samples["n"] >= 5
                    held_samples["n"] = 0
                    # Stop has returned. The stub records the close on its
                    # next pass, which is the count while that read is inside.
                    if not stop_thread.is_alive() and saw_close.is_set():
                        return True
                    return False

                self.assertTrue(
                    self._poll(stop_settled, timeout=1.5),
                    f"stop did not settle: inside={phase['inside']} "
                    f"counts={self._counts()} stop_alive={stop_thread.is_alive()} "
                    f"saw_close={phase.get('saw_close')}",
                )
                snap_counts = self._counts()
                snap_inside = phase["inside"]

                def side_chat():
                    return "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )

                side_box, side_thread = self._spawn(side_chat)
                workers.append(side_thread)
                side_thread.join(2)
                self.assertTrue(
                    stop_thread.is_alive()
                    and snap_inside
                    and snap_counts == (1, 0)
                    and phase.get("side_calls", 0) == 0
                    and isinstance(side_box.get("err"), self.lm.LocalGenerationBusy),
                    "stop freed the slot while the geniex chat read was inside: "
                    f"inside={snap_inside} counts={snap_counts} "
                    f"stop_alive={stop_thread.is_alive()} saw_close={phase.get('saw_close')} "
                    f"close_counts={phase.get('close_counts')} last_counts={phase.get('last_counts')} "
                    f"abort_type={phase.get('abort_type')} closed={clients[0].closed} "
                    f"side_calls={phase.get('side_calls', 0)} side_alive={side_thread.is_alive()} "
                    f"side_err={side_box.get('err')!r} side_out={side_box.get('out')!r}",
                )
                self.assertTrue(phase.get("saw_close"), "stop did not close the geniex chat client")
                self.assertTrue(clients[0].closed)
                self.assertEqual(phase.get("close_counts"), (1, 0))
                self.assertEqual(phase.get("abort_type"), "_NpuHttpAbort")
                self.assertTrue(holder_thread.is_alive(), "the geniex chat read left before the test released it")
                self.assertEqual(self._counts(), (1, 0))
                self.assertEqual(io_calls, [])

                release_read.set()
                holder_thread.join(4)
                stop_thread.join(4)
                self.assertFalse(holder_thread.is_alive(), holder)
                self.assertFalse(stop_thread.is_alive(), "stop stayed blocked after the geniex chat read left")
                self.assertNotIn("err", holder, holder)
                self.assertEqual(holder.get("text"), "stub-text")
                self.assertEqual(self._counts(), (0, 0))
                self.assertFalse(side_thread.is_alive(), side_box)
                self.assertEqual(phase.get("side_calls", 0), 0)
                self.assertEqual(phase.get("calls"), 1)

                class _Quick:
                    def __init__(self, *args, **kwargs):
                        self.closed = False
                        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

                    def close(self):
                        self.closed = True

                    def _create(self, **_kwargs):
                        lease = host.lm._ACTIVE_LEASE.get()
                        abort = getattr(lease, "abort", None) if lease is not None else None
                        phase["normal_in_use"] = host._counts()
                        phase["normal_abort_type"] = type(abort).__name__ if abort is not None else None
                        phase["normal_fired"] = bool(getattr(abort, "fired", False))
                        return SimpleNamespace(
                            choices=[SimpleNamespace(message=SimpleNamespace(content="stub-text"))]
                        )

                with patch("openai.OpenAI", _Quick):
                    normal = "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "hi"}],
                            max_tokens=32,
                            stream=False,
                        )
                    )
                self.assertEqual(normal, "stub-text")
                self.assertEqual(phase.get("normal_in_use"), (1, 0))
                self.assertEqual(phase.get("normal_abort_type"), "_NpuHttpAbort")
                self.assertFalse(phase.get("normal_fired"))
                self.assertEqual(self._counts(), (0, 0))
                self.assertEqual(
                    "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "after"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    ),
                    "ok",
                )
                self.assertEqual(self._counts(), (0, 0))
                self.assertEqual(phase.get("side_calls", 0), 1)
                self.assertEqual(phase.get("calls"), 2)
                self.assertEqual(io_calls, [])

            self._assert_server_untouched(box)
        finally:
            release_read.set()
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, workers)

    def test_stop_keeps_the_slot_until_the_http_read_leaves(self):
        """Stop must not hand the only slot to another chat while an HTTP read is inside.

        llama.cpp, openai-compat, and accel share ``_HttpAbort``. One slot.
        ``close()`` returns while ``create`` stays inside until this test
        releases it. ``_GENERATIONS_IN_USE`` stays 1 until that read sets
        the done flag. A second chat does not get ``ok`` and does not
        overlap. After the read finishes, the count is 0 and a later chat
        can take the slot.

        A ``TimeoutError`` from the read stays a ``TimeoutError``. A read
        that never sets the flag frees the slot when the join bound
        expires, and that wait is not a multi-minute block. Cancel still
        closes the client. A chat with no run id is not closed by an empty
        run id.
        """
        from agents.run_control import cancel_run, set_current_ids, start_run

        def hold(backend):
            release_read = threading.Event()
            saw_close = threading.Event()
            clients = []
            phase = {"inside": False, "calls": 0, "side_calls": 0}
            holder = {}
            host = self

            class _HttpClient:
                def __init__(self, *args, **kwargs):
                    self.closed = False
                    self.entered = threading.Event()
                    self.chat = SimpleNamespace(
                        completions=SimpleNamespace(create=self._create)
                    )
                    clients.append(self)

                def close(self):
                    self.closed = True

                def _create(self, **_kwargs):
                    phase["calls"] += 1
                    call_no = phase["calls"]
                    if call_no != 1:
                        phase["side_calls"] += 1
                        phase["side_during_inside"] = phase["inside"]
                        return SimpleNamespace(
                            choices=[
                                SimpleNamespace(
                                    message=SimpleNamespace(content="ok")
                                )
                            ]
                        )
                    phase["inside"] = True
                    lease = host.lm._ACTIVE_LEASE.get()
                    abort = getattr(lease, "abort", None) if lease is not None else None
                    phase["abort_type"] = type(abort).__name__ if abort is not None else None
                    phase["lease_run"] = getattr(lease, "run_id", None)
                    phase["entry_counts"] = host._counts()
                    self.entered.set()
                    deadline = time.monotonic() + 8
                    try:
                        while not release_read.is_set():
                            if time.monotonic() > deadline:
                                raise TimeoutError("http read")
                            fired = bool(getattr(abort, "fired", False))
                            if fired or self.closed:
                                phase["saw_close"] = True
                                phase["close_counts"] = host._counts()
                                saw_close.set()
                            phase["last_counts"] = host._counts()
                            release_read.wait(0.01)
                        return SimpleNamespace(
                            choices=[
                                SimpleNamespace(
                                    message=SimpleNamespace(content="stub-text")
                                )
                            ]
                        )
                    finally:
                        phase["inside"] = False
                        phase["left_counts"] = host._counts()

            box = self._open(slots=1, client_factory=_HttpClient)
            workers = []
            try:
                self.lm._RUNTIME["backend"] = backend
                if backend != "llama_server":
                    self.lm._RUNTIME["remote_model"] = "remote-test"
                self.assertEqual(self.lm._planned_local_slots(), 1)

                def run_holder():
                    def body():
                        rec = start_run(chat_id=f"http-read-{backend}")
                        holder["run_id"] = rec["run_id"]
                        try:
                            holder["text"] = "".join(
                                self.lm.generate_chat(
                                    [{"role": "user", "content": "hi"}],
                                    max_tokens=32,
                                    stream=False,
                                )
                            )
                        except Exception as exc:
                            holder["err"] = exc

                    contextvars.Context().run(body)

                holder_thread = threading.Thread(target=run_holder, daemon=True)
                workers.append(holder_thread)
                holder_thread.start()
                self.assertTrue(
                    self._poll(lambda: bool(clients) and clients[0].entered.is_set()),
                    f"{backend} read did not start",
                )
                self.assertEqual(phase.get("entry_counts"), (1, 0))
                self.assertEqual(phase.get("lease_run"), holder.get("run_id"))
                self.assertEqual(phase.get("abort_type"), "_HttpAbort")
                self.assertTrue(phase["inside"])
                self.assertEqual(self._counts(), (1, 0))
                self.assertFalse(clients[0].closed)

                self.lm.release_local_generation_for_run("not-this-run")
                self.assertFalse(saw_close.is_set(), f"a different run closed the {backend} read")
                self.assertEqual(self._counts(), (1, 0))
                self.assertTrue(holder_thread.is_alive())

                def run_stop():
                    cancel_run(holder["run_id"], "user_stop")

                stop_thread = threading.Thread(target=run_stop, daemon=True)
                workers.append(stop_thread)
                stop_thread.start()
                held_samples = {"n": 0}

                def stop_settled():
                    if not phase["inside"]:
                        return True
                    if (
                        saw_close.is_set()
                        and stop_thread.is_alive()
                        and self._counts() == (1, 0)
                    ):
                        held_samples["n"] += 1
                        return held_samples["n"] >= 5
                    held_samples["n"] = 0
                    if not stop_thread.is_alive() and saw_close.is_set():
                        return True
                    return False

                self.assertTrue(
                    self._poll(stop_settled, timeout=1.0),
                    f"{backend} stop did not settle: inside={phase['inside']} "
                    f"counts={self._counts()} stop_alive={stop_thread.is_alive()} "
                    f"saw_close={phase.get('saw_close')}",
                )
                snap_counts = self._counts()
                snap_inside = phase["inside"]

                def side_chat():
                    return "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )

                side_box, side_thread = self._spawn(side_chat)
                workers.append(side_thread)
                side_thread.join(0.5)
                self.assertTrue(
                    stop_thread.is_alive()
                    and snap_inside
                    and snap_counts == (1, 0)
                    and phase.get("side_calls", 0) == 0
                    and isinstance(side_box.get("err"), self.lm.LocalGenerationBusy),
                    "stop freed the slot while the http read was inside: "
                    f"backend={backend} inside={snap_inside} counts={snap_counts} "
                    f"stop_alive={stop_thread.is_alive()} saw_close={phase.get('saw_close')} "
                    f"close_counts={phase.get('close_counts')} last_counts={phase.get('last_counts')} "
                    f"abort_type={phase.get('abort_type')} closed={clients[0].closed} "
                    f"side_calls={phase.get('side_calls', 0)} side_alive={side_thread.is_alive()} "
                    f"side_err={side_box.get('err')!r} side_out={side_box.get('out')!r}",
                )
                self.assertTrue(clients[0].closed, "stop did not close the http client")
                self.assertEqual(phase.get("close_counts"), (1, 0))
                self.assertTrue(holder_thread.is_alive(), "the http read left before the test released it")
                self.assertEqual(self._counts(), (1, 0))
                with box.state_lock:
                    self.assertFalse(box.state["overlapped"])
                    self.assertLessEqual(box.state["max"], 1)

                release_read.set()
                holder_thread.join(4)
                stop_thread.join(4)
                self.assertFalse(holder_thread.is_alive(), holder)
                self.assertFalse(stop_thread.is_alive(), "stop stayed blocked after the http read left")
                self.assertNotIn("err", holder, holder)
                self.assertEqual(holder.get("text"), "stub-text")
                self.assertEqual(self._counts(), (0, 0))
                self.assertEqual(phase.get("side_calls", 0), 0)
                self.assertEqual(phase.get("calls"), 1)
                later = "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "after"}],
                        max_tokens=8,
                        stream=False,
                        wait=False,
                    )
                )
                self.assertEqual(later, "ok")
                self.assertEqual(self._counts(), (0, 0))
                self.assertEqual(phase.get("calls"), 2)
                self.assertEqual(phase.get("side_calls", 0), 1)
                self._assert_server_untouched(box)
            finally:
                release_read.set()
                box.release.set()
                set_current_ids(run_id="")
                self._close(box, workers)

        for backend in ("llama_server", "openai_compat", "accel_server"):
            hold(backend)
        self._assert_http_join_bound_releases_a_stuck_read()
        self._assert_http_timeout_stays_a_timeout()
        self._assert_http_read_with_no_run_id_is_not_stopped()

    def _assert_http_join_bound_releases_a_stuck_read(self):
        """A read that never sets the done flag must not hang Stop.

        Cancel still closes the client. After the join bound the slot is
        0 even though that read is still inside, and a later chat can
        take it.
        """
        from agents.run_control import cancel_run, set_current_ids, start_run

        release_read = threading.Event()
        saw_close = threading.Event()
        clients = []
        phase = {"inside": False, "calls": 0}
        holder = {}

        class _Stuck:
            def __init__(self, *args, **kwargs):
                self.closed = False
                self.entered = threading.Event()
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
                clients.append(self)

            def close(self):
                self.closed = True

            def _create(self, **_kwargs):
                phase["calls"] += 1
                call_no = phase["calls"]
                if call_no != 1:
                    phase["side_during_inside"] = phase["inside"]
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]
                    )
                phase["inside"] = True
                self.entered.set()
                deadline = time.monotonic() + 12
                try:
                    while not release_read.is_set():
                        if time.monotonic() > deadline:
                            raise TimeoutError("stuck http read")
                        if self.closed:
                            phase["saw_close"] = True
                            saw_close.set()
                        release_read.wait(0.01)
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="stub-text"))]
                    )
                finally:
                    phase["inside"] = False

        box = self._open(slots=1, client_factory=_Stuck)
        workers = []
        try:
            self.lm._RUNTIME["backend"] = "llama_server"
            self.assertEqual(self.lm._planned_local_slots(), 1)
            bound = float(self.lm._HTTP_ABORT_JOIN_SEC)
            self.assertGreaterEqual(bound, 1.0)
            self.assertLess(bound, 30.0)

            def run_holder():
                def body():
                    rec = start_run(chat_id="http-bound")
                    holder["run_id"] = rec["run_id"]
                    try:
                        holder["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=8,
                                stream=False,
                            )
                        )
                    except Exception as exc:
                        holder["err"] = exc

                contextvars.Context().run(body)

            holder_thread = threading.Thread(target=run_holder, daemon=True)
            workers.append(holder_thread)
            holder_thread.start()
            self.assertTrue(
                self._poll(lambda: bool(clients) and clients[0].entered.is_set()),
                "stuck http read did not start",
            )
            self.assertEqual(self._counts(), (1, 0))

            def run_stop():
                cancel_run(holder["run_id"], "user_stop")

            started = time.monotonic()
            stop_thread = threading.Thread(target=run_stop, daemon=True)
            workers.append(stop_thread)
            stop_thread.start()
            self.assertTrue(
                self._poll(lambda: saw_close.is_set() or not stop_thread.is_alive(), timeout=1.0),
                "stop did not close the stuck read",
            )
            self.assertTrue(
                stop_thread.is_alive() and phase["inside"] and self._counts() == (1, 0) and clients[0].closed,
                "bound path released the slot when close() returned: "
                f"alive={stop_thread.is_alive()} inside={phase['inside']} "
                f"counts={self._counts()} closed={clients[0].closed}",
            )
            self.assertTrue(
                self._poll(lambda: not stop_thread.is_alive(), timeout=bound + 2.0),
                "stop stayed blocked after the join bound",
            )
            elapsed = time.monotonic() - started
            self.assertGreaterEqual(elapsed, bound - 0.25)
            self.assertLess(elapsed, bound + 2.0)
            self.assertTrue(phase["inside"], "the stuck read left before the test released it")
            self.assertTrue(clients[0].closed)
            self.assertEqual(self._counts(), (0, 0))
            later = "".join(
                self.lm.generate_chat(
                    [{"role": "user", "content": "after"}],
                    max_tokens=8,
                    stream=False,
                    wait=False,
                )
            )
            self.assertEqual(later, "ok")
            self.assertTrue(phase["inside"])
            self.assertEqual(phase.get("side_during_inside"), True)
            self.assertEqual(self._counts(), (0, 0))
            release_read.set()
            holder_thread.join(4)
            self.assertFalse(holder_thread.is_alive(), holder)
            self.assertNotIn("err", holder, holder)
            self.assertEqual(holder.get("text"), "stub-text")
            self.assertEqual(self._counts(), (0, 0))
            self._assert_server_untouched(box)
        finally:
            release_read.set()
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, workers)

    def _assert_http_timeout_stays_a_timeout(self):
        """A timed-out HTTP read is still a TimeoutError, and the slot is free."""
        from agents.run_control import set_current_ids

        class _TimeoutClient:
            def __init__(self, *args, **kwargs):
                self.closed = False
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

            def close(self):
                self.closed = True

            def _create(self, **_kwargs):
                raise TimeoutError("read timed out")

        class _Ok:
            def __init__(self, *args, **kwargs):
                self.closed = False
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

            def close(self):
                self.closed = True

            def _create(self, **_kwargs):
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]
                )

        box = self._open(slots=1, client_factory=_TimeoutClient)
        try:
            self.lm._RUNTIME["backend"] = "llama_server"
            self.assertEqual(self.lm._planned_local_slots(), 1)
            with self.assertRaises(TimeoutError) as caught:
                "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=8,
                        stream=False,
                    )
                )
            self.assertEqual(str(caught.exception), "read timed out")
            self.assertEqual(self._counts(), (0, 0))
            with patch("openai.OpenAI", _Ok):
                later = "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "after"}],
                        max_tokens=8,
                        stream=False,
                        wait=False,
                    )
                )
            self.assertEqual(later, "ok")
            self.assertEqual(self._counts(), (0, 0))
            self._assert_server_untouched(box)
        finally:
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, [])

    def _assert_http_read_with_no_run_id_is_not_stopped(self):
        """An empty run id does not close this read or take its slot."""
        from agents.run_control import set_current_ids

        release_read = threading.Event()
        entered = threading.Event()
        closes = []
        holder = {}

        class _Client:
            def __init__(self, *args, **kwargs):
                self.closed = False
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

            def close(self):
                self.closed = True
                closes.append("close")

            def _create(self, **_kwargs):
                entered.set()
                if not release_read.wait(5):
                    raise TimeoutError("no-run read")
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="stub-text"))]
                )

        box = self._open(slots=1, client_factory=_Client)
        workers = []
        try:
            self.lm._RUNTIME["backend"] = "openai_compat"
            self.lm._RUNTIME["remote_model"] = "remote-test"
            self.assertEqual(self.lm._planned_local_slots(), 1)

            def run_holder():
                def body():
                    set_current_ids(run_id="")
                    try:
                        holder["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=8,
                                stream=False,
                            )
                        )
                    except Exception as exc:
                        holder["err"] = exc

                contextvars.Context().run(body)

            holder_thread = threading.Thread(target=run_holder, daemon=True)
            workers.append(holder_thread)
            holder_thread.start()
            self.assertTrue(entered.wait(5), "no-run read did not start")
            self.assertEqual(self._counts(), (1, 0))
            self.assertEqual(closes, [])
            self.lm.release_local_generation_for_run(None)
            self.lm.release_local_generation_for_run("")
            self.assertEqual(closes, [])
            self.assertEqual(self._counts(), (1, 0))
            self.assertTrue(holder_thread.is_alive())
            release_read.set()
            holder_thread.join(4)
            self.assertFalse(holder_thread.is_alive(), holder)
            self.assertNotIn("err", holder, holder)
            self.assertEqual(holder.get("text"), "stub-text")
            self.assertEqual(self._counts(), (0, 0))
            self.assertEqual(closes, [])
            self._assert_server_untouched(box)
        finally:
            release_read.set()
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, workers)

    def test_stop_bounds_a_stuck_geniex_read_at_the_join_bound(self):
        """One slot. A GenieX read that never sets the done flag must not hold Stop.

        ``_NpuHttpAbort`` waits until that read sets ``left``. While the read
        is still inside and the join bound has not elapsed, a second chat
        does not overlap. After the bound the slot is free and a later chat
        can take it. A read that sets the flag as soon as ``close()`` returns
        releases the slot well under the bound.
        """
        bound = float(self.lm._HTTP_ABORT_JOIN_SEC)
        self.assertEqual(bound, 2.0)
        prompt_elapsed = self._assert_prompt_geniex_read_releases_before_the_bound(bound)
        print(
            f"prompt_geniex_stop_elapsed_sec={prompt_elapsed:.4f} bound={bound}",
            flush=True,
        )
        stuck_elapsed = self._assert_stuck_geniex_read_releases_at_the_bound(bound)
        print(
            f"stuck_geniex_stop_elapsed_sec={stuck_elapsed:.4f} bound={bound}",
            flush=True,
        )

    def _assert_prompt_geniex_read_releases_before_the_bound(self, bound):
        """Stop returns once close() lets the GenieX read set the done flag."""
        from agents.run_control import cancel_run, set_current_ids, start_run

        release_read = threading.Event()
        clients = []
        phase = {"inside": False, "calls": 0}
        holder = {}
        io_calls = []
        host = self

        def refuse(*_args, **_kwargs):
            io_calls.append("io")
            raise AssertionError("geniex bound measurement performed io")

        class _Prompt:
            def __init__(self, *args, **kwargs):
                self.closed = False
                self.entered = threading.Event()
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
                clients.append(self)

            def close(self):
                self.closed = True

            def _create(self, **kwargs):
                phase["calls"] += 1
                if phase["calls"] != 1:
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]
                    )
                phase["extra_body"] = kwargs.get("extra_body")
                phase["inside"] = True
                lease = host.lm._ACTIVE_LEASE.get()
                abort = getattr(lease, "abort", None) if lease is not None else None
                phase["abort_type"] = type(abort).__name__ if abort is not None else None
                phase["left"] = getattr(abort, "_left", None)
                phase["lease_run"] = getattr(lease, "run_id", None)
                phase["entry_counts"] = host._counts()
                self.entered.set()
                deadline = time.monotonic() + 5
                try:
                    while not self.closed and not release_read.is_set():
                        if time.monotonic() > deadline:
                            raise TimeoutError("prompt geniex read")
                        time.sleep(0.01)
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="stub-text"))]
                    )
                finally:
                    phase["inside"] = False

        box = self._open(slots=1, client_factory=_Prompt)
        workers = []
        try:
            self.lm._RUNTIME["backend"] = "geniex"
            self.lm._RUNTIME["remote_model"] = "phi-test"
            self.assertEqual(self.lm._planned_local_slots(), 1)

            def run_holder():
                def body():
                    rec = start_run(chat_id="geniex-prompt-bound")
                    holder["run_id"] = rec["run_id"]
                    try:
                        holder["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=32,
                                stream=False,
                            )
                        )
                    except Exception as exc:
                        holder["err"] = exc

                contextvars.Context().run(body)

            with (
                patch("agents.geniex_bin.server_process_alive", lambda: True),
                patch("agents.geniex_bin.wait_until_ready", lambda **_k: True),
                patch("agents.geniex_bin.start_server", refuse),
                patch("agents.geniex_bin.stop_server", refuse),
                patch("agents.geniex_bin.probe_health", refuse),
                patch("agents.geniex_bin.pull", refuse),
                patch.object(self.lm, "ensure_ready", refuse),
                patch("httpx.Client", refuse),
                patch("agents.npu_runtime.generate", refuse),
                patch("agents.npu_runtime._sessions", refuse),
            ):
                holder_thread = threading.Thread(target=run_holder, daemon=True)
                workers.append(holder_thread)
                holder_thread.start()
                self.assertTrue(
                    self._poll(lambda: bool(clients) and clients[0].entered.is_set()),
                    "prompt geniex read did not start",
                )
                self.assertEqual(phase.get("entry_counts"), (1, 0))
                self.assertEqual(phase.get("abort_type"), "_NpuHttpAbort")
                self.assertEqual(phase.get("extra_body"), {"enable_think": False})
                self.assertIsInstance(phase.get("left"), threading.Event)
                self.assertFalse(phase["left"].is_set())
                self.assertEqual(phase.get("lease_run"), holder.get("run_id"))
                self.assertEqual(self._counts(), (1, 0))
                self.assertTrue(phase["inside"])

                def run_stop():
                    cancel_run(holder["run_id"], "user_stop")

                started = time.monotonic()
                stop_thread = threading.Thread(target=run_stop, daemon=True)
                workers.append(stop_thread)
                stop_thread.start()
                self.assertTrue(
                    self._poll(lambda: not stop_thread.is_alive(), timeout=bound),
                    "prompt geniex stop still blocked "
                    f"after {time.monotonic() - started:.3f}s bound={bound} "
                    f"counts={self._counts()} left_set={phase['left'].is_set()} "
                    f"closed={clients[0].closed} inside={phase['inside']}",
                )
                elapsed = time.monotonic() - started
                self.assertTrue(phase["left"].is_set(), "prompt read did not set the done flag")
                self.assertTrue(clients[0].closed)
                self.assertLess(
                    elapsed,
                    1.0,
                    f"prompt geniex stop waited {elapsed:.4f}s; bound={bound}",
                )
                self.assertLess(elapsed, bound)
                holder_thread.join(4)
                self.assertFalse(holder_thread.is_alive(), holder)
                self.assertNotIn("err", holder, holder)
                self.assertEqual(holder.get("text"), "stub-text")
                self.assertEqual(self._counts(), (0, 0))
                self.assertFalse(phase["inside"])
                later = "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "after"}],
                        max_tokens=8,
                        stream=False,
                        wait=False,
                    )
                )
                self.assertEqual(later, "ok")
                self.assertEqual(self._counts(), (0, 0))
                self.assertEqual(phase["calls"], 2)
                self.assertEqual(io_calls, [])
                self._assert_server_untouched(box)
                return elapsed
        finally:
            release_read.set()
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, workers)

    def _assert_stuck_geniex_read_releases_at_the_bound(self, bound):
        """A GenieX read that never sets left must not hold Stop past the bound."""
        from agents.run_control import cancel_run, set_current_ids, start_run

        release_read = threading.Event()
        saw_close = threading.Event()
        clients = []
        phase = {"inside": False, "calls": 0}
        holder = {}
        io_calls = []
        host = self

        def refuse(*_args, **_kwargs):
            io_calls.append("io")
            raise AssertionError("geniex bound measurement performed io")

        class _Stuck:
            def __init__(self, *args, **kwargs):
                self.closed = False
                self.entered = threading.Event()
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
                clients.append(self)

            def close(self):
                self.closed = True

            def _create(self, **kwargs):
                phase["calls"] += 1
                call_no = phase["calls"]
                if call_no != 1:
                    phase["side_during_inside"] = phase["inside"]
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]
                    )
                phase["extra_body"] = kwargs.get("extra_body")
                phase["inside"] = True
                lease = host.lm._ACTIVE_LEASE.get()
                abort = getattr(lease, "abort", None) if lease is not None else None
                phase["abort_type"] = type(abort).__name__ if abort is not None else None
                phase["left"] = getattr(abort, "_left", None)
                phase["lease_run"] = getattr(lease, "run_id", None)
                phase["entry_counts"] = host._counts()
                self.entered.set()
                deadline = time.monotonic() + 12
                try:
                    while not release_read.is_set():
                        if time.monotonic() > deadline:
                            raise TimeoutError("stuck geniex read")
                        if self.closed:
                            phase["saw_close"] = True
                            phase["close_counts"] = host._counts()
                            saw_close.set()
                        release_read.wait(0.01)
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="stub-text"))]
                    )
                finally:
                    phase["inside"] = False

        box = self._open(slots=1, client_factory=_Stuck)
        workers = []
        try:
            self.lm._RUNTIME["backend"] = "geniex"
            self.lm._RUNTIME["remote_model"] = "phi-test"
            self.assertEqual(self.lm._planned_local_slots(), 1)

            def run_holder():
                def body():
                    rec = start_run(chat_id="geniex-stuck-bound")
                    holder["run_id"] = rec["run_id"]
                    try:
                        holder["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=32,
                                stream=False,
                            )
                        )
                    except Exception as exc:
                        holder["err"] = exc

                contextvars.Context().run(body)

            with (
                patch("agents.geniex_bin.server_process_alive", lambda: True),
                patch("agents.geniex_bin.wait_until_ready", lambda **_k: True),
                patch("agents.geniex_bin.start_server", refuse),
                patch("agents.geniex_bin.stop_server", refuse),
                patch("agents.geniex_bin.probe_health", refuse),
                patch("agents.geniex_bin.pull", refuse),
                patch.object(self.lm, "ensure_ready", refuse),
                patch("httpx.Client", refuse),
                patch("agents.npu_runtime.generate", refuse),
                patch("agents.npu_runtime._sessions", refuse),
            ):
                holder_thread = threading.Thread(target=run_holder, daemon=True)
                workers.append(holder_thread)
                holder_thread.start()
                self.assertTrue(
                    self._poll(lambda: bool(clients) and clients[0].entered.is_set()),
                    "stuck geniex read did not start",
                )
                self.assertEqual(phase.get("entry_counts"), (1, 0))
                self.assertEqual(phase.get("abort_type"), "_NpuHttpAbort")
                self.assertEqual(phase.get("extra_body"), {"enable_think": False})
                self.assertIsInstance(phase.get("left"), threading.Event)
                self.assertFalse(phase["left"].is_set())
                self.assertEqual(phase.get("lease_run"), holder.get("run_id"))
                self.assertEqual(self._counts(), (1, 0))
                self.assertFalse(clients[0].closed)

                def run_stop():
                    cancel_run(holder["run_id"], "user_stop")

                started = time.monotonic()
                stop_thread = threading.Thread(target=run_stop, daemon=True)
                workers.append(stop_thread)
                stop_thread.start()
                self.assertTrue(
                    self._poll(
                        lambda: (
                            saw_close.is_set()
                            and stop_thread.is_alive()
                            and phase["inside"]
                            and self._counts() == (1, 0)
                        ),
                        timeout=1.0,
                    ),
                    "stuck geniex stop did not stay inside the read after close: "
                    f"alive={stop_thread.is_alive()} inside={phase['inside']} "
                    f"counts={self._counts()} saw_close={saw_close.is_set()} "
                    f"closed={clients[0].closed}",
                )
                self.assertEqual(phase.get("close_counts"), (1, 0))
                self.assertLess(time.monotonic() - started, bound)

                def side_chat():
                    return "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )

                side_box, side_thread = self._spawn(side_chat)
                workers.append(side_thread)
                side_thread.join(0.5)
                self.assertFalse(side_thread.is_alive(), side_box)
                self.assertLess(
                    time.monotonic() - started,
                    bound,
                    "overlap check ran after the join bound",
                )
                self.assertTrue(
                    stop_thread.is_alive()
                    and phase["inside"]
                    and not phase["left"].is_set()
                    and self._counts() == (1, 0)
                    and phase["calls"] == 1
                    and isinstance(side_box.get("err"), self.lm.LocalGenerationBusy),
                    "stop freed the slot while the geniex read was inside and the bound "
                    f"had not elapsed: elapsed={time.monotonic() - started:.3f} "
                    f"bound={bound} inside={phase['inside']} "
                    f"left_set={phase['left'].is_set()} counts={self._counts()} "
                    f"stop_alive={stop_thread.is_alive()} calls={phase['calls']} "
                    f"side_err={side_box.get('err')!r} side_out={side_box.get('out')!r}",
                )
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 0)
                    self.assertFalse(box.state["overlapped"])

                limit = bound + 1.0
                remaining = limit - (time.monotonic() - started)
                self.assertGreater(remaining, 0.0, "no time left to observe the join bound")
                self.assertTrue(
                    self._poll(lambda: not stop_thread.is_alive(), timeout=remaining),
                    "stop still blocked "
                    f"{time.monotonic() - started:.3f}s after a stuck geniex read "
                    f"with no deadline; bound={bound} counts={self._counts()} "
                    f"inside={phase['inside']} left_set={phase['left'].is_set()} "
                    f"closed={clients[0].closed} abort={phase.get('abort_type')}",
                )
                elapsed = time.monotonic() - started
                self.assertGreaterEqual(elapsed, bound - 0.25)
                self.assertLess(elapsed, limit)
                self.assertTrue(holder_thread.is_alive(), "the stuck read left before the test released it")
                self.assertTrue(phase["inside"])
                self.assertFalse(phase["left"].is_set())
                self.assertTrue(clients[0].closed)
                self.assertEqual(self._counts(), (0, 0))
                later = "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "after"}],
                        max_tokens=8,
                        stream=False,
                        wait=False,
                    )
                )
                self.assertEqual(later, "ok")
                self.assertTrue(phase["inside"])
                self.assertFalse(phase["left"].is_set())
                self.assertEqual(phase.get("side_during_inside"), True)
                self.assertEqual(phase["calls"], 2)
                self.assertEqual(self._counts(), (0, 0))
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 0)
                    self.assertFalse(box.state["overlapped"])
                release_read.set()
                holder_thread.join(4)
                stop_thread.join(4)
                self.assertFalse(holder_thread.is_alive(), holder)
                self.assertFalse(stop_thread.is_alive())
                self.assertNotIn("err", holder, holder)
                self.assertEqual(holder.get("text"), "stub-text")
                self.assertEqual(self._counts(), (0, 0))
                self.assertTrue(phase["left"].is_set())
                self.assertEqual(io_calls, [])
                self._assert_server_untouched(box)
                return elapsed
        finally:
            release_read.set()
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, workers)

    def _record_inprocess_entry(self, phase) -> None:
        lease = self.lm._ACTIVE_LEASE.get()
        abort = getattr(lease, "abort", None) if lease is not None else None
        phase["abort_type"] = type(abort).__name__ if abort is not None else None
        phase["abort"] = abort
        phase["left"] = getattr(abort, "left", None)
        phase["lease_run"] = getattr(lease, "run_id", None)
        phase["entry_counts"] = self._counts()

    def _arm_inprocess_llama(self, llm) -> None:
        """Point the body at a stub. Does not import llama.cpp or load weights."""
        self.lm._RUNTIME["backend"] = "llama_cpp"
        self.lm._RUNTIME["llm"] = llm
        self.lm._RUNTIME["remote_model"] = ""

    def test_stop_bounds_a_stuck_inprocess_body_at_the_join_bound(self):
        """One slot. Stop must not free an in-process body that is still inside.

        The prompt half uses the stream loop's ``_generation_cancelled`` check and
        must leave without waiting out the join bound. The stuck half blocks
        inside the completion iterator until this test opens the gate. That
        iterator does not poll cancel, so Stop still ends on the join bound.
        """
        bound = float(self.lm._HTTP_ABORT_JOIN_SEC)
        self.assertEqual(bound, 2.0)
        prompt = self._assert_prompt_inprocess_body_releases_before_the_bound(bound)
        print(
            "prompt_inprocess_stop_elapsed_sec="
            f"{prompt['elapsed']:.4f} bound={bound} "
            f"done={prompt['done']} abort={prompt['abort']} "
            f"pulls={prompt['pulls']} live_checks={prompt['live_checks']}",
            flush=True,
        )
        stuck_elapsed = self._assert_stuck_inprocess_body_releases_at_the_bound(bound)
        print(
            f"stuck_inprocess_stop_elapsed_sec={stuck_elapsed:.4f} bound={bound}",
            flush=True,
        )

    def _assert_prompt_inprocess_body_releases_before_the_bound(self, bound):
        """The stream loop returns when it sees the stop. The slot is free then.

        The production loop does not set a done flag. This records the real
        ``_generation_cancelled`` check returning true, then the generator
        finishing while the test gate is still closed.
        """
        from agents.run_control import set_current_ids, start_run, cancel_run

        release_read = threading.Event()
        paused = threading.Event()
        phase = {
            "inside": False,
            "calls": 0,
            "pulls": 0,
            "live_checks": 0,
            "done": threading.Event(),
        }
        holder = {}
        call_lock = threading.Lock()
        real_cancelled = self.lm._generation_cancelled

        def watch_cancel():
            cancelled = real_cancelled()
            if cancelled:
                phase["done"].set()
            else:
                phase["live_checks"] += 1
            return cancelled

        def refuse(*_args, **_kwargs):
            raise AssertionError("in-process measurement loaded a model")

        class _Llama:
            def create_chat_completion(self, **kwargs):
                with call_lock:
                    phase["calls"] += 1
                    call_no = phase["calls"]
                if call_no != 1:
                    if kwargs.get("stream"):
                        return iter(
                            [{"choices": [{"delta": {"content": "ok"}}]}]
                        )
                    return {"choices": [{"message": {"content": "ok"}}]}
                if not kwargs.get("stream"):
                    raise AssertionError(
                        "prompt in-process measurement expected the stream loop"
                    )
                phase["inside"] = True
                host._record_inprocess_entry(phase)
                entered.set()
                deadline = time.monotonic() + 5

                def chunks():
                    phase["pulls"] = 1
                    yield {"choices": [{"delta": {"content": "stub-text"}}]}
                    while True:
                        phase["pulls"] += 1
                        paused.set()
                        if time.monotonic() > deadline:
                            raise TimeoutError("prompt in-process body")
                        if release_read.wait(0.01):
                            return
                        yield {"choices": [{"delta": {"content": ""}}]}

                return chunks()

        host = self
        entered = threading.Event()
        stub = _Llama()
        box = self._open(slots=1, patch_cancel=False)
        workers = []
        try:
            self._arm_inprocess_llama(stub)
            self.assertEqual(self.lm._planned_local_slots(), 1)

            def run_holder():
                def body():
                    rec = start_run(chat_id="inprocess-prompt-bound")
                    holder["run_id"] = rec["run_id"]
                    try:
                        holder["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=32,
                                stream=True,
                            )
                        )
                    except Exception as exc:
                        holder["err"] = exc

                contextvars.Context().run(body)

            with (
                patch.object(self.lm, "_generation_cancelled", watch_cancel),
                patch.object(self.lm, "ensure_ready", refuse),
            ):
                holder_thread = threading.Thread(target=run_holder, daemon=True)
                workers.append(holder_thread)
                holder_thread.start()
                self.assertTrue(
                    paused.wait(4),
                    "prompt in-process body did not reach the second pull",
                )
                self.assertTrue(entered.is_set())
                self.assertGreaterEqual(phase["pulls"], 2)
                self.assertGreaterEqual(phase["live_checks"], 1)
                self.assertFalse(phase["done"].is_set())
                self.assertEqual(phase.get("entry_counts"), (1, 0))
                self.assertEqual(phase.get("lease_run"), holder.get("run_id"))
                self.assertEqual(phase.get("abort_type"), "_InProcessAbort")
                self.assertIsInstance(phase.get("left"), threading.Event)
                self.assertFalse(phase["left"].is_set())
                self.assertEqual(self._counts(), (1, 0))
                self.assertTrue(phase["inside"])
                self.assertFalse(release_read.is_set())

                def run_stop():
                    cancel_run(holder["run_id"], "user_stop")

                started = time.monotonic()
                stop_thread = threading.Thread(target=run_stop, daemon=True)
                workers.append(stop_thread)
                stop_thread.start()
                self.assertTrue(
                    self._poll(
                        lambda: (not stop_thread.is_alive())
                        and (not holder_thread.is_alive()),
                        timeout=bound,
                    ),
                    "prompt in-process stop still blocked "
                    f"after {time.monotonic() - started:.3f}s bound={bound} "
                    f"counts={self._counts()} done={phase['done'].is_set()} "
                    f"gate_closed={not release_read.is_set()} "
                    f"stop_alive={stop_thread.is_alive()} "
                    f"holder_alive={holder_thread.is_alive()} "
                    f"abort={phase.get('abort_type')}",
                )
                elapsed = time.monotonic() - started
                self.assertLess(
                    elapsed,
                    1.0,
                    f"prompt in-process stop waited {elapsed:.4f}s; bound={bound}",
                )
                self.assertLess(elapsed, bound)
                self.assertTrue(
                    phase["done"].is_set(),
                    "stream loop did not see _generation_cancelled",
                )
                self.assertFalse(release_read.is_set())
                self.assertNotIn("err", holder, holder)
                self.assertEqual(holder.get("text"), "stub-text")
                self.assertEqual(self._counts(), (0, 0))
                later = "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "after"}],
                        max_tokens=8,
                        stream=False,
                        wait=False,
                    )
                )
                self.assertEqual(later, "ok")
                self.assertEqual(phase["calls"], 2)
                self.assertEqual(self._counts(), (0, 0))
                self._assert_server_untouched(box)
                return {
                    "elapsed": elapsed,
                    "done": True,
                    "abort": phase.get("abort_type"),
                    "pulls": phase["pulls"],
                    "live_checks": phase["live_checks"],
                }
        finally:
            release_read.set()
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, workers)

    def _assert_stuck_inprocess_body_releases_at_the_bound(self, bound):
        """A llama.cpp iterator that ignores cancel must not drop the only slot.

        The snapshot is ``_GENERATIONS_IN_USE`` while this gate is still
        closed and the completion iterator has not returned. Zero there
        is the boundary miss. A chunk that arrives after Stop is not yielded.
        """
        from agents.run_control import set_current_ids, start_run, cancel_run

        release_read = threading.Event()
        entered = threading.Event()
        phase = {"inside": False, "calls": 0}
        holder = {}
        call_lock = threading.Lock()
        host = self

        def refuse(*_args, **_kwargs):
            raise AssertionError("in-process measurement loaded a model")

        class _Llama:
            def create_chat_completion(self, **kwargs):
                with call_lock:
                    phase["calls"] += 1
                    call_no = phase["calls"]
                if call_no != 1:
                    phase["side_during_inside"] = phase["inside"]
                    if kwargs.get("stream"):
                        return iter(
                            [{"choices": [{"delta": {"content": "ok"}}]}]
                        )
                    return {"choices": [{"message": {"content": "ok"}}]}
                if not kwargs.get("stream"):
                    raise AssertionError(
                        "stuck in-process measurement expected the stream iterator"
                    )

                def blocked():
                    phase["inside"] = True
                    host._record_inprocess_entry(phase)
                    entered.set()
                    deadline = time.monotonic() + 12
                    try:
                        while not release_read.is_set():
                            if time.monotonic() > deadline:
                                raise TimeoutError("stuck in-process body")
                            release_read.wait(0.01)
                    finally:
                        phase["inside"] = False
                    yield {"choices": [{"delta": {"content": "stub-text"}}]}

                return blocked()

        stub = _Llama()
        box = self._open(slots=1, patch_cancel=False)
        workers = []
        try:
            self._arm_inprocess_llama(stub)
            self.assertEqual(self.lm._planned_local_slots(), 1)

            def run_holder():
                def body():
                    rec = start_run(chat_id="inprocess-stuck-bound")
                    holder["run_id"] = rec["run_id"]
                    try:
                        holder["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=32,
                                stream=False,
                            )
                        )
                    except Exception as exc:
                        holder["err"] = exc

                contextvars.Context().run(body)

            with patch.object(self.lm, "ensure_ready", refuse):
                holder_thread = threading.Thread(target=run_holder, daemon=True)
                workers.append(holder_thread)
                holder_thread.start()
                self.assertTrue(
                    entered.wait(4),
                    "stuck in-process body did not start",
                )
                self.assertEqual(phase.get("entry_counts"), (1, 0))
                self.assertEqual(phase.get("lease_run"), holder.get("run_id"))
                self.assertEqual(self._counts(), (1, 0))
                self.assertTrue(phase["inside"])
                self.assertFalse(release_read.is_set())
                self.assertEqual(phase["calls"], 1)

                def run_stop():
                    cancel_run(holder["run_id"], "user_stop")

                started = time.monotonic()
                stop_thread = threading.Thread(target=run_stop, daemon=True)
                workers.append(stop_thread)
                stop_thread.start()
                # Long enough for an immediate drop to finish. Short of the
                # join bound, so a wait that is still inside the body is visible.
                stop_thread.join(0.3)
                snap = tuple(self._counts())

                def side_chat():
                    return "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )

                side_box, side_thread = self._spawn(side_chat)
                workers.append(side_thread)
                side_thread.join(0.5)
                elapsed_so_far = time.monotonic() - started
                print(
                    f"inprocess_in_use_while_inside={snap[0]} "
                    f"waiters={snap[1]} inside={phase['inside']} "
                    f"gate_closed={not release_read.is_set()} "
                    f"stop_alive={stop_thread.is_alive()} "
                    f"abort={phase.get('abort_type')} "
                    f"snapshot_sec={elapsed_so_far:.4f} "
                    f"calls={phase['calls']} "
                    f"side_err={side_box.get('err')!r} "
                    f"side_out={side_box.get('out')!r}",
                    flush=True,
                )
                self.assertTrue(
                    stop_thread.is_alive()
                    and phase["inside"]
                    and not release_read.is_set()
                    and snap == (1, 0)
                    and self._counts() == (1, 0)
                    and phase["calls"] == 1
                    and elapsed_so_far < bound
                    and isinstance(
                        side_box.get("err"), self.lm.LocalGenerationBusy
                    ),
                    "in-use count already "
                    f"{snap[0]} while the in-process body is inside the gate "
                    f"elapsed={elapsed_so_far:.3f} bound={bound} "
                    f"inside={phase['inside']} "
                    f"gate_closed={not release_read.is_set()} "
                    f"stop_alive={stop_thread.is_alive()} "
                    f"abort={phase.get('abort_type')} "
                    f"counts={snap} now={self._counts()} calls={phase['calls']} "
                    f"side_err={side_box.get('err')!r} "
                    f"side_out={side_box.get('out')!r} "
                    f"side_during_inside={phase.get('side_during_inside')!r}",
                )
                self.assertEqual(phase.get("abort_type"), "_InProcessAbort")
                self.assertIsInstance(phase.get("left"), threading.Event)
                self.assertFalse(phase["left"].is_set())
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 0)
                    self.assertFalse(box.state["overlapped"])

                limit = bound + 1.0
                remaining = limit - (time.monotonic() - started)
                self.assertGreater(remaining, 0.0, "no time left to observe the join bound")
                self.assertTrue(
                    self._poll(lambda: not stop_thread.is_alive(), timeout=remaining),
                    "stop still blocked "
                    f"{time.monotonic() - started:.3f}s after a stuck in-process "
                    f"body; bound={bound} counts={self._counts()} "
                    f"inside={phase['inside']} "
                    f"gate_closed={not release_read.is_set()} "
                    f"abort={phase.get('abort_type')}",
                )
                elapsed = time.monotonic() - started
                self.assertGreaterEqual(elapsed, bound - 0.25)
                self.assertLess(elapsed, limit)
                self.assertTrue(
                    holder_thread.is_alive(),
                    "the stuck body left before the test released it",
                )
                self.assertTrue(phase["inside"])
                self.assertFalse(phase["left"].is_set())
                self.assertTrue(phase["abort"].fired)
                self.assertEqual(self._counts(), (0, 0))
                later = "".join(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "after"}],
                        max_tokens=8,
                        stream=False,
                        wait=False,
                    )
                )
                self.assertEqual(later, "ok")
                self.assertTrue(phase["inside"])
                self.assertFalse(phase["left"].is_set())
                self.assertEqual(phase.get("side_during_inside"), True)
                self.assertEqual(phase["calls"], 2)
                self.assertEqual(self._counts(), (0, 0))
                with box.state_lock:
                    self.assertEqual(box.state["calls"], 0)
                    self.assertFalse(box.state["overlapped"])
                release_read.set()
                holder_thread.join(4)
                stop_thread.join(4)
                self.assertFalse(holder_thread.is_alive(), holder)
                self.assertFalse(stop_thread.is_alive())
                self.assertNotIn("err", holder, holder)
                self.assertEqual(holder.get("text"), "")
                self.assertEqual(self._counts(), (0, 0))
                self.assertFalse(phase["inside"])
                self.assertTrue(phase["left"].is_set())
                self._assert_server_untouched(box)
                return elapsed
        finally:
            release_read.set()
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, workers)

    def test_nonstream_llama_cpp_leaves_on_cancel_before_the_join_bound(self):
        """One slot. A non-stream llama.cpp reply must see Stop between chunks.

        ``stream=False`` today calls ``create_chat_completion`` once and does
        not return until that call returns. The stub blocks on that shape
        until this test opens the gate. ``stream=True`` yields ``ab`` then
        ``cd`` and, once this run is cancelled, returns without waiting for
        that gate. A miss is Stop returning on the 2.0 second bound while
        the non-stream call is still inside and the slot is already free.
        The caller still sees one chunk, ``abcd``, not the two deltas.
        """
        from agents.run_control import (
            cancel_run,
            is_cancelled,
            set_current_ids,
            start_run,
        )

        bound = float(self.lm._HTTP_ABORT_JOIN_SEC)
        self.assertEqual(bound, 2.0)
        set_current_ids(run_id="")
        gate = threading.Event()
        between = threading.Event()
        entered_nonstream = threading.Event()
        phase = {
            "mode": "contract",
            "calls": 0,
            "inside_nonstream": False,
            "nonstream_entered": False,
            "between": False,
            "pulls": 0,
            "stream_left_on_cancel": False,
            "contract_stream": False,
            "contract_nonstream": False,
        }
        holder = {}
        call_lock = threading.Lock()
        host = self

        def refuse(*_args, **_kwargs):
            raise AssertionError("non-stream measurement loaded a model")

        class _Llama:
            def create_chat_completion(self, **kwargs):
                streaming = kwargs.get("stream") is True
                with call_lock:
                    phase["calls"] += 1
                    if phase["mode"] == "cancel" and "cancel_stream" not in phase:
                        phase["cancel_stream"] = streaming
                if phase["mode"] == "contract":
                    if streaming:
                        phase["contract_stream"] = True

                        def chunks():
                            yield {"choices": [{"delta": {"content": "ab"}}]}
                            yield {"choices": [{"delta": {"content": "cd"}}]}

                        return chunks()
                    phase["contract_nonstream"] = True
                    return {"choices": [{"message": {"content": "abcd"}}]}
                if not streaming:
                    phase["nonstream_entered"] = True
                    phase["inside_nonstream"] = True
                    host._record_inprocess_entry(phase)
                    entered_nonstream.set()
                    deadline = time.monotonic() + 12
                    try:
                        while not gate.is_set():
                            if time.monotonic() > deadline:
                                raise TimeoutError(
                                    "non-stream create_chat_completion"
                                )
                            gate.wait(0.01)
                        return {"choices": [{"message": {"content": "abcd"}}]}
                    finally:
                        phase["inside_nonstream"] = False
                phase["stream_entered"] = True
                host._record_inprocess_entry(phase)

                def chunks():
                    phase["pulls"] = 1
                    yield {"choices": [{"delta": {"content": "ab"}}]}
                    phase["between"] = True
                    between.set()
                    deadline = time.monotonic() + 8
                    while not host.lm._generation_cancelled():
                        if time.monotonic() > deadline:
                            raise TimeoutError(
                                "stream chunk did not see cancel"
                            )
                        time.sleep(0.01)
                    phase["stream_left_on_cancel"] = True

                return chunks()

        stub = _Llama()
        box = self._open(slots=1, patch_cancel=False)
        workers = []
        try:
            self._arm_inprocess_llama(stub)
            self.assertEqual(self.lm._planned_local_slots(), 1)
            with patch.object(self.lm, "ensure_ready", refuse):
                contract_chunks = list(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=32,
                        stream=False,
                    )
                )
            print(
                f"nonstream_contract_chunks={contract_chunks!r} "
                f"contract_stream={phase['contract_stream']} "
                f"contract_nonstream={phase['contract_nonstream']}",
                flush=True,
            )
            self.assertEqual(contract_chunks, ["abcd"])
            phase["mode"] = "cancel"
            with call_lock:
                phase["calls"] = 0

            def run_holder():
                def body():
                    rec = start_run(chat_id="nonstream-cancel-chunks")
                    holder["run_id"] = rec["run_id"]
                    try:
                        holder["text"] = "".join(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=32,
                                stream=False,
                            )
                        )
                    except Exception as exc:
                        holder["err"] = exc

                contextvars.Context().run(body)

            with patch.object(self.lm, "ensure_ready", refuse):
                holder_thread = threading.Thread(target=run_holder, daemon=True)
                workers.append(holder_thread)
                holder_thread.start()
                self.assertTrue(
                    self._poll(
                        lambda: between.is_set() or entered_nonstream.is_set(),
                        timeout=4,
                    ),
                    "non-stream measurement did not enter create_chat_completion",
                )
                self.assertEqual(phase.get("entry_counts"), (1, 0))
                self.assertEqual(phase.get("lease_run"), holder.get("run_id"))
                self.assertEqual(phase.get("abort_type"), "_InProcessAbort")
                self.assertEqual(self._counts(), (1, 0))
                self.assertFalse(gate.is_set())
                self.assertFalse(is_cancelled(holder["run_id"]))
                self.assertTrue(
                    phase["inside_nonstream"] or phase["between"],
                    f"neither the blocking call nor a stream chunk is in progress "
                    f"inside={phase['inside_nonstream']} between={phase['between']}",
                )

                def side_chat():
                    return "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )

                side_box, side_thread = self._spawn(side_chat)
                workers.append(side_thread)
                side_thread.join(0.5)
                self.assertFalse(side_thread.is_alive(), side_box)
                self.assertIsInstance(
                    side_box.get("err"), self.lm.LocalGenerationBusy
                )
                self.assertEqual(phase["calls"], 1)
                self.assertEqual(self._counts(), (1, 0))
                self.assertFalse(is_cancelled(holder["run_id"]))
                print(
                    "nonstream_before_cancel "
                    f"inside_nonstream={phase['inside_nonstream']} "
                    f"between={phase['between']} "
                    f"cancel_stream={phase.get('cancel_stream')!r} "
                    f"counts={self._counts()} calls={phase['calls']} "
                    f"side_err={side_box.get('err')!r} "
                    f"cancel_seen={is_cancelled(holder['run_id'])}",
                    flush=True,
                )

                def run_stop():
                    cancel_run(holder["run_id"], "user_stop")

                started = time.monotonic()
                stop_thread = threading.Thread(target=run_stop, daemon=True)
                workers.append(stop_thread)
                stop_thread.start()
                left_promptly = self._poll(
                    lambda: (
                        (not stop_thread.is_alive())
                        and (not holder_thread.is_alive())
                        and (not phase["inside_nonstream"])
                        and self._counts() == (0, 0)
                    ),
                    timeout=1.0,
                )
                blocked_at_prompt = stop_thread.is_alive()
                elapsed = time.monotonic() - started
                if not left_promptly:
                    remain = (bound + 1.0) - elapsed
                    if remain > 0:
                        self._poll(
                            lambda: not stop_thread.is_alive(),
                            timeout=remain,
                        )
                    elapsed = time.monotonic() - started
                left = phase.get("left")
                left_set = isinstance(left, threading.Event) and left.is_set()
                print(
                    f"nonstream_stop_elapsed_sec={elapsed:.4f} bound={bound} "
                    f"left_promptly={left_promptly} "
                    f"blocked_at_prompt={blocked_at_prompt} "
                    f"stop_alive={stop_thread.is_alive()} "
                    f"holder_alive={holder_thread.is_alive()} "
                    f"inside_nonstream={phase['inside_nonstream']} "
                    f"nonstream_entered={phase['nonstream_entered']} "
                    f"gate_closed={not gate.is_set()} "
                    f"left_set={left_set} "
                    f"counts={self._counts()} "
                    f"calls={phase['calls']} "
                    f"cancel_stream={phase.get('cancel_stream')!r} "
                    f"pulls={phase['pulls']}",
                    flush=True,
                )
                self.assertTrue(
                    left_promptly
                    and (not phase["inside_nonstream"])
                    and (not holder_thread.is_alive())
                    and (not stop_thread.is_alive())
                    and self._counts() == (0, 0)
                    and elapsed < 1.0,
                    "Stop returned on the 2.0 second bound while non-stream "
                    "create_chat_completion was still inside and the slot was free: "
                    f"elapsed={elapsed:.4f} bound={bound} "
                    f"left_promptly={left_promptly} "
                    f"blocked_at_prompt={blocked_at_prompt} "
                    f"stop_alive={stop_thread.is_alive()} "
                    f"holder_alive={holder_thread.is_alive()} "
                    f"inside_nonstream={phase['inside_nonstream']} "
                    f"nonstream_entered={phase['nonstream_entered']} "
                    f"gate_closed={not gate.is_set()} "
                    f"left_set={left_set} "
                    f"abort={phase.get('abort_type')} "
                    f"counts={self._counts()} calls={phase['calls']} "
                    f"cancel_stream={phase.get('cancel_stream')!r} "
                    f"between={phase['between']} pulls={phase['pulls']}",
                )
                self.assertFalse(phase["nonstream_entered"])
                self.assertTrue(phase["between"])
                self.assertTrue(phase["stream_left_on_cancel"])
                self.assertTrue(phase.get("cancel_stream"))
                self.assertEqual(phase["pulls"], 1)
                self.assertFalse(gate.is_set())
                self.assertNotIn("err", holder, holder)
                self.assertEqual(holder.get("text"), "")
                self.assertLess(elapsed, bound)
                self.assertTrue(left_set)
                self.assertEqual(self._counts(), (0, 0))
                self._assert_server_untouched(box)
        finally:
            gate.set()
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, workers)

    def test_transformers_generate_leaves_on_cancel_before_the_join_bound(self):
        """One slot. A transformers ``generate`` must see Stop.

        ``stream=False`` and ``stream=True`` both call ``model.generate``
        once. When the run is not cancelled, each yields the decoded string
        once. The stub decodes to ``abcd``. There is no second yield.

        On a cancel call, ``model.generate`` blocks on a gate when it is
        not given a stopping criterion that returns true once
        ``_generation_cancelled()`` is true. If it is given that criterion
        and the criterion is consulted, ``generate`` returns when the
        criterion returns true and does not wait on the gate. Each of
        ``stream=False`` and ``stream=True`` is ``generate_chat`` under a
        run id. After ``generate`` is inside, the run is cancelled. A miss
        is Stop returning on the 2.0 second bound while ``generate`` is
        still inside and the slot is already free.

        When ``generate`` returns because that criterion saw cancel,
        ``generate_chat`` yields no chunk. Both stream flags deliver
        nothing. When ``generate`` is not cancelled, both flags still yield
        one chunk, ``abcd``. Stop returns well under 2.0 seconds. The slot
        is free after the generator closes. A second chat is busy while
        ``generate`` is inside.
        """
        import sys
        import types
        from contextlib import contextmanager

        from agents.run_control import (
            cancel_run,
            is_cancelled,
            set_current_ids,
            start_run,
        )

        bound = float(self.lm._HTTP_ABORT_JOIN_SEC)
        self.assertEqual(bound, 2.0)
        set_current_ids(run_id="")
        gate = threading.Event()
        entered = threading.Event()
        phase = {
            "mode": "contract",
            "calls": 0,
            "inside": False,
            "blocks_on_gate": False,
            "criteria_passed": False,
            "consulted": False,
            "consults": 0,
            "stopped_on_criterion": False,
            "last_verdict": None,
            "contract_criteria": [],
            "generate_keys": [],
        }
        holder = {}
        call_lock = threading.Lock()
        host = self

        def refuse(*_args, **_kwargs):
            raise AssertionError("transformers measurement loaded a model")

        class _InputIds:
            shape = (1, 4)

        class _GenRow:
            def __getitem__(self, item):
                return item

        class _GenIds:
            def __getitem__(self, index):
                if index != 0:
                    raise IndexError(index)
                return _GenRow()

        class _Tok:
            eos_token_id = 2

            def apply_chat_template(self, messages, tokenize=False, add_generation_prompt=True):
                return "prompt"

            def __call__(self, prompt, return_tensors="pt"):
                return {"input_ids": _InputIds()}

            def decode(self, gen, skip_special_tokens=True):
                return "abcd"

        def _as_stop_flag(value):
            if isinstance(value, bool):
                return value
            if value is None:
                return None
            item = getattr(value, "item", None)
            if callable(item):
                try:
                    return bool(item())
                except Exception:
                    return None
            if isinstance(value, (list, tuple)):
                flags = [_as_stop_flag(item) for item in value]
                if any(flag is None for flag in flags):
                    return None
                return any(flags)
            try:
                return bool(value)
            except Exception:
                return None

        def _consult(criteria):
            """True or False when a criterion was called. None when it was not.

            A list's members are called as ``criteria(input_ids, scores)``.
            A single callable is called the same way. That is the shape a
            ``stopping_criteria`` list has to have for this stub to honor it.
            """
            if criteria is None:
                return None
            dummy_ids = object()
            dummy_scores = object()

            def call(fn):
                if not callable(fn):
                    return None
                try:
                    return fn(dummy_ids, dummy_scores)
                except TypeError:
                    return None

            if isinstance(criteria, (list, tuple)):
                if not criteria:
                    return None
                flags = []
                for item in criteria:
                    flag = _as_stop_flag(call(item))
                    if flag is None:
                        return None
                    flags.append(flag)
                return any(flags)
            return _as_stop_flag(call(criteria))

        class _Model:
            def generate(self, *args, **kwargs):
                with call_lock:
                    phase["calls"] += 1
                if phase["mode"] == "contract":
                    phase["contract_criteria"].append(
                        "stopping_criteria" in kwargs
                    )
                    return _GenIds()
                phase["generate_keys"] = sorted(kwargs)
                criteria = kwargs.get("stopping_criteria")
                phase["criteria_passed"] = "stopping_criteria" in kwargs
                phase["criteria"] = criteria
                phase["criteria_type"] = (
                    type(criteria).__name__ if criteria is not None else None
                )
                phase["inside"] = True
                host._record_inprocess_entry(phase)
                verdict = _consult(criteria) if phase["criteria_passed"] else None
                phase["last_verdict"] = verdict
                if verdict is None:
                    phase["blocks_on_gate"] = True
                    entered.set()
                    deadline = time.monotonic() + 12
                    try:
                        while not gate.is_set():
                            if time.monotonic() > deadline:
                                raise TimeoutError(
                                    "transformers generate ignored cancel"
                                )
                            gate.wait(0.01)
                        return _GenIds()
                    finally:
                        phase["inside"] = False
                phase["blocks_on_gate"] = False
                phase["consulted"] = True
                phase["consults"] = 1
                if verdict is True:
                    phase["stopped_on_criterion"] = True
                    entered.set()
                    phase["inside"] = False
                    return _GenIds()
                entered.set()
                deadline = time.monotonic() + 8
                try:
                    while True:
                        if time.monotonic() > deadline:
                            raise TimeoutError(
                                "stopping criterion did not stop generate"
                            )
                        verdict = _consult(criteria)
                        phase["consults"] += 1
                        phase["last_verdict"] = verdict
                        if verdict is True:
                            phase["stopped_on_criterion"] = True
                            return _GenIds()
                        time.sleep(0.01)
                finally:
                    phase["inside"] = False

        @contextmanager
        def _no_grad():
            yield None

        previous_torch = sys.modules.get("torch")
        fake_torch = types.ModuleType("torch")
        fake_torch.no_grad = _no_grad
        sys.modules["torch"] = fake_torch

        tok = _Tok()
        model = _Model()
        box = self._open(slots=1, patch_cancel=False)
        workers = []
        try:
            self.lm._RUNTIME["backend"] = "transformers"
            self.lm._RUNTIME["llm"] = {"tok": tok, "model": model}
            self.lm._RUNTIME["remote_model"] = ""
            self.assertEqual(self.lm._planned_local_slots(), 1)
            with patch.object(self.lm, "ensure_ready", refuse):
                contract_false = list(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=32,
                        stream=False,
                    )
                )
                contract_true = list(
                    self.lm.generate_chat(
                        [{"role": "user", "content": "hi"}],
                        max_tokens=32,
                        stream=True,
                    )
                )
            print(
                f"transformers_contract_stream_false={contract_false!r} "
                f"transformers_contract_stream_true={contract_true!r} "
                f"contract_criteria={phase['contract_criteria']!r} "
                f"calls={phase['calls']}",
                flush=True,
            )
            self.assertEqual(contract_false, ["abcd"])
            self.assertEqual(contract_true, ["abcd"])
            self.assertEqual(len(contract_false), 1)
            self.assertEqual(len(contract_true), 1)
            phase["mode"] = "cancel"
            with call_lock:
                phase["calls"] = 0

            def run_holder():
                def body():
                    rec = start_run(chat_id="transformers-generate-cancel")
                    holder["run_id"] = rec["run_id"]
                    try:
                        holder["chunks"] = list(
                            self.lm.generate_chat(
                                [{"role": "user", "content": "hi"}],
                                max_tokens=32,
                                stream=False,
                            )
                        )
                        holder["text"] = "".join(holder["chunks"])
                    except Exception as exc:
                        holder["err"] = exc

                contextvars.Context().run(body)

            with patch.object(self.lm, "ensure_ready", refuse):
                holder_thread = threading.Thread(target=run_holder, daemon=True)
                workers.append(holder_thread)
                holder_thread.start()
                self.assertTrue(
                    entered.wait(4),
                    "transformers generate did not start "
                    f"err={holder.get('err')!r} inside={phase['inside']} "
                    f"calls={phase['calls']}",
                )
                self.assertTrue(phase["inside"])
                self.assertEqual(phase.get("entry_counts"), (1, 0))
                self.assertEqual(phase.get("lease_run"), holder.get("run_id"))
                self.assertEqual(phase.get("abort_type"), "_InProcessAbort")
                self.assertEqual(self._counts(), (1, 0))
                self.assertFalse(gate.is_set())
                self.assertFalse(is_cancelled(holder["run_id"]))
                self.assertEqual(phase["calls"], 1)

                def side_chat():
                    return "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )

                side_box, side_thread = self._spawn(side_chat)
                workers.append(side_thread)
                side_thread.join(0.5)
                self.assertFalse(side_thread.is_alive(), side_box)
                self.assertIsInstance(
                    side_box.get("err"), self.lm.LocalGenerationBusy
                )
                self.assertEqual(phase["calls"], 1)
                self.assertEqual(self._counts(), (1, 0))
                self.assertTrue(phase["inside"])
                self.assertFalse(is_cancelled(holder["run_id"]))
                self.assertFalse(gate.is_set())
                print(
                    "transformers_before_cancel "
                    f"inside={phase['inside']} "
                    f"blocks_on_gate={phase['blocks_on_gate']} "
                    f"criteria_passed={phase['criteria_passed']} "
                    f"criteria_type={phase.get('criteria_type')!r} "
                    f"consulted={phase['consulted']} "
                    f"consults={phase['consults']} "
                    f"last_verdict={phase['last_verdict']!r} "
                    f"counts={self._counts()} calls={phase['calls']} "
                    f"side_err={type(side_box.get('err')).__name__} "
                    f"cancel_seen={is_cancelled(holder['run_id'])} "
                    f"keys={phase['generate_keys']!r}",
                    flush=True,
                )

                def run_stop():
                    cancel_run(holder["run_id"], "user_stop")

                started = time.monotonic()
                stop_thread = threading.Thread(target=run_stop, daemon=True)
                workers.append(stop_thread)
                stop_thread.start()
                left_promptly = self._poll(
                    lambda: (
                        (not stop_thread.is_alive())
                        and (not holder_thread.is_alive())
                        and (not phase["inside"])
                        and self._counts() == (0, 0)
                    ),
                    timeout=1.0,
                )
                blocked_at_prompt = stop_thread.is_alive()
                elapsed = time.monotonic() - started
                if not left_promptly:
                    remain = (bound + 1.0) - elapsed
                    if remain > 0:
                        self._poll(
                            lambda: not stop_thread.is_alive(),
                            timeout=remain,
                        )
                    elapsed = time.monotonic() - started
                left = phase.get("left")
                left_set = isinstance(left, threading.Event) and left.is_set()
                print(
                    f"transformers_stop_elapsed_sec={elapsed:.4f} bound={bound} "
                    f"left_promptly={left_promptly} "
                    f"blocked_at_prompt={blocked_at_prompt} "
                    f"stop_alive={stop_thread.is_alive()} "
                    f"holder_alive={holder_thread.is_alive()} "
                    f"inside_generate={phase['inside']} "
                    f"blocks_on_gate={phase['blocks_on_gate']} "
                    f"criteria_passed={phase['criteria_passed']} "
                    f"consulted={phase['consulted']} "
                    f"consults={phase['consults']} "
                    f"stopped_on_criterion={phase['stopped_on_criterion']} "
                    f"gate_closed={not gate.is_set()} "
                    f"left_set={left_set} "
                    f"counts={self._counts()} "
                    f"calls={phase['calls']} "
                    f"holder_chunks={holder.get('chunks')!r} "
                    f"holder_err={holder.get('err')!r}",
                    flush=True,
                )
                self.assertTrue(
                    left_promptly
                    and (not phase["inside"])
                    and (not holder_thread.is_alive())
                    and (not stop_thread.is_alive())
                    and self._counts() == (0, 0)
                    and elapsed < 1.0,
                    "Stop returned on the 2.0 second bound while generate "
                    "was still inside and the slot was free: "
                    f"elapsed={elapsed:.4f} bound={bound} "
                    f"left_promptly={left_promptly} "
                    f"blocked_at_prompt={blocked_at_prompt} "
                    f"stop_alive={stop_thread.is_alive()} "
                    f"holder_alive={holder_thread.is_alive()} "
                    f"inside_generate={phase['inside']} "
                    f"blocks_on_gate={phase['blocks_on_gate']} "
                    f"criteria_passed={phase['criteria_passed']} "
                    f"consulted={phase['consulted']} "
                    f"consults={phase['consults']} "
                    f"stopped_on_criterion={phase['stopped_on_criterion']} "
                    f"gate_closed={not gate.is_set()} "
                    f"left_set={left_set} "
                    f"abort={phase.get('abort_type')} "
                    f"counts={self._counts()} calls={phase['calls']}",
                )
                self.assertFalse(phase["blocks_on_gate"])
                self.assertTrue(phase["criteria_passed"])
                self.assertTrue(phase["consulted"])
                self.assertTrue(phase["stopped_on_criterion"])
                self.assertGreaterEqual(phase["consults"], 1)
                self.assertIsInstance(phase.get("criteria"), list)
                self.assertTrue(phase["criteria"])
                self.assertTrue(all(callable(item) for item in phase["criteria"]))
                self.assertFalse(gate.is_set())
                self.assertTrue(left_set)
                self.assertLess(elapsed, bound)
                self.assertNotIn("err", holder, holder)
                false_chunks = list(holder.get("chunks") or [])
                false_text = holder.get("text")

                entered.clear()
                phase["inside"] = False
                phase["blocks_on_gate"] = False
                phase["consulted"] = False
                phase["consults"] = 0
                phase["stopped_on_criterion"] = False
                phase["last_verdict"] = None
                phase["criteria_passed"] = False
                with call_lock:
                    phase["calls"] = 0
                holder_true = {}

                def run_holder_true():
                    def body():
                        rec = start_run(chat_id="transformers-generate-cancel-stream")
                        holder_true["run_id"] = rec["run_id"]
                        try:
                            holder_true["chunks"] = list(
                                self.lm.generate_chat(
                                    [{"role": "user", "content": "hi"}],
                                    max_tokens=32,
                                    stream=True,
                                )
                            )
                            holder_true["text"] = "".join(holder_true["chunks"])
                        except Exception as exc:
                            holder_true["err"] = exc

                    contextvars.Context().run(body)

                holder_true_thread = threading.Thread(
                    target=run_holder_true, daemon=True
                )
                workers.append(holder_true_thread)
                holder_true_thread.start()
                self.assertTrue(
                    entered.wait(4),
                    "transformers stream generate did not start "
                    f"err={holder_true.get('err')!r} inside={phase['inside']} "
                    f"calls={phase['calls']}",
                )
                self.assertTrue(phase["inside"])
                self.assertEqual(phase.get("entry_counts"), (1, 0))
                self.assertEqual(phase.get("lease_run"), holder_true.get("run_id"))
                self.assertEqual(phase.get("abort_type"), "_InProcessAbort")
                self.assertEqual(self._counts(), (1, 0))
                self.assertFalse(gate.is_set())
                self.assertFalse(is_cancelled(holder_true["run_id"]))
                self.assertEqual(phase["calls"], 1)

                def side_chat_true():
                    return "".join(
                        self.lm.generate_chat(
                            [{"role": "user", "content": "side"}],
                            max_tokens=8,
                            stream=False,
                            wait=False,
                        )
                    )

                side_box_true, side_thread_true = self._spawn(side_chat_true)
                workers.append(side_thread_true)
                side_thread_true.join(0.5)
                self.assertFalse(side_thread_true.is_alive(), side_box_true)
                self.assertIsInstance(
                    side_box_true.get("err"), self.lm.LocalGenerationBusy
                )
                self.assertEqual(phase["calls"], 1)
                self.assertEqual(self._counts(), (1, 0))
                self.assertTrue(phase["inside"])
                self.assertFalse(is_cancelled(holder_true["run_id"]))
                self.assertFalse(gate.is_set())

                def run_stop_true():
                    cancel_run(holder_true["run_id"], "user_stop")

                started_true = time.monotonic()
                stop_true = threading.Thread(target=run_stop_true, daemon=True)
                workers.append(stop_true)
                stop_true.start()
                left_promptly_true = self._poll(
                    lambda: (
                        (not stop_true.is_alive())
                        and (not holder_true_thread.is_alive())
                        and (not phase["inside"])
                        and self._counts() == (0, 0)
                    ),
                    timeout=1.0,
                )
                elapsed_true = time.monotonic() - started_true
                if not left_promptly_true:
                    remain_true = (bound + 1.0) - elapsed_true
                    if remain_true > 0:
                        self._poll(
                            lambda: not stop_true.is_alive(),
                            timeout=remain_true,
                        )
                    elapsed_true = time.monotonic() - started_true
                left_true = phase.get("left")
                left_set_true = (
                    isinstance(left_true, threading.Event) and left_true.is_set()
                )
                print(
                    f"transformers_stream_stop_elapsed_sec={elapsed_true:.4f} "
                    f"bound={bound} "
                    f"left_promptly={left_promptly_true} "
                    f"stop_alive={stop_true.is_alive()} "
                    f"holder_alive={holder_true_thread.is_alive()} "
                    f"inside_generate={phase['inside']} "
                    f"blocks_on_gate={phase['blocks_on_gate']} "
                    f"criteria_passed={phase['criteria_passed']} "
                    f"consulted={phase['consulted']} "
                    f"consults={phase['consults']} "
                    f"stopped_on_criterion={phase['stopped_on_criterion']} "
                    f"gate_closed={not gate.is_set()} "
                    f"left_set={left_set_true} "
                    f"counts={self._counts()} "
                    f"calls={phase['calls']} "
                    f"holder_chunks={holder_true.get('chunks')!r} "
                    f"holder_err={holder_true.get('err')!r} "
                    f"stream_false_chunks={false_chunks!r}",
                    flush=True,
                )
                self.assertTrue(
                    left_promptly_true
                    and (not phase["inside"])
                    and (not holder_true_thread.is_alive())
                    and (not stop_true.is_alive())
                    and self._counts() == (0, 0)
                    and elapsed_true < 1.0,
                    "Stop returned on the 2.0 second bound while stream "
                    "generate was still inside and the slot was free: "
                    f"elapsed={elapsed_true:.4f} bound={bound} "
                    f"left_promptly={left_promptly_true} "
                    f"stop_alive={stop_true.is_alive()} "
                    f"holder_alive={holder_true_thread.is_alive()} "
                    f"inside_generate={phase['inside']} "
                    f"stopped_on_criterion={phase['stopped_on_criterion']} "
                    f"left_set={left_set_true} "
                    f"counts={self._counts()} calls={phase['calls']}",
                )
                self.assertFalse(phase["blocks_on_gate"])
                self.assertTrue(phase["criteria_passed"])
                self.assertTrue(phase["consulted"])
                self.assertTrue(phase["stopped_on_criterion"])
                self.assertGreaterEqual(phase["consults"], 1)
                self.assertFalse(gate.is_set())
                self.assertTrue(left_set_true)
                self.assertLess(elapsed_true, bound)
                self.assertNotIn("err", holder_true, holder_true)
                self.assertEqual(self._counts(), (0, 0))
                self._assert_server_untouched(box)
                self.assertEqual(
                    (
                        false_chunks,
                        false_text,
                        holder_true.get("chunks"),
                        holder_true.get("text"),
                    ),
                    ([], "", [], ""),
                    "cancelled generate must yield no chunk for both stream flags",
                )
        finally:
            gate.set()
            box.release.set()
            set_current_ids(run_id="")
            self._close(box, workers)
            if previous_torch is None:
                sys.modules.pop("torch", None)
            else:
                sys.modules["torch"] = previous_torch


class SixGigabytePlanTests(unittest.TestCase):
    """16 GB RAM and a 6 GB GPU. The device dict is explicit. No live probe.

    ``inference_budget(allow_probe=False)`` reads the snapshot the test passes.
    ``plan_inference_budget`` is the same plan with that snapshot's fields.
    """

    def _plan(self, devices: list[dict], free_ram_gb: float) -> dict:
        snap = {
            "probe": "ready",
            "system_ram_gb": 16,
            "devices": [dict(row) for row in devices],
        }
        with (
            patch("agents.hardware.hardware_snapshot", return_value=snap) as snapshot,
            patch("agents.hardware.detect_hardware", side_effect=AssertionError("detect_hardware")),
            patch(
                "agents.hardware.schedule_hardware_probe",
                side_effect=AssertionError("schedule_hardware_probe"),
            ),
            patch("agents.hardware._run", side_effect=AssertionError("probe")),
            patch("agents.hardware.subprocess.run", side_effect=AssertionError("subprocess")),
            patch("agents.hardware._nvidia_gpus", side_effect=AssertionError("nvidia-smi")),
            patch(
                "agents.hardware._win_video_controllers",
                side_effect=AssertionError("video-controller"),
            ),
            patch("agents.hardware._available_ram_gb", return_value=free_ram_gb),
            patch("agents.hardware._vulkan_loader_present", return_value=False),
            patch("agents.geniex_bin.available", return_value=False),
            patch("agents.llama_cpp_bin.start_server", side_effect=AssertionError("start_server")),
            patch("agents.llama_cpp_bin.ensure_binary", side_effect=AssertionError("ensure_binary")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            budget = inference_budget(allow_probe=False)
        snapshot.assert_called_once_with(refresh=False)
        return budget

    def _occupancy(self, budget: dict) -> dict:
        import agents.hardware as hw

        device = budget["device"]
        reference = float(budget["reference_gb"])
        tokens = int(budget["context_tokens"])
        slots = int(budget["max_concurrent_local_slots"])
        ram_mb = int(budget["ram_mb"])
        headroom_mb = int(budget["headroom_mb"])
        vram_mb = budget["vram_mb"]
        mode = hw._kv_mode_for(device, vram_mb, ram_mb)
        safety = hw._safety_for(device)
        kib = hw._kv_kib(reference, mode)
        kv_mb = hw._kv_mib(tokens, slots, kib, safety)
        weights_mb = reference * 1024.0
        usable = hw._usable_vram_mb(vram_mb) if device in ("cuda", "rocm", "vulkan") else None
        self.assertTrue(
            hw._weights_fit(
                device=device,
                weights_mb=weights_mb,
                kv_mb=kv_mb,
                usable_mb=usable,
                ram_mb=ram_mb,
                headroom_mb=headroom_mb,
            )
        )
        return {
            "mode": mode,
            "safety": safety,
            "kib": kib,
            "weights_mb": weights_mb,
            "kv_mb": kv_mb,
            "usable_mb": usable,
            "reserve_mb": hw._vram_reserve_mb(vram_mb) if vram_mb else 0,
            "graph_mb": hw._GPU_GRAPH_MB,
        }

    def test_a_16gb_6gb_plan_fits_or_the_gpu_is_not_selected(self):
        import agents.hardware as hw

        free_high = 6
        free_low = 2
        self.assertEqual(int(round(free_high * 1024)), 6144)
        self.assertGreaterEqual(6144, 3072)
        self.assertEqual(int(round(free_low * 1024)), 2048)
        self.assertLess(2048, 3072)

        gpu = self._plan([_NVIDIA_6], free_high)
        pressed = self._plan([_NVIDIA_6], free_low)
        cpu = self._plan([], free_high)
        listed = {
            "kind": "gpu",
            "vendor": "nvidia",
            "name": "NVIDIA GeForce RTX 3060 Laptop GPU",
            "memory_gb": 6.0,
            "memory_shared": False,
            "source": "Win32_VideoController",
        }
        listed_only = self._plan([listed], free_high)

        gpu_direct = plan_inference_budget(
            ram_gb=16,
            devices=[dict(_NVIDIA_6)],
            runtimes={"cuda": True},
            free_ram_gb=free_high,
        )
        pressed_direct = plan_inference_budget(
            ram_gb=16,
            devices=[dict(_NVIDIA_6)],
            runtimes={"cuda": True},
            free_ram_gb=free_low,
        )
        cpu_direct = plan_inference_budget(
            ram_gb=16,
            devices=[],
            runtimes={},
            free_ram_gb=free_high,
        )
        listed_direct = plan_inference_budget(
            ram_gb=16,
            devices=[dict(listed)],
            runtimes={"cuda": False, "vulkan": False},
            free_ram_gb=free_high,
        )
        listed_vulkan = plan_inference_budget(
            ram_gb=16,
            devices=[dict(listed)],
            runtimes={"cuda": False, "vulkan": True},
            free_ram_gb=free_high,
        )
        self.assertEqual(gpu, gpu_direct)
        self.assertEqual(pressed, pressed_direct)
        self.assertEqual(cpu, cpu_direct)
        self.assertEqual(listed_only, listed_direct)
        self.assertEqual(listed_vulkan, listed_direct)

        gpu_notes = (
            "Profile constrained_discrete. Designed size: a 3B-4B Q4 model. "
            "Context cap: 8192. Sequences: 1. RAM headroom: 4096 MB. "
            "Discrete VRAM 6144 MB with 768 MB held for the driver and desktop. "
            "NVIDIA driver answered nvidia-smi. "
            "KV cache for this plan is q8_0 on K and V, with flash attention required for the V cache. "
            "The designed model fits on the accelerator with this context. "
            "A heavier GGUF keeps only the layers that fit beside the KV cache. "
            "Context is the largest window in the 2k-32k ladder that fits this design. "
            "The training context stays in the GGUF header."
        )
        pressed_notes = (
            "Profile constrained_discrete. Designed size: a 3B-4B Q4 model. "
            "Context cap: 4096. Sequences: 1. RAM headroom: 4096 MB. "
            "Discrete VRAM 6144 MB with 768 MB held for the driver and desktop. "
            "Free RAM is 2048 MB, under the 3072 MB pressure line, so the plan stays on a small model, "
            "one sequence, and at most 4096 tokens. "
            "NVIDIA driver answered nvidia-smi. "
            "KV cache for this plan is q8_0 on K and V, with flash attention required for the V cache. "
            "The designed model fits on the accelerator with this context. "
            "A heavier GGUF keeps only the layers that fit beside the KV cache. "
            "Context is the largest window in the 2k-32k ladder that fits this design. "
            "The training context stays in the GGUF header."
        )
        cpu_notes = (
            "Profile cpu_only. Designed size: a 3B-4B Q4 model. "
            "Context cap: 4096. Sequences: 1. RAM headroom: 4096 MB. "
            "CPU KV keeps K at q8_0 and V at f16. Weights stay mmap'd; mlock is off. "
            "Context is the largest window in the 2k-32k ladder that fits this design. "
            "The training context stays in the GGUF header."
        )
        listed_notes = (
            "Profile cpu_only. Designed size: a 3B-4B Q4 model. "
            "Context cap: 4096. Sequences: 1. RAM headroom: 4096 MB. "
            "An NVIDIA GPU is visible and CUDA is not selected because nvidia-smi did not verify the driver. "
            "CPU KV keeps K at q8_0 and V at f16. Weights stay mmap'd; mlock is off. "
            "Context is the largest window in the 2k-32k ladder that fits this design. "
            "The training context stays in the GGUF header."
        )
        expected = {
            "gpu": {
                "device": "cuda",
                "runtime": "llama.cpp-cuda",
                "max_concurrent_local_slots": 1,
                "context_tokens": 8192,
                "vram_mb": 6144,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "reference_gb": 2.5,
                "reliable": True,
                "notes": gpu_notes,
                "profile": "constrained_discrete",
                "kv_cache": "q8_0",
                "offload": "all",
            },
            "pressure": {
                "device": "cuda",
                "runtime": "llama.cpp-cuda",
                "max_concurrent_local_slots": 1,
                "context_tokens": 4096,
                "vram_mb": 6144,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "reference_gb": 2.5,
                "reliable": True,
                "notes": pressed_notes,
                "profile": "constrained_discrete",
                "kv_cache": "q8_0",
                "offload": "all",
            },
            "cpu": {
                "device": "cpu",
                "runtime": "llama.cpp-cpu",
                "max_concurrent_local_slots": 1,
                "context_tokens": 4096,
                "vram_mb": None,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "reference_gb": 2.5,
                "reliable": True,
                "notes": cpu_notes,
                "profile": "cpu_only",
                "kv_cache": "q8_0",
                "offload": "none",
            },
            "listed": {
                "device": "cpu",
                "runtime": "llama.cpp-cpu",
                "max_concurrent_local_slots": 1,
                "context_tokens": 4096,
                "vram_mb": None,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "reference_gb": 2.5,
                "reliable": True,
                "notes": listed_notes,
                "profile": "cpu_only",
                "kv_cache": "q8_0",
                "offload": "none",
            },
        }
        plans = {"gpu": gpu, "pressure": pressed, "cpu": cpu, "listed": listed_only}
        for name, budget in plans.items():
            with self.subTest(plan=name):
                self.assertEqual(budget, expected[name])
                for key in (
                    "device",
                    "runtime",
                    "max_concurrent_local_slots",
                    "context_tokens",
                    "vram_mb",
                    "ram_mb",
                    "headroom_mb",
                    "reference_gb",
                    "reliable",
                    "notes",
                ):
                    self.assertIn(key, budget)

        self.assertNotIn("3072", gpu["notes"])
        self.assertIn("3072", pressed["notes"])
        self.assertIn("2048", pressed["notes"])
        self.assertEqual(gpu["reference_gb"], pressed["reference_gb"])
        self.assertEqual(gpu["device"], "cuda")
        self.assertNotEqual(pressed["context_tokens"], gpu["context_tokens"])
        self.assertTrue(cpu["reliable"])
        self.assertLessEqual(cpu["reference_gb"] * 1024.0, cpu["ram_mb"])
        if gpu["device"] != "cpu":
            self.assertTrue(gpu["reliable"])
            self.assertLess(gpu["reference_gb"], gpu["vram_mb"] / 1024.0)

        gpu_fit = self._occupancy(gpu)
        pressed_fit = self._occupancy(pressed)
        cpu_fit = self._occupancy(cpu)
        self._occupancy(listed_only)
        self.assertEqual(gpu_fit["usable_mb"], 5376)
        self.assertEqual(gpu_fit["reserve_mb"], 768)
        self.assertEqual(gpu_fit["graph_mb"], 512)
        self.assertEqual(gpu_fit["mode"], "q8_0")
        self.assertEqual(gpu_fit["safety"], 1.55)
        self.assertEqual(gpu_fit["kib"], 51.0)
        self.assertEqual(gpu_fit["weights_mb"], 2560.0)
        self.assertEqual(f"{gpu_fit['kv_mb']:.1f}", "632.4")
        self.assertLessEqual(
            gpu_fit["weights_mb"] + gpu_fit["kv_mb"] + gpu_fit["graph_mb"],
            gpu_fit["usable_mb"],
        )
        self.assertEqual(f"{pressed_fit['kv_mb']:.1f}", "316.2")
        self.assertLessEqual(
            pressed_fit["weights_mb"] + pressed_fit["kv_mb"] + pressed_fit["graph_mb"],
            pressed_fit["usable_mb"],
        )
        self.assertEqual(cpu_fit["mode"], "q8_k")
        self.assertEqual(cpu_fit["safety"], 1.25)
        self.assertEqual(cpu_fit["kib"], 73.5)
        self.assertEqual(cpu_fit["weights_mb"], 2560.0)
        self.assertEqual(f"{cpu_fit['kv_mb']:.1f}", "367.5")
        self.assertEqual(
            cpu["headroom_mb"] + cpu_fit["weights_mb"] + cpu_fit["kv_mb"] + 768,
            7791.5,
        )
        self.assertLessEqual(
            cpu["headroom_mb"] + cpu_fit["weights_mb"] + cpu_fit["kv_mb"] + 768,
            cpu["ram_mb"],
        )
        self.assertEqual(cpu["reference_gb"], 2.5)
        self.assertEqual(gpu["reference_gb"], 2.5)
        self.assertIn("a 3B-4B Q4 model", cpu["notes"])

        usable = gpu_fit["usable_mb"]
        for reference, tokens in ((4.7, 2048), (4.9, 2048), (6.0, 2048), (6.0, 8192), (9.0, 2048)):
            weights = reference * 1024.0
            kv = hw._kv_mib(tokens, 1, hw._kv_kib(reference, "q8_0"), hw._safety_for("cuda"))
            self.assertFalse(
                hw._weights_fit(
                    device="cuda",
                    weights_mb=weights,
                    kv_mb=kv,
                    usable_mb=usable,
                    ram_mb=16384,
                    headroom_mb=4096,
                ),
                f"{reference} GB at {tokens} tokens",
            )
        self.assertGreater(6.0 * 1024.0, usable)

    def _snapshot_plan(self, devices: list[dict], free_ram_gb: float, *, vulkan: bool) -> dict:
        """``inference_budget(allow_probe=False)`` on an explicit snapshot.

        The loader flag is the argument, not this PC's ``vulkan-1.dll``.
        """
        snap = {
            "probe": "ready",
            "system_ram_gb": 16,
            "devices": [dict(row) for row in devices],
        }
        with (
            patch("agents.hardware.hardware_snapshot", return_value=snap) as snapshot,
            patch("agents.hardware.detect_hardware", side_effect=AssertionError("detect_hardware")),
            patch(
                "agents.hardware.schedule_hardware_probe",
                side_effect=AssertionError("schedule_hardware_probe"),
            ),
            patch("agents.hardware._run", side_effect=AssertionError("probe")),
            patch("agents.hardware.subprocess.run", side_effect=AssertionError("subprocess")),
            patch("agents.hardware._nvidia_gpus", side_effect=AssertionError("nvidia-smi")),
            patch("agents.hardware._amd_rocm_gpus", side_effect=AssertionError("rocm-smi")),
            patch(
                "agents.hardware._win_video_controllers",
                side_effect=AssertionError("video-controller"),
            ),
            patch("agents.hardware._available_ram_gb", return_value=free_ram_gb),
            patch("agents.hardware._vulkan_loader_present", return_value=vulkan),
            patch("agents.geniex_bin.available", return_value=False),
            patch("agents.llama_cpp_bin.start_server", side_effect=AssertionError("start_server")),
            patch("agents.llama_cpp_bin.ensure_binary", side_effect=AssertionError("ensure_binary")),
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
        ):
            budget = inference_budget(allow_probe=False)
        snapshot.assert_called_once_with(refresh=False)
        return budget

    def test_a_16gb_6gb_amd_plan_fits_or_the_gpu_is_not_selected(self):
        """6 GB AMD. ROCm is ``source`` ``rocm-smi``. Vulkan is the loader flag.

        The planner has no AMD source that means unverified. ``Win32_VideoController``
        stays on Vulkan when the loader flag is true.
        """
        import agents.hardware as hw

        free_high = 6
        free_low = 2
        self.assertEqual(int(round(free_high * 1024)), 6144)
        self.assertGreaterEqual(6144, 3072)
        self.assertEqual(int(round(free_low * 1024)), 2048)
        self.assertLess(2048, 3072)

        bare = {
            "kind": "gpu",
            "vendor": "amd",
            "name": "AMD Radeon RX 7800 XT",
            "memory_gb": 6.0,
            "memory_shared": False,
        }
        rocm_card = dict(bare, source="rocm-smi")
        listed = dict(bare, source="Win32_VideoController")
        rocm_flags = {"cuda": False, "rocm": True, "vulkan": False, "metal": False, "geniex": False}
        vulkan_flags = {"cuda": False, "rocm": False, "vulkan": True, "metal": False, "geniex": False}
        cpu_flags = {"cuda": False, "rocm": False, "vulkan": False, "metal": False, "geniex": False}

        def direct(devices: list[dict], runtimes: dict, free_ram_gb: float) -> dict:
            return plan_inference_budget(
                ram_gb=16,
                devices=[dict(row) for row in devices],
                runtimes=runtimes,
                free_ram_gb=free_ram_gb,
            )

        rocm_high = self._snapshot_plan([rocm_card], free_high, vulkan=False)
        rocm_low = self._snapshot_plan([rocm_card], free_low, vulkan=False)
        rocm_with_loader = self._snapshot_plan([rocm_card], free_high, vulkan=True)
        vulkan_high = self._snapshot_plan([bare], free_high, vulkan=True)
        vulkan_low = self._snapshot_plan([bare], free_low, vulkan=True)
        listed_cpu = self._snapshot_plan([listed], free_high, vulkan=False)
        listed_vulkan = self._snapshot_plan([listed], free_high, vulkan=True)
        bare_cpu = self._snapshot_plan([bare], free_high, vulkan=False)

        self.assertEqual(rocm_high, direct([rocm_card], rocm_flags, free_high))
        self.assertEqual(rocm_low, direct([rocm_card], rocm_flags, free_low))
        self.assertEqual(
            rocm_with_loader,
            direct([rocm_card], {"cuda": False, "rocm": True, "vulkan": True, "metal": False, "geniex": False}, free_high),
        )
        self.assertEqual(vulkan_high, direct([bare], vulkan_flags, free_high))
        self.assertEqual(vulkan_low, direct([bare], vulkan_flags, free_low))
        self.assertEqual(listed_cpu, direct([listed], cpu_flags, free_high))
        self.assertEqual(listed_vulkan, direct([listed], vulkan_flags, free_high))
        self.assertEqual(bare_cpu, direct([bare], cpu_flags, free_high))
        self.assertEqual(rocm_with_loader, rocm_high)
        self.assertEqual(listed_vulkan, vulkan_high)
        self.assertEqual(listed_cpu, bare_cpu)

        head = "Profile constrained_discrete. Designed size: a 3B-4B Q4 model. "
        ctx_8192 = "Context cap: 8192. Sequences: 1. RAM headroom: 4096 MB. "
        ctx_4096 = "Context cap: 4096. Sequences: 1. RAM headroom: 4096 MB. "
        vram = "Discrete VRAM 6144 MB with 768 MB held for the driver and desktop. "
        pressure = (
            "Free RAM is 2048 MB, under the 3072 MB pressure line, so the plan stays on a small model, "
            "one sequence, and at most 4096 tokens. "
        )
        rocm_why = "rocm-smi reported the AMD GPU. "
        kv_q8 = (
            "KV cache for this plan is q8_0 on K and V, with flash attention required for the V cache. "
        )
        vulkan_why = "Vulkan loader is present for the amd GPU. This is not a completed device init. "
        fits = (
            "The designed model fits on the accelerator with this context. "
            "A heavier GGUF keeps only the layers that fit beside the KV cache. "
        )
        ladder = (
            "Context is the largest window in the 2k-32k ladder that fits this design. "
            "The training context stays in the GGUF header."
        )
        cpu_head = "Profile cpu_only. Designed size: a 3B-4B Q4 model. "
        cpu_why = "An AMD GPU is visible without a verified ROCm or Vulkan runtime. "
        cpu_kv = "CPU KV keeps K at q8_0 and V at f16. Weights stay mmap'd; mlock is off. "
        expected = {
            "rocm_high": {
                "device": "rocm",
                "runtime": "llama.cpp-rocm",
                "max_concurrent_local_slots": 1,
                "context_tokens": 8192,
                "vram_mb": 6144,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "reference_gb": 2.5,
                "reliable": True,
                "notes": head + ctx_8192 + vram + rocm_why + kv_q8 + fits + ladder,
                "profile": "constrained_discrete",
                "kv_cache": "q8_0",
                "offload": "all",
            },
            "rocm_low": {
                "device": "rocm",
                "runtime": "llama.cpp-rocm",
                "max_concurrent_local_slots": 1,
                "context_tokens": 4096,
                "vram_mb": 6144,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "reference_gb": 2.5,
                "reliable": True,
                "notes": head + ctx_4096 + vram + pressure + rocm_why + kv_q8 + fits + ladder,
                "profile": "constrained_discrete",
                "kv_cache": "q8_0",
                "offload": "all",
            },
            "vulkan_high": {
                "device": "vulkan",
                "runtime": "llama.cpp-vulkan",
                "max_concurrent_local_slots": 1,
                "context_tokens": 8192,
                "vram_mb": 6144,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "reference_gb": 2.5,
                "reliable": True,
                "notes": head + ctx_8192 + vram + vulkan_why + fits + ladder,
                "profile": "constrained_discrete",
                "kv_cache": "f16",
                "offload": "all",
            },
            "vulkan_low": {
                "device": "vulkan",
                "runtime": "llama.cpp-vulkan",
                "max_concurrent_local_slots": 1,
                "context_tokens": 4096,
                "vram_mb": 6144,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "reference_gb": 2.5,
                "reliable": True,
                "notes": head + ctx_4096 + vram + pressure + vulkan_why + fits + ladder,
                "profile": "constrained_discrete",
                "kv_cache": "f16",
                "offload": "all",
            },
            "cpu": {
                "device": "cpu",
                "runtime": "llama.cpp-cpu",
                "max_concurrent_local_slots": 1,
                "context_tokens": 4096,
                "vram_mb": None,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "reference_gb": 2.5,
                "reliable": True,
                "notes": cpu_head + ctx_4096 + cpu_why + cpu_kv + ladder,
                "profile": "cpu_only",
                "kv_cache": "q8_0",
                "offload": "none",
            },
        }
        plans = {
            "rocm_high": rocm_high,
            "rocm_low": rocm_low,
            "vulkan_high": vulkan_high,
            "vulkan_low": vulkan_low,
            "cpu": listed_cpu,
        }
        for name, budget in plans.items():
            with self.subTest(plan=name):
                self.assertEqual(budget, expected[name])
                for key in (
                    "device",
                    "runtime",
                    "reference_gb",
                    "context_tokens",
                    "vram_mb",
                    "ram_mb",
                    "headroom_mb",
                    "reliable",
                    "offload",
                    "notes",
                ):
                    self.assertIn(key, budget)

        self.assertEqual(bare_cpu, expected["cpu"])
        self.assertNotIn("3072", rocm_high["notes"])
        self.assertNotIn("3072", vulkan_high["notes"])
        self.assertIn("3072", rocm_low["notes"])
        self.assertIn("2048", rocm_low["notes"])
        self.assertIn("3072", vulkan_low["notes"])
        self.assertIn("2048", vulkan_low["notes"])
        self.assertEqual(rocm_high["reference_gb"], rocm_low["reference_gb"])
        self.assertEqual(vulkan_high["reference_gb"], vulkan_low["reference_gb"])
        self.assertNotEqual(rocm_high["context_tokens"], rocm_low["context_tokens"])
        self.assertNotEqual(vulkan_high["context_tokens"], vulkan_low["context_tokens"])
        self.assertEqual(rocm_high["device"], "rocm")
        self.assertEqual(vulkan_high["device"], "vulkan")
        self.assertNotEqual(rocm_high["runtime"], vulkan_high["runtime"])
        self.assertEqual(listed_cpu["device"], "cpu")
        self.assertTrue(listed_cpu["reliable"])
        self.assertEqual(listed_cpu["reference_gb"], 2.5)
        self.assertEqual(rocm_high["reference_gb"], 2.5)
        self.assertEqual(listed_vulkan["device"], "vulkan")
        for budget in (rocm_high, rocm_low, vulkan_high, vulkan_low):
            self.assertTrue(budget["reliable"])
            self.assertLess(budget["reference_gb"], budget["vram_mb"] / 1024.0)
        self.assertLessEqual(listed_cpu["reference_gb"] * 1024.0, listed_cpu["ram_mb"])

        rocm_fit = self._occupancy(rocm_high)
        rocm_low_fit = self._occupancy(rocm_low)
        vulkan_fit = self._occupancy(vulkan_high)
        vulkan_low_fit = self._occupancy(vulkan_low)
        cpu_fit = self._occupancy(listed_cpu)
        self._occupancy(bare_cpu)
        self.assertEqual(rocm_fit["usable_mb"], 5376)
        self.assertEqual(vulkan_fit["usable_mb"], 5376)
        self.assertEqual(rocm_fit["reserve_mb"], 768)
        self.assertEqual(rocm_fit["graph_mb"], 512)
        self.assertEqual(rocm_fit["mode"], "q8_0")
        self.assertEqual(vulkan_fit["mode"], "f16")
        self.assertEqual(rocm_fit["safety"], 1.55)
        self.assertEqual(vulkan_fit["safety"], 1.55)
        self.assertEqual(rocm_fit["kib"], 51.0)
        self.assertEqual(vulkan_fit["kib"], 96.0)
        self.assertEqual(rocm_fit["weights_mb"], 2560.0)
        self.assertEqual(vulkan_fit["weights_mb"], 2560.0)
        self.assertEqual(f"{rocm_fit['kv_mb']:.1f}", "632.4")
        self.assertEqual(f"{rocm_low_fit['kv_mb']:.1f}", "316.2")
        self.assertEqual(f"{vulkan_fit['kv_mb']:.1f}", "1190.4")
        self.assertEqual(f"{vulkan_low_fit['kv_mb']:.1f}", "595.2")
        self.assertEqual(
            f"{rocm_fit['weights_mb'] + rocm_fit['kv_mb'] + rocm_fit['graph_mb']:.1f}",
            "3704.4",
        )
        self.assertEqual(
            f"{rocm_low_fit['weights_mb'] + rocm_low_fit['kv_mb'] + rocm_low_fit['graph_mb']:.1f}",
            "3388.2",
        )
        self.assertEqual(
            f"{vulkan_fit['weights_mb'] + vulkan_fit['kv_mb'] + vulkan_fit['graph_mb']:.1f}",
            "4262.4",
        )
        self.assertEqual(
            f"{vulkan_low_fit['weights_mb'] + vulkan_low_fit['kv_mb'] + vulkan_low_fit['graph_mb']:.1f}",
            "3667.2",
        )
        for fit in (rocm_fit, rocm_low_fit, vulkan_fit, vulkan_low_fit):
            self.assertLessEqual(
                fit["weights_mb"] + fit["kv_mb"] + fit["graph_mb"],
                fit["usable_mb"],
            )
        self.assertEqual(cpu_fit["mode"], "q8_k")
        self.assertEqual(cpu_fit["safety"], 1.25)
        self.assertEqual(cpu_fit["kib"], 73.5)
        self.assertEqual(cpu_fit["weights_mb"], 2560.0)
        self.assertEqual(f"{cpu_fit['kv_mb']:.1f}", "367.5")
        self.assertEqual(
            listed_cpu["headroom_mb"] + cpu_fit["weights_mb"] + cpu_fit["kv_mb"] + 768,
            7791.5,
        )
        self.assertLessEqual(
            listed_cpu["headroom_mb"] + cpu_fit["weights_mb"] + cpu_fit["kv_mb"] + 768,
            listed_cpu["ram_mb"],
        )
        self.assertEqual(listed_cpu["reference_gb"], 2.5)
        self.assertIn("a 3B-4B Q4 model", listed_cpu["notes"])

        usable = rocm_fit["usable_mb"]
        for device in ("rocm", "vulkan"):
            mode = hw._kv_mode_for(device, 6144, 16384)
            for reference, tokens in ((4.7, 2048), (4.9, 2048), (6.0, 2048), (6.0, 8192), (9.0, 2048)):
                weights = reference * 1024.0
                kv = hw._kv_mib(tokens, 1, hw._kv_kib(reference, mode), hw._safety_for(device))
                self.assertFalse(
                    hw._weights_fit(
                        device=device,
                        weights_mb=weights,
                        kv_mb=kv,
                        usable_mb=usable,
                        ram_mb=16384,
                        headroom_mb=4096,
                    ),
                    f"{device} {reference} GB at {tokens} tokens",
                )
        self.assertGreater(6.0 * 1024.0, usable)


class UnifiedMemoryPlanTests(unittest.TestCase):
    """16 GB Apple Silicon is one pool. The call does not probe this machine.

    ``plan_inference_budget`` has no ``allow_probe`` parameter. RAM, the GPU
    row, and the runtime flags are arguments. Probe entry points raise.
    """

    _FLAGS = {"cuda": False, "rocm": False, "vulkan": False, "metal": True, "geniex": False}

    def _device(self, memory_gb):
        return {
            "kind": "gpu",
            "vendor": "apple",
            "name": "Apple M3 Max",
            "memory_gb": memory_gb,
            "memory_shared": True,
            "source": "system_profiler" if memory_gb is not None else "sysctl",
        }

    def _plan(self, memory_gb, free_ram_gb):
        with (
            patch("agents.hardware.detect_hardware", side_effect=AssertionError("detect_hardware")),
            patch(
                "agents.hardware.schedule_hardware_probe",
                side_effect=AssertionError("schedule_hardware_probe"),
            ),
            patch("agents.hardware.hardware_snapshot", side_effect=AssertionError("snapshot")),
            patch("agents.hardware._run", side_effect=AssertionError("probe")),
            patch("agents.hardware.subprocess.run", side_effect=AssertionError("subprocess")),
            patch("agents.hardware._nvidia_gpus", side_effect=AssertionError("nvidia-smi")),
            patch("agents.hardware._macos_displays", side_effect=AssertionError("system_profiler")),
            patch("agents.hardware._available_ram_gb", side_effect=AssertionError("free-ram")),
        ):
            return plan_inference_budget(
                ram_gb=16,
                free_ram_gb=free_ram_gb,
                devices=[self._device(memory_gb)],
                runtimes=dict(self._FLAGS),
            )

    def _occupy(self, budget):
        import agents.hardware as hw

        device = budget["device"]
        reference = float(budget["reference_gb"])
        tokens = int(budget["context_tokens"])
        ram_mb = int(budget["ram_mb"])
        headroom = int(budget["headroom_mb"])
        vram_mb = budget["vram_mb"]
        weights = reference * 1024.0
        mode = hw._kv_mode_for(device, vram_mb, ram_mb)
        safety = hw._safety_for(device)
        kib = hw._kv_kib(reference, mode)
        kv = hw._kv_mib(tokens, int(budget["max_concurrent_local_slots"]), kib, safety)
        usable = min(int(ram_mb * 0.72), max(0, ram_mb - headroom))
        self.assertTrue(
            hw._weights_fit(
                device=device,
                weights_mb=weights,
                kv_mb=kv,
                usable_mb=usable,
                ram_mb=ram_mb,
                headroom_mb=headroom,
            )
        )
        gpu_need = weights + kv + hw._GPU_GRAPH_MB
        ram_need = headroom + 1024 + (weights * 0.20) + (kv * 0.15)
        self.assertLessEqual(usable, ram_mb)
        self.assertLessEqual(gpu_need, usable)
        self.assertLessEqual(ram_need, ram_mb)
        self.assertLessEqual(gpu_need + ram_need, ram_mb)
        claimed = ram_mb + (int(vram_mb) if vram_mb else 0)
        self.assertLessEqual(claimed, ram_mb)
        return {
            "weights": weights,
            "kv": kv,
            "usable": usable,
            "gpu_need": gpu_need,
            "ram_need": ram_need,
            "kib": kib,
            "mode": mode,
            "safety": safety,
        }

    def test_16gb_apple_metal_fits_in_one_pool(self):
        self.assertNotIn("allow_probe", inspect.signature(plan_inference_budget).parameters)
        self.assertEqual(int(round(6 * 1024)), 6144)
        self.assertGreaterEqual(6144, 3072)
        self.assertEqual(int(round(2 * 1024)), 2048)
        self.assertLess(2048, 3072)

        high = self._plan(16.0, 6)
        low = self._plan(16.0, 2)
        unset = self._plan(None, 6)
        for key in (
            "device",
            "runtime",
            "reference_gb",
            "context_tokens",
            "vram_mb",
            "ram_mb",
            "headroom_mb",
            "reliable",
            "offload",
        ):
            self.assertEqual(unset[key], high[key], key)

        self.assertEqual(high["device"], "metal")
        self.assertEqual(high["runtime"], "llama.cpp-metal")
        self.assertEqual(high["reference_gb"], 2.5)
        self.assertEqual(high["context_tokens"], 8192)
        self.assertIsNone(high["vram_mb"])
        self.assertEqual(high["ram_mb"], 16384)
        self.assertEqual(high["headroom_mb"], 4096)
        self.assertTrue(high["reliable"])
        self.assertEqual(high["offload"], "all")
        self.assertIn("11796", high["notes"])
        self.assertNotIn("3072", high["notes"])

        high_fit = self._occupy(high)
        self.assertEqual(high_fit["mode"], "q8_0")
        self.assertEqual(high_fit["safety"], 1.55)
        self.assertEqual(high_fit["kib"], 51.0)
        self.assertEqual(high_fit["weights"], 2560.0)
        self.assertEqual(high_fit["kv"], 632.4)
        self.assertEqual(high_fit["usable"], 11796)
        self.assertEqual(high_fit["gpu_need"], 3704.4)
        self.assertEqual(high_fit["ram_need"], 5726.86)
        self.assertEqual(high_fit["gpu_need"] + high_fit["ram_need"], 9431.26)

        self.assertEqual(low["device"], "metal")
        self.assertEqual(low["runtime"], "llama.cpp-metal")
        self.assertEqual(low["reference_gb"], 2.5)
        self.assertEqual(low["context_tokens"], 4096)
        self.assertIsNone(low["vram_mb"])
        self.assertEqual(low["ram_mb"], 16384)
        self.assertEqual(low["headroom_mb"], 4096)
        self.assertTrue(low["reliable"])
        self.assertEqual(low["offload"], "all")
        self.assertIn("2048", low["notes"])
        self.assertIn("3072", low["notes"])

        low_fit = self._occupy(low)
        self.assertEqual(low_fit["weights"], 2560.0)
        self.assertEqual(low_fit["kv"], 316.2)
        self.assertEqual(low_fit["usable"], 11796)
        self.assertEqual(low_fit["gpu_need"], 3388.2)
        self.assertEqual(low_fit["ram_need"], 5679.43)
        self.assertLessEqual(low_fit["gpu_need"] + low_fit["ram_need"], low["ram_mb"])
        self.assertEqual(round(low_fit["gpu_need"] + low_fit["ram_need"], 2), 9067.63)


class MeasuredLocalPlanTests(unittest.TestCase):
    """Section 247 CPU rows. The planner gets explicit RAM. No probe and no GGUF.

    ``devices`` is ``[]`` and ``runtimes`` is ``{}``. ``detect_hardware``,
    ``schedule_hardware_probe``, and ``subprocess.run`` raise if called.
    """

    def test_cpu_free_ram_rows_match_the_measured_plans(self):
        import asyncio
        import inspect

        from agents.hardware import PUBLIC_INFERENCE_BUDGET_KEYS
        from agents.local_models import _plan_reference_gb, _planned_local_slots, _suggest_entry, recommend
        from main import api_get_runtime

        cases = (
            {
                "ram_gb": 16,
                "free_ram_gb": 6,
                "free_mb": 6144,
                "reference_gb": 2.5,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "label": "a 3B-4B Q4 model",
                "pressure": False,
            },
            {
                "ram_gb": 16,
                "free_ram_gb": 3072 / 1024,
                "free_mb": 3072,
                "reference_gb": 2.5,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "label": "a 3B-4B Q4 model",
                "pressure": False,
            },
            {
                "ram_gb": 16,
                "free_ram_gb": 3071 / 1024,
                "free_mb": 3071,
                "reference_gb": 2.0,
                "ram_mb": 16384,
                "headroom_mb": 4096,
                "label": "a 3B-4B Q4 model",
                "pressure": True,
            },
            {
                "ram_gb": 4,
                "free_ram_gb": 6,
                "free_mb": 6144,
                "reference_gb": 0.8,
                "ram_mb": 4096,
                "headroom_mb": 1024,
                "label": "about a 1B Q4 model",
                "pressure": False,
            },
            {
                "ram_gb": 4,
                "free_ram_gb": 2,
                "free_mb": 2048,
                "reference_gb": 0.8,
                "ram_mb": 4096,
                "headroom_mb": 1024,
                "label": "about a 1B Q4 model",
                "pressure": True,
            },
        )
        plans = {}
        with (
            patch("agents.hardware.detect_hardware", side_effect=AssertionError("detect_hardware")) as detect,
            patch(
                "agents.hardware.schedule_hardware_probe",
                side_effect=AssertionError("schedule_hardware_probe"),
            ) as schedule,
            patch("agents.hardware.subprocess.run", side_effect=AssertionError("subprocess")) as spawned,
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            patch("agents.llama_cpp_bin.start_server", side_effect=AssertionError("start_server")),
            patch("agents.llama_cpp_bin.ensure_binary", side_effect=AssertionError("ensure_binary")),
        ):
            for case in cases:
                free_mb = max(0, int(round(float(case["free_ram_gb"]) * 1024)))
                self.assertEqual(free_mb, case["free_mb"])
                self.assertEqual(free_mb < 3072, case["pressure"])
                budget = plan_inference_budget(
                    ram_gb=case["ram_gb"],
                    devices=[],
                    runtimes={},
                    free_ram_gb=case["free_ram_gb"],
                )
                plans[(case["ram_gb"], case["free_mb"])] = budget
                with self.subTest(ram_gb=case["ram_gb"], free_mb=case["free_mb"]):
                    self.assertEqual(budget["device"], "cpu")
                    self.assertEqual(budget["runtime"], "llama.cpp-cpu")
                    self.assertEqual(budget["reference_gb"], case["reference_gb"])
                    self.assertEqual(budget["context_tokens"], 4096)
                    self.assertEqual(budget["max_concurrent_local_slots"], 1)
                    self.assertEqual(budget["ram_mb"], case["ram_mb"])
                    self.assertEqual(budget["headroom_mb"], case["headroom_mb"])
                    self.assertTrue(budget["reliable"])
                    self.assertEqual(budget["profile"], "cpu_only")
                    self.assertIsNone(budget["vram_mb"])
                    self.assertIn(case["label"], budget["notes"])
                    if case["pressure"]:
                        self.assertIn(
                            f"Free RAM is {case['free_mb']} MB, under the 3072 MB pressure line",
                            budget["notes"],
                        )
                    else:
                        self.assertNotIn("3072", budget["notes"])

            hw = _hw(8.5, 16, [])
            expected_names = (
                (plans[(16, 6144)], "phi35-mini-q4"),
                (plans[(16, 3071)], "qwen25-3b-q4"),
                (plans[(4, 6144)], "llama32-1b-q4"),
            )
            for plan, model_id in expected_names:
                payload = recommend(hw, budget=plan)
                suggested = _row(payload, payload["suggested_model_id"])
                ceiling = _plan_reference_gb(plan)
                with self.subTest(model_id=model_id, reference_gb=plan["reference_gb"]):
                    self.assertEqual(ceiling, plan["reference_gb"])
                    self.assertEqual(payload["suggested_model_id"], model_id)
                    self.assertEqual(suggested["size_gb"], ceiling)
                    self.assertEqual(payload["suggested_context_tokens"], plan["context_tokens"])
            for fn in (recommend, _suggest_entry, _plan_reference_gb):
                self.assertNotIn("2.5", inspect.getsource(fn), fn.__name__)

            wide = plans[(16, 6144)]
            self.assertNotIn("reference_gb", PUBLIC_INFERENCE_BUDGET_KEYS)
            with (
                patch(
                    "agents.hardware.hardware_snapshot",
                    return_value={"probe": "ready", "system_ram_gb": 16, "devices": []},
                ),
                patch("agents.hardware.inference_budget", return_value=wide),
            ):
                shown = asyncio.run(api_get_runtime())["inference_budget"]
            self.assertNotIn("reference_gb", shown)
            self.assertEqual(shown["device"], "cpu")
            self.assertEqual(shown["context_tokens"], wide["context_tokens"])
            self.assertEqual(shown["max_concurrent_local_slots"], wide["max_concurrent_local_slots"])
            self.assertIn("a 3B-4B Q4 model", shown["notes"])
            for value in shown.values():
                self.assertNotEqual(value, wide["reference_gb"])

            slot_rows = (
                {},
                {"max_concurrent_local_slots": None},
                {"max_concurrent_local_slots": True},
                {"max_concurrent_local_slots": "nope"},
                {"max_concurrent_local_slots": 0},
                {"max_concurrent_local_slots": -2},
            )
            for raw in slot_rows:
                seen = []

                def budget(*, allow_probe=True, value=raw):
                    seen.append(allow_probe)
                    if allow_probe:
                        raise AssertionError("probe")
                    return dict(value)

                with patch("agents.hardware.inference_budget", budget):
                    slots = _planned_local_slots()
                with self.subTest(raw=raw):
                    self.assertEqual(seen, [False])
                    self.assertEqual(slots, 1)

            self.assertEqual(detect.call_count, 0)
            self.assertEqual(schedule.call_count, 0)
            self.assertEqual(spawned.call_count, 0)


class MeasuredGpuPlanTests(unittest.TestCase):
    """Section 249. Shared non-Apple GPUs stay off Metal.

    NVIDIA CUDA, unverified NVIDIA with Vulkan, and Apple Metal already
    have tests. These calls pass fake device dicts at ``ram_gb`` 31.57
    and ``free_ram_gb`` 12. Probe entry points raise.
    """

    def test_adreno_and_other_shared_gpus_stay_off_metal(self):
        adreno = {
            "kind": "gpu",
            "vendor": "qualcomm",
            "name": "Qualcomm(R) Adreno(TM) X1-85 GPU",
            "memory_gb": None,
            "memory_shared": True,
        }
        intel = {
            "kind": "gpu",
            "vendor": "intel",
            "name": "Intel UHD Graphics",
            "memory_gb": None,
            "memory_shared": True,
            "memory_gb_estimate": 4.0,
        }
        amd_shared = {
            "kind": "gpu",
            "vendor": "amd",
            "name": "AMD Radeon RX 7800 XT",
            "memory_gb": 16.0,
            "memory_shared": True,
        }
        metal_on = {"cuda": False, "rocm": False, "vulkan": False, "metal": True, "geniex": False}
        metal_off = dict(metal_on, metal=False)
        self.assertTrue(metal_on["metal"])
        self.assertFalse(metal_off["metal"])
        adreno_note = (
            "Adreno graphics share system RAM. The OpenCL llama.cpp build is not selected; "
            "it fails to reserve multi-GB GGUF buffers."
        )
        shared_note = "Integrated graphics share system RAM and stay unused."
        rows = (
            ("adreno", adreno, adreno_note),
            ("intel", intel, shared_note),
            ("amd_shared", amd_shared, shared_note),
        )
        with (
            patch("agents.hardware.detect_hardware", side_effect=AssertionError("detect_hardware")) as detect,
            patch(
                "agents.hardware.schedule_hardware_probe",
                side_effect=AssertionError("schedule_hardware_probe"),
            ) as schedule,
            patch("agents.hardware.hardware_snapshot", side_effect=AssertionError("snapshot")) as snapshot,
            patch("agents.hardware._run", side_effect=AssertionError("probe")) as probe,
            patch("agents.hardware.subprocess.run", side_effect=AssertionError("subprocess")) as spawned,
            patch("agents.hardware._nvidia_gpus", side_effect=AssertionError("nvidia-smi")) as nvidia,
            patch("agents.hardware._macos_displays", side_effect=AssertionError("system_profiler")) as apple_probe,
            patch("agents.hardware._available_ram_gb", side_effect=AssertionError("free-ram")) as free_ram,
            patch("agents.hardware._vulkan_loader_present", side_effect=AssertionError("vulkan")) as vulkan,
            patch("agents.local_models.load_model", side_effect=AssertionError("load_model")),
            patch("agents.llama_cpp_bin.start_server", side_effect=AssertionError("start_server")),
            patch("agents.llama_cpp_bin.ensure_binary", side_effect=AssertionError("ensure_binary")),
        ):
            for name, device, note in rows:
                self.assertTrue(device["memory_shared"])
                self.assertNotEqual(device["vendor"], "apple")
                on = plan_inference_budget(
                    ram_gb=31.57,
                    free_ram_gb=12,
                    devices=[dict(device)],
                    runtimes=dict(metal_on),
                )
                off = plan_inference_budget(
                    ram_gb=31.57,
                    free_ram_gb=12,
                    devices=[dict(device)],
                    runtimes=dict(metal_off),
                )
                with self.subTest(device=name):
                    self.assertEqual(on, off)
                    self.assertEqual(on["device"], "cpu")
                    self.assertEqual(on["runtime"], "llama.cpp-cpu")
                    self.assertNotEqual(on["device"], "metal")
                    self.assertNotEqual(on["runtime"], "llama.cpp-metal")
                    self.assertIsNone(on["vram_mb"])
                    self.assertEqual(on["offload"], "none")
                    self.assertEqual(on["reference_gb"], 4.9)
                    self.assertEqual(on["context_tokens"], 8192)
                    self.assertEqual(on["max_concurrent_local_slots"], 1)
                    self.assertEqual(on["ram_mb"], 32328)
                    self.assertEqual(on["headroom_mb"], 8082)
                    self.assertTrue(on["reliable"])
                    self.assertEqual(on["profile"], "cpu_only")
                    self.assertIn(note, on["notes"])
                    self.assertNotIn("Metal", on["notes"])
                    self.assertNotIn("unified", on["notes"].lower())
            self.assertEqual(detect.call_count, 0)
            self.assertEqual(schedule.call_count, 0)
            self.assertEqual(snapshot.call_count, 0)
            self.assertEqual(probe.call_count, 0)
            self.assertEqual(spawned.call_count, 0)
            self.assertEqual(nvidia.call_count, 0)
            self.assertEqual(apple_probe.call_count, 0)
            self.assertEqual(free_ram.call_count, 0)
            self.assertEqual(vulkan.call_count, 0)


if __name__ == "__main__":
    unittest.main()
