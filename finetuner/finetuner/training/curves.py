"""Training-curve smoothing and PNG figures for SFT runs.

Each logged loss and token accuracy is one optimizer step (one gradient-accumulation
window). The displayed trend is a bias-corrected exponential moving average with
time constant ``1 / (1 - EMA_BETA)`` steps, about 50 optimizer steps at the default
beta. That is the same kind of smoothing a training dashboard applies. An average
from step 0 is not used, because early loss would dominate the number.
"""

from __future__ import annotations

import math
from pathlib import Path

EMA_BETA = 0.98

_BG = "#FFFFFF"
_AX = "#FAFAF9"
_INK = "#1C1917"
_MUTED = "#A8A29E"
_GRID = "#E7E5E4"
_CLIP = "#78716C"

# One accent per metric so the set reads as a family.
_LOSS = "#C2410C"
_ACC = "#0F766E"
_ENTROPY = "#6D28D9"
_GRAD = "#B45309"
_LR = "#1D4ED8"
_TOKENS = "#44403C"


def ema(values: list[float], beta: float = EMA_BETA) -> list[float]:
    """Bias-corrected exponential moving average. Empty input returns []."""
    if not values:
        return []
    if not 0.0 <= beta < 1.0:
        raise ValueError(f"EMA beta must be in [0, 1), got {beta}")
    smoothed: list[float] = []
    acc = 0.0
    for t, value in enumerate(values, start=1):
        acc = beta * acc + (1.0 - beta) * value
        smoothed.append(acc / (1.0 - beta**t))
    return smoothed


def training_rows(history: list[dict]) -> list[dict]:
    """Per-step training logs. Skips eval rows and the final train_loss summary."""
    return [entry for entry in history if isinstance(entry, dict) and "loss" in entry]


def continue_cumulative(values: list[float]) -> list[float]:
    """Stitch a running total that starts over at 0 when a run is resumed."""
    if not values:
        return []
    stitched = [values[0]]
    offset = 0.0
    previous = values[0]
    for value in values[1:]:
        if value < previous:
            offset += previous
        stitched.append(offset + value)
        previous = value
    return stitched


def series(history: list[dict], key: str) -> tuple[list[float], list[float]]:
    steps: list[float] = []
    values: list[float] = []
    for index, row in enumerate(training_rows(history)):
        raw = row.get(key)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            continue
        value = float(raw)
        if not math.isfinite(value):
            continue
        step = row.get("step", index + 1)
        try:
            step_value = float(step)
        except (TypeError, ValueError):
            step_value = float(index + 1)
        steps.append(step_value)
        values.append(value)
    return steps, values


def smoothed_last(history: list[dict], key: str, beta: float = EMA_BETA) -> float | None:
    """Latest EMA value for a logged metric, or None when the key was never logged."""
    _steps, values = series(history, key)
    smoothed = ema(values, beta)
    if not smoothed:
        return None
    return smoothed[-1]


def write_training_figures(
    history: list[dict],
    dest_dir: Path,
    *,
    max_grad_norm: float | None = None,
    title: str = "Training curves",
    beta: float = EMA_BETA,
) -> list[Path]:
    """Write PNG charts for the metrics that matter on an SFT run.

    Returns the files written. An empty history writes nothing.
    """
    dest = Path(dest_dir)
    panels = _panels(history, max_grad_norm=max_grad_norm, beta=beta)
    if not panels:
        return []

    import matplotlib

    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt

    dest.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for panel in panels:
        if panel["dashboard_only"]:
            continue
        path = dest / panel["filename"]
        fig, ax = plt.subplots(figsize=(9.6, 4.8), layout="constrained")
        fig.patch.set_facecolor(_BG)
        _draw_panel(ax, panel)
        fig.savefig(path, dpi=160, facecolor=fig.get_facecolor())
        plt.close(fig)
        written.append(path)

    dashboard = dest / "training_curves.png"
    fig, axes = plt.subplots(3, 2, figsize=(12.8, 11.2), layout="constrained")
    fig.patch.set_facecolor(_BG)
    window = int(round(1.0 / (1.0 - beta))) if beta < 1.0 else 1
    fig.suptitle(
        f"{title}\nEach point is one optimizer step. Bold line: ~{window}-step exponential average.",
        fontsize=13,
        color=_INK,
    )
    flat_axes = list(axes.ravel())
    for ax, panel in zip(flat_axes, panels):
        _draw_panel(ax, panel)
    for ax in flat_axes[len(panels) :]:
        ax.axis("off")
    fig.savefig(dashboard, dpi=160, facecolor=fig.get_facecolor())
    plt.close(fig)
    written.append(dashboard)
    return written


