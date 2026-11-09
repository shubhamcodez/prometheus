"""Detect GPU / NPU / RAM on Windows, macOS, and Linux (dev or packaged install)."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

_CACHE: dict[str, Any] | None = None
_CACHE_AT = 0.0
_DETECT_LOCK = threading.Lock()
_PROBE_LOCK = threading.Lock()
_PROBE_RUNNING = False
_CACHE_TTL_SEC = 300.0
_HARDWARE_FILE_MAX = 256_000
_PROBE_OUT_MAX = 512_000


def _read_probe(stream, sink: list[str], hit: dict[str, bool]) -> None:
    if stream is None:
        return
    chunks: list[str] = []
    total = 0
    limit = _PROBE_OUT_MAX
    try:
        while total < limit:
            block = stream.read(8192)
            if not block:
                break
            room = limit - total
            chunks.append(block[:room])
            total += min(len(block), room)
            if len(block) > room:
                hit["v"] = True
                while stream.read(8192):
                    pass
                break
    except Exception:
        hit["v"] = True
    sink.append("".join(chunks))


def _run(cmd: list[str], timeout: float = 12) -> str:
    try:
        from tools.win_subprocess import popen_hidden

        proc = popen_hidden(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    sink: list[str] = []
    hit = {"v": False}
    thread = threading.Thread(target=_read_probe, args=(proc.stdout, sink, hit), daemon=True)
    thread.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=1)
        except Exception:
            pass
        thread.join(timeout=1)
        return ""
    thread.join(timeout=2)
    if proc.stdout is not None:
        try:
            proc.stdout.close()
        except Exception:
            pass
    if proc.returncode != 0 or hit["v"]:
        return ""
    return (sink[0] if sink else "").strip()


def _ps(script: str, timeout: float = 15) -> str:
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        return ""
    return _run(
        [exe, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
        timeout=timeout,
    )


def _gb(nbytes: float | int | None) -> float | None:
    if nbytes is None:
        return None
    try:
        n = float(nbytes)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    if n < 256:
        return round(n, 2)
    if n < 1024 * 1024:
        return round(n / 1024.0, 2)
    if n < 1024**3:
        return round(n / (1024**2), 2)
    return round(n / (1024**3), 2)


def _vendor_from_name(name: str) -> str:
    low = name.lower()
    if any(x in low for x in ("coral", "edge tpu", "edgetpu", "global unichip", "apex")):
        return "google"
    if any(x in low for x in ("ryzen ai", "xdna", "amd ipu", "ipu compute")):
        return "amd"
    if "ai boost" in low:
        return "intel"
    if any(x in low for x in ("nvidia", "geforce", "rtx", "gtx", "quadro", "tesla", "titan")):
        return "nvidia"
    if any(x in low for x in ("amd", "radeon", "rx ", "vega", "instinct")):
        return "amd"
    if any(x in low for x in ("intel", "arc ", "iris", "uhd graphics", "xe graphics")):
        return "intel"
    if any(x in low for x in ("adreno", "qualcomm", "snapdragon")):
        return "qualcomm"
    if any(x in low for x in ("apple", "m1", "m2", "m3", "m4", "m5")):
        return "apple"
    return "unknown"


def _is_shared_gpu(vendor: str, name: str, mem_gb: float | None) -> bool:
    low = name.lower()
    if vendor in ("qualcomm", "apple"):
        return True
    if vendor == "intel" and not re.search(r"\barc\b", low):
        return True
    if "iris" in low or "uhd" in low or "integrated" in low:
        return True
    if mem_gb is None:
        return vendor != "nvidia"
    return False


def _nvidia_gpus() -> list[dict[str, Any]]:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return []
    raw = _run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    out: list[dict[str, Any]] = []
    for line in raw.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            mem_mib = float(parts[1])
        except ValueError:
            continue
        out.append(
            {
                "kind": "gpu",
                "vendor": "nvidia",
                "name": parts[0],
                "memory_gb": round(mem_mib / 1024.0, 2),
                "memory_shared": False,
                "source": "nvidia-smi",
            }
        )
    return out


def _amd_rocm_gpus() -> list[dict[str, Any]]:
    smi = shutil.which("rocm-smi")
    if not smi:
        return []
    raw = _run([smi, "--showmeminfo", "vram", "--json"])
    if not raw:
        raw = _run([smi, "--showproductname", "--showmeminfo", "vram"])
    out: list[dict[str, Any]] = []
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            for key, card in data.items():
                if not isinstance(card, dict):
                    continue
                name = str(card.get("Card Series") or card.get("Device Name") or key)
                mem = None
                for mk in ("VRAM Total Memory (B)", "vram"):
                    if mk in card:
                        mem = _gb(card[mk])
                        break
                out.append(
                    {
                        "kind": "gpu",
                        "vendor": "amd",
                        "name": name,
                        "memory_gb": mem,
                        "memory_shared": mem is None,
                        "source": "rocm-smi",
                    }
                )
    except json.JSONDecodeError:
        name = "AMD GPU"
        mem = None
        m = re.search(r"(\d+)\s*MiB", raw, re.I)
        if m:
            mem = round(float(m.group(1)) / 1024.0, 2)
        if "vram" in raw.lower() or "amd" in raw.lower():
            out.append(
                {
                    "kind": "gpu",
                    "vendor": "amd",
                    "name": name,
                    "memory_gb": mem,
                    "memory_shared": mem is None,
                    "source": "rocm-smi",
                }
            )
    return out


def _win_ram_ctypes() -> float | None:
    """RAM via kernel32 — no console, no PowerShell."""
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return _gb(stat.ullTotalPhys)
    except Exception:
        return None
    return None


def _system_ram_gb() -> float | None:
    if sys.platform == "win32":
        ram = _win_ram_ctypes()
        if ram:
            return ram
        raw = _ps("(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory")
        try:
            return _gb(float(raw.splitlines()[0].strip()))
        except (IndexError, ValueError):
            wmic = _run(["wmic", "computersystem", "get", "TotalPhysicalMemory", "/value"])
            m = re.search(r"TotalPhysicalMemory=(\d+)", wmic)
            return _gb(float(m.group(1))) if m else None
    if sys.platform == "darwin":
        raw = _run(["sysctl", "-n", "hw.memsize"])
        try:
            return _gb(float(raw.splitlines()[0].strip()))
        except (IndexError, ValueError):
            return None
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page = os.sysconf("SC_PAGE_SIZE")
        return _gb(pages * page)
    except (ValueError, OSError, AttributeError):
        pass
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                kb = float(line.split()[1])
                return round(kb / (1024 * 1024), 2)
    except OSError:
        return None
    return None


def _win_video_controllers() -> list[dict[str, Any]]:
    raw = _ps(
        "Get-CimInstance Win32_VideoController | "
        "Select-Object Name, AdapterRAM, PNPDeviceID | ConvertTo-Json -Compress"
    )
    if not raw:
        raw = _run(["wmic", "path", "win32_videocontroller", "get", "Name,AdapterRAM", "/format:csv"])
        out: list[dict[str, Any]] = []
        for line in raw.splitlines()[1:]:
            cols = [c.strip() for c in line.split(",")]
            if len(cols) < 3:
                continue
            try:
                ram = float(cols[-2]) if cols[-2].isdigit() else None
            except ValueError:
                ram = None
            name = cols[-1]
            if not name:
                continue
            vendor = _vendor_from_name(name)
            mem = _gb(ram) if ram and ram not in (0, 4294967295) else None
            out.append(
                {
                    "kind": "gpu",
                    "vendor": vendor,
                    "name": name,
                    "memory_gb": mem,
                    "memory_shared": _is_shared_gpu(vendor, name, mem),
                    "source": "wmic",
                }
            )
        return out
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    rows = data if isinstance(data, list) else [data]
    out = []
    for row in rows:
        name = str(row.get("Name") or "").strip()
        if not name:
            continue
        low = name.lower()
        if "microsoft basic" in low or "remote desktop" in low:
            continue
        ram = row.get("AdapterRAM")
        mem = _gb(ram) if isinstance(ram, (int, float)) and ram not in (0, 4294967295) else None
        vendor = _vendor_from_name(name)
        out.append(
            {
                "kind": "gpu",
                "vendor": vendor,
                "name": name,
                "memory_gb": mem,
                "memory_shared": _is_shared_gpu(vendor, name, mem),
                "source": "Win32_VideoController",
                "pnp": str(row.get("PNPDeviceID") or ""),
            }
        )
    return out


def _win_npus() -> list[dict[str, Any]]:
    raw = _ps(
        "$devs = Get-CimInstance Win32_PnPEntity | Where-Object { "
        "$_.Name -match 'NPU|Neural Processing|Hexagon|AI Boost|Intel\\(R\\) AI Boost|"
        "Snapdragon.*NPU|Qualcomm.*NPU|Copilot\\+ PC NPU|Ryzen AI|XDNA|IPU Compute|Coral|Edge TPU|Apex' }; "
        "if (-not $devs) { '[]' } else { $devs | Select-Object Name, PNPDeviceID, Manufacturer | "
        "ConvertTo-Json -Compress }"
    )
    if not raw or raw == "[]":
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    rows = data if isinstance(data, list) else [data]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        name = str(row.get("Name") or "").strip()
        if not name or name.lower() in seen:
            continue
        low = name.lower()
        if any(
            x in low
            for x in (
                "input configuration",
                "keyboard",
                "mouse",
                "touchpad",
                "hid-compliant",
                "hid compliant",
            )
        ):
            continue
        is_tpu = any(x in low for x in ("coral", "edge tpu", "apex"))
        if not is_tpu and not any(
            x in low
            for x in ("npu", "hexagon", "neural processing", "ai boost", "ryzen ai", "xdna", "ipu compute")
        ):
            continue
        seen.add(name.lower())
        out.append(
            {
                "kind": "tpu" if is_tpu else "npu",
                "vendor": _vendor_from_name(name),
                "name": name,
                "memory_gb": None,
                "memory_shared": True,
                "source": "Win32_PnPEntity",
                "pnp": str(row.get("PNPDeviceID") or ""),
            }
        )
    return out


def _linux_sysfs_gpus() -> list[dict[str, Any]]:
    try:
        cards = sorted(Path("/sys/class/drm").glob("card[0-9]*"))
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for card in cards:
        if "-" in card.name:
            continue
        name = card.name
        vendor = "unknown"
        mem = None
        try:
            v = (card / "device" / "vendor").read_text(encoding="utf-8").strip()
            vendor = {"0x10de": "nvidia", "0x1002": "amd", "0x8086": "intel", "0x5143": "qualcomm"}.get(v, vendor)
        except OSError:
            pass
        try:
            uevent = (card / "device" / "uevent").read_text(encoding="utf-8")
            m = re.search(r"DRIVER=(\S+)", uevent)
            if m and name == card.name:
                name = f"{card.name} ({m.group(1)})"
        except OSError:
            pass
        for cand in (
            card / "device" / "mem_info_vram_total",
            card / "device" / "gpu_mem_total",
        ):
            try:
                mem = _gb(int(cand.read_text(encoding="utf-8").strip()))
                break
            except (OSError, ValueError):
                continue
        out.append(
            {
                "kind": "gpu",
                "vendor": vendor,
                "name": name,
                "memory_gb": mem,
                "memory_shared": _is_shared_gpu(vendor, name, mem),
                "source": "sysfs",
            }
        )
    return out


_ACCEL_DRIVERS = {"intel_vpu": "intel", "amdxdna": "amd", "qcom": "qualcomm", "qaic": "qualcomm", "fastrpc": "qualcomm"}
_CORAL_USB = {("1a6e", "089a"), ("18d1", "9302")}


def _linux_npus(root: str = "/") -> list[dict[str, Any]]:
    """NPUs under /sys/class/accel (vendor from the driver), plus Coral Edge TPUs."""
    base = Path(root)
    out: list[dict[str, Any]] = []
    try:
        accel = base / "sys/class/accel"
        if accel.is_dir():
            for p in sorted(accel.iterdir()):
                vendor = "unknown"
                try:
                    driver = (p / "device" / "driver").resolve().name.lower()
                except OSError:
                    driver = ""
                for key, value in _ACCEL_DRIVERS.items():
                    if key in driver:
                        vendor = value
                out.append(
                    {
                        "kind": "npu",
                        "vendor": vendor,
                        "name": f"{p.name} ({driver})" if driver else p.name,
                        "memory_gb": None,
                        "memory_shared": True,
                        "source": "sysfs-accel",
                    }
                )
    except OSError:
        pass
    try:
        apex = sorted((base / "dev").glob("apex_*"))
    except OSError:
        apex = []
    for p in apex:
        out.append(
            {"kind": "tpu", "vendor": "google", "name": f"Coral Edge TPU (PCIe {p.name})", "memory_gb": None, "memory_shared": True, "source": "dev-apex"}
        )
    try:
        usb = list((base / "sys/bus/usb/devices").iterdir())
    except OSError:
        usb = []
    for dev in usb:
        try:
            ids = ((dev / "idVendor").read_text().strip().lower(), (dev / "idProduct").read_text().strip().lower())
        except OSError:
            continue
        if ids in _CORAL_USB:
            out.append(
                {"kind": "tpu", "vendor": "google", "name": "Coral USB Accelerator (Edge TPU)", "memory_gb": None, "memory_shared": True, "source": "sysfs-usb"}
            )
    return out


def _macos_displays() -> list[dict[str, Any]]:
    raw = _run(["system_profiler", "SPDisplaysDataType", "-json"], timeout=20)
    out: list[dict[str, Any]] = []
    if raw:
        try:
            data = json.loads(raw)
            for row in data.get("SPDisplaysDataType") or []:
                name = str(row.get("sppci_model") or row.get("_name") or "GPU")
                vram = row.get("spdisplays_vram") or row.get("spdisplays_vram_shared")
                mem = None
                if isinstance(vram, (int, float)):
                    mem = _gb(vram)
                elif isinstance(vram, str):
                    m = re.search(r"([\d.]+)\s*(GB|MB)", vram, re.I)
                    if m:
                        n = float(m.group(1))
                        mem = n if m.group(2).upper() == "GB" else round(n / 1024.0, 2)
                vendor = _vendor_from_name(name)
                shared = "shared" in str(vram).lower() or _is_shared_gpu(vendor, name, mem)
                out.append(
                    {
                        "kind": "gpu",
                        "vendor": vendor,
                        "name": name,
                        "memory_gb": mem,
                        "memory_shared": shared,
                        "source": "system_profiler",
                    }
                )
        except json.JSONDecodeError:
            pass
    chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"]) or platform.processor()
    if chip and re.search(r"\bM[1-5]\b", chip):
        if not any(d.get("vendor") == "apple" for d in out):
            out.append(
                {
                    "kind": "gpu",
                    "vendor": "apple",
                    "name": f"{chip} GPU",
                    "memory_gb": None,
                    "memory_shared": True,
                    "source": "sysctl",
                }
            )
        out.append(
            {
                "kind": "npu",
                "vendor": "apple",
                "name": "Apple Neural Engine",
                "memory_gb": None,
                "memory_shared": True,
                "source": "sysctl",
            }
        )
    return out


def _dedupe(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for d in devices:
        key = re.sub(r"\s+", " ", f"{d.get('kind')}|{d.get('name')}".lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(d)
    return out


def _usable_gb(devices: list[dict[str, Any]], ram_gb: float | None) -> tuple[float, str]:
    dedicated = [d for d in devices if d.get("memory_gb") and not d.get("memory_shared")]
    if dedicated:
        return max(float(d["memory_gb"]) for d in dedicated), "dedicated_gpu"
    if ram_gb:
        unified = any(d.get("memory_shared") or d.get("vendor") in ("apple", "qualcomm") for d in devices)
        if unified or any(d.get("kind") in ("gpu", "npu") for d in devices):
            if ram_gb >= 64:
                return round(min(ram_gb * 0.3, 24.0), 2), "unified_or_system_ram"
            if ram_gb >= 48:
                return round(min(ram_gb * 0.3, 14.0), 2), "unified_or_system_ram"
            return round(min(ram_gb * 0.28, 8.5), 2), "unified_or_system_ram"
        return round(min(ram_gb * 0.22, 6.0), 2), "cpu_ram"
    return 2.0, "fallback"


def _runtime_hint(devices: list[dict[str, Any]]) -> str:
    """Which llama.cpp flavor this machine should download (fastest *supported* runtime).

    Stock llama.cpp GGUF servers do not use Qualcomm Hexagon NPU. Adreno OpenCL
    builds cannot reserve memory for typical multi-GB chat GGUFs, so Snapdragon
    Windows picks the CPU ARM64 build. Discrete NVIDIA uses CUDA; AMD prefers Vulkan.
    """
    names = " ".join(str(d.get("name") or "") for d in devices).lower()
    vendors = {str(d.get("vendor") or "") for d in devices}
    arm = platform.machine().lower() in ("arm64", "aarch64")
    if sys.platform == "win32":
        # Adreno OpenCL cannot hold typical chat GGUFs (alloc fails ~2 GiB).
        # Prefer the CPU ARM64 build on Snapdragon; OpenCL stays a fallback in llama_cpp_bin.
        if arm:
            return "win-cpu-arm64"
        if any(d.get("vendor") == "nvidia" and not d.get("memory_shared") for d in devices):
            return "win-cuda-12.4-x64"
        if "amd" in vendors:
            return "win-vulkan-x64"
        return "win-cpu-x64"
    if sys.platform == "darwin":
        return "macos-arm64" if arm else "macos-x64"
    if arm:
        return "ubuntu-cpu-arm64"
    if any(d.get("vendor") == "nvidia" and not d.get("memory_shared") for d in devices):
        return "ubuntu-cuda"
    return "ubuntu-cpu-x64"


def _public_hardware(snap: dict[str, Any]) -> dict[str, Any]:
    """A copy so a caller cannot change the cached probe."""
    out = dict(snap)
    devices = out.get("devices")
    if isinstance(devices, list):
        out["devices"] = [dict(item) if isinstance(item, dict) else item for item in devices]
    return out


def _pending_hardware() -> dict[str, Any]:
    from agents.lifecycles.hardware import HardwareProbeStatus

    ram = _win_ram_ctypes() if sys.platform == "win32" else None
    return {
        "os": f"{platform.system()} {platform.release()}".strip(),
        "arch": platform.machine(),
        "cpu": platform.processor() or None,
        "system_ram_gb": ram,
        "devices": [],
        "has_gpu": False,
        "has_npu": False,
        "usable_memory_gb": ram,
        "usable_from": HardwareProbeStatus.PENDING.value,
        "accelerator_count": 0,
        "recommended_runtime": None,
        "probe": HardwareProbeStatus.PENDING.value,
    }


def _read_disk_cache() -> dict[str, Any] | None:
    try:
        from config import data_root

        path = data_root() / "hardware.json"
        if not path.is_file() or path.stat().st_size > _HARDWARE_FILE_MAX:
            return None
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_HARDWARE_FILE_MAX)
            if handle.read(1):
                return None
        data = json.loads(text)
        return data if isinstance(data, dict) and data else None
    except Exception:
        return None


def hardware_snapshot(*, refresh: bool = True) -> dict[str, Any]:
    """Return last GPU/RAM probe immediately. Refresh runs in a hidden background thread."""
    global _CACHE, _CACHE_AT
    if _CACHE is None:
        disk = _read_disk_cache()
        if disk:
            _CACHE = disk
            _CACHE_AT = time.time()
    if refresh:
        stale = _CACHE is None or (time.time() - _CACHE_AT) >= _CACHE_TTL_SEC
        from agents.lifecycles.hardware import HardwareProbeStatus, parse_probe_status

        pending = bool(
            _CACHE and parse_probe_status(_CACHE.get("probe")) == HardwareProbeStatus.PENDING
        )
        if stale or pending:
            schedule_hardware_probe()
    return _public_hardware(_CACHE) if _CACHE else _pending_hardware()


def schedule_hardware_probe() -> None:
    """Start one silent probe thread. Never blocks the caller."""
    global _PROBE_RUNNING
    with _PROBE_LOCK:
        if _PROBE_RUNNING:
            return
        _PROBE_RUNNING = True

    def _run() -> None:
        global _PROBE_RUNNING
        try:
            detect_hardware(force=True)
        except Exception:
            pass
        finally:
            with _PROBE_LOCK:
                _PROBE_RUNNING = False

    threading.Thread(target=_run, name="prometheus-hw-probe", daemon=True).start()


def detect_hardware(*, force: bool = False) -> dict[str, Any]:
    """Probe this machine. Call from a background thread — this can spawn nvidia-smi / CIM."""
    global _CACHE, _CACHE_AT
    if not force:
        snap = hardware_snapshot(refresh=True)
        from agents.lifecycles.hardware import HardwareProbeStatus, parse_probe_status

        if (
            parse_probe_status(snap.get("probe"), default=HardwareProbeStatus.READY)
            != HardwareProbeStatus.PENDING
            and _CACHE
            and (time.time() - _CACHE_AT) < _CACHE_TTL_SEC
        ):
            return snap
    with _DETECT_LOCK:
        from agents.lifecycles.hardware import HardwareProbeStatus, parse_probe_status, set_probe_status

        if (
            _CACHE
            and not force
            and (time.time() - _CACHE_AT) < _CACHE_TTL_SEC
            and parse_probe_status(_CACHE.get("probe"), default=HardwareProbeStatus.READY)
            != HardwareProbeStatus.PENDING
        ):
            return _public_hardware(_CACHE)

        devices: list[dict[str, Any]] = []
        devices.extend(_nvidia_gpus())
        devices.extend(_amd_rocm_gpus())
        nvidia_names = {re.sub(r"\s+", " ", d["name"].lower()) for d in devices if d.get("vendor") == "nvidia"}

        if sys.platform == "win32":
            for d in _win_video_controllers():
                key = re.sub(r"\s+", " ", d["name"].lower())
                if any(n in key or key in n for n in nvidia_names):
                    continue
                devices.append(d)
            devices.extend(_win_npus())
        elif sys.platform == "darwin":
            devices.extend(_macos_displays())
        else:
            if not any(d.get("source") == "nvidia-smi" for d in devices):
                devices.extend(_linux_sysfs_gpus())
            devices.extend(_linux_npus())

        devices = _dedupe(devices)
        ram_gb = _system_ram_gb()
        usable_gb, usable_from = _usable_gb(devices, ram_gb)
        for d in devices:
            if d.get("memory_gb") is None and d.get("memory_shared") and ram_gb:
                d["memory_gb_estimate"] = round(min(8.0, ram_gb * 0.25), 2)

        result = {
            "os": f"{platform.system()} {platform.release()}".strip(),
            "arch": platform.machine(),
            "cpu": platform.processor() or None,
            "system_ram_gb": ram_gb,
            "devices": devices,
            "has_gpu": any(d.get("kind") == "gpu" for d in devices),
            "has_npu": any(d.get("kind") == "npu" for d in devices),
            "has_tpu": any(d.get("kind") == "tpu" for d in devices),
            "usable_memory_gb": usable_gb,
            "usable_from": usable_from,
            "accelerator_count": sum(1 for d in devices if d.get("kind") in ("gpu", "npu", "tpu")),
            "recommended_runtime": _runtime_hint(devices),
            "probe": set_probe_status(
                (_CACHE or {}).get("probe") or HardwareProbeStatus.PENDING,
                HardwareProbeStatus.READY,
            ).value,
        }
        _CACHE = result
        _CACHE_AT = time.time()
        try:
            from config import data_root

            path = data_root() / "hardware.json"
            path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        except Exception:
            pass
        return _public_hardware(result)


# --- Inference budget -------------------------------------------------------
# The live probe above and this planner are separate. plan_inference_budget()
# does not spawn processes, open a GGUF, or allocate weights. inference_budget()
# is the only wrapper that reads this machine.
#
# KV bytes follow llama.cpp's dense GQA formula (discussion #10068):
#   n_ctx * n_layer * n_kv_head * (key + value) * bytes_per_value
# f16 is 2 bytes/value. q8_0 is 34/32. A 7B–8B GQA model is about 128 KiB/token
# at f16. MoE, MLA, and Mamba caches are not this shape; the loader treats a
# header expert_count above 1 as a reason to stay on CPU under 24 GB.

INFERENCE_BUDGET_KEYS = (
    "device",
    "runtime",
    "max_concurrent_local_slots",
    "context_tokens",
    "vram_mb",
    "ram_mb",
    "headroom_mb",
    "notes",
    "reliable",
)

_CONTEXT_LADDER = (32768, 16384, 8192, 4096, 2048)
_GPU_GRAPH_MB = 512
_Q8_OF_F16 = 1.0625 / 2.0  # block_q8_0 is 34 bytes per 32 values
_REFERENCE_STEPS = (20.0, 9.0, 4.9, 4.7, 2.5, 2.0, 1.1, 0.8)
_GGUF_HINT_LIMIT = 8_000_000
_GGUF_SCALARS = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}


def _mb_from_gb(value: float | int | None) -> int | None:
    if value is None:
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return int(round(n * 1024))


def _ram_headroom_mb(ram_mb: int) -> int:
    """RAM left for the OS, the desktop, and this app. Not a VRAM figure."""
    quarter = ram_mb // 4
    third = max(1, ram_mb // 3)
    floor = 2048 if ram_mb >= 8192 else max(512, ram_mb // 5)
    return int(max(floor, min(8192, quarter, third)))


def _vram_reserve_mb(vram_mb: int) -> int:
    """Driver, compositor, and a compute-graph pad. 12% with a 768 MB floor."""
    return max(768, int(vram_mb * 0.12))


def _usable_vram_mb(vram_mb: int | None) -> int | None:
    if not vram_mb or vram_mb <= 0:
        return None
    return max(0, int(vram_mb) - _vram_reserve_mb(int(vram_mb)))


def _f16_kv_kib(model_gb: float) -> float:
    """Same size bands as agents/local_context.py, in KiB per token at f16."""
    if model_gb <= 1.2:
        return 48.0
    if model_gb <= 3.0:
        return 96.0
    return 128.0


def _kv_kib(model_gb: float, mode: str) -> float:
    f16 = _f16_kv_kib(model_gb)
    if mode == "q8_0":
        return f16 * _Q8_OF_F16
    if mode == "q8_k":
        # K at q8_0, V left at f16 (quantized V needs flash attention).
        return f16 * ((_Q8_OF_F16 + 1.0) / 2.0)
    return f16


def _kv_mib(tokens: int, slots: int, kib: float, safety: float) -> float:
    return (max(1, tokens) * max(1, slots) * kib * safety) / 1024.0


def _assumed_layers(model_gb: float) -> int:
    """Dense layer count used only when the GGUF header was not read.

    The bands overestimate a few architectures so each layer looks smaller and
    a partial offload keeps an extra layer on CPU.
    """
    if model_gb <= 0.7:
        return 32
    if model_gb <= 1.3:
        return 16
    if model_gb <= 2.2:
        return 28
    if model_gb <= 3.2:
        return 36
    if model_gb <= 6.5:
        return 32
    if model_gb <= 12.0:
        return 48
    if model_gb <= 24.0:
        return 64
    return 80


def _failed_budget(reason: str) -> dict[str, Any]:
    text = (reason or "hardware probe failed").strip()
    return {
        "device": "cpu",
        "runtime": "llama.cpp-cpu",
        "max_concurrent_local_slots": 1,
        "context_tokens": 2048,
        "vram_mb": None,
        "ram_mb": None,
        "headroom_mb": 4096,
        "notes": (
            "Probe failed. One CPU sequence, 2048-token cap, no GPU offload. " + text
        ),
        "reliable": False,
        "profile": "probe_failed",
        "kv_cache": "f16",
        "offload": "none",
        "reference_gb": None,
    }


def _budget_dict(**fields: Any) -> dict[str, Any]:
    out = _failed_budget("")
    out.update(fields)
    out["max_concurrent_local_slots"] = int(out["max_concurrent_local_slots"])
    out["context_tokens"] = int(out["context_tokens"])
    out["headroom_mb"] = int(out["headroom_mb"])
    out["reliable"] = bool(out["reliable"])
    out["notes"] = str(out.get("notes") or "")
    out["vram_mb"] = None if out.get("vram_mb") is None else int(out["vram_mb"])
    out["ram_mb"] = None if out.get("ram_mb") is None else int(out["ram_mb"])
    if out.get("reference_gb") is not None:
        out["reference_gb"] = round(float(out["reference_gb"]), 2)
    for key in INFERENCE_BUDGET_KEYS:
        if key not in out:
            raise KeyError(key)
    return out


def _is_qualcomm_npu(device: dict[str, Any]) -> bool:
    if str(device.get("kind") or "") != "npu":
        return False
    name = str(device.get("name") or "").lower()
    vendor = str(device.get("vendor") or "").lower()
    return vendor == "qualcomm" or "hexagon" in name or "snapdragon" in name


def _discrete_gpus(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for device in devices:
        if str(device.get("kind") or "") != "gpu":
            continue
        if device.get("memory_shared"):
            continue
        if _mb_from_gb(device.get("memory_gb")) is None:
            continue
        out.append(device)
    return out


def _largest_mb(devices: list[dict[str, Any]]) -> int | None:
    sizes = [mb for mb in (_mb_from_gb(d.get("memory_gb")) for d in devices) if mb]
    return max(sizes) if sizes else None


def _choose_execution(
    devices: list[dict[str, Any]],
    runtimes: dict[str, bool],
) -> tuple[str, str, int | None, str]:
    """Pick a runtime only when the probe verified that runtime.

    Returns device, runtime, discrete vram MB, and a short reason.
    """
    discrete = _discrete_gpus(devices)
    nvidia = [d for d in discrete if str(d.get("vendor") or "") == "nvidia"]
    amd = [d for d in discrete if str(d.get("vendor") or "") == "amd"]
    notes: list[str] = []
    if nvidia and runtimes.get("cuda"):
        return "cuda", "llama.cpp-cuda", _largest_mb(nvidia), "NVIDIA driver answered nvidia-smi."
    if amd and runtimes.get("rocm"):
        return "rocm", "llama.cpp-rocm", _largest_mb(amd), "rocm-smi reported the AMD GPU."
    vulkan_pool = [
        d
        for d in discrete
        if not (str(d.get("vendor") or "") == "nvidia" and not runtimes.get("cuda"))
    ]
    if vulkan_pool and runtimes.get("vulkan"):
        best = max(vulkan_pool, key=lambda d: float(d.get("memory_gb") or 0))
        vendor = str(best.get("vendor") or "gpu")
        return (
            "vulkan",
            "llama.cpp-vulkan",
            _mb_from_gb(best.get("memory_gb")),
            f"Vulkan loader is present for the {vendor} GPU. This is not a completed device init.",
        )
    apple = [d for d in devices if str(d.get("vendor") or "") == "apple" and str(d.get("kind") or "") == "gpu"]
    if apple and runtimes.get("metal"):
        return (
            "metal",
            "llama.cpp-metal",
            None,
            "Apple GPU uses unified memory. The plan reserves 72% of RAM as the Metal working set.",
        )
    qualcomm = [d for d in devices if _is_qualcomm_npu(d)]
    if qualcomm and runtimes.get("geniex") and not discrete:
        return (
            "npu",
            "geniex",
            None,
            "Qualcomm Hexagon through GenieX. Q4_0 GGUF or a qairt bundle, one sequence.",
        )
    if nvidia and not runtimes.get("cuda"):
        notes.append("An NVIDIA GPU is visible and CUDA is not selected because nvidia-smi did not verify the driver.")
    if amd and not runtimes.get("rocm") and not (vulkan_pool and runtimes.get("vulkan")):
        notes.append("An AMD GPU is visible without a verified ROCm or Vulkan runtime.")
    if any(str(d.get("vendor") or "") == "intel" and str(d.get("kind") or "") == "npu" for d in devices):
        notes.append(
            "An Intel NPU is visible. GGUF stays on the CPU plan; the OpenVINO NPU path is not selected."
        )
    if any(
        str(d.get("vendor") or "") == "amd" and str(d.get("kind") or "") == "npu" for d in devices
    ):
        notes.append("An AMD Ryzen AI NPU is visible. Lemonade is not selected; the CPU plan is used.")
    if qualcomm and not runtimes.get("geniex"):
        notes.append(
            "A Qualcomm NPU is visible and GenieX is not installed. Stock llama.cpp does not run Hexagon."
        )
    if any(str(d.get("kind") or "") == "tpu" for d in devices):
        notes.append("A Google Edge TPU is visible. Its 8 MB SRAM cannot hold a chat model.")
    shared = [
        d
        for d in devices
        if str(d.get("kind") or "") == "gpu" and d.get("memory_shared") and str(d.get("vendor") or "") != "apple"
    ]
    adreno = [d for d in shared if "adreno" in str(d.get("name") or "").lower()]
    other_shared = [d for d in shared if d not in adreno]
    if adreno:
        notes.append(
            "Adreno graphics share system RAM. The OpenCL llama.cpp build is not selected; it fails to reserve multi-GB GGUF buffers."
        )
    if other_shared:
        notes.append("Integrated graphics share system RAM and stay unused.")
    if discrete and not notes:
        notes.append("A discrete GPU was reported without a verified llama.cpp runtime.")
    return "cpu", "llama.cpp-cpu", None, " ".join(notes)


def _kv_mode_for(device: str, vram_mb: int | None, ram_mb: int) -> str:
    if device in ("cuda", "rocm"):
        if vram_mb is not None and vram_mb < 16 * 1024:
            return "q8_0"
        return "f16"
    if device == "metal":
        return "q8_0" if ram_mb <= 32 * 1024 else "f16"
    if device == "cpu":
        return "q8_k"
    return "f16"


def _safety_for(device: str) -> float:
    if device in ("cuda", "rocm", "vulkan", "metal"):
        return 1.55
    return 1.25


def _roomy_ram(ram_mb: int) -> bool:
    """24 GB class, including a 32 GB stick that Windows reports as ~31.5 GB."""
    return ram_mb >= 24 * 1024


def _large_ram(ram_mb: int) -> bool:
    return ram_mb >= 56 * 1024


def _useful_cap(device: str, reference_gb: float, ram_mb: int) -> int:
    if device == "npu":
        return 4096
    if ram_mb <= 20 * 1024:
        return 4096 if device == "cpu" else 8192
    if device == "cpu":
        if _large_ram(ram_mb):
            return 16384
        if _roomy_ram(ram_mb):
            return 8192
        return 4096
    if reference_gb <= 3.0:
        return 8192
    if reference_gb <= 6.5:
        return 16384
    return 32768


def _ideal_reference_gb(
    device: str,
    *,
    ram_mb: int,
    usable_mb: int | None,
    pressure: bool,
) -> float:
    small = ram_mb <= 20 * 1024 or pressure
    if device == "npu":
        return 2.5
    if device == "cpu":
        if ram_mb < 12 * 1024:
            return 0.8
        # Free RAM under 3072 MB stays on 2.0 GB. Above that line, 2.5 GB is
        # the ceiling under 24 GB. That step fits the 4096-token CPU cap.
        if pressure:
            return 2.0
        if _large_ram(ram_mb):
            return 9.0
        if _roomy_ram(ram_mb):
            return 4.9
        return 2.5
    usable = usable_mb or 0
    if small:
        if usable >= int(4.5 * 1024):
            return 2.5
        if usable >= 2048:
            return 1.1
        return 0.8
    if usable >= 40 * 1024:
        return 20.0
    if usable >= 20 * 1024:
        return 9.0
    if usable >= 10 * 1024:
        return 4.9
    if usable >= 7 * 1024:
        return 4.7
    if usable >= int(4.5 * 1024):
        return 2.5
    if usable >= 2048:
        return 1.1
    return 0.8


def _weights_fit(
    *,
    device: str,
    weights_mb: float,
    kv_mb: float,
    usable_mb: int | None,
    ram_mb: int,
    headroom_mb: int,
) -> bool:
    if device in ("cuda", "rocm", "vulkan", "metal"):
        if usable_mb is None:
            return False
        if weights_mb + kv_mb + _GPU_GRAPH_MB > usable_mb:
            return False
        ram_need = headroom_mb + 1024 + (weights_mb * 0.20) + (kv_mb * 0.15)
        return ram_mb >= ram_need
    return ram_mb >= headroom_mb + weights_mb + kv_mb + 768


def _profile_name(device: str, ram_mb: int, vram_mb: int | None) -> str:
    if device == "npu":
        return "npu"
    if device == "cpu":
        return "cpu_only"
    if device == "metal":
        return "unified_gpu" if ram_mb < 48 * 1024 else "high_memory_gpu"
    if ram_mb <= 20 * 1024 or (vram_mb is not None and vram_mb <= 8 * 1024):
        return "constrained_discrete"
    if vram_mb is not None and vram_mb >= 16 * 1024 and ram_mb >= 32 * 1024:
        return "high_memory_gpu"
    return "discrete_gpu"


def _class_label(reference_gb: float) -> str:
    if reference_gb <= 0.9:
        return "about a 1B Q4 model"
    if reference_gb <= 1.3:
        return "about a 1B-1.5B Q4 model"
    if reference_gb <= 3.0:
        return "a 3B-4B Q4 model"
    if reference_gb <= 5.5:
        return "a 7B-8B Q4 model"
    if reference_gb <= 12.0:
        return "a 14B Q4 model"
    return "a 32B Q4 model"


def plan_inference_budget(
    *,
    ram_gb: float | None = None,
    free_ram_gb: float | None = None,
    devices: list[dict[str, Any]] | None = None,
    runtimes: dict[str, bool] | None = None,
    probe_ok: bool = True,
    probe_error: str = "",
) -> dict[str, Any]:
    """Size a local model for a machine described by the caller.

    No process is started and no weight file is opened. Pass ram and devices
    for a hypothetical PC; tests use that to simulate 16 GB RAM and 6 GB VRAM.
    `runtimes` must name backends the caller has actually verified. A GPU
    without a verified runtime stays on the CPU plan.
    """
    if not probe_ok:
        return _failed_budget(probe_error or "hardware probe failed")
    ram_mb = _mb_from_gb(ram_gb)
    if ram_mb is None:
        return _failed_budget(probe_error or "system RAM could not be read")
    device_rows = [d for d in (devices or []) if isinstance(d, dict)]
    flags = {str(k): bool(v) for k, v in (runtimes or {}).items()}
    device, runtime, vram_mb, why = _choose_execution(device_rows, flags)
    headroom = _ram_headroom_mb(ram_mb)
    if device == "metal":
        usable: int | None = min(int(ram_mb * 0.72), max(0, ram_mb - headroom))
    elif device in ("cuda", "rocm", "vulkan"):
        usable = _usable_vram_mb(vram_mb)
    else:
        usable = None
    if free_ram_gb is None:
        free_mb = max(0, ram_mb - headroom) // 2
        pressure = False
    else:
        try:
            free_mb = max(0, int(round(float(free_ram_gb) * 1024)))
        except (TypeError, ValueError):
            free_mb = 0
        pressure = free_mb < 3072
    kv_mode = _kv_mode_for(device, vram_mb, ram_mb)
    safety = _safety_for(device)
    ideal = _ideal_reference_gb(device, ram_mb=ram_mb, usable_mb=usable, pressure=pressure)
    steps = [g for g in _REFERENCE_STEPS if g <= ideal + 0.05] or [0.8]

    def fits(reference_gb: float, tokens: int, slots: int) -> bool:
        weights = reference_gb * 1024.0
        kv = _kv_mib(tokens, slots, _kv_kib(reference_gb, kv_mode), safety)
        return _weights_fit(
            device=device,
            weights_mb=weights,
            kv_mb=kv,
            usable_mb=usable,
            ram_mb=ram_mb,
            headroom_mb=headroom,
        )

    reference = steps[-1]
    for candidate in steps:
        if fits(candidate, 2048, 1):
            reference = candidate
            break
    cap = _useful_cap(device, reference, ram_mb)
    if pressure:
        cap = min(cap, 4096)
    ladder = [n for n in _CONTEXT_LADDER if n <= cap] or [2048]
    context = 2048
    for tokens in ladder:
        if fits(reference, tokens, 1):
            context = tokens
            break
    profile = _profile_name(device, ram_mb, vram_mb)
    slots_cap = 1
    if (
        not pressure
        and profile == "high_memory_gpu"
        and device in ("cuda", "rocm", "vulkan", "metal")
        and ram_mb >= 48 * 1024
        and (vram_mb or 0) >= 16 * 1024
        and context >= 16384
    ):
        slots_cap = 2
    slots = 1
    if slots_cap >= 2:
        pair_ctx = min(context, 16384)
        one_kv = _kv_mib(pair_ctx, 1, _kv_kib(reference, kv_mode), safety)
        if fits(reference, pair_ctx, 2) and free_mb >= one_kv + 2048:
            context = pair_ctx
            slots = 2
    if device in ("cpu", "npu") or ram_mb <= 20 * 1024 or (vram_mb is not None and vram_mb <= 8 * 1024):
        slots = 1
    offload = "none"
    if device == "npu":
        offload = "npu"
    elif device in ("cuda", "rocm", "vulkan", "metal"):
        weights = reference * 1024.0
        kv = _kv_mib(context, slots, _kv_kib(reference, kv_mode), safety)
        full = usable is not None and weights + kv + _GPU_GRAPH_MB <= usable
        offload = "all" if full else "partial"
    reserve = _vram_reserve_mb(vram_mb) if vram_mb else 0
    sentences = [
        f"Profile {profile}. Designed size: {_class_label(reference)}.",
        f"Context cap: {context}. Sequences: {slots}. RAM headroom: {headroom} MB.",
    ]
    if vram_mb:
        sentences.append(
            f"Discrete VRAM {vram_mb} MB with {reserve} MB held for the driver and desktop."
        )
    if device == "metal" and usable is not None:
        sentences.append(f"Unified working set used for the fit: {usable} MB.")
    if pressure:
        sentences.append(
            f"Free RAM is {free_mb} MB, under the 3072 MB pressure line, so the plan stays on a small model, one sequence, and at most 4096 tokens."
        )
    if why:
        sentences.append(why)
    if device in ("cuda", "rocm") and kv_mode == "q8_0":
        sentences.append("KV cache for this plan is q8_0 on K and V, with flash attention required for the V cache.")
    elif device == "cpu":
        sentences.append("CPU KV keeps K at q8_0 and V at f16. Weights stay mmap'd; mlock is off.")
    if offload == "all":
        sentences.append(
            "The designed model fits on the accelerator with this context. A heavier GGUF keeps only the layers that fit beside the KV cache."
        )
    elif offload == "partial":
        sentences.append("The designed model needs partial layer offload at this context.")
    sentences.append(
        "Context is the largest window in the 2k-32k ladder that fits this design. The training context stays in the GGUF header."
    )
    return _budget_dict(
        device=device,
        runtime=runtime,
        max_concurrent_local_slots=slots,
        context_tokens=context,
        vram_mb=vram_mb,
        ram_mb=ram_mb,
        headroom_mb=headroom,
        notes=" ".join(s.strip() for s in sentences if s.strip()),
        reliable=True,
        profile=profile,
        kv_cache="q8_0" if kv_mode in ("q8_0", "q8_k") else "f16",
        offload=offload,
        reference_gb=reference,
    )


def _snapshot_usable(snap: dict[str, Any] | None) -> bool:
    if not isinstance(snap, dict):
        return False
    probe = str(snap.get("probe") or "")
    if probe in ("pending", "error"):
        return False
    return _mb_from_gb(snap.get("system_ram_gb")) is not None


def _available_ram_gb() -> float | None:
    """Free physical RAM. Failure returns None so the planner uses a conservative estimate."""
    if sys.platform == "win32":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return _gb(stat.ullAvailPhys)
        except Exception:
            return None
        return None
    try:
        text = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        text = ""
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            try:
                return round(float(line.split()[1]) / (1024 * 1024), 2)
            except (IndexError, ValueError):
                return None
    return None


def _vulkan_loader_present() -> bool:
    if shutil.which("vulkaninfo"):
        return True
    if sys.platform == "win32":
        root = os.environ.get("SYSTEMROOT") or r"C:\Windows"
        return Path(root, "System32", "vulkan-1.dll").is_file()
    for candidate in (
        "/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
        "/usr/lib64/libvulkan.so.1",
        "/usr/lib/libvulkan.so.1",
    ):
        if Path(candidate).is_file():
            return True
    return False


def _verified_runtimes(devices: list[dict[str, Any]]) -> dict[str, bool]:
    """Driver and loader checks only. This does not create a GPU context."""
    cuda = any(
        d.get("vendor") == "nvidia" and not d.get("memory_shared") and d.get("source") == "nvidia-smi"
        for d in devices
    )
    rocm = any(d.get("source") == "rocm-smi" and d.get("vendor") == "amd" for d in devices)
    metal = sys.platform == "darwin" and any(d.get("vendor") == "apple" for d in devices)
    geniex = False
    try:
        from agents.geniex_bin import available, hexagon_present

        geniex = bool(available() and hexagon_present(devices))
    except Exception:
        geniex = False
    return {
        "cuda": bool(cuda),
        "rocm": bool(rocm),
        "vulkan": _vulkan_loader_present(),
        "metal": bool(metal),
        "geniex": geniex,
    }


PUBLIC_INFERENCE_BUDGET_KEYS = (
    "device",
    "runtime",
    "context_tokens",
    "max_concurrent_local_slots",
    "headroom_mb",
    "notes",
    "reliable",
)


def public_inference_budget() -> dict[str, Any]:
    """Budget fields for a status payload. No probe and no model load.

    A failure or a non-dict plan returns an empty dict so the caller can
    still answer. The keys are the ones Settings already knows how to show.
    """
    try:
        budget = inference_budget(allow_probe=False)
    except Exception:
        return {}
    if not isinstance(budget, dict):
        return {}
    return {key: budget.get(key) for key in PUBLIC_INFERENCE_BUDGET_KEYS}


def inference_budget(*, allow_probe: bool = True) -> dict[str, Any]:
    """Budget for this machine. Safe when no model is loaded.

    Does not download a runtime or map a weight file. The first call may run
    the existing hardware probe when the cache is empty. `allow_probe=False`
    returns a conservative plan while that probe is still pending.
    """
    try:
        snap = hardware_snapshot(refresh=False)
    except Exception as exc:
        return _failed_budget(f"hardware snapshot failed: {type(exc).__name__}: {exc}")
    if not _snapshot_usable(snap) and allow_probe:
        try:
            snap = detect_hardware(force=False)
        except Exception as exc:
            return _failed_budget(f"hardware probe failed: {type(exc).__name__}: {exc}")
    if not isinstance(snap, dict) or not _snapshot_usable(snap):
        probe = str(snap.get("probe") or "pending") if isinstance(snap, dict) else "unavailable"
        return _failed_budget(f"hardware probe is {probe}")
    try:
        ram_gb = float(snap.get("system_ram_gb") or 0) or None
    except (TypeError, ValueError):
        ram_gb = None
    try:
        devices = [d for d in (snap.get("devices") or []) if isinstance(d, dict)]
        return plan_inference_budget(
            ram_gb=ram_gb,
            free_ram_gb=_available_ram_gb(),
            devices=devices,
            runtimes=_verified_runtimes(devices),
            probe_ok=True,
        )
    except Exception as exc:
        return _failed_budget(f"inference plan failed: {type(exc).__name__}: {exc}")


def clamp_gpu_layers(planned: int, requested: int | None) -> int:
    """Never raise a planned offload. A CPU plan stays at 0."""
    try:
        planned_n = int(planned)
    except (TypeError, ValueError):
        planned_n = 0
    if requested is None:
        return max(0, planned_n)
    try:
        requested_n = int(requested)
    except (TypeError, ValueError):
        return max(0, planned_n)
    if requested_n <= 0 or planned_n <= 0:
        return 0
    if planned_n >= 99:
        return requested_n
    return min(requested_n, planned_n)


def _gguf_skip(data: bytes, index: int, value_type: int, depth: int = 0) -> int:
    if depth > 4 or index < 0 or index > len(data):
        raise ValueError("gguf nest")
    if value_type == 8:
        if index + 8 > len(data):
            raise ValueError("gguf string")
        (length,) = struct.unpack_from("<Q", data, index)
        if length > _GGUF_HINT_LIMIT:
            raise ValueError("gguf string length")
        end = index + 8 + length
        if end > len(data):
            raise ValueError("gguf string end")
        return end
    if value_type == 9:
        if index + 12 > len(data):
            raise ValueError("gguf array")
        elem = struct.unpack_from("<I", data, index)[0]
        count = struct.unpack_from("<Q", data, index + 4)[0]
        if count > 2_000_000:
            raise ValueError("gguf array length")
        cursor = index + 12
        for _ in range(int(count)):
            cursor = _gguf_skip(data, cursor, elem, depth + 1)
        return cursor
    size = _GGUF_SCALARS.get(value_type)
    if size is None:
        raise ValueError("gguf type")
    end = index + size
    if end > len(data):
        raise ValueError("gguf scalar")
    return end


def _gguf_scalar(data: bytes, index: int, value_type: int) -> tuple[int | None, int]:
    if value_type in (4, 5, 10, 11):
        if value_type in (4, 5):
            if index + 4 > len(data):
                raise ValueError("gguf int")
            raw = struct.unpack_from("<i" if value_type == 5 else "<I", data, index)[0]
            return int(raw), index + 4
        if index + 8 > len(data):
            raise ValueError("gguf long")
        raw = struct.unpack_from("<q" if value_type == 11 else "<Q", data, index)[0]
        return int(raw), index + 8
    return None, _gguf_skip(data, index, value_type)


def read_gguf_hint(path: str | Path, *, limit: int = _GGUF_HINT_LIMIT) -> dict[str, int]:
    """Read a few architecture keys from a GGUF header. Does not map tensors."""
    try:
        with Path(path).open("rb") as handle:
            data = handle.read(max(64, int(limit)))
    except OSError:
        return {}
    if len(data) < 24 or data[:4] != b"GGUF":
        return {}
    version = struct.unpack_from("<I", data, 4)[0]
    if version not in (2, 3):
        return {}
    try:
        kv_count = struct.unpack_from("<Q", data, 16)[0]
    except struct.error:
        return {}
    if kv_count > 100_000:
        return {}
    wanted = {
        "block_count": "block_count",
        "attention.head_count_kv": "head_count_kv",
        "attention.head_count": "head_count",
        "attention.key_length": "key_length",
        "embedding_length": "embedding_length",
        "expert_count": "expert_count",
    }
    found: dict[str, int] = {}
    cursor = 24
    for _ in range(int(kv_count)):
        if cursor + 8 > len(data):
            break
        try:
            key_len = struct.unpack_from("<Q", data, cursor)[0]
        except struct.error:
            break
        if key_len > 512 or cursor + 8 + key_len + 4 > len(data):
            break
        key = data[cursor + 8 : cursor + 8 + key_len].decode("utf-8", "replace")
        cursor += 8 + key_len
        value_type = struct.unpack_from("<I", data, cursor)[0]
        cursor += 4
        try:
            value, cursor = _gguf_scalar(data, cursor, value_type)
        except (ValueError, struct.error):
            break
        for suffix, name in wanted.items():
            if key == suffix or key.endswith("." + suffix):
                if value is not None and value > 0:
                    found[name] = int(value)
                break
        if len(found) == len(wanted):
            break
    return found


def _kib_from_hint(hint: dict[str, int], mode: str) -> float | None:
    layers = hint.get("block_count")
    kv_heads = hint.get("head_count_kv")
    key = hint.get("key_length")
    if not key and hint.get("embedding_length") and hint.get("head_count"):
        heads = hint["head_count"]
        if heads > 0:
            key = hint["embedding_length"] // heads
    if not layers or not kv_heads or not key:
        return None
    f16_kib = (layers * kv_heads * key * 4) / 1024.0
    if f16_kib <= 0:
        return None
    if mode == "q8_0":
        return f16_kib * _Q8_OF_F16
    if mode == "q8_k":
        return f16_kib * ((_Q8_OF_F16 + 1.0) / 2.0)
    return f16_kib


def _round_down_ctx(tokens: int) -> int:
    for step in _CONTEXT_LADDER:
        if step <= tokens:
            return step
    return 2048


def plan_local_launch(
    budget: dict[str, Any],
    *,
    model_gb: float | None = None,
    model_path: str | None = None,
    entry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Per-model context and GPU layers inside an existing budget.

    `ngl` 99 means every transformer layer. 0 means CPU. Anything between is a
    partial offload that leaves at least one layer on CPU. A missing or
    unreadable size never receives a full-GPU layer count.
    """
    budget = budget if isinstance(budget, dict) else _failed_budget("missing budget")
    device = str(budget.get("device") or "cpu")
    if not budget.get("reliable"):
        device = "cpu"
    try:
        size = float(model_gb) if model_gb is not None else 0.0
    except (TypeError, ValueError):
        size = 0.0
    if size <= 0 and isinstance(entry, dict):
        try:
            size = float(entry.get("size_gb") or 0)
        except (TypeError, ValueError):
            size = 0.0
    hint: dict[str, int] = {}
    if model_path and str(model_path).lower().endswith(".gguf"):
        hint = read_gguf_hint(model_path)
    ram_mb = budget.get("ram_mb")
    try:
        ram_mb_i = int(ram_mb) if ram_mb else 0
    except (TypeError, ValueError):
        ram_mb_i = 0
    vram_mb = budget.get("vram_mb")
    try:
        vram_mb_i = int(vram_mb) if vram_mb else None
    except (TypeError, ValueError):
        vram_mb_i = None
    headroom = int(budget.get("headroom_mb") or 4096)
    if device == "metal" and ram_mb_i:
        usable = min(int(ram_mb_i * 0.72), max(0, ram_mb_i - headroom))
    elif device in ("cuda", "rocm", "vulkan"):
        usable = _usable_vram_mb(vram_mb_i)
    else:
        usable = None
    kv_mode = "f16" if device == "cpu" and not budget.get("reliable") else _kv_mode_for(device, vram_mb_i, ram_mb_i or 16384)
    if str(budget.get("kv_cache") or "") == "f16" and device in ("cuda", "rocm", "metal"):
        kv_mode = "f16"
    if str(budget.get("kv_cache") or "") == "q8_0" and device in ("cuda", "rocm"):
        kv_mode = "q8_0"
    if device == "cpu" and budget.get("reliable"):
        kv_mode = "q8_k"
    safety = _safety_for(device if budget.get("reliable") else "cpu")
    measured = _kib_from_hint(hint, kv_mode)
    kib = measured if measured is not None else _kv_kib(size or 2.5, kv_mode)
    cap = int(budget.get("context_tokens") or 2048)
    slots = int(budget.get("max_concurrent_local_slots") or 1)
    if slots < 1:
        slots = 1
    notes: list[str] = []
    experts = int(hint.get("expert_count") or 0)
    moe_cpu = bool(experts > 1 and (vram_mb_i or 0) < 24 * 1024)
    if moe_cpu:
        notes.append(
            f"GGUF header reports {experts} experts. Under 24 GB the dense layer estimate is not used; this model stays on CPU."
        )

    def ram_fits(tokens: int, slot_count: int) -> bool:
        """System RAM holds the file once plus KV. VRAM is decided later."""
        if size <= 0 or ram_mb_i <= 0:
            return False
        kv = _kv_mib(tokens, slot_count, kib, safety)
        return ram_mb_i >= headroom + (size * 1024.0) + kv + 768

    context = _round_down_ctx(min(cap, 32768))
    if size > 0 and ram_mb_i > 0:
        while context > 2048 and not ram_fits(context, 1):
            context = _round_down_ctx(context // 2)
        ram_ok = ram_fits(context, 1) or ram_fits(2048, 1)
        if not ram_ok:
            context = 2048
    else:
        ram_ok = False
        context = min(context, 4096)
        notes.append("Model size is unknown, so the launch stays on CPU with a short context.")
    if isinstance(entry, dict) and entry:
        try:
            from agents.local_context import model_max_context

            context = min(context, _round_down_ctx(model_max_context(entry)))
        except Exception:
            pass
    while slots > 1 and size > 0 and not ram_fits(context, slots):
        slots -= 1
    gpu_device = device in ("cuda", "rocm", "vulkan", "metal") and bool(budget.get("reliable")) and not moe_cpu
    layers = int(hint.get("block_count") or 0) or (_assumed_layers(size) if size > 0 else 0)

    def layer_count(slot_count: int) -> tuple[int, float | None, bool]:
        if not gpu_device or not ram_ok or size <= 0 or not usable:
            return 0, None, False
        weights = size * 1024.0
        kv = _kv_mib(context, slot_count, kib, safety)
        if weights + kv + _GPU_GRAPH_MB <= usable:
            return 99, 1.0, True
        room = usable - kv - _GPU_GRAPH_MB
        fraction = room / weights if weights else 0.0
        if room > 256 and fraction >= 0.45 and layers > 1:
            n = int(layers * fraction * 0.90)
            return max(1, min(layers - 1, n)), fraction, False
        return 0, max(0.0, fraction), False

    ngl, fraction, full_gpu = layer_count(slots)
    if ngl <= 0 and slots > 1:
        slots = 1
        ngl, fraction, full_gpu = layer_count(slots)
        notes.append("The extra sequence did not leave a safe GPU layer count, so this file uses one sequence.")
    if ngl > 0 and not full_gpu:
        notes.append(
            f"Partial offload: {ngl} of about {layers} layers. A full GPU load does not fit this file plus KV."
        )
    elif gpu_device and ngl <= 0 and size > 0:
        if ram_ok:
            notes.append("Too little of this file fits beside the KV cache, so GPU layers stay at 0.")
        else:
            notes.append("This file does not fit the RAM headroom at a 2048-token window, so GPU layers stay at 0.")
    if ngl <= 0:
        full_gpu = False
        launch_device = "cpu" if device != "npu" else "npu"
    else:
        launch_device = device
    cache_k = None
    cache_v = None
    flash = None
    if launch_device in ("cuda", "rocm") and ngl > 0:
        flash = "on"
        if kv_mode == "q8_0":
            cache_k = "q8_0"
            cache_v = "q8_0"
    elif launch_device == "vulkan" and ngl > 0:
        flash = "auto"
    elif launch_device == "metal" and ngl > 0:
        flash = "on"
        if kv_mode == "q8_0":
            cache_k = "q8_0"
            cache_v = "q8_0"
    elif launch_device == "cpu" and budget.get("reliable") and size > 0:
        cache_k = "q8_0"
    if device == "npu":
        launch_device = "npu"
        ngl = 0
        slots = 1
        cache_k = None
        cache_v = None
        flash = None
    return {
        "n_ctx": int(context),
        "ngl": int(ngl),
        "n_parallel": int(slots),
        "cache_k": cache_k,
        "cache_v": cache_v,
        "flash_attn": flash,
        "full_gpu": bool(full_gpu),
        "device": launch_device,
        "layers": int(layers),
        "fit_fraction": None if fraction is None else round(float(fraction), 3),
        "notes": " ".join(notes).strip(),
        "budget": dict(budget),
    }
