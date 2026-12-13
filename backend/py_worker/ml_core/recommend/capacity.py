"""LoRA capacity and rank selection from Engram's information bound.

Engram ("Predicting LoRA size for any dataset") measures a dataset by the
base model's code length

    I_θ(D) = -sum_i log2 P_θ(x_i | x_<i)

and the capacity of one rank-r adapter on an m×n matrix by

    C(r) ≈ 1/(2 ln 2) * E[ sum_{i=1..r} σ_i(Z)^2 ]

with Z_ij standard normal. In the large-matrix limit that expectation is the
Marchenko-Pastur integral they give in closed form. For r much smaller than
min(m, n) it collapses to

    C(r) ≈ r (sqrt(m) + sqrt(n))^2 / (2 ln 2)

At full rank it recovers mn / (2 ln 2), about 378k bits for a 512×1024
matrix, which matches the figure in the article.

A full transformer is not the sum of those matrices. Engram measured
super-additive depth curves on Qwen3.5-0.8B: about 1.5 bits per LoRA
parameter for one layer and about 3.29 for 24 MLP layers, against a
single-matrix theory near 1.30 bits/parameter. This module applies that
published ratio on top of the per-matrix law. The curve was not remeasured
for every architecture here, so callers should keep a capacity band.

The rank they ship is the smallest rank whose capacity covers 95% of the
dataset. Supported ranks are the powers of two this application's LoRA
control can store.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


SUPPORTED_RANKS: tuple[int, ...] = (1, 2, 4, 8, 16, 32, 64, 128)
COVERAGE = 0.95

# Published bits/parameter anchors. Theory is the single-matrix low-rank
# figure Engram quotes next to the 24-layer measurement (1.30). The 1-layer
# and 24-layer numbers are measured infinite-training capacities.
_THEORY_BPP = 1.30
_ONE_LAYER_BPP = 1.50
_DEEP_BPP = 3.29
_DEEP_LAYERS = 24
_ONE_LAYER_RATIO = _ONE_LAYER_BPP / _THEORY_BPP
_DEEP_RATIO = _DEEP_BPP / _THEORY_BPP

# Use the linear low-rank formula only while r is a small fraction of the
# shorter side. Past that, the singular-value tail matters and the
# Marchenko-Pastur curve is the one Engram tells you to solve.
_LOW_RANK_FRACTION = 0.05


def information_bits(total_nats: float) -> float:
    """Convert a sum of natural-log token NLLs into bits. I = NLL / ln 2."""
    if total_nats < 0:
        raise ValueError("negative log-likelihood cannot be negative")
    return total_nats / math.log(2)


def information_bits_from_mean(n_tokens: float, mean_nats: float) -> float:
    """I_θ(D) when every token has the same mean NLL."""
    if n_tokens < 0 or mean_nats < 0:
        raise ValueError("token count and mean NLL must be non-negative")
    return information_bits(n_tokens * mean_nats)


def low_rank_capacity(rank: int, rows: int, cols: int) -> float:
    """C(r) ≈ r (sqrt(m) + sqrt(n))^2 / (2 ln 2), in bits."""
    if rank < 0 or rows <= 0 or cols <= 0:
        raise ValueError("rank must be non-negative and the matrix must be non-empty")
    usable = min(rank, rows, cols)
    edge = (math.sqrt(rows) + math.sqrt(cols)) ** 2
    return usable * edge / (2.0 * math.log(2))


def full_rank_capacity(rows: int, cols: int) -> float:
    """Wilks limit quoted by Engram: mn / (2 ln 2) bits."""
    if rows <= 0 or cols <= 0:
        raise ValueError("matrix dimensions must be positive")
    return rows * cols / (2.0 * math.log(2))


def _ordered(rows: int, cols: int) -> tuple[int, int, float]:
    """Return (shorter, longer, γ) with γ = shorter/longer ≤ 1."""
    short, long = (rows, cols) if rows <= cols else (cols, rows)
    return short, long, short / long


def _rank_fraction(phi: float, gamma: float) -> float:
    """Share of singular values kept at angle φ. Engram's r(φ) / m."""
    root = math.sqrt(gamma)
    if phi >= math.pi - 1e-9:
        angle = math.pi / 2.0
    else:
        ratio = (1.0 - root) / (1.0 + root)
        angle = math.atan(ratio * math.tan(phi / 2.0))
    numer = (1.0 + gamma) * phi - 2.0 * root * math.sin(phi) - 2.0 * (1.0 - gamma) * angle
    return numer / (2.0 * math.pi * gamma)


