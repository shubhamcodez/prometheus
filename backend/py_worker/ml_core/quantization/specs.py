from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class QuantizationBackend(str, Enum):
    GGUF = "gguf"
    OPENVINO = "openvino"
    ONNX = "onnx"
    AWQ = "awq"


class DeviceTarget(str, Enum):
    AUTO = "auto"
    CPU = "cpu"
    NVIDIA_GPU = "nvidia_gpu"
    AMD_GPU = "amd_gpu"
    INTEL_GPU = "intel_gpu"
    APPLE_GPU = "apple_gpu"
    INTEL_NPU = "intel_npu"
    QUALCOMM_NPU = "qualcomm_npu"


@dataclass(frozen=True)
class BackendSpec:
    backend: QuantizationBackend
    name: str
    output_format: str
    supported_bits: tuple[int, ...]
    targets: tuple[DeviceTarget, ...]
    package_hint: str
    description: str
    experimental_targets: tuple[DeviceTarget, ...] = ()


_BACKENDS: dict[QuantizationBackend, BackendSpec] = {
    QuantizationBackend.GGUF: BackendSpec(
        QuantizationBackend.GGUF,
        "GGUF / llama.cpp",
        "gguf",
        (2, 3, 4, 5, 6, 8),
        (
            DeviceTarget.CPU,
            DeviceTarget.NVIDIA_GPU,
            DeviceTarget.AMD_GPU,
            DeviceTarget.INTEL_GPU,
            DeviceTarget.APPLE_GPU,
        ),
        "llama.cpp",
        "Broad CPU/GPU deployment through llama.cpp backends (CUDA, HIP, Metal, Vulkan, SYCL).",
    ),
    QuantizationBackend.OPENVINO: BackendSpec(
        QuantizationBackend.OPENVINO,
        "OpenVINO IR",
        "openvino_ir",
        (4, 8),
        (DeviceTarget.CPU, DeviceTarget.INTEL_GPU, DeviceTarget.INTEL_NPU),
        "pip install optimum[openvino]",
        "Intel CPU, GPU, and supported Core Ultra NPU deployment with NNCF compression.",
    ),
    QuantizationBackend.ONNX: BackendSpec(
        QuantizationBackend.ONNX,
        "ONNX Runtime",
        "onnx",
        (8,),
        (DeviceTarget.CPU, DeviceTarget.QUALCOMM_NPU),
        "pip install optimum[onnxruntime]",
        "INT8 ONNX graph for CPU, or a QNN/HTP recipe for Qualcomm Hexagon NPUs. "
        "Generic ONNX is not enough for NVIDIA/AMD GPUs.",
    ),
    QuantizationBackend.AWQ: BackendSpec(
        QuantizationBackend.AWQ,
        "Activation-aware Weight Quantization",
        "safetensors",
        (4,),
        (DeviceTarget.NVIDIA_GPU,),
        "pip install llm-awq",
        "Calibration-aware 4-bit weights for compatible CUDA inference engines.",
    ),
}


def backend_specs() -> list[BackendSpec]:
    return list(_BACKENDS.values())


def get_backend_spec(backend: QuantizationBackend | str) -> BackendSpec:
    return _BACKENDS[QuantizationBackend(backend)]


# Named GGUF quant types including I-quants that benefit from an importance matrix.
GGUF_QUANT_TYPES: dict[str, int] = {
    "Q2_K": 2,
    "Q3_K_M": 3,
    "Q4_K_M": 4,
    "Q5_K_M": 5,
    "Q6_K": 6,
    "Q8_0": 8,
    "IQ2_XXS": 2,
    "IQ2_XS": 2,
    "IQ3_XXS": 3,
    "IQ3_S": 3,
    "IQ4_XS": 4,
    "IQ4_NL": 4,
}


