"""Turn the benchmark grid, scaling law, and LoRA capacity into one recommendation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from py_worker.ml_core.recommend.capacity import (
    COVERAGE,
    SUPPORTED_RANKS,
    MatrixShape,
    adapter_parameters,
    information_bits_from_mean,
    select_rank,
    transformer_capacity,
)
from py_worker.ml_core.recommend.dataset_stats import DatasetCount, count_training_source
from py_worker.ml_core.recommend.grid import (
    Architecture,
    ModelSpec,
    collect_saved_scores,
    infer_model,
    load_grid,
    resolve_architecture,
    resolve_score,
)
from py_worker.ml_core.recommend.scaling import (
    EVIDENCE_UNCERTAINTY,
    MINIMUM_EXCESS_REMAINING,
    RECOMMENDED_EXCESS_REMAINING,
    ScalingUncertainty,
    b_from_initial_loss,
    capability,
    capability_factor,
    floor_loss,
    loss_from_capability,
    loss_from_score,
    nice_ceil,
    nice_floor,
    reference_prelearned,
    required_samples,
    samples_for_excess_fraction,
    transition_size,
)


_BITS_BAND = {
    "published": (0.75, 1.35),
    "user_eval": (0.80, 1.25),
    "text_sibling": (0.60, 1.60),
    "base_model": (0.55, 1.70),
    "insufficient": (0.40, 2.50),
}
_TOKEN_BAND = (0.50, 2.00)
_CAPACITY_BAND = 0.25
_INSUFFICIENT_CAPABILITIES = (0.15, 0.40, 0.75)
_POINT_CAPABILITY = 0.40

_EVIDENCE_LABEL = {
    "published": "published instruct score",
    "text_sibling": "text-model score of the same size, not a VL eval",
    "base_model": "base-model score, not the instruct checkpoint",
    "user_eval": "evaluation run in this app",
    "insufficient": "no public score stored",
}


@dataclass(frozen=True)
class TrainingAdvice:
    summary: str
    tooltip: str
    minimum: int | None = 0
    minimum_low: int = 0
    minimum_high: int | None = None
    recommended: int | None = None
    recommended_low: int | None = None
    recommended_high: int | None = None
    dataset_examples: int | None = None
    dataset_status: str = "unknown"
    lora_rank: int | None = None
    lora_alpha: int | None = None
    lora_fits: bool = True
    evidence: str = ""
    score: float | None = None


def advise(
    family: str,
    size: str,
    domain_id: str,
    *,
    target_accuracy: float = 0.0,
    user_scores: dict[str, float] | None = None,
    model_path: str = "",
    model_label: str = "",
    runs_root: Path | None = None,
    use_saved_evals: bool = True,
    dataset_path: str = "",
    dataset_preset_id: str = "",
    dataset_hf_id: str = "",
    bundled_only: bool = False,
    use_lora: bool = False,
    target_modules: list[str] | None = None,
    measured_mean_nats: float | None = None,
    measured_tokens: int | None = None,
) -> TrainingAdvice:
    """Recommend dataset size, then LoRA rank when a local dataset can be counted."""
    grid = load_grid()
    try:
        spec = grid.model(family, size)
        domain = grid.domain(domain_id)
    except KeyError as exc:
        return TrainingAdvice(summary=str(exc), tooltip=grid.notes)

    saved: dict[str, float] = {}
    if use_saved_evals:
        saved = collect_saved_scores(
            model_path,
            model_label,
            spec.repo_id,
            runs_root=runs_root,
        )
    merged = dict(saved)
    if user_scores:
        for task_id, score in user_scores.items():
            merged[task_id] = _direct_fraction(score)

    resolved = resolve_score(spec, domain, merged)
    uncertainty = EVIDENCE_UNCERTAINTY.get(resolved.evidence, EVIDENCE_UNCERTAINTY["insufficient"])
    target = _clean_target(target_accuracy)
    current = _POINT_CAPABILITY if resolved.score is None else capability(resolved.score, resolved.chance)
    floor = floor_loss(domain.floor_nats, spec.params_billion)
    point_prelearned = _prelearned(spec, domain, current, 1.0)
    point_beta = domain.beta

    minimum, minimum_low, minimum_high = _size_band(
        spec,
        domain,
        current,
        uncertainty,
        resolved.evidence,
        target=None if target is None else _midpoint_score(resolved.score, resolved.chance, target, current),
        remaining=MINIMUM_EXCESS_REMAINING,
        floor=floor,
        chance=resolved.chance,
    )
    recommended, recommended_low, recommended_high = _size_band(
        spec,
        domain,
        current,
        uncertainty,
        resolved.evidence,
        target=target,
        remaining=RECOMMENDED_EXCESS_REMAINING,
        floor=floor,
        chance=resolved.chance,
    )

    counted = count_training_source(
        dataset_path,
        dataset_preset_id,
        dataset_hf_id,
        bundled_only,
    )
    status = _dataset_status(counted.examples, minimum, recommended)
    architecture = resolve_architecture(spec, model_path)
    lora = _lora_plan(
        architecture,
        target_modules,
        counted,
        mean_nats=_mean_nats(current, floor, measured_mean_nats),
        measured=measured_mean_nats is not None,
        measured_tokens=measured_tokens,
        evidence=resolved.evidence,
    )

    summary = _summary(
        spec,
        domain.name,
        resolved.score,
        resolved.chance,
        resolved.benchmark,
        resolved.evidence,
        target,
        minimum,
        minimum_low,
        minimum_high,
        recommended,
        recommended_low,
        recommended_high,
        counted,
        status,
        use_lora,
        lora,
        point_prelearned,
        point_beta,
        floor,
        current,
    )
    return TrainingAdvice(
        summary=summary,
        tooltip=_tooltip(grid.notes),
        minimum=minimum,
        minimum_low=minimum_low,
        minimum_high=minimum_high,
        recommended=recommended,
        recommended_low=recommended_low,
        recommended_high=recommended_high,
        dataset_examples=counted.examples,
        dataset_status=status,
        lora_rank=lora.rank,
        lora_alpha=lora.alpha,
        lora_fits=lora.fits,
        evidence=resolved.evidence,
        score=resolved.score,
    )


def infer_family_size(*texts: str) -> tuple[str, str] | None:
    spec = infer_model(*texts)
    if spec is None:
        return None
    return spec.family, spec.size


@dataclass(frozen=True)
class _LoraPlan:
    rank: int | None = None
    rank_low: int | None = None
    rank_high: int | None = None
    alpha: int | None = None
    fits: bool = True
    fits_high: bool = True
    information: float | None = None
    information_low: float | None = None
    information_high: float | None = None
    measured: bool = False
    detail: str = ""


def _lora_plan(
    architecture: Architecture,
    target_modules: list[str] | None,
    counted: DatasetCount,
    *,
    mean_nats: float,
    measured: bool,
    measured_tokens: int | None,
    evidence: str,
) -> _LoraPlan:
    tokens = measured_tokens if measured_tokens is not None else counted.tokens
    if tokens is None or tokens <= 0 or mean_nats <= 0:
        return _LoraPlan(detail="LoRA rank is computed once a local dataset can be counted.")
    shapes, unknown = _shapes(architecture, target_modules)
    if not shapes:
        return _LoraPlan(detail="LoRA rank needs at least one known linear module.")

    band = _BITS_BAND.get(evidence, _BITS_BAND["insufficient"])
    if measured:
        band = (0.95, 1.05)
    token_low, token_high = (1.0, 1.0) if measured_tokens is not None else _TOKEN_BAND
    if not counted.tokens_are_estimated and measured_tokens is None:
        token_low, token_high = (1.0, 1.0)
    information = information_bits_from_mean(tokens, mean_nats)
    information_low = information_bits_from_mean(tokens * token_low, mean_nats * band[0])
    information_high = information_bits_from_mean(tokens * token_high, mean_nats * band[1])

    def capacity_at(rank: int, scale: float = 1.0) -> float:
        return transformer_capacity(rank, shapes, architecture.layers) * scale

    rank, fits = select_rank(capacity_at, information)
    rank_low, _fits_low = select_rank(lambda rank: capacity_at(rank, 1.0 + _CAPACITY_BAND), information_low)
    rank_high, fits_high = select_rank(
        lambda rank: capacity_at(rank, max(0.05, 1.0 - _CAPACITY_BAND)),
        information_high,
    )
    alpha = None if rank is None else min(256, max(1, 2 * rank))
    detail = _lora_detail(
        architecture,
        shapes,
        unknown,
        rank,
        rank_low,
        rank_high,
        alpha,
        fits,
        fits_high,
        information,
        measured,
        counted.tokens_are_estimated,
    )
    return _LoraPlan(
        rank=rank,
        rank_low=rank_low,
        rank_high=rank_high,
        alpha=alpha,
        fits=fits,
        fits_high=fits_high,
        information=information,
        information_low=information_low,
        information_high=information_high,
        measured=measured,
        detail=detail,
    )


def _shapes(
    architecture: Architecture,
    target_modules: list[str] | None,
) -> tuple[tuple[MatrixShape, ...], tuple[str, ...]]:
    requested = [item.strip() for item in (target_modules or []) if item and item.strip()]
    names = requested or list(architecture.default_modules())
    shapes: list[MatrixShape] = []
    unknown: list[str] = []
    for name in names:
        try:
            rows, cols = architecture.module_shape(name)
        except KeyError:
            unknown.append(name)
            continue
        shapes.append(MatrixShape(name, rows, cols))
    if not shapes:
        for name in architecture.default_modules():
            rows, cols = architecture.module_shape(name)
            shapes.append(MatrixShape(name, rows, cols))
    return tuple(shapes), tuple(unknown)


def _mean_nats(current: float, floor: float, measured_mean_nats: float | None) -> float:
    if measured_mean_nats is not None:
        return max(0.0, measured_mean_nats)
    return loss_from_capability(current, floor)


def _direct_fraction(score: float) -> float:
    value = score / 100.0 if score > 1.0 else score
    return min(1.0, max(0.0, value))


def _clean_target(target_accuracy: float) -> float | None:
    if target_accuracy <= 0:
        return None
    if target_accuracy > 1.0:
        target_accuracy = target_accuracy / 100.0
    return min(1.0, target_accuracy)


def _midpoint_score(
    score: float | None,
    chance: float,
    target: float,
    current_capability: float,
) -> float:
    current_score = chance + current_capability * (1.0 - chance) if score is None else score
    if target <= current_score:
        return current_score
    return 0.5 * (current_score + target)


def _prelearned(spec: ModelSpec, domain, score_capability: float, scale: float) -> float:
    base = reference_prelearned(spec.params_billion) * domain.prelearned_factor
    return base * capability_factor(score_capability) * scale


def _capabilities(evidence: str, current: float, uncertainty: ScalingUncertainty) -> tuple[float, ...]:
    if evidence == "insufficient":
        return _INSUFFICIENT_CAPABILITIES
    pad = uncertainty.capability_pad
    return (
        min(0.97, max(0.0, current - pad)),
        current,
        min(0.97, max(0.0, current + pad)),
    )


def _size_band(
    spec: ModelSpec,
    domain,
    current: float,
    uncertainty: ScalingUncertainty,
    evidence: str,
    *,
    target: float | None,
    remaining: float,
    floor: float,
    chance: float,
) -> tuple[int | None, int, int | None]:
    """Return (point, low, high). high is None when some corners have no finite D*."""
    point = _one_size(spec, domain, current, 1.0, domain.beta, target, remaining, floor, chance)
    samples: list[float] = []
    unbounded = False
    betas = (
        max(0.25, domain.beta - uncertainty.beta_delta),
        domain.beta,
        domain.beta + uncertainty.beta_delta,
    )
    scales = (uncertainty.scale_low, 1.0, uncertainty.scale_high)
    for score_capability in _capabilities(evidence, current, uncertainty):
        for scale in scales:
            for beta in betas:
                value = _one_size(
                    spec,
                    domain,
                    score_capability,
                    scale,
                    beta,
                    target,
                    remaining,
                    floor,
                    chance,
                )
                if value is None:
                    unbounded = True
                else:
                    samples.append(value)
    if point is None:
        low = nice_floor(min(samples)) if samples else 0
        return None, low, None
    low = nice_floor(min(samples)) if samples else nice_floor(point)
    high = None if unbounded else nice_ceil(max(samples)) if samples else nice_ceil(point)
    shown = nice_ceil(point)
    if high is not None:
        high = max(high, shown)
    low = min(low, shown)
    return shown, low, high


def _one_size(
    spec: ModelSpec,
    domain,
    score_capability: float,
    scale: float,
    beta: float,
    target: float | None,
    remaining: float,
    floor: float,
    chance: float,
) -> float | None:
    prelearned = _prelearned(spec, domain, score_capability, scale)
    if target is None:
        return samples_for_excess_fraction(prelearned, beta, remaining)
    initial = loss_from_capability(score_capability, floor)
    if target >= 0.999:
        return None
    target_loss = loss_from_score(target, chance, floor)
    if target_loss >= initial:
        return 0.0
    b_param = b_from_initial_loss(initial, floor, prelearned)
    return required_samples(target_loss, b_param, prelearned, beta, floor)


def _dataset_status(examples: int | None, minimum: int | None, recommended: int | None) -> str:
    if examples is None or minimum is None:
        return "unknown"
    if recommended is None:
        return "meets_minimum" if examples >= minimum else "below_minimum"
    if examples < minimum:
        return "below_minimum"
    if examples < recommended:
        return "meets_minimum"
    return "meets_recommended"


def _summary(
    spec: ModelSpec,
    domain_name: str,
    score: float | None,
    chance: float,
    benchmark: str,
    evidence: str,
    target: float | None,
    minimum: int,
    minimum_low: int,
    minimum_high: int | None,
    recommended: int | None,
    recommended_low: int | None,
    recommended_high: int | None,
    counted: DatasetCount,
    status: str,
    use_lora: bool,
    lora: _LoraPlan,
    prelearned: float,
    beta: float,
    floor: float,
    current: float,
) -> str:
    lines = [
        _prior_sentence(spec, domain_name, score, benchmark, evidence),
        _size_sentence(
            "Minimum",
            minimum,
            minimum_low,
            minimum_high,
            "about a 20% cut in excess loss" if target is None else "halfway from the prior to the target",
        ),
        _size_sentence(
            "Recommended",
            recommended,
            recommended_low,
            recommended_high,
            "about a 50% cut in excess loss" if target is None else "the inverted law at the target",
        ),
    ]
    if target is not None:
        lines.append(f"Target accuracy {target:.1%}.")
        if score is not None and target <= score:
            lines.append("The prior already meets that target.")
        elif recommended is None:
            lines.append("That target is at or below the estimated loss floor, so there is no finite dataset size.")
    else:
        lines.append("Set a target accuracy to aim at a score instead of a fixed loss cut.")
    lines.append(_dataset_sentence(counted, status, minimum, recommended))
    lines.append(_lora_sentence(use_lora, lora))
    lines.append(_law_sentence(prelearned, beta, floor, current))
    return "\n".join(part for part in lines if part)


def _prior_sentence(
    spec: ModelSpec,
    domain_name: str,
    score: float | None,
    benchmark: str,
    evidence: str,
) -> str:
    head = f"{spec.family_name} {spec.size} on {domain_name}."
    how = _EVIDENCE_LABEL.get(evidence, evidence)
    if score is None:
        return f"{head} {how.capitalize()}, so this is a wide estimate."
    metric = benchmark or "the benchmark"
    return f"{head} Prior {score:.1%} on {metric} ({how})."


def _size_sentence(
    label: str,
    point: int | None,
    low: int | None,
    high: int | None,
    meaning: str,
) -> str:
    if point is None:
        return f"{label}: no finite size ({meaning})."
    if high is None:
        return f"{label} {point:,} examples, and the upper end is unbounded ({meaning}). Range starts at {low:,}."
    return f"{label} {point:,} examples (range {low:,}–{high:,}, {meaning})."


def _dataset_sentence(
    counted: DatasetCount,
    status: str,
    minimum: int,
    recommended: int | None,
) -> str:
    if counted.examples is None:
        note = counted.note or "Add a local JSONL or JSON dataset to check it against these sizes."
        return note
    count = f"This dataset has {counted.examples:,} examples."
    if status == "unknown":
        extra = f" {counted.note}" if counted.note else ""
        return f"{count}{extra}"
    if minimum == 0 and recommended == 0:
        verdict = "No extra examples are required for this target."
    elif status == "below_minimum":
        verdict = f"It is short of the minimum ({minimum:,})."
    elif status == "meets_minimum":
        if recommended is None:
            verdict = "It clears the minimum. The recommended size is not finite for this target."
        else:
            verdict = f"It clears the minimum and is still under the recommended {recommended:,}."
    else:
        verdict = "It meets the recommended size."
    extra = f" {counted.note}" if counted.note else ""
    return f"{count} {verdict}{extra}"


def _lora_sentence(use_lora: bool, plan: _LoraPlan) -> str:
    if plan.rank is None:
        return plan.detail
    prefix = "LoRA rank set to" if use_lora else "If you turn LoRA on, use rank"
    span = ""
    if plan.rank_low is not None and plan.rank_high is not None and plan.rank_low != plan.rank_high:
        span = f" Uncertainty spans ranks {plan.rank_low}–{plan.rank_high}."
    short = ""
    if not plan.fits or not plan.fits_high:
        short = " The largest supported rank may still be short of 95% of the information, so full fine-tuning has more room."
    return f"{prefix} {plan.rank}.{span}{short} {plan.detail}"


def _lora_detail(
    architecture: Architecture,
    shapes: tuple[MatrixShape, ...],
    unknown: tuple[str, ...],
    rank: int | None,
    rank_low: int | None,
    rank_high: int | None,
    alpha: int | None,
    fits: bool,
    fits_high: bool,
    information: float,
    measured: bool,
    tokens_estimated: bool,
) -> str:
    del rank_low, rank_high, fits, fits_high
    if rank is None or alpha is None:
        return ""
    params = adapter_parameters(shapes, rank, architecture.layers)
    modules = ", ".join(f"{shape.name} {shape.rows}×{shape.cols}" for shape in shapes)
    source = "measured token NLL" if measured else "a loss prior times an estimated token count"
    if tokens_estimated and not measured:
        source += " (about 4 characters per token)"
    unknown_note = f" Ignored unknown modules: {', '.join(unknown)}." if unknown else ""
    return (
        f"Information is about {_format_bits(information)} under {source}, not a full forward pass. "
        f"Smallest supported rank with capacity at {COVERAGE:.0%} of that information. "
        f"Each adapted matrix gets A ({rank}×n) and B (m×{rank}) on {architecture.layers} layers: {modules}. "
        f"{params:,} trainable parameters. Alpha {alpha} (= 2×rank).{unknown_note}"
    )


def _law_sentence(prelearned: float, beta: float, floor: float, current: float) -> str:
    try:
        initial = loss_from_capability(current, floor)
        b_param = b_from_initial_loss(initial, floor, prelearned)
        transition = transition_size(prelearned, b_param, floor, beta)
    except ValueError:
        transition = None
    transition_note = ""
    if transition is not None and 100 <= transition <= 5_000_000:
        transition_note = f" The pre-power transition sits near {nice_ceil(transition):,} examples."
    return (
        "Sizes come from inverting the rectified scaling law. "
        "Benchmark scores set the pre-learned-data prior; they are not validation loss."
        + transition_note
    )


def _format_bits(bits: float) -> str:
    if bits >= 8 * 1024 * 1024:
        return f"{bits / (8 * 1024 * 1024):.1f} MB ({bits:,.0f} bits)"
    if bits >= 8 * 1024:
        return f"{bits / (8 * 1024):.1f} KB ({bits:,.0f} bits)"
    return f"{bits:,.0f} bits"


def _tooltip(grid_notes: str) -> str:
    return (
        "Lin et al. 2024, Equation 7: L(D) = B / (D_l + D^β) + E, inverted for D*. "
        "They fit B, E, D_l, and β on validation loss for FLAN, WMT19, and Gigaword, "
        "and they removed the outer exponent used by earlier scaling laws. "
        "Those fits are not published for these checkpoints, so D_l and β here are "
        "transferred priors. Accuracy only moves D_l and, when you set a target, "
        "a monotone stand-in for loss. "
        "Engram sizes one LoRA matrix by C(r) ≈ r (sqrt(m) + sqrt(n))^2 / (2 ln 2) "
        "when rank is low, and by the Marchenko-Pastur expectation otherwise. "
        "The full network multiplies that sum by the depth curve measured on "
        "Qwen3.5-0.8B (about 1.5 bits/parameter at one layer and 3.29 at 24 layers). "
        "Rank is the smallest of 1, 2, 4, 8, 16, 32, 64, 128 with C(r) ≥ 0.95 I. "
        "Engram fixed alpha at 256 so rank would not change the step size; this app "
        "keeps alpha = 2×rank. Information defaults to a token estimate because a "
        "forward pass is optional. "
        + grid_notes
    )


def supported_lora_ranks() -> tuple[int, ...]:
    return SUPPORTED_RANKS
