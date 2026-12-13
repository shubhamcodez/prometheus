"""LFM2.5-2.6B trading pipeline.

Flow:
  SFT → GRPO → format → eval/bench (finetuned language baseline)
  → tools → agent → eval/bench again (+ harness gates)

Designed for ~4–5 days on RTX 3050 6GB (QLoRA). Use --smoke first.

Agent stages use personal repo-root ``harness/`` (gitignored): model analyzes;
harness owns ``run_forecast``.

Examples:
    .\\.venv\\Scripts\\python.exe -u scripts\\run_trading_lfm_pipeline.py --smoke
    .\\.venv\\Scripts\\python.exe -u scripts\\run_trading_lfm_pipeline.py --full
    .\\.venv\\Scripts\\python.exe -u scripts\\run_trading_lfm_pipeline.py --full --from-stage tools
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from finetuner.core.hf_download import download_hf_model
from finetuner.core.job import TrainingConfig
from finetuner.core.model_catalog import find_downloaded_model
from finetuner.core.paths import model_download_path, project_root, runs_dir
from finetuner.datasets.finance_rl import prepare_finance_rl_datasets
from finetuner.datasets.hf_datasets import load_env_file
from finetuner.datasets.loader import load_preset_dataset
from finetuner.eval.runner import run_evals
from finetuner.eval.tasks import frozen_benchmark_ids
from finetuner.training.common import latest_checkpoint

MODEL_ID = "LiquidAI/LFM2.5-2.6B"
PROJECT = "trading-lfm25-26b"
FINANCE_EVALS = ("flare_sm_acl", "flare_finqa", "financebench")

# Trading-weighted SFT mix (preset_id -> max_samples, 0 = all).
SFT_LIMITS_FULL = {
    "flare_sm_acl": 0,
    "flare_sm_cikm": 0,
    "fingpt_forecaster": 0,
    "flare_fiqasa": 0,
    "flare_finqa": 4000,
    "flare_convfinqa": 2000,
    "financebench": 100,
    "fingpt_fiqa": 1500,
    "finance_alpaca": 800,
}
SFT_REPEATS = {
    "flare_sm_acl": 2,  # trading core
    "flare_sm_cikm": 1,
    "fingpt_forecaster": 1,
    "flare_fiqasa": 1,
    "flare_finqa": 1,
    "flare_convfinqa": 1,
    "financebench": 8,
    "fingpt_fiqa": 1,
    "finance_alpaca": 1,
}

# Wall budget on 6GB QLoRA (conservative sec/step).
FULL_BUDGET = {
    "sft_hours": 24.0,
    "grpo_sm_hours": 16.0,
    "grpo_finqa_hours": 12.0,
    "format_hours": 1.0,
    "tools_hours": 2.0,
    "agent_hours": 4.0,
    "sft_sec": 12.0,
    "grpo_sec": 55.0,  # gens=4 rollouts are slower than gens=2
    "tools_sec": 12.0,
}

STAGES = (
    "download",
    "mix",
    "sft",
    "rl_data",
    "grpo_sm",
    "grpo_finqa",
    "format",
    # Measure language FT before tool/agent training.
    "eval_ft",
    "benchmark_ft",
    # Tool trajectories + agent SFT.
    "tools",
    "agent",
    # Re-measure after agentic training.
    "eval",
    "benchmark",
)

ANSWER_CUES = {
    "flare_sm_acl": "Reply with exactly one word: Rise or Fall.",
    "flare_sm_cikm": "Reply with exactly one word: Rise or Fall.",
    "flare_fiqasa": "Reply with exactly one word: positive, negative, or neutral.",
    "flare_finqa": "Reply with only the final numeric or short answer.",
    "flare_convfinqa": "Reply with only the final numeric or short answer.",
    "financebench": "Reply with only the final numeric or short answer.",
    "fingpt_fiqa": "Reply with only the final short answer.",
    "fingpt_forecaster": (
        "End with a clear next-week direction: up or down (and optionally the % move)."
    ),
}


def _log(msg: str) -> None:
    from finetuner.training.console import paint_log

    print(paint_log(msg), flush=True)


def _require_harness():
    """Personal /harness/ (gitignored) — required for tools/agent stages."""
    try:
        from harness.orchestrator import run_scripted_episode  # noqa: F401
        from harness.prepare_mix import build_agent_sft_mix  # noqa: F401
        from harness.scenarios import load_scenarios  # noqa: F401
        from harness.traj import write_harness_traj  # noqa: F401
    except ImportError as exc:
        raise SystemExit(
            "Personal harness package missing. Expected repo-root /harness/ "
            "(gitignored like /models/). Clone or restore it before tools/agent stages."
        ) from exc
    from harness.orchestrator import run_scripted_episode
    from harness.prepare_mix import build_agent_sft_mix
    from harness.scenarios import load_scenarios
    from harness.traj import write_harness_traj

    return build_agent_sft_mix, write_harness_traj, load_scenarios, run_scripted_episode


def _run_harness_scripted_eval(log) -> dict:
    _, _, load_scenarios, run_scripted_episode = _require_harness()
    scores = []
    for scenario in load_scenarios():
        ep = run_scripted_episode(scenario)
        scores.append(
            {
                "id": ep.scenario_id,
                "total": ep.scores["total"],
                "harness_forecast": ep.scores.get("harness_forecast"),
                "tools_called": ep.scores.get("tools_called"),
            }
        )
        log(f"  HARNESS {ep.scenario_id}: total={ep.scores['total']:.3f}")
    mean_total = sum(float(s["total"]) for s in scores) / max(len(scores), 1)
    log(f"  HARNESS scripted mean_total={mean_total:.3f}")
    return {"mean_total": mean_total, "episodes": scores}


def _score_eval_suite(model_path: str, samples: int, log, *, label: str) -> dict:
    log(f"{label}: scoring evals {', '.join(FINANCE_EVALS)}...")
    results = run_evals(model_path, list(FINANCE_EVALS), max_samples=samples, log_callback=log)
    out = {
        r.task_id: {"score": r.score, "metric": r.metric, "name": r.task_name} for r in results
    }
    for r in results:
        log(f"  {label} {r.task_name}: {r.score:.1f}%")
    return out


def _score_benchmark_suite(
    model_path: str,
    samples: int,
    log,
    *,
    label: str,
    include_harness: bool,
) -> dict:
    bench_ids = frozen_benchmark_ids()
    log(f"{label}: frozen benchmark {', '.join(bench_ids)}")
    results = run_evals(model_path, bench_ids, max_samples=samples, log_callback=log)
    out: dict = {
        "tasks": {
            r.task_id: {"score": r.score, "metric": r.metric, "name": r.task_name} for r in results
        }
    }
    for r in results:
        log(f"  {label} {r.task_name}: {r.score:.1f}%")
    if include_harness:
        log(f"{label}: harness scripted gates...")
        try:
            out["harness"] = _run_harness_scripted_eval(log)
        except SystemExit as exc:
            out["harness"] = {"error": str(exc)}
            log(f"  HARNESS skipped: {exc}")
    return out


def _run_root() -> Path:
    path = runs_dir() / PROJECT
    path.mkdir(parents=True, exist_ok=True)
    return path


def _ensure_model() -> str:
    cached = find_downloaded_model(MODEL_ID)
    if cached:
        _log(f"Reusing downloaded model: {cached}")
        return cached
    dest = model_download_path(MODEL_ID)
    if dest.exists() and any(dest.iterdir()):
        return str(dest)
    download_hf_model(MODEL_ID, dest, on_log=_log)
    return str(dest)


def _with_answer_cue(row: dict, preset_id: str) -> dict:
    """Inject a short system cue so SFT matches eval (Rise/Fall or bare number)."""
    cue = ANSWER_CUES.get(preset_id)
    if not cue:
        return row
    item = dict(row)
    messages = item.get("messages")
    if isinstance(messages, list) and messages:
        if messages[0].get("role") == "system":
            messages = list(messages)
            messages[0] = {
                "role": "system",
                "content": f"{messages[0].get('content', '').strip()}\n{cue}".strip(),
            }
        else:
            messages = [{"role": "system", "content": cue}, *messages]
        item["messages"] = messages
        item.pop("text", None)
        return item
    text = str(item.get("text") or "")
    if "### Instruction:" in text:
        item["text"] = text.replace(
            "### Instruction:\n",
            f"### Instruction:\n{cue}\n",
            1,
        )
    elif text:
        item["text"] = f"{cue}\n\n{text}"
    return item


def _build_sft_mix(out_path: Path, *, smoke: bool) -> Path:
    rows: list[dict] = []
    rng = random.Random(42)
    if smoke:
        limits = {k: 48 for k in SFT_LIMITS_FULL}
        repeats = {k: 1 for k in SFT_LIMITS_FULL}
    else:
        limits = SFT_LIMITS_FULL
        repeats = SFT_REPEATS
    for preset_id, limit in limits.items():
        ds = load_preset_dataset(preset_id, max_samples=limit, log=_log)
        chunk = []
        for row in ds:
            item = dict(row)
            item["source_preset"] = preset_id
            item = _with_answer_cue(item, preset_id)
            chunk.append(item)
        n_rep = max(1, repeats.get(preset_id, 1))
        for _ in range(n_rep):
            rows.extend(chunk)
        _log(f"  {preset_id}: {len(chunk)} x{n_rep}")
    rng.shuffle(rows)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    _log(f"SFT mix: {len(rows)} rows -> {out_path}")
    return out_path


def _build_format_refresh_mix(out_path: Path, *, smoke: bool) -> Path:
    """Short SM+FinQA mix to restore label/number answers after tools SFT."""
    limits = {
        "flare_sm_acl": 64 if smoke else 2000,
        "flare_sm_cikm": 64 if smoke else 1000,
        "flare_fiqasa": 32 if smoke else 750,
        "flare_finqa": 64 if smoke else 1500,
        "financebench": 32 if smoke else 100,
    }
    rows: list[dict] = []
    rng = random.Random(11)
    for preset_id, limit in limits.items():
        ds = load_preset_dataset(preset_id, max_samples=limit, log=_log)
        for row in ds:
            item = dict(row)
            item["source_preset"] = preset_id
            rows.append(_with_answer_cue(item, preset_id))
    rng.shuffle(rows)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    _log(f"Format refresh mix: {len(rows)} rows -> {out_path}")
    return out_path


def _write_tool_traj(out_path: Path, n: int) -> Path:
    """Minimal tool-use trajectories for agentic SFT (paper-trading style)."""
    rng = random.Random(7)
    tickers = ["AAPL", "MSFT", "NVDA", "SPY", "TSLA", "AMZN", "META", "GOOG"]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as handle:
        for i in range(n):
            ticker = tickers[i % len(tickers)]
            price = round(rng.uniform(20, 400), 2)
            move = rng.choice(["Rise", "Fall"])
            risk_pct = round(rng.uniform(0.25, 1.0), 2)
            side = "buy" if move == "Rise" else "sell"
            text = (
                "### Instruction:\n"
                f"You are a trading agent. Check a quote for {ticker}, respect a "
                f"{risk_pct}% portfolio risk cap, and decide a small paper trade.\n"
                "Use tools, then give a final action.\n\n"
                "### Response:\n"
                f'<|tool_call_start|>[get_quote(symbol="{ticker}")]<|tool_call_end|>\n'
                f'tool: {{"symbol": "{ticker}", "last": {price}, "currency": "USD"}}\n'
                f'<|tool_call_start|>[check_risk(symbol="{ticker}", risk_pct={risk_pct})]'
                f"<|tool_call_end|>\n"
                f'tool: {{"ok": true, "max_notional_pct": {risk_pct}}}\n'
                f"Final: {side} {ticker} with risk {risk_pct}% (signal {move})."
            )
            handle.write(json.dumps({"text": text, "task": "tool_traj"}, ensure_ascii=False) + "\n")
    _log(f"Tool trajectories: {n} -> {out_path}")
    return out_path


def _train(
    *,
    model_path: str,
    output_dir: Path,
    dataset_path: Path,
    method: str,
    max_steps: int,
    qlora: bool,
    resume: bool,
    reward: str = "exact_match",
    max_seq: int = 768,
    lr: float = 2e-4,
    save_steps: int = 25,
    num_generations: int = 4,
    max_completion: int = 0,
) -> str:
    """Run each stage in a fresh process.

    Unsloth stays on for GRPO. The KV dtype guard casts float keys onto the
    bfloat16 static cache so Windows 4-bit generate does not crash.
    """
    if method == "grpo":
        batch, accum = 1, max(4, num_generations)
        if accum % num_generations != 0:
            accum = num_generations * 2
        train_lr = 5e-6
    else:
        batch, accum = 1, 4
        train_lr = lr
    use_unsloth = os.environ.get("FINETUNER_USE_UNSLOTH", "1")
    # Liquid/Unsloth LFM2.5 modules (hybrid conv blocks use w1/w2/w3, not gate/up/down).
    lfm_targets = ["q_proj", "k_proj", "v_proj", "out_proj", "in_proj", "w1", "w2", "w3"]
    cfg = TrainingConfig(
        training_method=method,
        quality_recipe=True,
        use_chat_template=True,
        use_lora=True,
        use_qlora=qlora,
        allow_synthetic_preferences=False,
        reward_function=reward,
        grpo_num_generations=num_generations,
        grpo_max_completion_length=max_completion,
        max_steps=max_steps,
        learning_rate=train_lr,
        batch_size=batch,
        gradient_accumulation_steps=accum,
        max_seq_length=max_seq,
        lora_rank=16,
        lora_alpha=32,
        lora_target_modules=lfm_targets,
        save_steps=save_steps,
        save_total_limit=6,
        resume_from_checkpoint=resume,
        seed=42,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = output_dir / "_stage_config.json"
    result_path = output_dir / "_stage_result.txt"
    from dataclasses import fields as dc_fields

    payload = {
        "model_path": model_path,
        "output_dir": str(output_dir),
        "dataset_path": str(dataset_path),
        "training": {f.name: getattr(cfg, f.name) for f in dc_fields(cfg)},
        "result_path": str(result_path),
    }
    cfg_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _log(
        f"TRAIN {method} steps={max_steps} qlora={qlora} seq={max_seq} "
        f"unsloth={use_unsloth} -> {output_dir}"
    )
    env = os.environ.copy()
    env["FINETUNER_USE_UNSLOTH"] = use_unsloth
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # Cursor/tee often pipe stdout (not a TTY); still emit ANSI unless NO_COLOR.
    if "NO_COLOR" not in env:
        env.setdefault("FORCE_COLOR", "1")
    worker = r"""
