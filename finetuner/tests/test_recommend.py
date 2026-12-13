"""Dataset-size and LoRA-rank recommendations."""

from __future__ import annotations

import json
import math

import pytest

from finetuner.core.hf_trending import FEATURED_MODELS
from finetuner.core.job import ProjectConfig
from finetuner.recommend.advice import advise
from finetuner.recommend.capacity import (
    full_rank_capacity,
    information_bits,
    joint_multiplier,
    low_rank_capacity,
    marchenko_pastur_capacity,
    select_rank,
)
from finetuner.recommend.dataset_stats import count_path
from finetuner.recommend.grid import infer_model, load_grid, resolve_architecture
from finetuner.recommend.scaling import rectified_loss, required_samples


def test_rectified_law_inverts_and_rejects_the_floor():
    b_param, prelearned, beta, floor = 1200.0, 500.0, 0.8, 0.5
    data_size = 2000.0
    loss = rectified_loss(data_size, b_param, prelearned, beta, floor)
    assert required_samples(loss, b_param, prelearned, beta, floor) == pytest.approx(data_size)
    assert required_samples(floor, b_param, prelearned, beta, floor) is None
    harder = required_samples(loss - 0.05, b_param, prelearned, beta, floor)
    assert harder is not None and harder > data_size
    already = rectified_loss(0.0, b_param, prelearned, beta, floor)
    assert required_samples(already + 0.1, b_param, prelearned, beta, floor) == 0.0


def test_low_rank_capacity_matches_engram_v_proj():
    # 512×1024 value projection: about 1.40 bits per LoRA parameter, 378k bits at full rank.
    capacity = low_rank_capacity(1, 512, 1024)
    assert capacity / (512 + 1024) == pytest.approx(1.40, abs=0.02)
    assert full_rank_capacity(512, 1024) == pytest.approx(378_000, rel=0.01)
    assert marchenko_pastur_capacity(1, 512, 1024) == pytest.approx(capacity, rel=0.05)
    assert information_bits(math.log(2)) == pytest.approx(1.0)


def test_depth_curve_uses_published_anchors():
    assert joint_multiplier(1, 1) == 1.0
    assert joint_multiplier(1, 3) == pytest.approx(1.5 / 1.30, rel=0.01)
    assert joint_multiplier(24, 72) == pytest.approx(3.29 / 1.30, rel=0.01)
    assert joint_multiplier(28, 196) > joint_multiplier(24, 72)


def test_rank_is_smallest_that_covers_95_percent():
    def capacity(rank: int) -> float:
        return 1000.0 * rank

    assert select_rank(capacity, 999 / 0.95, (1, 2, 4, 8)) == (1, True)
    assert select_rank(capacity, 3999 / 0.95, (1, 2, 4, 8)) == (4, True)
    assert select_rank(capacity, 100_000, (1, 2, 4)) == (4, False)


def test_grid_covers_featured_models_and_every_domain():
    grid = load_grid()
    assert set(grid.domains) == {
        "mathematics",
        "science",
        "computer_science",
        "reasoning",
        "finance",
        "optimization",
        "safety",
    }
    for model in grid.models:
        assert set(model.scores) == set(grid.domains)
    for featured in FEATURED_MODELS:
        found = infer_model(featured.repo_id, featured.name, featured.params)
        assert found is not None, featured.repo_id
        assert found.repo_id == featured.repo_id


def test_qwen25_7b_math_uses_published_gsm8k_prior():
    advice = advise("qwen2.5", "7B", "mathematics", use_saved_evals=False)
    assert advice.score == pytest.approx(0.916)
    assert advice.evidence == "published"
    assert advice.minimum >= 1_000
    assert advice.recommended is not None
    assert advice.recommended > advice.minimum
    assert "GSM8K" in advice.summary
    assert "91.6%" in advice.summary


def test_user_eval_replaces_public_score_and_shrinks_the_first_step():
    published = advise("qwen2.5", "7B", "mathematics", use_saved_evals=False)
    measured = advise(
        "qwen2.5",
        "7B",
        "mathematics",
        user_scores={"gsm8k": 0.50},
        use_saved_evals=False,
    )
    assert measured.evidence == "user_eval"
    assert measured.score == pytest.approx(0.50)
    assert measured.minimum < published.minimum