def _panels(history: list[dict], *, max_grad_norm: float | None, beta: float) -> list[dict]:
    specs = (
        ("loss", "Training loss", "cross-entropy (nats)", "loss.png", _LOSS, True, False),
        (
            "mean_token_accuracy",
            "Token accuracy",
            "assistant tokens matched",
            "token_accuracy.png",
            _ACC,
            True,
            False,
        ),
        ("entropy", "Predictive entropy", "nats", "entropy.png", _ENTROPY, True, False),
        ("grad_norm", "Gradient norm", "L2 before clipping", "grad_norm.png", _GRAD, True, False),
        ("learning_rate", "Learning rate", "", "learning_rate.png", _LR, False, False),
        ("num_tokens", "Tokens processed", "cumulative", "", _TOKENS, False, True),
    )
    panels: list[dict] = []
    for key, name, ylabel, filename, color, smooth, dashboard_only in specs:
        steps, values = series(history, key)
        if not values:
            continue
        if key == "num_tokens":
            values = continue_cumulative(values)
        clip = None
        if key == "grad_norm" and max_grad_norm and max_grad_norm > 0 and max(values) >= 0.5 * max_grad_norm:
            clip = float(max_grad_norm)
        panels.append(
            {
                "name": name,
                "ylabel": ylabel,
                "filename": filename,
                "color": color,
                "smooth": smooth,
                "dashboard_only": dashboard_only,
                "steps": steps,
                "values": values,
                "smoothed": ema(values, beta) if smooth else None,
                "clip": clip,
            }
        )
    return panels


def _draw_panel(ax, panel: dict) -> None:
    import matplotlib.ticker as ticker

    ax.set_facecolor(_AX)
    ax.grid(True, axis="y", color=_GRID, linewidth=0.8)
    ax.grid(False, axis="x")
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(_MUTED)
    ax.tick_params(colors=_INK, labelsize=9)
    ax.xaxis.set_major_locator(ticker.MaxNLocator(nbins=6, integer=True))
    steps = panel["steps"]
    values = panel["values"]
    color = panel["color"]
    if panel["smooth"] and panel["smoothed"] is not None:
        ax.plot(steps, values, color=color, alpha=0.28, linewidth=0.9, label="step")
        ax.plot(steps, panel["smoothed"], color=color, linewidth=2.1, label="smoothed")
    else:
        ax.plot(steps, values, color=color, linewidth=2.0)
    if panel["clip"] is not None:
        ax.axhline(
            panel["clip"],
            color=_CLIP,
            linewidth=1.0,
            linestyle="--",
            label=f"clip {panel['clip']:g}",
        )
    if panel["name"] == "Tokens processed":
        ax.yaxis.set_major_formatter(ticker.FuncFormatter(_compact_count))
    if panel["name"] == "Learning rate":
        ax.ticklabel_format(axis="y", style="sci", scilimits=(0, 0))
    if panel["name"] == "Gradient norm" and _use_log_scale(values):
        ax.set_yscale("log")
    ax.set_title(panel["name"], loc="left", fontsize=12, color=_INK, pad=8)
    ax.set_xlabel("optimizer step", fontsize=9, color=_INK)
    if panel["ylabel"]:
        ax.set_ylabel(panel["ylabel"], fontsize=9, color=_INK)
    if panel["smooth"] or panel["clip"] is not None:
        ax.legend(frameon=False, fontsize=8, loc="best")
    if len(steps) >= 2:
        pad = (steps[-1] - steps[0]) * 0.01
        ax.set_xlim(steps[0] - pad, steps[-1] + pad)


def _use_log_scale(values: list[float]) -> bool:
    """Log scale when a few spikes would otherwise flatten the clip line."""
    positive = [value for value in values if value > 0]
    if len(positive) < 2:
        return False
    ordered = sorted(positive)
    median = ordered[len(ordered) // 2]
    return median > 0 and max(positive) > 5 * median


def _compact_count(value: float, _pos: int) -> str:
    absolute = abs(value)
    if absolute >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    if absolute >= 1_000:
        return f"{value / 1_000:.0f}k"
    return f"{value:.0f}"
