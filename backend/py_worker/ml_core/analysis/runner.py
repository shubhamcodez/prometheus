from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import numpy as np

from py_worker.ml_core.analysis.artifacts import LayerAnalysis, RepresentationPoint, write_analysis_artifact
from py_worker.ml_core.analysis.config import AnalysisConfig
from py_worker.ml_core.analysis.metrics import (
    effective_rank,
    histogram,
    kl_divergence,
    label_centroid_distances,
    label_distribution,
    mean_cosine_drift,
    wasserstein_1d,
)
from py_worker.ml_core.analysis.reducers import linear_cka, reduce_2d
from py_worker.ml_core.training.common import load_raw_dataset


def _text_and_label(row: dict[str, Any], index: int) -> tuple[str, str]:
    del index
    text = next(
        (str(row[key]) for key in ("text", "prompt", "question", "instruction") if row.get(key)),
        str(row),
    )
    label = next(
        (
            str(row[key])
            for key in ("topic", "subject", "domain", "category", "label")
            if row.get(key)
        ),
        "unlabeled",
    )
    return text, label


def _load_causal_lm(model_path: str):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    model = AutoModelForCausalLM.from_pretrained(
        model_path,
        torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
        device_map="auto" if torch.cuda.is_available() else None,
        trust_remote_code=True,
    )
    model.eval()
    return model, tokenizer


