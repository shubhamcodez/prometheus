from __future__ import annotations

import math
import shutil
from pathlib import Path

from py_worker.ml_core.training.curves import continue_cumulative, ema, series, smoothed_last, write_training_figures


def test_ema_matches_a_constant_series():
    for value in ema([1.5, 1.5, 1.5]):
        assert math.isclose(value, 1.5)
    assert ema([]) == []


def test_ema_starts_on_the_first_value_and_follows_recent_steps():
    assert ema([2.0, 0.0])[0] == 2.0
    fell = ema([1.0] * 40 + [0.0] * 40)
    rose = ema([0.0] * 40 + [1.0] * 40)
    assert fell[-1] < 0.5
    assert rose[-1] > 0.5


def test_continue_cumulative_stitches_a_resumed_counter():
    assert continue_cumulative([10, 20, 30, 5, 15]) == [10, 20, 30, 35, 45]


def test_series_keeps_training_steps_only():
    history = [
        {"loss": 1.0, "mean_token_accuracy": 0.5, "step": 1},
        {"eval_loss": 0.2, "eval_mean_token_accuracy": 0.9, "step": 1},
        {"loss": 0.5, "mean_token_accuracy": 0.8, "step": 2},
        {"train_loss": 0.75, "step": 2},
        {"loss": float("nan"), "step": 3},
    ]
    steps, values = series(history, "loss")
    assert steps == [1.0, 2.0]
    assert values == [1.0, 0.5]
    assert smoothed_last(history, "mean_token_accuracy") == ema([0.5, 0.8])[-1]


def test_write_training_figures_pngs():
    root = Path(__file__).resolve().parent / "_curve_probe"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir()
    history = []
    for step in range(1, 41):
        history.append(
            {
                "loss": 2.0 / step + 0.2 * math.sin(step),
                "mean_token_accuracy": 0.55 + 0.01 * step / 40,
                "entropy": 1.2 - 0.01 * step,
                "grad_norm": 0.4 + (1.8 if step % 7 == 0 else 0.2),
                "learning_rate": 2e-4 * (1 - step / 40),
                "num_tokens": step * 5000,
                "step": step,
            }
        )
    try:
        paths = write_training_figures(history, root, max_grad_norm=1.0, title="probe")
        names = {path.name for path in paths}
        assert names == {
            "loss.png",
            "token_accuracy.png",
            "entropy.png",
            "grad_norm.png",
            "learning_rate.png",
            "training_curves.png",
        }
        for path in paths:
            assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        assert write_training_figures([], root) == []
    finally:
        shutil.rmtree(root, ignore_errors=True)
