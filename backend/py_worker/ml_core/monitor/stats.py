"""Qt-free system hardware telemetry collector (CPU, RAM, NVIDIA GPU, NPU, TPU)."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class SystemStats:
    cpu_percent: float = 0.0
    ram_used_gb: float = 0.0
    ram_total_gb: float = 0.0
    gpu_available: bool = False
    gpu_name: str = ""
    gpu_util_percent: float = 0.0
    gpu_mem_used_gb: float = 0.0
    gpu_mem_total_gb: float = 0.0
    gpu_temp_c: float = 0.0
    npu_available: bool = False
    npu_name: str = ""
    npu_util_percent: float = 0.0
    npu_mem_used_gb: float = 0.0
    npu_mem_shared_gb: float = 0.0
    tpu_available: bool = False
    tpu_name: str = ""
    tpu_util_percent: float = 0.0
    tpu_mem_used_gb: float = 0.0
    tpu_mem_total_gb: float = 0.0
    tpu_detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class StatsCollector:
    """Collects system stats. NVML is initialized once per process."""

    _nvml_initialized = False
    _gpu_handle = None

    @classmethod
    def _init_nvml(cls) -> None:
        if cls._nvml_initialized:
            return
        try:
            import pynvml

            pynvml.nvmlInit()
            cls._gpu_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            cls._nvml_initialized = True
        except Exception:
            cls._nvml_initialized = False
            cls._gpu_handle = None

    @classmethod
    def shutdown_nvml(cls) -> None:
        if not cls._nvml_initialized:
            return
        try:
            import pynvml

            pynvml.nvmlShutdown()
        except Exception:
            pass
        cls._nvml_initialized = False
        cls._gpu_handle = None

    @classmethod
    def collect(cls) -> SystemStats:
        stats = SystemStats()
        try:
            import psutil

            stats.cpu_percent = float(psutil.cpu_percent(interval=None))
            mem = psutil.virtual_memory()
            stats.ram_used_gb = mem.used / (1024**3)
            stats.ram_total_gb = mem.total / (1024**3)
        except Exception:
            pass

        cls._init_nvml()
        if cls._gpu_handle is not None:
            try:
                import pynvml

                stats.gpu_available = True
                name = pynvml.nvmlDeviceGetName(cls._gpu_handle)
                if isinstance(name, bytes):
                    name = name.decode("utf-8", errors="replace")
                stats.gpu_name = str(name)
                util = pynvml.nvmlDeviceGetUtilizationRates(cls._gpu_handle)
                stats.gpu_util_percent = float(util.gpu)
                mem_info = pynvml.nvmlDeviceGetMemoryInfo(cls._gpu_handle)
                stats.gpu_mem_used_gb = mem_info.used / (1024**3)
                stats.gpu_mem_total_gb = mem_info.total / (1024**3)
                try:
                    stats.gpu_temp_c = float(
                        pynvml.nvmlDeviceGetTemperature(
                            cls._gpu_handle, pynvml.NVML_TEMPERATURE_GPU
                        )
                    )
                except Exception:
                    stats.gpu_temp_c = 0.0
            except Exception:
                stats.gpu_available = False

        from py_worker.ml_core.monitor.npu import NpuCollector
        from py_worker.ml_core.monitor.tpu import TpuCollector

        npu = NpuCollector.collect()
        stats.npu_available = npu.available
        stats.npu_name = npu.name
        stats.npu_util_percent = npu.util_percent
        stats.npu_mem_used_gb = npu.mem_used_gb
        stats.npu_mem_shared_gb = npu.mem_shared_gb

        tpu = TpuCollector.collect()
        stats.tpu_available = tpu.available
        stats.tpu_name = tpu.name
        stats.tpu_util_percent = tpu.util_percent
        stats.tpu_mem_used_gb = tpu.mem_used_gb
        stats.tpu_mem_total_gb = tpu.mem_total_gb
        stats.tpu_detail = tpu.detail
        return stats
