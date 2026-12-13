"""Build finance RLVR (GRPO) and preference (DPO) datasets from FLARE / FinanceBench."""

from __future__ import annotations

import hashlib
import json
import random
import re
from pathlib import Path
from typing import Callable

from py_worker.ml_core.datasets.presets import _compact_flare_prompt, _format_financebench
from py_worker.ml_core.training.chat_format import _unwrap_prompt

LogFn = Callable[[str], None]

_NUM_RE = re.compile(r"[-+]?(?:\d+\.\d+|\d+)(?:e[-+]?\d+)?", re.IGNORECASE)


def _log(log: LogFn | None, msg: str) -> None:
    if log:
        log(msg)


def _finance_rejected(answer: str, seed: int) -> str:
    """Hard negative: flip Rise/Fall, perturb numbers, or give a wrong short answer."""
    text = str(answer or "").strip()
    low = text.lower()
    if low in {"rise", "fall"}:
        return "Fall" if low == "rise" else "Rise"
    if low in {"yes", "no"}:
        return "no" if low == "yes" else "yes"
    nums = _NUM_RE.findall(text.replace(",", ""))
    if nums:
        digest = hashlib.sha256(f"{seed}:{text}".encode("utf-8")).digest()
        try:
            value = float(nums[0])
            delta = max(abs(value) * 0.1, 1.0) * (1 + digest[0] % 3)
            wrong = value + delta if digest[1] % 2 == 0 else value - delta
            if "." not in nums[0] and "e" not in nums[0].lower():
                return str(int(round(wrong)))
            return f"{wrong:.4g}"
        except ValueError:
            pass
    return "Unable to determine from the given evidence."


def _prompt_from_flare_row(row: dict) -> tuple[str, str]:
    answer = str(row.get("answer") or "").strip()
    body = _compact_flare_prompt(row)
    if not body or not answer:
        return "", ""
    prompt = body.strip()
    if not prompt.rstrip().endswith(":"):
        prompt = f"{prompt}\nAnswer:"
    return prompt, answer


def _prompt_from_financebench_row(row: dict) -> tuple[str, str]:
    formatted = _format_financebench(row)
    if not formatted or "### Response:" not in formatted:
        return "", ""
    left, right = formatted.split("### Response:", 1)
    prompt = _unwrap_prompt(left)
    if not prompt.rstrip().endswith("Answer:"):
        prompt = f"{prompt.rstrip()}\nAnswer:"
    return prompt.strip(), right.strip()


def build_finance_grpo_rows(
    *,
    finqa_limit: int = 3000,
    sm_limit: int = 4000,
    financebench_limit: int = 100,
    log: LogFn | None = None,
) -> list[dict]:
    """Prompt + ground_truth rows for GRPO/RLOO (verifiable rewards)."""
    from py_worker.ml_core.datasets.hf_datasets import load_env_file, load_hf_split

    load_env_file()
    rows: list[dict] = []

    _log(log, "Loading FLARE FinQA train for GRPO...")
    finqa = load_hf_split("ChanceFocus/flare-finqa", None, "train")
    if finqa_limit and len(finqa) > finqa_limit:
        finqa = finqa.select(range(finqa_limit))
    for row in finqa:
        prompt, answer = _prompt_from_flare_row(row)
        if prompt and answer:
            rows.append(
                {
                    "prompt": prompt,
                    "ground_truth": answer,
                    "task": "flare_finqa",
                    "reward_hint": "finance_match",
                }
            )
    _log(log, f"  FinQA prompts: {sum(1 for r in rows if r['task'] == 'flare_finqa')}")

    _log(log, "Loading FLARE SM-ACL train for GRPO...")
    sm = load_hf_split("ChanceFocus/flare-sm-acl", None, "train")
    if sm_limit and len(sm) > sm_limit:
        sm = sm.select(range(sm_limit))
    before = len(rows)
    for row in sm:
        prompt, answer = _prompt_from_flare_row(row)
        if prompt and answer:
            rows.append(
                {
                    "prompt": prompt,
                    "ground_truth": answer,
                    "task": "flare_sm_acl",
                    "reward_hint": "rise_fall",
                }
            )
    _log(log, f"  SM-ACL prompts: {len(rows) - before}")

    _log(log, "Loading FLARE SM-CIKM train for GRPO...")
    cikm = load_hf_split("ChanceFocus/flare-sm-cikm", None, "train")
    cikm_limit = min(sm_limit, 2000) if sm_limit else 2000
    if len(cikm) > cikm_limit:
        cikm = cikm.select(range(cikm_limit))
    before = len(rows)
    for row in cikm:
        prompt, answer = _prompt_from_flare_row(row)
        if prompt and answer:
            rows.append(
                {
                    "prompt": prompt,
                    "ground_truth": answer,
                    "task": "flare_sm_cikm",
                    "reward_hint": "rise_fall",
                }
            )
    _log(log, f"  SM-CIKM prompts: {len(rows) - before}")

    _log(log, "Loading FLARE ConvFinQA train for GRPO...")
    conv = load_hf_split("ChanceFocus/flare-convfinqa", None, "train")
    conv_limit = min(finqa_limit, 1500) if finqa_limit else 1500
    if len(conv) > conv_limit:
        conv = conv.select(range(conv_limit))
    before = len(rows)
    for row in conv:
        prompt, answer = _prompt_from_flare_row(row)
        if prompt and answer:
            rows.append(
                {
                    "prompt": prompt,
                    "ground_truth": answer,
                    "task": "flare_convfinqa",
                    "reward_hint": "finance_match",
                }
            )
    _log(log, f"  ConvFinQA prompts: {len(rows) - before}")

    if financebench_limit:
        _log(log, "Loading FinanceBench train slice for GRPO...")
        bench = load_hf_split("PatronusAI/financebench", None, "train")
        # Keep same train slice as SFT (0..99); eval uses offset 100+.
        n = min(financebench_limit, len(bench), 100)
        before = len(rows)
        for i in range(n):
            prompt, answer = _prompt_from_financebench_row(bench[i])
            if prompt and answer:
                rows.append(
                    {
                        "prompt": prompt,
                        "ground_truth": answer,
                        "task": "financebench",
                        "reward_hint": "finance_match",
                    }
                )
        _log(log, f"  FinanceBench prompts: {len(rows) - before}")

    return rows


