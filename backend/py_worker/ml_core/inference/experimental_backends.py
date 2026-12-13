"""Stubs for backends that are documented but not first-class in Inferna.

BitNet (1.58-bit) and Apple MLX can be excellent on specific hardware, but Inferna's
portable path for Apple Silicon is llama.cpp Metal + GGUF. These stubs exist so the
planner/UI can mention them without shipping broken integrations.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExperimentalBackend:
    id: str
    name: str
    status: str
    reason: str
    preferred_alternative: str


EXPERIMENTAL_BACKENDS: tuple[ExperimentalBackend, ...] = (
    ExperimentalBackend(
        id="bitnet",
        name="BitNet",
        status="stub",
        reason=(
            "BitNet 1.58-bit kernels are not wired into Inferna serve/quantize. "
            "Use a GGUF I-quant (e.g. IQ4_XS with imatrix) on llama.cpp instead."
        ),
        preferred_alternative="llamacpp+gguf",
    ),
    ExperimentalBackend(
        id="mlx",
        name="MLX",
        status="stub",
        reason=(
            "MLX is excellent on Apple Silicon but is not a first-class Inferna engine. "
            "Use llama.cpp with the Metal backend (target=apple_gpu) for GGUF serving."
        ),
        preferred_alternative="llamacpp+metal",
    ),
)


def experimental_backend_notes() -> list[str]:
    return [f"{item.name}: {item.reason}" for item in EXPERIMENTAL_BACKENDS]


def get_experimental_backend(backend_id: str) -> ExperimentalBackend | None:
    for item in EXPERIMENTAL_BACKENDS:
        if item.id == backend_id:
            return item
    return None
