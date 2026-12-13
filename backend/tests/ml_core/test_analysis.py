from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from py_worker.ml_core.analysis.artifacts import LayerAnalysis, RepresentationPoint, write_analysis_artifact
from py_worker.ml_core.analysis.config import AnalysisConfig
from py_worker.ml_core.analysis.metrics import (
    effective_rank,
    histogram,
    kl_divergence,
    label_centroid_distances,
    label_distribution,
    mean_cosine_drift,
    population_stability_index,
    wasserstein_1d,
)
from py_worker.ml_core.analysis.reducers import linear_cka, pca_2d, reduce_2d


def test_pca_is_deterministic_and_centered():
    values = np.array([[1, 2, 3], [2, 4, 6], [3, 6, 9], [4, 8, 12]], dtype=float)
    first, metadata = pca_2d(values)
    second, _ = reduce_2d(values, "pca", seed=999)
    np.testing.assert_allclose(first, second)
    np.testing.assert_allclose(first.mean(axis=0), [0, 0], atol=1e-10)
    assert metadata["explained_variance_ratio"][0] > 0.99


def test_linear_cka_detects_identical_representation_geometry():
    values = np.array([[1, 0], [0, 1], [1, 1], [2, 1]], dtype=float)
    assert linear_cka(values, values) == pytest.approx(1.0)


def test_effective_rank_is_positive_for_full_rank_matrix():
    # After mean-centering, a 4x4 identity has rank 3.
    values = np.eye(4)
    assert effective_rank(values) == pytest.approx(3.0, abs=1e-6)
    tall = np.array([[1, 0], [0, 1], [1, 1], [2, 1]], dtype=float)
    assert effective_rank(tall) > 1.0


def test_label_distribution_and_centroid_distances():
    labels = ["math", "math", "code", "code"]
    dist = label_distribution(labels)
    assert dist[0]["fraction"] == pytest.approx(0.5)
    matrix = np.array([[1, 0], [1, 0.1], [0, 1], [0.1, 1]], dtype=float)
    pairs = label_centroid_distances(matrix, labels)
    assert pairs
    assert pairs[0]["distance"] > 0.5


def test_distribution_shift_metrics():
    hist = histogram([1, 2, 2, 3], bins=3, value_range=(1.0, 3.0))
    assert sum(hist["counts"]) == 4
    assert kl_divergence([10, 0, 0], [10, 0, 0]) == pytest.approx(0.0, abs=1e-6)
    assert wasserstein_1d([1, 0, 0], [0, 0, 1], hist["edges"]) > 0
    assert population_stability_index([8, 2], [2, 8]) > 0
    left = np.array([[1.0, 0.0], [1.0, 0.0]])
    right = np.array([[0.0, 1.0], [0.0, 1.0]])
    assert mean_cosine_drift(left, right) == pytest.approx(1.0, abs=1e-6)


def test_analysis_config_roundtrips_reference_model():
    config = AnalysisConfig(reference_model_path="/models/base")
    restored = AnalysisConfig.from_dict(config.to_dict())
    assert restored.reference_model_path == "/models/base"


def test_analysis_artifact_schema():
    path = write_analysis_artifact(
        Path(__file__).resolve().parent / "_tmp_representations.json",
        model="model",
        reducer="pca",
        pooling="mean",
        layers=[
            LayerAnalysis(
                0,
                [RepresentationPoint("0", "math", "2+2", 0.0, 1.0)],
                1.0,
                0.1,
                effective_rank=2.5,
                norm_histogram={"bins": [1.0], "counts": [1], "edges": [0.5, 1.5]},
                label_centroid_distances=[],
            )
        ],
        cka=[[1.0]],
        label_distribution=[{"label": "math", "count": 1, "fraction": 1.0}],
        comparison={
            "reference_model": "base",
            "layer_cka": [{"layer": 0, "cka": 0.9}],
            "activation_drift": [{"layer": 0, "drift": 0.1}],
        },
    )
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        assert payload["schema_version"] == 1
        assert payload["layers"][0]["points"][0]["label"] == "math"
        assert payload["layers"][0]["effective_rank"] == 2.5
        assert payload["label_distribution"][0]["label"] == "math"
        assert payload["comparison"]["activation_drift"][0]["drift"] == 0.1
        assert payload["layer_profile"][0]["layer"] == 0
    finally:
        Path(path).unlink(missing_ok=True)
