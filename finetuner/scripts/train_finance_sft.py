"""Fine-tune Qwen3-0.6B on finance/quant datasets with resumable checkpoints.

Ctrl+C anytime — periodic checkpoint-* folders are kept. Re-run the same command
to resume from the latest checkpoint in the run directory.

Examples:
    .\\.venv\\Scripts\\python.exe scripts\\train_finance_sft.py --hours 4
    .\\.venv\\Scripts\\python.exe scripts\\train_finance_sft.py --full-epoch
    .\\.venv\\Scripts\\python.exe scripts\\train_finance_sft.py --smoke
    .\\.venv\\Scripts\\python.exe scripts\\train_finance_sft.py --hours 4 --no-resume
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from finetuner.core.job import TrainingConfig
from finetuner.core.model_catalog import find_downloaded_model
from finetuner.core.paths import DEFAULT_MODEL_ID, model_download_path, runs_dir
from finetuner.datasets.hf_datasets import load_env_file
from finetuner.datasets.loader import load_preset_dataset
from finetuner.eval.runner import run_evals
from finetuner.training.common import latest_checkpoint
from finetuner.training.runner import train

MODEL_ID = DEFAULT_MODEL_ID  # Qwen/Qwen3-0.6B
# Matched to eval tasks: FinQA/SM-ACL train splits + small FinanceBench train slice.
FINANCE_PRESETS = (
    "flare_sm_acl",
    "flare_finqa",
    "financebench",
    "fingpt_fiqa",
    "finance_alpaca",
)
# Upsample hard / in-distribution tasks inside the mix.
PRESET_LIMITS_FULL = {
    "flare_sm_acl": 0,  # all train rows
    "flare_finqa": 0,  # all train rows
    "financebench": 100,  # held-out eval uses offset 100+
    "fingpt_fiqa": 800,
    "finance_alpaca": 500,
}
PRESET_REPEATS = {
    "flare_sm_acl": 1,
    "flare_finqa": 3,
    # v2 used 4 copies (0.9% of the mix) and FinanceBench regressed.
    "financebench": 16,
    "fingpt_fiqa": 1,
    "finance_alpaca": 1,
}
FINANCE_EVALS = ("flare_sm_acl", "flare_finqa", "financebench")
DEFAULT_SEC_PER_STEP = 2.6  # measured 2.5s/step at seq=1024, batch=1 on RTX 3050 6GB
RUN_NAME = "train_matched_v3"
SMOKE_RUN_NAME = "train_matched_smoke"
MIX_NAME = "finance_mix_matched.jsonl"
MAX_SEQ_LENGTH = 1024


def _log(msg: str) -> None:
    """Print with flush so long eval/train loops show live progress in Windows terminals."""
    print(msg, flush=True)


def _model_path() -> str:
    cached = find_downloaded_model(MODEL_ID)
    if cached:
        return cached
    dest = model_download_path(MODEL_ID)
    if dest.exists() and any(dest.iterdir()):
        return str(dest)
    from finetuner.core.hf_download import download_hf_model

    download_hf_model(MODEL_ID, dest, on_log=_log)
    return str(dest)


def _mix_datasets(out_path: Path, *, full: bool, per_preset: int = 500) -> Path:
    rows: list[dict] = []
    rng = random.Random(42)
    for preset_id in FINANCE_PRESETS:
        if full:
            limit = PRESET_LIMITS_FULL.get(preset_id, 0)
            repeats = PRESET_REPEATS.get(preset_id, 1)
        else:
            boost = 2 if preset_id in {"flare_sm_acl", "flare_finqa", "financebench"} else 1
            limit = per_preset * boost
            repeats = 1
        ds = load_preset_dataset(preset_id, max_samples=limit, log=_log)
        chunk = []
        for row in ds:
            item = dict(row)
            item["source_preset"] = preset_id
            chunk.append(item)
        for _ in range(max(1, repeats)):
            rows.extend(chunk)
        _log(f"  {preset_id}: {len(chunk)} rows x{repeats} -> {len(chunk) * repeats}")
    rng.shuffle(rows)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    _log(f"Wrote finance SFT set: {len(rows)} rows -> {out_path}")
    return out_path


def _plan_steps(n_rows: int, hours: float | None, full_epoch: bool, batch: int, accum: int) -> int:
    eff = max(1, batch * accum)
    epoch_steps = max(1, (n_rows + eff - 1) // eff)
    if full_epoch:
        return epoch_steps
    if hours is None or hours <= 0:
        return min(epoch_steps, 200)
    budget = int((hours * 3600) / DEFAULT_SEC_PER_STEP)
    return max(50, min(epoch_steps, budget))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=float, default=4.0, help="Wall-time budget for training")
    parser.add_argument(
        "--full-epoch",
        action="store_true",
        help="Train one full epoch over all rows (long; use Ctrl+C + resume)",
    )
    parser.add_argument("--smoke", action="store_true", help="Tiny subset + 20 steps")
    parser.add_argument("--skip-baseline", action="store_true")
    parser.add_argument("--no-resume", action="store_true", help="Ignore existing checkpoints")
    parser.add_argument(
        "--qlora",
        action="store_true",
        help="4-bit QLoRA (more VRAM headroom, usually slower steps on 6GB GPUs)",
    )
    parser.add_argument("--save-steps", type=int, default=50, help="Checkpoint every N optimizer steps")
    parser.add_argument("--eval-samples", type=int, default=50)
    parser.add_argument(
        "--rebuild-mix",
        action="store_true",
        help="Force rebuild of the matched JSONL mix even if it already exists",
    )
    args = parser.parse_args()

    load_env_file()
    out = runs_dir() / "finance-sft-qwen3-06b"
    out.mkdir(parents=True, exist_ok=True)
    train_dir = out / (SMOKE_RUN_NAME if args.smoke else RUN_NAME)

    model_path = _model_path()
    _log(f"Model: {MODEL_ID} @ {model_path}")

    if args.smoke:
        data_path = out / "finance_mix_matched_smoke.jsonl"
        if args.rebuild_mix or not data_path.exists():
            data_path = _mix_datasets(data_path, full=False, per_preset=64)
        else:
            _log(f"Reusing smoke mix: {data_path}")
    else:
        data_path = out / MIX_NAME
        if args.rebuild_mix or not data_path.exists():
            data_path = _mix_datasets(data_path, full=True)
        else:
            _log(f"Reusing matched mix: {data_path}")

    n_rows = sum(1 for line in data_path.open(encoding="utf-8") if line.strip())
    # seq=1024 needs smaller micro-batch on 6GB; keep effective batch via accum.
    if args.smoke:
        batch_size = 1
        grad_accum = 2
    elif args.qlora:
        batch_size = 2
        grad_accum = 4
    else:
        batch_size = 1
        grad_accum = 8
    sec = 12.0 if args.qlora else DEFAULT_SEC_PER_STEP
    max_steps = 20 if args.smoke else _plan_steps(
        n_rows, None if args.full_epoch else args.hours, args.full_epoch, batch_size, grad_accum
    )
    if not args.smoke and not args.full_epoch:
        max_steps = max(50, min(max_steps, int((args.hours * 3600) / sec)))
    eff = batch_size * grad_accum
    est_h = max_steps * sec / 3600
    technique = "QLoRA" if args.qlora else "LoRA"
    _log(
        f"Plan: {n_rows} rows | {technique} | batch={batch_size} accum={grad_accum} "
        f"(eff={eff}) | max_seq={MAX_SEQ_LENGTH} | max_steps={max_steps} | "
        f"save_steps={args.save_steps} | ~{est_h:.1f}h"
    )
    _log(
        f"Coverage target: ~{min(n_rows, max_steps * eff)} / {n_rows} examples "
        f"({100.0 * min(n_rows, max_steps * eff) / max(n_rows, 1):.1f}% of one epoch)"
    )
    _log(f"Run dir (resumable): {train_dir}")
    existing = latest_checkpoint(train_dir)
    if existing and not args.no_resume:
        _log(f"Will resume from: {existing}")
    elif existing and args.no_resume:
        _log(f"Ignoring checkpoint (--no-resume): {existing}")

    baseline_path = out / "baseline_evals_matched.json"
    if args.smoke:
        baseline = {}
    elif args.skip_baseline:
        if baseline_path.exists():
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
            _log(f"Reusing baseline scores from {baseline_path}")
        else:
            baseline = {}
            _log("Skipping baseline eval (--skip-baseline).")
    elif baseline_path.exists():
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        _log(f"Reusing baseline scores from {baseline_path}")
    else:
        _log("Scoring base model on finance benchmarks...")
        baseline_results = run_evals(
            model_path, list(FINANCE_EVALS), max_samples=args.eval_samples, log_callback=_log
        )
        baseline = {
            r.task_id: {"task_name": r.task_name, "score": r.score, "metric": r.metric}
            for r in baseline_results
        }
        baseline_path.write_text(json.dumps(baseline, indent=2), encoding="utf-8")

    training = TrainingConfig(
        training_method="sft",
        quality_recipe=True,
        use_chat_template=True,
        use_lora=True,
        use_qlora=bool(args.qlora),
        allow_synthetic_preferences=False,
        max_steps=max_steps,
        learning_rate=2e-4,
        batch_size=batch_size,
        gradient_accumulation_steps=grad_accum,
        max_seq_length=MAX_SEQ_LENGTH,
        lora_rank=16,
        lora_alpha=32,
        save_steps=args.save_steps,
        save_total_limit=8,
        resume_from_checkpoint=not args.no_resume,
        seed=42,
    )

    _log(f"Starting {technique} SFT (Ctrl+C safe) -> {train_dir}")
    t0 = time.time()
    try:
        trained = train(
            model_path=model_path,
            output_dir=str(train_dir),
            training=training,
            dataset_path=str(data_path),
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
    sec_per_step = elapsed / max(max_steps, 1)
    _log(f"Trained model: {trained}")
    _log(f"Train wall time: {elapsed / 3600:.2f}h ({sec_per_step:.2f}s/step measured)")

    if args.smoke:
        _log("Smoke done — run without --smoke for the long job.")
        return 0

    # Skip eval if this resume has not finished the planned steps yet.
    state_files = list(train_dir.glob("checkpoint-*/trainer_state.json"))
    finished = True
    if state_files:
        try:
            state = json.loads(sorted(state_files)[-1].read_text(encoding="utf-8"))
            finished = int(state.get("global_step", 0)) >= max_steps
        except Exception:
            finished = True
    if not finished:
        _log("Training not finished yet — skip final eval. Re-run to continue.")
        return 0

    _log("Scoring fine-tuned model on finance benchmarks...")
    tuned_results = run_evals(
        trained, list(FINANCE_EVALS), max_samples=args.eval_samples, log_callback=_log
    )
    tuned = {
        r.task_id: {"task_name": r.task_name, "score": r.score, "metric": r.metric}
        for r in tuned_results
    }
    summary = {
        "base_model": MODEL_ID,
        "technique": "LoRA+matched-mix",
        "max_steps": max_steps,
        "save_steps": args.save_steps,
        "batch_size": batch_size,
        "grad_accum": grad_accum,
        "max_seq_length": MAX_SEQ_LENGTH,
        "train_hours": elapsed / 3600,
        "sec_per_step": sec_per_step,
        "dataset_rows": n_rows,
        "baseline": baseline,
        "tuned": tuned,
        "model": trained,
        "dataset": str(data_path),
        "run_dir": str(train_dir),
    }
    summary_path = out / "summary_matched_v3.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _log("\n=== Finance SFT summary (Qwen3-0.6B matched) ===")
    for task_id in FINANCE_EVALS:
        before = baseline.get(task_id, {}).get("score")
        after = tuned.get(task_id, {}).get("score")
        name = tuned.get(task_id, {}).get("task_name") or task_id
        if before is None or after is None:
            _log(f"{name}: n/a -> {after}")
            continue
        _log(f"{name}: {before:.1f}% -> {after:.1f}% ({after - before:+.1f})")
    _log(f"Artifacts: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
