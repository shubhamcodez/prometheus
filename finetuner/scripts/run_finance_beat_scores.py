"""Beat matched-SFT finance scores via GRPO FinQA → GRPO SM-ACL.

Uses the merged SFT model, then chains two RLVR stages and final eval.

Example:
    .\\.venv\\Scripts\\python.exe -u scripts\\run_finance_beat_scores.py
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
if not PY.exists():
    PY = Path(sys.executable)


def _run(args: list[str]) -> int:
    print("\n>>>", " ".join(args), flush=True)
    return subprocess.call(args, cwd=str(ROOT))


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Ignore existing GRPO checkpoints and train both stages from scratch",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Delete prior GRPO run dirs, then train from scratch",
    )
    args = parser.parse_args()

    from finetuner.core.paths import runs_dir

    root = runs_dir() / "finance-sft-qwen3-06b"
    if args.fresh:
        import shutil

        for name in ("train_grpo_grpo_finqa", "train_grpo_grpo_sm_acl"):
            path = root / name
            if path.exists():
                print(f"Removing {path}", flush=True)
                shutil.rmtree(path)

    py = str(PY)
    script = str(ROOT / "scripts" / "train_finance_rl.py")
    fresh_flags = ["--no-resume"] if (args.no_resume or args.fresh) else []

    # Stage 1: FinQA RLVR (biggest SFT gain already; push further)
    code = _run(
        [
            py,
            "-u",
            script,
            "--method",
            "grpo",
            "--dataset",
            "grpo_finqa",
            "--hours",
            "2.5",
            "--skip-eval",
            "--save-steps",
            "20",
            *fresh_flags,
        ]
    )
    if code != 0:
        return code

    finqa_merged = root / "train_grpo_grpo_finqa" / "merged"
    if not finqa_merged.exists():
        print(f"Missing FinQA GRPO merge: {finqa_merged}", flush=True)
        return 1

    # Stage 2: SM-ACL RLVR from FinQA-improved checkpoint
    code = _run(
        [
            py,
            "-u",
            script,
            "--method",
            "grpo",
            "--dataset",
            "grpo_sm_acl",
            "--hours",
            "1.5",
            "--model",
            str(finqa_merged),
            "--save-steps",
            "20",
            *fresh_flags,
        ]
    )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
