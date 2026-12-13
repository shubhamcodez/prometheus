"""Frozen trading bench: trained checkpoint vs base LFM2.5-2.6B.

Uses the same scorer (think-close + answer cues) for both models so the
delta is training effect, not protocol drift.

Example:
    python -u scripts/bench_trading_vs_baseline.py
    python -u scripts/bench_trading_vs_baseline.py --samples 50
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from finetuner.core.model_catalog import find_downloaded_model
from finetuner.core.paths import runs_dir
from finetuner.datasets.hf_datasets import load_env_file
from finetuner.eval.runner import run_evals
from finetuner.eval.tasks import frozen_benchmark_ids

MODEL_ID = "LiquidAI/LFM2.5-2.6B"
PROJECT = "trading-lfm25-26b"


def _log(msg: str) -> None:
    print(msg, flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument(
        "--trained",
        default="",
        help="Path to trained merged model (default: runs/.../train_format/merged)",
    )
    parser.add_argument(
        "--baseline",
        default="",
        help="Path to base LFM (default: local download of LiquidAI/LFM2.5-2.6B)",
    )
    parser.add_argument(
        "--skip-forecaster",
        action="store_true",
        help="Drop fingpt_forecaster (long prompts; can stall on 6GB)",
    )
    parser.add_argument(
        "--only",
        choices=("both", "baseline", "trained"),
        default="both",
        help="Which model(s) to score",
    )
    parser.add_argument(
        "--tasks",
        default="",
        help="Comma-separated task ids (default: frozen trading pack)",
    )
    parser.add_argument(
        "--merge-json",
        default="",
        help="Merge into existing report JSON instead of replacing scores",
    )
    args = parser.parse_args()

    load_env_file()
    root = runs_dir() / PROJECT
    trained = Path(args.trained) if args.trained else root / "train_format" / "merged"
    baseline = args.baseline or find_downloaded_model(MODEL_ID)
    if not baseline:
        raise SystemExit(f"Baseline model not found for {MODEL_ID}")
    if args.only in {"both", "trained"} and not trained.exists():
        raise SystemExit(f"Trained model missing: {trained}")

    if args.tasks.strip():
        task_ids = [t.strip() for t in args.tasks.split(",") if t.strip()]
    else:
        task_ids = frozen_benchmark_ids()
    if args.skip_forecaster:
        task_ids = [t for t in task_ids if t != "fingpt_forecaster"]

    out = root / "bench_vs_baseline.json"
    if args.merge_json:
        merge_path = Path(args.merge_json)
        report = json.loads(merge_path.read_text(encoding="utf-8"))
    elif out.exists() and args.only != "both":
        report = json.loads(out.read_text(encoding="utf-8"))
    else:
        report = {
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "samples": args.samples,
            "tasks": [],
            "protocol": "think-close + eval answer cues",
            "models": {
                "baseline": str(baseline),
                "trained": str(trained),
            },
            "scores": {},
            "delta_pp": {},
            "notes": [],
        }

    report["samples"] = args.samples
    report["protocol"] = "think-close + eval answer cues"
    report.setdefault("scores", {})
    report.setdefault("delta_pp", {})
    report.setdefault("notes", [])
    report["models"] = {"baseline": str(baseline), "trained": str(trained)}
    for t in task_ids:
        if t not in report["tasks"]:
            report.setdefault("tasks", [])
            if "tasks" not in report or not isinstance(report["tasks"], list):
                report["tasks"] = []
            if t not in report["tasks"]:
                report["tasks"].append(t)

    labels: list[tuple[str, str]] = []
    if args.only in {"both", "baseline"}:
        labels.append(("baseline", str(baseline)))
    if args.only in {"both", "trained"}:
        labels.append(("trained", str(trained)))

    for label, path in labels:
        _log(f"\n=== {label.upper()} @ {path} ===")
        results = run_evals(
            path,
            task_ids,
            max_samples=args.samples,
            log_callback=_log,
        )
        bucket = report["scores"].setdefault(label, {})
        for r in results:
            bucket[r.task_id] = {
                "score": r.score,
                "metric": r.metric,
                "name": r.task_name,
            }
            _log(f"  {label}: {r.task_name}: {r.score:.1f}%")

    base_scores = report["scores"].get("baseline", {})
    train_scores = report["scores"].get("trained", {})
    shared = [t for t in report.get("tasks", task_ids) if t in base_scores and t in train_scores]
    if shared:
        _log("\n=== DELTA (trained − baseline, percentage points) ===")
        for task_id in shared:
            b = float(base_scores[task_id]["score"])
            t = float(train_scores[task_id]["score"])
            delta = t - b
            report["delta_pp"][task_id] = round(delta, 2)
            name = train_scores[task_id]["name"]
            sign = "+" if delta >= 0 else ""
            _log(f"  {name}: {b:.1f}% → {t:.1f}%  ({sign}{delta:.1f} pp)")

    report["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    _log(f"\nWrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