@dataclass
class QuantizationConfig:
    backend: str = QuantizationBackend.GGUF.value
    target: str = DeviceTarget.CPU.value
    bits: int = 4
    group_size: int = 128
    scheme: str = "symmetric"
    quant_type: str = ""
    use_imatrix: bool = False
    leave_output_tensor: bool = True
    calibration_dataset: str = ""
    llama_cpp_path: str = ""
    model_path: str = ""
    extra_options: dict[str, Any] | None = None

    def validate(self) -> list[str]:
        errors: list[str] = []
        try:
            backend = QuantizationBackend(self.backend)
            spec = get_backend_spec(backend)
        except ValueError:
            return [f"Unknown quantization backend: {self.backend}"]
        try:
            target = DeviceTarget(self.target)
        except ValueError:
            return [f"Unknown deployment target: {self.target}"]
        if target == DeviceTarget.AUTO:
            errors.append("Select a concrete deployment target before quantizing")
        elif target not in spec.targets:
            errors.append(f"{spec.name} does not support target {target.value}")
        if self.bits not in spec.supported_bits:
            errors.append(
                f"{spec.name} supports {', '.join(map(str, spec.supported_bits))}-bit artifacts, "
                f"not {self.bits}-bit"
            )
        if self.group_size not in (-1, 0) and self.group_size < 16:
            errors.append("group_size must be -1/0 (per-channel) or at least 16")
        if self.scheme not in {"symmetric", "asymmetric"}:
            errors.append("scheme must be 'symmetric' or 'asymmetric'")
        if backend == QuantizationBackend.AWQ and not self.calibration_dataset:
            errors.append("AWQ requires a representative calibration dataset")
        if self.quant_type:
            if backend != QuantizationBackend.GGUF:
                errors.append("quant_type is only valid for the GGUF backend")
            elif self.quant_type.upper() not in GGUF_QUANT_TYPES:
                errors.append(
                    f"Unknown GGUF quant_type {self.quant_type!r}; "
                    f"expected one of {', '.join(sorted(GGUF_QUANT_TYPES))}"
                )
            else:
                expected_bits = GGUF_QUANT_TYPES[self.quant_type.upper()]
                if self.bits != expected_bits:
                    errors.append(
                        f"quant_type {self.quant_type.upper()} is {expected_bits}-bit, "
                        f"but bits={self.bits}"
                    )
        if self.use_imatrix:
            if backend != QuantizationBackend.GGUF:
                errors.append("use_imatrix is only supported for GGUF / llama.cpp")
            elif not self.calibration_dataset:
                errors.append("Building an importance matrix requires calibration_dataset")
        quant_upper = (self.quant_type or "").upper()
        if quant_upper.startswith("IQ") and not self.use_imatrix:
            # Soft guidance: I-quants without imatrix still validate, but planners
            # and the Deploy UI auto-enable the checkbox; keep a note via extras.
            extras = dict(self.extra_options or {})
            if extras.get("require_imatrix_for_iq"):
                errors.append(
                    f"{quant_upper} quality benefits from use_imatrix + calibration_dataset"
                )
        return errors

    def require_valid(self) -> None:
        errors = self.validate()
        if errors:
            raise ValueError("; ".join(errors))

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "target": self.target,
            "bits": self.bits,
            "group_size": self.group_size,
            "scheme": self.scheme,
            "quant_type": self.quant_type,
            "use_imatrix": self.use_imatrix,
            "leave_output_tensor": self.leave_output_tensor,
            "calibration_dataset": self.calibration_dataset,
            "llama_cpp_path": self.llama_cpp_path,
            "model_path": self.model_path,
            "extra_options": self.extra_options or {},
        }

    def resolved_gguf_quant_type(self) -> str:
        if self.quant_type:
            return self.quant_type.upper()
        return {2: "Q2_K", 3: "Q3_K_M", 4: "Q4_K_M", 5: "Q5_K_M", 6: "Q6_K", 8: "Q8_0"}[
            self.bits
        ]

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> QuantizationConfig:
        data = data or {}
        valid = cls().__dict__.keys()
        return cls(**{key: value for key, value in data.items() if key in valid})
