"""Rectified scaling law for fine-tune dataset size.

Lin et al., ICML 2024, define the law (their Equation 7) as

    L(D) = B / (D_l + D^β) + E

and drop the outer exponent used by earlier scaling laws. Inverting for the
smallest D that reaches a target loss L* > E gives

    D* = (B / (L* - E) - D_l) ^ (1/β)

when that quantity is positive. D* = 0 when the checkpoint is already at or
below L* with no extra data. There is no finite D* when L* <= E.

The paper fits B, E, D_l, and β to validation loss, per model and per task,
on FLAN, WMT19, and Gigaword. It does not publish those fits for the
checkpoints in this app, and it does not treat benchmark accuracy as loss.
Accuracy enters here only as a prior on how much downstream data pretraining
already covers (D_l) and, when the user sets a target score, as a monotone
stand-in for where the current and target losses sit. Sample counts are
therefore ranges, wider when the score is missing or taken from a different
checkpoint than the one being fine-tuned.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


# Fractional excess-loss cuts used when the user does not set a target score.
# "Excess" is L(D) - E, the gap that remains above the irreducible floor.
MINIMUM_EXCESS_REMAINING = 0.80
RECOMMENDED_EXCESS_REMAINING = 0.50

# Loss-prior anchors. These are not fitted losses from Lin et al.
# L_weak is a high token-level loss (about 4 bits) for unfamiliar text.
# Engram's published datasets land around 1–4 bits/token, which is the same
# band once converted with ln 2.
LOSS_WEAK_NATS = 2.8
LOSS_CURVE_POWER = 1.5
# Capability c=0.4 is the reference point where the size prior is unscaled.
CAPABILITY_REFERENCE = 0.40


@dataclass(frozen=True)
class ScalingUncertainty:
    """Relative knobs for one evidence grade."""

    beta_delta: float
    scale_low: float
    scale_high: float
    capability_pad: float


EVIDENCE_UNCERTAINTY: dict[str, ScalingUncertainty] = {
    "published": ScalingUncertainty(0.05, 0.60, 1.60, 0.02),
    "text_sibling": ScalingUncertainty(0.08, 0.50, 2.00, 0.05),
    "base_model": ScalingUncertainty(0.10, 0.45, 2.20, 0.06),
    "user_eval": ScalingUncertainty(0.05, 0.70, 1.40, 0.03),
    "insufficient": ScalingUncertainty(0.15, 0.30, 3.00, 0.0),
}


def rectified_loss(data_size: float, b_param: float, prelearned: float, beta: float, floor: float) -> float:
    """Equation 7. data_size is the fine-tune set size D."""
    if data_size < 0 or prelearned <= 0 or beta <= 0 or b_param <= 0:
        raise ValueError("scaling parameters must be positive and D must be non-negative")
    return b_param / (prelearned + data_size**beta) + floor


def required_samples(
    target_loss: float,
    b_param: float,
    prelearned: float,
    beta: float,
    floor: float,
) -> float | None:
    """Invert Equation 7. None means the target is at or below the floor E."""
    if prelearned <= 0 or beta <= 0 or b_param <= 0:
        raise ValueError("scaling parameters must be positive")
    gap = target_loss - floor
    if gap <= 0:
        return None
    inner = b_param / gap - prelearned
    if inner <= 0:
        return 0.0
    return inner ** (1.0 / beta)


def samples_for_excess_fraction(
    prelearned: float,
    beta: float,
    remaining: float,
) -> float:
    """D that leaves `remaining` of the excess loss L(0) - E.

    Because L(D) - E = (L(0) - E) * D_l / (D_l + D^β), the dataset size that
    keeps a fixed fraction of the excess does not depend on B or E.
    """
    if not 0 < remaining < 1:
        raise ValueError("remaining excess fraction must be between 0 and 1")
    if prelearned <= 0 or beta <= 0:
        raise ValueError("D_l and beta must be positive")
    return (prelearned * (1.0 - remaining) / remaining) ** (1.0 / beta)


def transition_size(prelearned: float, b_param: float, floor: float, beta: float) -> float:
    """Dataset size at the pre-power / power inflection in Theorem 3.3.

    The paper's log-log inflection is x0 = log(D_l^2 + B D_l / E) / (2β),
    so D0 = exp(x0).
    """
    if prelearned <= 0 or b_param <= 0 or floor <= 0 or beta <= 0:
        raise ValueError("scaling parameters must be positive")
    inside = prelearned**2 + b_param * prelearned / floor
    return inside ** (1.0 / (2.0 * beta))


def capability(score: float, chance: float) -> float:
    """Map accuracy to the fraction of the non-chance headroom already achieved."""
    span = 1.0 - chance
    if span <= 1e-6:
        return 0.0
    raw = (score - chance) / span
    return min(0.995, max(0.0, raw))


def capability_factor(score_capability: float) -> float:
    """Scale D_l so a stronger prior means more pre-learned downstream data."""
    value = min(0.97, max(0.0, score_capability))
    return ((0.25 + value) / (0.25 + CAPABILITY_REFERENCE)) ** 2


def reference_prelearned(params_billion: float) -> float:
    """D_l at capability 0.4, before the domain multiplier.

    7B is anchored at 3,000 equivalent downstream examples so that fractional
    loss cuts land in the 10^2–10^6 sample window Lin et al. actually studied.
    Smaller models get a smaller prior, with a mild power so a 0.5B model is
    not hundreds of times smaller.
    """
    params = max(0.3, params_billion)
    return 3000.0 * (params / 7.0) ** 0.55


def floor_loss(domain_floor: float, params_billion: float) -> float:
    """Irreducible loss E. Larger models get a slightly lower floor."""
    params = max(0.3, params_billion)
    scaled = domain_floor * (7.0 / params) ** 0.08
    return min(1.2, max(0.35, scaled))


def loss_from_capability(score_capability: float, floor: float) -> float:
    """Monotone prior from capability to validation loss. Not a fitted NLL."""
    value = min(0.995, max(0.0, score_capability))
    return floor + (LOSS_WEAK_NATS - floor) * (1.0 - value) ** LOSS_CURVE_POWER


def loss_from_score(score: float, chance: float, floor: float) -> float:
    return loss_from_capability(capability(score, chance), floor)


def b_from_initial_loss(initial_loss: float, floor: float, prelearned: float) -> float:
    """Choose B so L(0) equals the loss prior. L(0) = B / D_l + E."""
    excess = initial_loss - floor
    if excess <= 0 or prelearned <= 0:
        raise ValueError("initial loss must sit strictly above the floor")
    return excess * prelearned


def nice_step(value: float) -> int:
    magnitude = max(value, 1.0)
    if magnitude < 100:
        return 10
    if magnitude < 1_000:
        return 50
    if magnitude < 10_000:
        return 100
    if magnitude < 100_000:
        return 1_000
    return 5_000


def nice_ceil(value: float) -> int:
    if value <= 0:
        return 0
    step = nice_step(value)
    return int(math.ceil(value / step) * step)


def nice_floor(value: float) -> int:
    if value <= 0:
        return 0
    step = nice_step(value)
    return int(math.floor(value / step) * step)
