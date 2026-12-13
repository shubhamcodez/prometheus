"""Model compression and deployment-target planning."""

from py_worker.ml_core.quantization.specs import (
    DeviceTarget,
    QuantizationBackend,
    QuantizationConfig,
    backend_specs,
)

__all__ = ["DeviceTarget", "QuantizationBackend", "QuantizationConfig", "backend_specs"]
