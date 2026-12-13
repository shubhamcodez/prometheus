from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from py_worker.ml_core.core.artifacts import atomic_write_json


@dataclass
class RepresentationPoint:
    sample_id: str
    label: str
    text: str
    x: float
    y: float

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class LayerAnalysis:
    layer: int
    points: list[RepresentationPoint]
    activation_norm_mean: float
    activation_norm_std: float
    attention_entropy_mean: float | None = None
    effective_rank: float | None = None
    norm_histogram: dict[str, Any] = field(default_factory=dict)
    label_centroid_distances: list[dict[str, Any]] = field(default_factory=list)
    reducer_metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "points": [point.to_dict() for point in self.points],
            "activation_norm_mean": self.activation_norm_mean,
            "activation_norm_std": self.activation_norm_std,
            "attention_entropy_mean": self.attention_entropy_mean,
            "effective_rank": self.effective_rank,
            "norm_histogram": self.norm_histogram,
            "label_centroid_distances": self.label_centroid_distances,
            "reducer_metadata": self.reducer_metadata,
        }


def write_analysis_artifact(
    path: str | Path,
    *,
    model: str,
    reducer: str,
    pooling: str,
    layers: list[LayerAnalysis],
    cka: list[list[float]],
    label_distribution: list[dict[str, Any]] | None = None,
    layer_profile: list[dict[str, Any]] | None = None,
    comparison: dict[str, Any] | None = None,
) -> str:
    destination = Path(path)
    payload: dict[str, Any] = {
        "schema_version": 1,
        "model": model,
        "reducer": reducer,
        "pooling": pooling,
        "layers": [layer.to_dict() for layer in layers],
        "cka": cka,
        "label_distribution": label_distribution or [],
        "layer_profile": layer_profile
        or [
            {
                "layer": layer.layer,
                "activation_norm_mean": layer.activation_norm_mean,
                "activation_norm_std": layer.activation_norm_std,
                "attention_entropy_mean": layer.attention_entropy_mean,
                "effective_rank": layer.effective_rank,
            }
            for layer in layers
        ],
    }
    if comparison:
        payload["comparison"] = comparison
    atomic_write_json(destination, payload)
    return str(destination.resolve())
