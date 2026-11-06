"""Accelerator ranking and fallback with mocked device inventories per vendor."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents import accelerators as acc  # noqa: E402


def gpu(vendor, name, mem=None, shared=False):
    return {"kind": "gpu", "vendor": vendor, "name": name, "memory_gb": mem, "memory_shared": shared}


def npu(vendor, name):
    return {"kind": "npu", "vendor": vendor, "name": name, "memory_gb": None, "memory_shared": True}


def tpu(name="Coral USB Accelerator (Edge TPU)"):
    return {"kind": "tpu", "vendor": "google", "name": name, "memory_gb": None, "memory_shared": True}


NONE = {"none": True}


def rt(**kw):
    out = dict(NONE)
    out.update(kw)
    return out


def plan(devices, runtimes, plat, **kw):
    kw.setdefault("state", {})
    kw.setdefault("override", "auto")
    return acc.plan({"devices": devices}, runtimes=runtimes, plat=plat, **kw)


class RankingTests(unittest.TestCase):
    def test_nvidia_desktop_prefers_cuda_then_vulkan_then_cpu(self):
        p = plan([gpu("nvidia", "NVIDIA GeForce RTX 4090", 24)], rt(nvidia=True, vulkan=True), "win32-x64")
        self.assertEqual(p["order"], ["cuda", "vulkan", "cpu"])
        cuda = next(c for c in p["candidates"] if c["id"] == "cuda")
        self.assertEqual(cuda["ngl"], 99)
        self.assertIn("win-cuda-12.4-x64", cuda["assets"])
        self.assertEqual(cuda["artifact"], "gguf")

    def test_nvidia_linux_uses_ubuntu_cuda(self):
        p = plan([gpu("nvidia", "NVIDIA A100", 80)], rt(nvidia=True), "linux-x64")
        self.assertEqual(p["chosen"], "cuda")
        self.assertEqual(p["candidates"][0]["assets"], ["ubuntu-cuda"])

    def test_amd_ryzen_ai_npu_first_when_lemonade_installed(self):
        devices = [npu("amd", "AMD Ryzen AI NPU (XDNA 2)"), gpu("amd", "AMD Radeon 890M", None, True)]
        p = plan(devices, rt(lemonade=True, rocm=True, vulkan=True), "win32-x64", artifacts={"gguf": True, "onnx-hybrid": "amd/x"})
        self.assertEqual(p["order"][0], "amd-npu-ryzenai")
        self.assertEqual(p["order"][1:], ["rocm", "vulkan", "cpu"])
        first = p["candidates"][0]
        self.assertEqual(first["artifact"], "onnx-hybrid")
        self.assertEqual(first["artifact_ref"], "amd/x")
        self.assertFalse(first["verified"])

    def test_amd_npu_without_runtime_or_onnx_build_falls_to_gpu(self):
        devices = [npu("amd", "AMD Ryzen AI NPU"), gpu("amd", "AMD Radeon RX 7900 XTX", 24)]
        p = plan(devices, rt(vulkan=True), "win32-x64")
        self.assertEqual(p["chosen"], "vulkan")
        row = next(c for c in p["candidates"] if c["id"] == "amd-npu-ryzenai")
        self.assertFalse(row["runnable"])
        self.assertIn("Lemonade", row["reason"])
        self.assertIn("onnx-hybrid", row["reason"])

    def test_intel_core_ultra_npu_then_gpu(self):
        devices = [npu("intel", "Intel(R) AI Boost"), gpu("intel", "Intel(R) Arc(TM) Graphics", None, True)]
        p = plan(devices, rt(ovms=True, vulkan=True), "win32-x64", artifacts={"gguf": True, "openvino-ir": "OpenVINO/m-int4-cw-ov"})
        self.assertEqual(p["order"], ["intel-npu-openvino", "intel-gpu-openvino", "sycl", "vulkan", "cpu"])
        self.assertEqual(p["candidates"][0]["target_device"], "NPU")

    def test_intel_without_openvino_uses_sycl(self):
        devices = [npu("intel", "Intel(R) AI Boost"), gpu("intel", "Intel(R) Arc(TM) A770", 16)]
        p = plan(devices, rt(vulkan=True), "win32-x64")
        self.assertEqual(p["chosen"], "sycl")

    def test_qualcomm_snapdragon_npu_then_adreno_then_cpu(self):
        devices = [gpu("qualcomm", "Qualcomm(R) Adreno(TM) X1-85 GPU", None, True), npu("qualcomm", "Snapdragon(R) X Elite - X1E78100 - Qualcomm(R) Hexagon(TM) NPU")]
        p = plan(devices, rt(geniex=True, vulkan=True), "win32-arm64", model_gb=4.6)
        self.assertEqual(p["order"], ["qnn-npu", "geniex-gpu", "cpu"])
        self.assertEqual(p["candidates"][0]["compute"], "npu")
        adreno = next(c for c in p["candidates"] if c["id"] == "opencl-adreno")
        self.assertFalse(adreno["runnable"])
        self.assertIn("1.8 GB", adreno["reason"])
        self.assertIn("qnn-hybrid", [o["id"] for o in p["options"]])

    def test_qualcomm_small_model_may_use_adreno_opencl(self):
        devices = [gpu("qualcomm", "Adreno X1-85", None, True), npu("qualcomm", "Hexagon NPU")]
        p = plan(devices, rt(geniex=True), "win32-arm64", model_gb=0.8)
        self.assertEqual(p["order"], ["qnn-npu", "geniex-gpu", "opencl-adreno", "cpu"])

    def test_qairt_bundle_runs_only_on_hexagon(self):
        devices = [npu("qualcomm", "Hexagon NPU")]
        p = plan(devices, rt(geniex=True), "win32-arm64", artifacts={"qairt": "ai-hub-models/Qwen3-4B-Instruct-2507"})
        self.assertEqual(p["order"], ["qnn-npu"])
        self.assertEqual(p["candidates"][0]["artifact"], "qairt")

    def test_hexagon_on_x64_is_not_runnable(self):
        p = plan([npu("qualcomm", "Hexagon NPU")], rt(geniex=False), "win32-x64")
        self.assertEqual(p["order"], ["cpu"])

    def test_coral_edge_tpu_is_ranked_but_skipped(self):
        p = plan([tpu()], rt(edgetpu=True), "linux-x64")
        tpu_row = p["candidates"][0]
        self.assertEqual(tpu_row["id"], "edge-tpu")
        self.assertEqual(tpu_row["kind"], "tpu")
        self.assertFalse(tpu_row["runnable"])
        self.assertIn("8 MB", tpu_row["reason"])
        self.assertEqual(p["chosen"], "cpu")

    def test_apple_silicon_uses_metal_not_ane(self):
        devices = [gpu("apple", "Apple M3 Max", None, True), npu("apple", "Apple Neural Engine")]
        p = plan(devices, rt(), "darwin-arm64")
        self.assertEqual(p["order"], ["metal", "cpu"])
        ane = next(c for c in p["candidates"] if c["id"] == "apple-ane")
        self.assertFalse(ane["runnable"])

    def test_tier_order_npu_tpu_gpu_cpu(self):
        devices = [gpu("nvidia", "RTX 4080", 16), tpu(), npu("intel", "Intel(R) AI Boost")]
        p = plan(devices, rt(nvidia=True, ovms=True, edgetpu=True), "linux-x64", artifacts={"gguf": True, "openvino-ir": "x"})
        kinds = [c["kind"] for c in p["candidates"]]
        self.assertEqual(kinds, sorted(kinds, key=acc.TIERS.index))
        self.assertEqual(p["chosen"], "intel-npu-openvino")

    def test_discrete_gpu_beats_integrated_in_same_tier(self):
        devices = [gpu("intel", "Intel UHD Graphics", None, True), gpu("nvidia", "RTX 3060", 12)]
        p = plan(devices, rt(nvidia=True, vulkan=True), "win32-x64")
        self.assertEqual(p["order"][0], "cuda")

    def test_cpu_only_machine(self):
        p = plan([], rt(), "linux-arm64")
        self.assertEqual(p["order"], ["cpu"])
        self.assertEqual(p["candidates"][0]["assets"], ["ubuntu-cpu-arm64", "bin-ubuntu"])


class OverrideAndFallbackTests(unittest.TestCase):
    devices = [gpu("qualcomm", "Adreno X1-85", None, True), npu("qualcomm", "Hexagon NPU")]

    def test_manual_override_goes_first(self):
        p = plan(self.devices, rt(geniex=True), "win32-arm64", override="cpu", model_gb=4.6)
        self.assertEqual(p["order"][0], "cpu")
        self.assertEqual(p["chosen"], "cpu")

    def test_manual_only_backend(self):
        p = plan(self.devices, rt(geniex=True), "win32-arm64", model_gb=4.6)
        self.assertNotIn("qnn-hybrid", p["order"])
        p = plan(self.devices, rt(geniex=True), "win32-arm64", override="qnn-hybrid", model_gb=4.6)
        self.assertEqual(p["order"][0], "qnn-hybrid")

    def test_override_that_cannot_run_falls_back_to_auto(self):
        p = plan(self.devices, rt(geniex=True), "win32-arm64", override="cuda", model_gb=4.6)
        self.assertEqual(p["chosen"], "qnn-npu")
        self.assertIn("cannot run here", p["override_note"])

    def test_recent_failure_is_skipped_until_ttl(self):
        state = {"failures": {"qnn-npu": {"error": "HTP crashed", "at": time.time()}}}
        p = plan(self.devices, rt(geniex=True), "win32-arm64", state=state, model_gb=4.6)
        self.assertEqual(p["chosen"], "geniex-gpu")
        old = {"failures": {"qnn-npu": {"error": "x", "at": time.time() - acc.FAIL_TTL_SEC - 5}}}
        p = plan(self.devices, rt(geniex=True), "win32-arm64", state=old, model_gb=4.6)
        self.assertEqual(p["chosen"], "qnn-npu")

    def test_run_chain_falls_through_and_records(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(acc, "_state_path", return_value=Path(tmp) / "s.json"):
            p = plan(self.devices, rt(geniex=True), "win32-arm64", model_gb=4.6)
            rows = {r["id"]: r for r in p["candidates"]}
            order = [rows[i] for i in p["order"]]
            tried = []

            def attempt(row):
                tried.append(row["id"])
                if row["id"] != "cpu":
                    raise RuntimeError(f"{row['id']} broke")
                return "ok"

            with self.assertLogs("prometheus.accelerators", level="WARNING") as logs:
                row, result = acc.run_chain(order, attempt, model_id="m")
            self.assertEqual(tried, ["qnn-npu", "geniex-gpu", "cpu"])
            self.assertEqual((row["id"], result), ("cpu", "ok"))
            self.assertTrue(any("qnn-npu failed" in line for line in logs.output))
            state = acc.read_state()
            self.assertIn("qnn-npu", state["failures"])
            self.assertEqual(state["active"]["backend"], "cpu")
            p2 = acc.plan({"devices": self.devices}, runtimes=rt(geniex=True), plat="win32-arm64", override="auto", model_gb=4.6)
            self.assertEqual(p2["chosen"], "cpu")

    def test_run_chain_all_fail_raises(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(acc, "_state_path", return_value=Path(tmp) / "s.json"):
            with self.assertLogs("prometheus.accelerators", level="WARNING"):
                with self.assertRaises(RuntimeError):
                    acc.run_chain([{"id": "cpu"}], lambda row: (_ for _ in ()).throw(OSError("no")))


class ArtifactTests(unittest.TestCase):
    def test_model_artifacts(self):
        self.assertEqual(acc.model_artifacts({"id": "smollm2-360m-q8"}), {"gguf": True})
        arts = acc.model_artifacts({"id": "llama31-8b-q4"})
        self.assertTrue(arts["gguf"])
        self.assertTrue(arts["onnx-hybrid"].startswith("amd/"))
        q = acc.model_artifacts({"id": "qwen3-4b-qairt", "runtime": "qairt", "repo_id": "ai-hub-models/Qwen3-4B-Instruct-2507"}, "geniex")
        self.assertEqual(q, {"qairt": "ai-hub-models/Qwen3-4B-Instruct-2507"})

    def test_platform_key(self):
        self.assertEqual(acc.platform_key("win32", "ARM64"), "win32-arm64")
        self.assertEqual(acc.platform_key("linux", "x86_64"), "linux-x64")
        self.assertEqual(acc.platform_key("darwin", "arm64"), "darwin-arm64")

    def test_server_commands(self):
        from agents import accel_servers

        ov = accel_servers.command("ovms", "OpenVINO/Phi-3.5-mini-instruct-int4-cw-ov", target_device="NPU", exe="ovms")
        self.assertIn("--target_device", ov[-1])
        self.assertEqual(ov[-1][ov[-1].index("--target_device") + 1], "NPU")
        lem = accel_servers.command("lemonade", "amd/Llama-3.1-8B-Instruct-awq", exe="lemonade-server")
        self.assertEqual(lem[0][:2], ["lemonade-server", "pull"])
        self.assertIn("oga-hybrid", lem[0])
        self.assertEqual(lem[-1][:2], ["lemonade-server", "serve"])


class GeniexRequestTests(unittest.TestCase):
    def test_gguf_on_disk_goes_through_localfs_any_quant(self):
        from agents import geniex_bin

        with tempfile.TemporaryDirectory() as tmp:
            blob = Path(tmp) / "blob"
            blob.write_bytes(b"GGUF" + b"0" * 64)
            snap = Path(tmp) / "Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf"
            try:
                os.symlink(blob, snap)
            except (OSError, NotImplementedError):
                snap.write_bytes(blob.read_bytes())
            with mock.patch.object(geniex_bin, "runtime_dir", return_value=Path(tmp) / "gx"):
                req = geniex_bin.model_request({"id": "llama31-8b-q4", "repo_id": "bartowski/x", "quant": "Q4_K_M"}, str(snap))
                self.assertEqual(req["hub"], "localfs")
                self.assertEqual(req["name"], "local/llama31-8b-q4")
                folder = geniex_bin.stage_local_gguf(req["source"], req["local_path"])
                staged = list(Path(folder).glob("*.gguf"))
                self.assertEqual([p.name for p in staged], [snap.name])
                self.assertFalse(staged[0].is_symlink())
                self.assertEqual(staged[0].stat().st_size, blob.stat().st_size)

    def test_remote_gguf_uses_catalog_quant_not_q4_0(self):
        from agents import geniex_bin

        req = geniex_bin.model_request({"id": "x", "repo_id": "bartowski/Meta-Llama-3.1-8B-Instruct-GGUF", "quant": "Q4_K_M"}, None)
        self.assertEqual(req["name"], "bartowski/Meta-Llama-3.1-8B-Instruct-GGUF:Q4_K_M")


class HardwareDetectionTests(unittest.TestCase):
    def test_vendor_names(self):
        from agents.hardware import _vendor_from_name

        self.assertEqual(_vendor_from_name("Coral PCIe Accelerator"), "google")
        self.assertEqual(_vendor_from_name("NPU Compute Accelerator Device (Ryzen AI)"), "amd")
        self.assertEqual(_vendor_from_name("Intel(R) AI Boost"), "intel")
        self.assertEqual(_vendor_from_name("Qualcomm(R) Hexagon(TM) NPU"), "qualcomm")

    def test_linux_accel_and_coral(self):
        from agents.hardware import _linux_npus

        with tempfile.TemporaryDirectory() as root:
            r = Path(root)
            drv = r / "sys/bus/pci/drivers/intel_vpu"
            drv.mkdir(parents=True)
            dev = r / "sys/devices/pci0/0000-00-0b.0"
            dev.mkdir(parents=True)
            accel = r / "sys/class/accel/accel0"
            accel.mkdir(parents=True)
            try:
                os.symlink(dev, accel / "device", target_is_directory=True)
                os.symlink(drv, dev / "driver", target_is_directory=True)
                links = True
            except (OSError, NotImplementedError):
                links = False
            (r / "dev").mkdir()
            (r / "dev/apex_0").write_text("")
            usb = r / "sys/bus/usb/devices/2-1"
            usb.mkdir(parents=True)
            (usb / "idVendor").write_text("18d1\n")
            (usb / "idProduct").write_text("9302\n")
            found = _linux_npus(root)
            kinds = [(d["kind"], d["vendor"]) for d in found]
            self.assertIn(("npu", "intel" if links else "unknown"), kinds)
            self.assertEqual(kinds.count(("tpu", "google")), 2)


if __name__ == "__main__":
    unittest.main()
