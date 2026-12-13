"""Prepare finance GRPO + DPO datasets for post-SFT RLVR.

Examples:
    .\\.venv\\Scripts\\python.exe scripts\\prepare_finance_rl_data.py
    .\\.venv\\Scripts\\python.exe scripts\\prepare_finance_rl_data.py --finqa-limit 1500 --sm-limit 2000
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from finetuner.core.paths import runs_dir
from finetuner.datasets.finance_rl import prepare_finance_rl_datasets
from finetuner.datasets.hf_datasets import load_env_file


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--finqa-limit", type=int, default=3000)
    parser.add_argument("--sm-limit", type=int, default=4000)
    parser.add_argument("--financebench-limit", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    load_env_file()

    def log(msg: str) -> None:
        print(msg, flush=True)

    out = runs_dir() / "finance-sft-qwen3-06b" / "rl_data"
    paths = prepare_finance_rl_datasets(
        out,
        seed=args.seed,
        finqa_limit=args.finqa_limit,
        sm_limit=args.sm_limit,
        financebench_limit=args.financebench_limit,
        log=log,
    )
    log("Ready. Next:")
    log(
        "  .\\.venv\\Scripts\\python.exe scripts\\train_finance_rl.py --method grpo "
        "--dataset grpo_finqa --hours 2"
    )
    log(
        "  .\\.venv\\Scripts\\python.exe scripts\\train_finance_rl.py --method dpo "
        "--dataset dpo --hours 1"
    )
    log(f"Files under: {out}")
    for key, path in paths.items():
        log(f"  {key}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
