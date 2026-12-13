"""Post-SFT finance RLVR (GRPO) or preference (DPO) on Qwen3-0.6B.

Run after matched SFT finishes. Prepares datasets on first use if missing.

Examples:
    .\\.venv\\Scripts\\python.exe scripts\\prepare_finance_rl_data.py
    .\\.venv\\Scripts\\python.exe scripts\\train_finance_rl.py --method grpo --dataset grpo_finqa --hours 2
    .\\.venv\\Scripts\\python.exe scripts\\train_finance_rl.py --method grpo --dataset grpo_sm_acl --hours 1
    .\\.venv\\Scripts\\python.exe scripts\\train_finance_rl.py --method dpo --dataset dpo --hours 1
    .\\.venv\\Scripts\\python.exe scripts\\train_finance_rl.py --method grpo --prepare-only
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

from finetuner.core.job import TrainingConfig
from finetuner.core.paths import DEFAULT_MODEL_ID, runs_dir
from finetuner.datasets.finance_rl import prepare_finance_rl_datasets
from finetuner.datasets.hf_datasets import load_env_file
from finetuner.eval.runner import run_evals
from finetuner.training.common import latest_checkpoint
from finetuner.training.runner import train

MODEL_ID = DEFAULT_MODEL_ID
FINANCE_EVALS = ("flare_sm_acl", "flare_finqa", "financebench")
DATASETS = {
    "grpo_all": "finance_grpo_all.jsonl",
    "grpo_finqa": "finance_grpo_finqa.jsonl",
    "grpo_sm_acl": "finance_grpo_sm_acl.jsonl",
    "dpo": "finance_dpo_pairs.jsonl",
}
REWARD_BY_DATASET = {
    "grpo_all": "finance_match",
    "grpo_finqa": "finance_match",
    "grpo_sm_acl": "rise_fall",
    "dpo": "exact_match",
}
# GRPO is generation-heavy; ~2 gens × short completions on 6GB.
GRPO_SEC_PER_STEP = 18.0
DPO_SEC_PER_STEP = 4.0


def _log(msg: str) -> None:
    print(msg, flush=True)


def _resolve_model(explicit: str | None) -> str:
    if explicit:
        path = Path(explicit)
        if not path.exists():
            raise FileNotFoundError(f"Model path not found: {explicit}")
        return str(path)
    root = runs_dir() / "finance-sft-qwen3-06b"
    for candidate in (
        root / "train_matched_v2" / "merged",
        root / "train_qlora_long" / "merged",
    ):
        if candidate.exists() and any(candidate.iterdir()):
            return str(candidate)
    raise FileNotFoundError(
        "No merged SFT model found. Finish SFT first or pass --model PATH.\n"
        f"Looked under {root}"
    )


def _ensure_datasets(out: Path, rebuild: bool) -> Path:
    data_dir = out / "rl_data"
    manifest = data_dir / "finance_rl_manifest.json"
    needed = [data_dir / name for name in DATASETS.values()]
    if rebuild or not manifest.exists() or any(not p.exists() for p in needed):
        _log("Preparing finance RL datasets...")
        prepare_finance_rl_datasets(data_dir, log=_log)
    else:
        _log(f"Reusing RL datasets in {data_dir}")
    return data_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--method", choices=("grpo", "dpo"), default="grpo")
    parser.add_argument(
        "--dataset",
        choices=tuple(DATASETS),
        default="grpo_finqa",
        help="Which prepared JSONL to train on",
    )
    parser.add_argument("--hours", type=float, default=2.0)
    parser.add_argument("--max-steps", type=int, default=0, help="Override hour-based step budget")
    parser.add_argument("--model", type=str, default="", help="SFT merged model path")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--rebuild-data", action="store_true")
    parser.add_argument("--skip-eval", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--save-steps", type=int, default=25)
    parser.add_argument("--eval-samples", type=int, default=50)
    parser.add_argument("--num-generations", type=int, default=2, help="GRPO group size")
    parser.add_argument("--qlora", action="store_true")
    args = parser.parse_args()

    if args.method == "dpo" and args.dataset != "dpo":
        _log("DPO requires --dataset dpo; switching.")
        args.dataset = "dpo"
    if args.method == "grpo" and args.dataset == "dpo":
        _log("GRPO cannot use DPO pairs; switching to grpo_finqa.")
        args.dataset = "grpo_finqa"

    load_env_file()
    out = runs_dir() / "finance-sft-qwen3-06b"
    out.mkdir(parents=True, exist_ok=True)
    data_dir = _ensure_datasets(out, rebuild=args.rebuild_data)
    if args.prepare_only:
        _log("Prepare-only done.")
        return 0

    model_path = _resolve_model(args.model or None)
    dataset_path = data_dir / DATASETS[args.dataset]
    n_rows = sum(1 for line in dataset_path.open(encoding="utf-8") if line.strip())
    reward = REWARD_BY_DATASET[args.dataset]

    # GRPO: keep micro-batch tiny; num_generations must divide effective batch.
    if args.method == "grpo":
        batch_size = 1
        grad_accum = max(args.num_generations, 2)
        if grad_accum % args.num_generations != 0:
            grad_accum = args.num_generations * 2
        sec = GRPO_SEC_PER_STEP
        lr = 5e-6
        max_seq = 768
        run_name = f"train_{args.method}_{args.dataset}"
    else:
        batch_size = 1
        grad_accum = 8
        sec = DPO_SEC_PER_STEP
        lr = 5e-6
        max_seq = 768
        run_name = "train_dpo_finance"

    if args.max_steps > 0:
        max_steps = args.max_steps
    else:
        max_steps = max(20, int((args.hours * 3600) / sec))
    # Cap so we don't loop the small set forever without need.
    epoch_steps = max(1, (n_rows + batch_size * grad_accum - 1) // (batch_size * grad_accum))
    max_steps = min(max_steps, max(epoch_steps * 2, 50))

    train_dir = out / run_name
    _log(f"Model: {MODEL_ID} @ {model_path}")
    _log(
        f"Plan: {args.method.upper()} | dataset={args.dataset} ({n_rows} rows) | "
        f"reward={reward} | batch={batch_size} accum={grad_accum} | "
        f"max_steps={max_steps} | max_seq={max_seq} | ~{max_steps * sec / 3600:.1f}h"
    )
    _log(f"Run dir: {train_dir}")
    existing = latest_checkpoint(train_dir)
    if existing and not args.no_resume:
        _log(f"Will resume from: {existing}")

    training = TrainingConfig(
        training_method=args.method,
        quality_recipe=True,
        use_chat_template=True,
        use_lora=True,
        use_qlora=bool(args.qlora),
        allow_synthetic_preferences=False,
        reward_function=reward,
        grpo_num_generations=args.num_generations if args.method == "grpo" else 2,
        dpo_beta=0.1,
        max_steps=max_steps,
        learning_rate=lr,
        batch_size=batch_size,
        gradient_accumulation_steps=grad_accum,
        max_seq_length=max_seq,
        lora_rank=16,
        lora_alpha=32,
        save_steps=args.save_steps,
        save_total_limit=6,
        resume_from_checkpoint=not args.no_resume,
        seed=42,
    )

    _log(f"Starting {args.method.upper()} -> {train_dir}")
    t0 = time.time()
    try:
        trained = train(
            model_path=model_path,
            output_dir=str(train_dir),
            training=training,
            dataset_path=str(dataset_path),
            log_callback=_log,
        )
    except KeyboardInterrupt:
        ckpt = latest_checkpoint(train_dir)
        _log("\nStopped by user.")
        if ckpt:
            _log(f"Latest checkpoint: {ckpt}")
            _log("Resume with the same command (omit --no-resume).")
        return 130

    elapsed = time.time() - t0
    _log(f"Trained model: {trained}")
    _log(f"Wall time: {elapsed / 3600:.2f}h")

    summary = {
        "base_model": MODEL_ID,
        "method": args.method,
        "dataset": args.dataset,
        "reward_function": reward,
        "max_steps": max_steps,
        "train_hours": elapsed / 3600,
        "model": trained,
        "dataset_path": str(dataset_path),
        "run_dir": str(train_dir),
        "sft_model": model_path,
    }

    if not args.skip_eval:
        _log("Scoring on finance benchmarks...")
        results = run_evals(
            trained, list(FINANCE_EVALS), max_samples=args.eval_samples, log_callback=_log
        )
        summary["tuned"] = {
            r.task_id: {"task_name": r.task_name, "score": r.score, "metric": r.metric}
            for r in results
        }
        baseline_path = out / "baseline_evals_matched.json"
        if baseline_path.exists():
            summary["baseline"] = json.loads(baseline_path.read_text(encoding="utf-8"))
        _log(f"\n=== Finance {args.method.upper()} summary ===")
        for task_id in FINANCE_EVALS:
            after = summary.get("tuned", {}).get(task_id, {}).get("score")
            before = summary.get("baseline", {}).get(task_id, {}).get("score")
            name = summary.get("tuned", {}).get(task_id, {}).get("task_name") or task_id
            if before is None:
                _log(f"{name}: n/a -> {after}")
            else:
                _log(f"{name}: {before:.1f}% -> {after:.1f}% ({after - before:+.1f})")

    summary_path = out / f"summary_{run_name}.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _log(f"Artifacts: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