def _phi_for_rank(rank: int, short: int, gamma: float) -> float:
    """Solve r(φ) = rank. φ is monotone on (0, π]."""
    if rank >= short:
        return math.pi - 1e-9
    target = rank / short
    low = 1e-8
    high = math.pi - 1e-9
    for _ in range(60):
        mid = 0.5 * (low + high)
        if _rank_fraction(mid, gamma) < target:
            low = mid
        else:
            high = mid
    return high


def marchenko_pastur_capacity(rank: int, rows: int, cols: int) -> float:
    """C(r) from Engram's closed form φ ↦ (r(φ), C(φ))."""
    if rank < 0 or rows <= 0 or cols <= 0:
        raise ValueError("rank must be non-negative and the matrix must be non-empty")
    if rank == 0:
        return 0.0
    short, long, gamma = _ordered(rows, cols)
    phi = _phi_for_rank(min(rank, short), short, gamma)
    fraction = (phi - math.sin(phi) * math.cos(phi)) / math.pi
    return full_rank_capacity(short, long) * fraction


def matrix_capacity(rank: int, rows: int, cols: int) -> float:
    """Low-rank line when r is small, otherwise the Marchenko-Pastur curve."""
    if rank <= 0:
        return 0.0
    short = min(rows, cols)
    if rank <= max(1, int(_LOW_RANK_FRACTION * short)):
        return low_rank_capacity(rank, rows, cols)
    return marchenko_pastur_capacity(rank, rows, cols)


def joint_multiplier(n_layers: int, n_matrices: int) -> float:
    """Depth correction from Engram's measured full-network curve.

    One matrix stays on the single-matrix law (multiplier 1). Several matrices
    in one layer use the 1-layer ratio (1.5 / 1.30). By 24 layers the ratio
    is 3.29 / 1.30. Depth past 24 is only a short extrapolation.
    """
    if n_matrices <= 1:
        return 1.0
    layers = max(1, n_layers)
    t = math.log(layers) / math.log(_DEEP_LAYERS)
    t = min(1.15, max(0.0, t))
    return _ONE_LAYER_RATIO + (_DEEP_RATIO - _ONE_LAYER_RATIO) * t


@dataclass(frozen=True)
class MatrixShape:
    name: str
    rows: int
    cols: int


def adapter_parameters(shapes: tuple[MatrixShape, ...] | list[MatrixShape], rank: int, layers: int) -> int:
    """Trainable LoRA parameters: one A (r×n) and one B (m×r) per matrix per layer."""
    per_layer = sum(rank * (shape.rows + shape.cols) for shape in shapes)
    return max(1, layers) * per_layer


def transformer_capacity(
    rank: int,
    shapes: tuple[MatrixShape, ...] | list[MatrixShape],
    layers: int,
) -> float:
    """Sum of per-matrix capacities, scaled by the published depth curve."""
    if not shapes:
        return 0.0
    raw = sum(matrix_capacity(rank, shape.rows, shape.cols) for shape in shapes)
    return raw * max(1, layers) * joint_multiplier(layers, len(shapes) * max(1, layers))


def select_rank(
    capacity_at: callable,
    information: float,
    ranks: tuple[int, ...] = SUPPORTED_RANKS,
    coverage: float = COVERAGE,
) -> tuple[int | None, bool]:
    """Smallest supported rank with C(r) >= coverage * I.

    Returns (rank, fits). fits is false when even the largest rank is short,
    in which case rank is that largest value so the control still has a number.
    """
    if information <= 0:
        return (ranks[0] if ranks else None), True
    target = coverage * information
    chosen = None
    for rank in ranks:
        if capacity_at(rank) >= target:
            chosen = rank
            break
    if chosen is None:
        return (ranks[-1] if ranks else None), False
    return chosen, True


def bits_per_parameter(capacity: float, parameters: int) -> float:
    if parameters <= 0:
        return 0.0
    return capacity / parameters