def test_saved_results_override_the_grid(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    payload = {
        "results": [
            {
                "model_name": "Qwen2.5 7B",
                "model_identifier": "Qwen/Qwen2.5-7B-Instruct",
                "eval_results": [
                    {"task_id": "gsm8k", "task_name": "GSM8K", "score": 40.0, "metric": "acc"}
                ],
            }
        ]
    }
    (run / "results.json").write_text(json.dumps(payload), encoding="utf-8")
    advice = advise(
        "qwen2.5",
        "7B",
        "mathematics",
        model_label="Qwen/Qwen2.5-7B-Instruct",
        runs_root=tmp_path,
    )
    assert advice.score == pytest.approx(0.40)
    assert advice.evidence == "user_eval"


def test_missing_score_widens_the_range():
    known = advise("qwen2.5", "7B", "mathematics", use_saved_evals=False)
    unknown = advise("qwen3", "0.6B", "mathematics", use_saved_evals=False)
    assert unknown.evidence == "insufficient"
    assert unknown.recommended_high and unknown.recommended_low
    assert known.recommended_high and known.recommended_low
    unknown_span = unknown.recommended_high / max(unknown.recommended_low, 1)
    known_span = known.recommended_high / max(known.recommended_low, 1)
    assert unknown_span > known_span


def test_target_below_the_prior_needs_no_extra_samples():
    advice = advise(
        "qwen2.5",
        "7B",
        "mathematics",
        target_accuracy=0.5,
        use_saved_evals=False,
    )
    assert advice.minimum == 0
    assert advice.recommended == 0
    assert "already meets" in advice.summary


def test_perfect_target_has_no_finite_recommendation():
    advice = advise(
        "qwen2.5",
        "7B",
        "mathematics",
        target_accuracy=1,
        use_saved_evals=False,
    )
    assert advice.recommended is None
    assert "no finite" in advice.summary


def test_dataset_shortfall_and_lora_rank(tmp_path):
    path = tmp_path / "tiny.jsonl"
    rows = [{"instruction": "Add 1 and 1.", "output": "2"} for _ in range(12)]
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    counted = count_path(path)
    assert counted.examples == 12
    assert counted.tokens and counted.tokens > 0

    short = advise(
        "qwen2.5",
        "7B",
        "mathematics",
        dataset_path=str(path),
        use_lora=True,
        use_saved_evals=False,
    )
    assert short.dataset_examples == 12
    assert short.dataset_status == "below_minimum"
    assert short.lora_rank == 1
    assert short.lora_alpha == 2
    assert "short of the minimum" in short.summary
    assert "q_proj" in short.summary

    large = advise(
        "qwen2.5",
        "0.5B",
        "finance",
        measured_tokens=80_000_000,
        measured_mean_nats=2.5,
        use_lora=True,
        use_saved_evals=False,
    )
    assert large.lora_rank is not None
    assert large.lora_rank >= 8


def test_local_config_overrides_catalog_shapes(tmp_path):
    model = tmp_path / "model"
    model.mkdir()
    (model / "config.json").write_text(
        json.dumps(
            {
                "hidden_size": 64,
                "intermediate_size": 128,
                "num_hidden_layers": 2,
                "num_attention_heads": 4,
                "num_key_value_heads": 2,
                "head_dim": 16,
                "model_type": "qwen2",
            }
        ),
        encoding="utf-8",
    )
    spec = load_grid().model("qwen2.5", "7B")
    architecture = resolve_architecture(spec, str(model))
    assert architecture.hidden == 64
    assert architecture.layers == 2
    assert architecture.source == "local config.json"


def test_recommendation_fields_round_trip():
    config = ProjectConfig()
    config.training.recommend_family = "qwen2.5"
    config.training.recommend_size = "7B"
    config.training.recommend_domain = "finance"
    config.training.target_performance = 0.7
    config.training.lora_auto_rank = False
    restored = ProjectConfig.from_dict(config.to_dict())
    assert restored.training.recommend_domain == "finance"
    assert restored.training.target_performance == pytest.approx(0.7)
    assert restored.training.lora_auto_rank is False


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.mark.ui
def test_training_tab_shows_sample_and_lora_advice(app):
    from finetuner.ui.training_tab import TrainingTab

    tab = TrainingTab(ProjectConfig())
    assert "Minimum" in tab.sample_advice.text()
    assert "Recommended" in tab.sample_advice.text()
    index = tab.domain_combo.findData("mathematics")
    tab.family_combo.setCurrentIndex(tab.family_combo.findData("qwen2.5"))
    tab.size_combo.setCurrentIndex(tab.size_combo.findData("7B"))
    tab.domain_combo.setCurrentIndex(index)
    assert "Mathematics" in tab.sample_advice.text()
    assert "Minimum" in tab.sample_advice.text()
    assert tab.config.training.recommend_domain == "mathematics"
    assert tab.config.training.recommend_size == "7B"