def build_finance_dpo_rows(
    *,
    finqa_limit: int = 2000,
    sm_limit: int = 3000,
    financebench_limit: int = 100,
    seed: int = 42,
    log: LogFn | None = None,
) -> list[dict]:
    """Real preference pairs: gold chosen vs hard finance negatives."""
    base = build_finance_grpo_rows(
        finqa_limit=finqa_limit,
        sm_limit=sm_limit,
        financebench_limit=financebench_limit,
        log=log,
    )
    pairs = []
    for i, row in enumerate(base):
        chosen = str(row["ground_truth"])
        pairs.append(
            {
                "prompt": row["prompt"],
                "chosen": chosen,
                "rejected": _finance_rejected(chosen, seed + i),
                "task": row["task"],
            }
        )
    return pairs


def write_jsonl(path: Path, rows: list[dict], log: LogFn | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    _log(log, f"Wrote {len(rows)} rows -> {path}")
    return path


def prepare_finance_rl_datasets(
    out_dir: Path,
    *,
    seed: int = 42,
    shuffle: bool = True,
    finqa_limit: int = 3000,
    sm_limit: int = 4000,
    financebench_limit: int = 100,
    log: LogFn | None = None,
) -> dict[str, Path]:
    """Materialize GRPO + DPO JSONL files under out_dir."""
    rng = random.Random(seed)
    grpo_rows = build_finance_grpo_rows(
        finqa_limit=finqa_limit,
        sm_limit=sm_limit,
        financebench_limit=financebench_limit,
        log=log,
    )
    dpo_rows = build_finance_dpo_rows(
        finqa_limit=min(finqa_limit, 2000),
        sm_limit=min(sm_limit, 3000),
        financebench_limit=financebench_limit,
        seed=seed,
        log=log,
    )
    if shuffle:
        rng.shuffle(grpo_rows)
        rng.shuffle(dpo_rows)

    # Task-split GRPO sets so reward_function can match the task.
    by_task: dict[str, list[dict]] = {}
    for row in grpo_rows:
        by_task.setdefault(row["task"], []).append(
            {"prompt": row["prompt"], "ground_truth": row["ground_truth"]}
        )

    paths = {
        "grpo_all": write_jsonl(out_dir / "finance_grpo_all.jsonl", grpo_rows, log),
        "grpo_finqa": write_jsonl(
            out_dir / "finance_grpo_finqa.jsonl",
            by_task.get("flare_finqa", []) + by_task.get("flare_convfinqa", []),
            log,
        ),
        "grpo_sm_acl": write_jsonl(
            out_dir / "finance_grpo_sm_acl.jsonl",
            by_task.get("flare_sm_acl", []) + by_task.get("flare_sm_cikm", []),
            log,
        ),
        "dpo": write_jsonl(out_dir / "finance_dpo_pairs.jsonl", dpo_rows, log),
    }
    manifest = {
        "grpo_all": len(grpo_rows),
        "grpo_finqa": len(by_task.get("flare_finqa", [])) + len(by_task.get("flare_convfinqa", [])),
        "grpo_sm_acl": len(by_task.get("flare_sm_acl", [])) + len(by_task.get("flare_sm_cikm", [])),
        "grpo_sm_cikm": len(by_task.get("flare_sm_cikm", [])),
        "grpo_convfinqa": len(by_task.get("flare_convfinqa", [])),
        "grpo_financebench": len(by_task.get("financebench", [])),
        "dpo": len(dpo_rows),
        "files": {key: str(path) for key, path in paths.items()},
    }
    manifest_path = out_dir / "finance_rl_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    _log(log, f"Manifest: {manifest_path}")
    paths["manifest"] = manifest_path
    return paths
