"""Alignment and distribution-shift metrics for representation analysis."""

from __future__ import annotations

from typing import Any

import numpy as np


def histogram(
    values: Any,
    *,
    bins: int = 24,
    value_range: tuple[float, float] | None = None,
) -> dict[str, Any]:
    array = np.asarray(values, dtype=np.float64).ravel()
    if array.size == 0:
        return {"bins": [], "counts": [], "edges": []}
    lo, hi = value_range if value_range is not None else (float(array.min()), float(array.max()))
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        hi = lo + 1.0
    counts, edges = np.histogram(array, bins=bins, range=(lo, hi))
    centers = ((edges[:-1] + edges[1:]) / 2.0).tolist()
    return {
        "bins": centers,
        "counts": counts.astype(int).tolist(),
        "edges": edges.tolist(),
    }


def effective_rank(matrix: Any, *, eps: float = 1e-12) -> float:
    """Soft effective rank from singular-value entropy (Roy & Vetterli)."""
    values = np.asarray(matrix, dtype=np.float64)
    if values.ndim != 2 or min(values.shape) == 0:
        return 0.0
    centered = values - values.mean(axis=0, keepdims=True)
    singular = np.linalg.svd(centered, compute_uv=False)
    power = np.square(singular)
    total = float(power.sum())
    if total <= eps:
        return 0.0
    probs = power / total
    probs = probs[probs > eps]
    entropy = float(-(probs * np.log(probs)).sum())
    return float(np.exp(entropy))


def label_distribution(labels: list[str]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for label in labels:
        key = str(label or "unlabeled")
        counts[key] = counts.get(key, 0) + 1
    total = max(sum(counts.values()), 1)
    return [
        {"label": label, "count": count, "fraction": count / total}
        for label, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


def label_centroid_distances(matrix: Any, labels: list[str]) -> list[dict[str, Any]]:
    """Pairwise cosine distances between class centroids in representation space."""
    values = np.asarray(matrix, dtype=np.float64)
    groups: dict[str, list[np.ndarray]] = {}
    for index, label in enumerate(labels):
        groups.setdefault(str(label or "unlabeled"), []).append(values[index])
    if len(groups) < 2:
        return []
    centroids: dict[str, np.ndarray] = {}
    for label, rows in groups.items():
        centroid = np.mean(np.stack(rows), axis=0)
        norm = float(np.linalg.norm(centroid))
        centroids[label] = centroid / norm if norm > 1e-12 else centroid
    names = sorted(centroids)
    pairs: list[dict[str, Any]] = []
    for i, left in enumerate(names):
        for right in names[i + 1 :]:
            cosine = float(np.dot(centroids[left], centroids[right]))
            pairs.append(
                {
                    "left": left,
                    "right": right,
                    "cosine": cosine,
                    "distance": float(1.0 - cosine),
                }
            )
    pairs.sort(key=lambda item: -item["distance"])
    return pairs


def mean_cosine_drift(left: Any, right: Any) -> float:
    """1 - cosine similarity of mean activations (activation drift)."""
    a = np.asarray(left, dtype=np.float64).mean(axis=0)
    b = np.asarray(right, dtype=np.float64).mean(axis=0)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-12:
        return 0.0
    return float(1.0 - np.dot(a, b) / denom)


def kl_divergence(p_counts: Any, q_counts: Any, *, eps: float = 1e-12) -> float:
    """KL(P || Q) over two aligned histograms."""
    p = np.asarray(p_counts, dtype=np.float64).ravel()
    q = np.asarray(q_counts, dtype=np.float64).ravel()
    if p.shape != q.shape or p.size == 0:
        return 0.0
    p = p + eps
    q = q + eps
    p = p / p.sum()
    q = q / q.sum()
    return float(np.sum(p * np.log(p / q)))


def wasserstein_1d(p_counts: Any, q_counts: Any, edges: Any) -> float:
    """Approximate 1D Wasserstein distance between histograms."""
    p = np.asarray(p_counts, dtype=np.float64).ravel()
    q = np.asarray(q_counts, dtype=np.float64).ravel()
    bounds = np.asarray(edges, dtype=np.float64).ravel()
    if p.shape != q.shape or p.size == 0 or bounds.size != p.size + 1:
        return 0.0
    p = p / max(p.sum(), 1e-12)
    q = q / max(q.sum(), 1e-12)
    centers = (bounds[:-1] + bounds[1:]) / 2.0
    cdf_p = np.cumsum(p)
    cdf_q = np.cumsum(q)
    widths = np.diff(bounds)
    return float(np.sum(np.abs(cdf_p - cdf_q) * widths))


def population_stability_index(
    expected_counts: Any, actual_counts: Any, *, eps: float = 1e-12
) -> float:
    """PSI between two aligned categorical/binned distributions."""
    expected = np.asarray(expected_counts, dtype=np.float64).ravel()
    actual = np.asarray(actual_counts, dtype=np.float64).ravel()
    if expected.shape != actual.shape or expected.size == 0:
        return 0.0
    expected = expected + eps
    actual = actual + eps
    expected = expected / expected.sum()
    actual = actual / actual.sum()
    return float(np.sum((actual - expected) * np.log(actual / expected)))