import json, sys
from pathlib import Path
root = Path(r"%s")
sys.path.insert(0, str(root))
cfg_path = Path(sys.argv[1])
payload = json.loads(cfg_path.read_text(encoding="utf-8"))
from finetuner.core.job import TrainingConfig
from finetuner.training.console import paint_log
from finetuner.training.runner import train

def _clog(m):
    print(paint_log(m), flush=True)

training = TrainingConfig(**payload["training"])
out = train(
    model_path=payload["model_path"],
    output_dir=payload["output_dir"],
    training=training,
    dataset_path=payload["dataset_path"],
    log_callback=_clog,
)
Path(payload["result_path"]).write_text(out, encoding="utf-8")
_clog("STAGE_RESULT " + out)
""" % str(ROOT).replace("\\", "\\\\")
    proc = subprocess.run(
        [sys.executable, "-c", worker, str(cfg_path)],
        cwd=str(ROOT),
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Training stage {method} failed with exit {proc.returncode}")
    if result_path.exists():
        return result_path.read_text(encoding="utf-8").strip()
    merged = output_dir / "merged"
    if merged.exists():
        return str(merged)
    raise RuntimeError(f"Training stage {method} finished but no result path was written")


def _hours_to_steps(hours: float, sec: float, floor: int = 20) -> int:
    return max(floor, int((hours * 3600) / sec))


def _stage_index(name: str) -> int:
    return STAGES.index(name)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="Tiny end-to-end check of every stage")
    parser.add_argument("--full", action="store_true", help="~4–5 day LFM trading run")
    parser.add_argument("--from-stage", choices=STAGES, default="download")
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--no-qlora", action="store_true", help="fp16 LoRA (likely OOM on 6GB)")
    parser.add_argument("--eval-samples", type=int, default=0)
    args = parser.parse_args()
    if not args.smoke and not args.full:
        _log("Pass --smoke (verify) or --full (4–5 day run).")
        return 2

    load_env_file()
    qlora = not args.no_qlora
    resume = not args.no_resume
    root = _run_root()
    start = _stage_index(args.from_stage)
    smoke = args.smoke
    eval_samples = args.eval_samples or (8 if smoke else 100)

    if smoke:
        sft_steps, grpo_steps, tool_steps, format_steps, agent_steps = 6, 2, 4, 4, 4
        max_seq_sft, max_seq_grpo, max_seq_agent = 512, 512, 768
        save_steps = 2
        grpo_gens = 2
    else:
        sft_steps = _hours_to_steps(FULL_BUDGET["sft_hours"], FULL_BUDGET["sft_sec"], 200)
        grpo_sm_steps = _hours_to_steps(FULL_BUDGET["grpo_sm_hours"], FULL_BUDGET["grpo_sec"], 80)
        grpo_finqa_steps = _hours_to_steps(
            FULL_BUDGET["grpo_finqa_hours"], FULL_BUDGET["grpo_sec"], 60
        )
        tool_steps = _hours_to_steps(FULL_BUDGET["tools_hours"], FULL_BUDGET["tools_sec"], 80)
        format_steps = _hours_to_steps(
            FULL_BUDGET["format_hours"], FULL_BUDGET["tools_sec"], 100
        )
        agent_steps = _hours_to_steps(
            FULL_BUDGET["agent_hours"], FULL_BUDGET["tools_sec"], 120
        )
        max_seq_sft, max_seq_grpo, max_seq_agent = 768, 640, 1536
        save_steps = 25
        grpo_steps = None  # per-stage below
        grpo_gens = 4

    _log(f"Pipeline root: {root}")
    _log(f"Mode: {'SMOKE' if smoke else 'FULL ~4-5d'} | model={MODEL_ID} | qlora={qlora}")
    state_path = root / ("pipeline_smoke.json" if smoke else "pipeline_state.json")
    state: dict = {"model_id": MODEL_ID, "smoke": smoke, "stages": {}}

    model_path = ""
    if start <= _stage_index("download"):
        model_path = _ensure_model()
        state["stages"]["download"] = {"path": model_path}
    else:
        model_path = _ensure_model()

    mix_path = root / ("sft_mix_smoke.jsonl" if smoke else "sft_mix_trading.jsonl")
    if start <= _stage_index("mix"):
        _build_sft_mix(mix_path, smoke=smoke)
        # Enrich with local disk corpora when present (headlines / fiqasa / cikm).
        _append_local_trading_rows(mix_path, smoke=smoke)
        state["stages"]["mix"] = {"path": str(mix_path)}

    sft_dir = root / ("train_sft_smoke" if smoke else "train_sft")
    sft_model = model_path
    if start <= _stage_index("sft"):
        sft_model = _train(
            model_path=model_path,
            output_dir=sft_dir,
            dataset_path=mix_path,
            method="sft",
            max_steps=sft_steps,
            qlora=qlora,
            resume=resume,
            max_seq=max_seq_sft,
            lr=1e-4,
            save_steps=save_steps,
        )
        state["stages"]["sft"] = {"model": sft_model, "steps": sft_steps}
    else:
        merged = sft_dir / "merged"
        sft_model = str(merged) if merged.exists() else (latest_checkpoint(sft_dir) or model_path)

    rl_dir = root / "rl_data"
    if start <= _stage_index("rl_data"):
        prepare_finance_rl_datasets(rl_dir, log=_log)
        state["stages"]["rl_data"] = {"path": str(rl_dir)}

    sm_dir = root / ("train_grpo_sm_smoke" if smoke else "train_grpo_sm")
    cur = sft_model
    if start <= _stage_index("grpo_sm"):
        steps = grpo_steps if smoke else grpo_sm_steps
        cur = _train(
            model_path=cur,
            output_dir=sm_dir,
            dataset_path=rl_dir / "finance_grpo_sm_acl.jsonl",
            method="grpo",
            max_steps=steps,
            qlora=qlora,
            resume=resume,
            reward="rise_fall",
            max_seq=max_seq_grpo,
            save_steps=save_steps,
            num_generations=grpo_gens,
            max_completion=32,
        )
        state["stages"]["grpo_sm"] = {"model": cur, "steps": steps}
    else:
        merged = sm_dir / "merged"
        if merged.exists():
            cur = str(merged)

    finqa_dir = root / ("train_grpo_finqa_smoke" if smoke else "train_grpo_finqa")
    if start <= _stage_index("grpo_finqa"):
        steps = grpo_steps if smoke else grpo_finqa_steps
        cur = _train(
            model_path=cur,
            output_dir=finqa_dir,
            dataset_path=rl_dir / "finance_grpo_finqa.jsonl",
            method="grpo",
            max_steps=steps,
            qlora=qlora,
            resume=resume,
            reward="finance_match",
            max_seq=max_seq_grpo,
            save_steps=save_steps,
            num_generations=grpo_gens,
            max_completion=128,
        )
        state["stages"]["grpo_finqa"] = {"model": cur, "steps": steps}
    else:
        merged = finqa_dir / "merged"
        if merged.exists():
            cur = str(merged)

    # --- Language FT complete (GRPO + format) → score before tools/agent ---
    format_dir = root / ("train_format_smoke" if smoke else "train_format")
    format_mix = root / ("format_mix_smoke.jsonl" if smoke else "format_mix.jsonl")
    if start <= _stage_index("format"):
        _build_format_refresh_mix(format_mix, smoke=smoke)
        steps = format_steps
        cur = _train(
            model_path=cur,
            output_dir=format_dir,
            dataset_path=format_mix,
            method="sft",
            max_steps=steps,
            qlora=qlora,
            resume=resume,
            max_seq=min(512, max_seq_sft),
            lr=5e-5,
            save_steps=save_steps,
        )
        state["stages"]["format"] = {"model": cur, "steps": steps}
    else:
        merged = format_dir / "merged"
        if merged.exists():
            cur = str(merged)

    if start <= _stage_index("eval_ft"):
        state["stages"]["eval_ft"] = _score_eval_suite(
            cur, eval_samples, _log, label="EVAL_FT"
        )

    if start <= _stage_index("benchmark_ft"):
        # Language-only snapshot. No harness gate yet (tools not trained).
        state["stages"]["benchmark_ft"] = _score_benchmark_suite(
            cur,
            eval_samples,
            _log,
            label="BENCH_FT",
            include_harness=False,
        )

    # --- Tool traj → agent SFT ---
    tools_dir = root / ("train_tools_smoke" if smoke else "train_tools")
    traj_path = root / ("tool_traj_smoke.jsonl" if smoke else "tool_traj.jsonl")
    if start <= _stage_index("tools"):
        _, write_harness_traj, _, _ = _require_harness()
        write_harness_traj(traj_path, repeats=1 if smoke else 4, include_no_tool=True)
        steps = tool_steps
        cur = _train(
            model_path=cur,
            output_dir=tools_dir,
            dataset_path=traj_path,
            method="sft",
            max_steps=steps,
            qlora=qlora,
            resume=resume,
            max_seq=min(max_seq_agent, max_seq_sft * 2),
            lr=5e-5,
            save_steps=save_steps,
        )
        state["stages"]["tools"] = {
            "model": cur,
            "steps": steps,
            "dataset": str(traj_path),
            "kind": "harness_tool_traj",
        }
    else:
        merged = tools_dir / "merged"
        if merged.exists():
            cur = str(merged)

    agent_dir = root / ("train_agent_smoke" if smoke else "train_agent")
    agent_mix = root / ("agent_sft_mix_smoke.jsonl" if smoke else "agent_sft_mix.jsonl")
    if start <= _stage_index("agent"):
        build_agent_sft_mix, _, _, _ = _require_harness()
        _log("Building agent SFT mix (harness traj + FiQA keep-alive)...")
        meta = build_agent_sft_mix(
            agent_mix,
            traj_repeats=1 if smoke else 12,
            fiqa_limit=64 if smoke else 1500,
            log=_log,
        )
        steps = agent_steps
        cur = _train(
            model_path=cur,
            output_dir=agent_dir,
            dataset_path=agent_mix,
            method="sft",
            max_steps=steps,
            qlora=qlora,
            resume=resume,
            max_seq=max_seq_agent,
            lr=2e-5 if not smoke else 5e-5,
            save_steps=save_steps,
        )
        state["stages"]["agent"] = {
            "model": cur,
            "steps": steps,
            "mix": meta,
            "note": "Model analyzes/tools; harness owns run_forecast.",
        }
    else:
        merged = agent_dir / "merged"
        if merged.exists():
            cur = str(merged)

    # --- After agent: evals + benchmarks again ---
    if start <= _stage_index("eval"):
        state["stages"]["eval"] = _score_eval_suite(
            cur, eval_samples, _log, label="EVAL_AGENT"
        )

    if start <= _stage_index("benchmark"):
        state["stages"]["benchmark"] = _score_benchmark_suite(
            cur,
            eval_samples,
            _log,
            label="BENCH_AGENT",
            include_harness=True,
        )
        # Delta vs pre-tool language FT when both present.
        ft = (state["stages"].get("benchmark_ft") or {}).get("tasks") or {}
        post = (state["stages"].get("benchmark") or {}).get("tasks") or {}
        if ft and post:
            delta = {}
            for tid, row in post.items():
                if tid in ft:
                    delta[tid] = round(float(row["score"]) - float(ft[tid]["score"]), 2)
            state["stages"]["benchmark_delta_pp"] = delta
            _log("BENCH delta (after agent − after FT), pp:")
            for tid, d in delta.items():
                sign = "+" if d >= 0 else ""
                _log(f"  {post[tid]['name']}: {sign}{d}")
        state["stages"]["benchmark_not_run"] = {
            "stockbench": (
                "82-day portfolio sim needs Polygon/Finnhub. "
                "Harness scripted gates score tool+forecast protocol instead."
            ),
            "bfcl_tau": (
                "Public agent benches (BFCL / tau-bench) are optional later; "
                "this run uses personal /harness/ scenarios."
            ),
            "market_bench": (
                "Needs Databento order-book rounds and a reference backtester."
            ),
            "quanteval": (
                "Question set is not a public loadable split. "
                "ConvFinQA and FinQA cover the numeric slice."
            ),
            "qfbench": (
                "Sandboxed pricing and risk coding, not a trading book."
            ),
        }

    state["final_model"] = cur
    state["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    _log(f"State: {state_path}")
    _log(f"Final model: {cur}")
    if smoke:
        _log("SMOKE OK — every stage completed. Start the long run with --full")
    else:
        _log("FULL pipeline stage pass finished (resume with --from-stage if needed).")
    return 0


def _append_local_trading_rows(mix_path: Path, *, smoke: bool) -> None:
    """Append Rise/Fall rows from local datasets/ if Arrow exports exist."""
    try:
        from datasets import load_from_disk
    except ImportError:
        return
    # CIKM and FiQA are already in the HF mix. Headlines is gold-price Yes/No, not a trade.
    extras = [
        (project_root() / "datasets" / "flare-headlines" / "train", 3000, "flare_headlines"),
    ]
    limit_scale = 0.1 if smoke else 1.0
    added = 0
    with mix_path.open("a", encoding="utf-8") as handle:
        for path, limit, tag in extras:
            if not path.exists():
                continue
            ds = load_from_disk(str(path))
            n = min(len(ds), max(16, int(limit * limit_scale)))
            for i in range(n):
                row = ds[i]
                query = str(row.get("query") or "").strip()
                answer = str(row.get("answer") or "").strip()
                if not query or not answer:
                    continue
                text = f"### Instruction:\n{query}\n### Response:\n{answer}"
                handle.write(
                    json.dumps(
                        {"text": text, "task": tag, "source_preset": tag},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                added += 1
            _log(f"  local {tag}: +{n}")
    if added:
        _log(f"Appended {added} local trading rows to {mix_path}")


if __name__ == "__main__":
    raise SystemExit(main())