def _release_model(model) -> None:
    import gc

    import torch

    del model
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def _extract_representations(
    model_path: str,
    samples: list[tuple[str, str]],
    config: AnalysisConfig,
    log: Callable[[str], None] | None = None,
    *,
    collect_nll: bool = False,
) -> tuple[dict[int, list[np.ndarray]], dict[int, list[float]], list[float]]:
    import torch

    model, tokenizer = _load_causal_lm(model_path)
    device = next(model.parameters()).device
    layer_vectors: dict[int, list[np.ndarray]] = {}
    attention_entropy: dict[int, list[float]] = {}
    nll_values: list[float] = []
    count = len(samples)

    for index, (text, _label) in enumerate(samples):
        encoded = tokenizer(
            text, return_tensors="pt", truncation=True, max_length=config.max_length
        )
        encoded = {key: value.to(device) for key, value in encoded.items()}
        try:
            with torch.inference_mode():
                output = model(
                    **encoded,
                    output_hidden_states=True,
                    output_attentions=config.include_attention_entropy,
                    return_dict=True,
                )
        except (NotImplementedError, ValueError) as exc:
            if not config.include_attention_entropy:
                raise
            if log and index == 0:
                log(f"Attention tensors unavailable for this architecture ({exc}); continuing.")
            with torch.inference_mode():
                output = model(
                    **encoded,
                    output_hidden_states=True,
                    output_attentions=False,
                    return_dict=True,
                )
        if collect_nll:
            labels = encoded["input_ids"].clone()
            with torch.inference_mode():
                loss_output = model(**encoded, labels=labels, return_dict=True)
            nll_values.append(float(loss_output.loss.detach().float().cpu()))
        hidden_states = output.hidden_states
        selected_layers = config.layers or sorted(
            {0, len(hidden_states) // 2, len(hidden_states) - 1}
        )
        for layer in selected_layers:
            resolved = layer if layer >= 0 else len(hidden_states) + layer
            if not 0 <= resolved < len(hidden_states):
                raise ValueError(f"Layer {layer} is outside 0..{len(hidden_states) - 1}")
            values = hidden_states[resolved][0].float()
            pooled = values[-1] if config.pooling == "last" else values.mean(dim=0)
            layer_vectors.setdefault(resolved, []).append(pooled.cpu().numpy())
            attentions = getattr(output, "attentions", None)
            if attentions and resolved > 0 and resolved - 1 < len(attentions):
                attention = attentions[resolved - 1][0].float().clamp_min(1e-9)
                entropy = -(attention * attention.log()).sum(dim=-1).mean().item()
                attention_entropy.setdefault(resolved, []).append(entropy)
        if log and (index + 1) % 10 == 0:
            log(f"Representation extraction ({Path(model_path).name}): {index + 1}/{count}")

    _release_model(model)
    return layer_vectors, attention_entropy, nll_values


def _build_comparison(
    model_path: str,
    reference_path: str,
    primary_vectors: dict[int, list[np.ndarray]],
    primary_nll: list[float],
    samples: list[tuple[str, str]],
    config: AnalysisConfig,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    if log:
        log(f"Comparing against reference model: {reference_path}")
    ref_vectors, _ref_entropy, ref_nll = _extract_representations(
        reference_path, samples, config, log, collect_nll=True
    )

    shared_layers = sorted(set(primary_vectors) & set(ref_vectors))
    layer_cka = []
    activation_drift = []
    for layer in shared_layers:
        left = np.stack(primary_vectors[layer])
        right = np.stack(ref_vectors[layer])
        layer_cka.append({"layer": layer, "cka": linear_cka(left, right)})
        activation_drift.append({"layer": layer, "drift": mean_cosine_drift(left, right)})

    all_nll = primary_nll + ref_nll
    value_range = (min(all_nll), max(all_nll)) if all_nll else (0.0, 1.0)
    primary_hist = histogram(primary_nll, bins=20, value_range=value_range)
    ref_hist = histogram(ref_nll, bins=20, value_range=value_range)
    return {
        "reference_model": reference_path,
        "model": model_path,
        "layer_cka": layer_cka,
        "activation_drift": activation_drift,
        "perplexity": {
            "bins": primary_hist["bins"],
            "edges": primary_hist["edges"],
            "model_counts": primary_hist["counts"],
            "reference_counts": ref_hist["counts"],
            "model_mean_nll": float(np.mean(primary_nll)) if primary_nll else None,
            "reference_mean_nll": float(np.mean(ref_nll)) if ref_nll else None,
            "kl_model_vs_reference": kl_divergence(
                primary_hist["counts"], ref_hist["counts"]
            ),
            "wasserstein": wasserstein_1d(
                primary_hist["counts"], ref_hist["counts"], primary_hist["edges"]
            ),
        },
    }


def analyze_model(
    model_path: str,
    dataset_path: str,
    output_dir: str,
    config: AnalysisConfig | None = None,
    log: Callable[[str], None] | None = None,
) -> str:
    config = config or AnalysisConfig()
    config.require_valid()

    dataset = load_raw_dataset(dataset_path)
    count = min(len(dataset), config.max_samples)
    if count < 2:
        raise ValueError("Representation analysis requires at least two samples")
    samples = [_text_and_label(dataset[index], index) for index in range(count)]
    labels = [label for _text, label in samples]

    reference = str(config.reference_model_path or "").strip()
    compare = bool(reference) and Path(reference).resolve() != Path(model_path).resolve()
    if reference and not compare and log:
        log("Reference model matches the analysis model; skipping comparison.")

    layer_vectors, attention_entropy, primary_nll = _extract_representations(
        model_path, samples, config, log, collect_nll=compare
    )

    analyses: list[LayerAnalysis] = []
    matrices: list[np.ndarray] = []
    for layer, vectors in sorted(layer_vectors.items()):
        matrix = np.stack(vectors)
        matrices.append(matrix)
        points_2d, metadata = reduce_2d(
            matrix, config.reducer, seed=config.seed, perplexity=config.perplexity
        )
        norms = np.linalg.norm(matrix, axis=1)
        points = [
            RepresentationPoint(
                sample_id=str(index),
                label=samples[index][1],
                text=samples[index][0][:500],
                x=float(points_2d[index, 0]),
                y=float(points_2d[index, 1]),
            )
            for index in range(count)
        ]
        entropy = attention_entropy.get(layer, [])
        analyses.append(
            LayerAnalysis(
                layer=layer,
                points=points,
                activation_norm_mean=float(norms.mean()),
                activation_norm_std=float(norms.std()),
                attention_entropy_mean=float(np.mean(entropy)) if entropy else None,
                effective_rank=effective_rank(matrix),
                norm_histogram=histogram(norms, bins=20),
                label_centroid_distances=label_centroid_distances(matrix, labels),
                reducer_metadata=metadata,
            )
        )

    cka = [[linear_cka(left, right) for right in matrices] for left in matrices]
    layer_profile = [
        {
            "layer": layer.layer,
            "activation_norm_mean": layer.activation_norm_mean,
            "activation_norm_std": layer.activation_norm_std,
            "attention_entropy_mean": layer.attention_entropy_mean,
            "effective_rank": layer.effective_rank,
        }
        for layer in analyses
    ]

    comparison = None
    if compare:
        try:
            comparison = _build_comparison(
                model_path,
                reference,
                layer_vectors,
                primary_nll,
                samples,
                config,
                log,
            )
        except Exception as exc:
            if log:
                log(f"Reference comparison skipped: {exc}")

    destination = Path(output_dir) / "representations.json"
    if log:
        log(f"Representation analysis saved to {destination}")
    return write_analysis_artifact(
        destination,
        model=model_path,
        reducer=config.reducer,
        pooling=config.pooling,
        layers=analyses,
        cka=cka,
        label_distribution=label_distribution(labels),
        layer_profile=layer_profile,
        comparison=comparison,
    )
