"""Re-score trading checkpoints with the fixed SM eval protocol.

Writes runs/trading-lfm25-26b/rescue_eval.json
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from finetuner.datasets.hf_datasets import load_env_file
from finetuner.eval.runner import run_evals
from finetuner.core.paths import runs_dir

FINANCE_EVALS = ("flare_sm_acl", "flare_finqa", "financebench")
CHECKPOINTS = (
    ("train_grpo_sm", "train_grpo_sm/merged"),
    ("train_grpo_finqa", "train_grpo_finqa/merged"),
    ("train_tools", "train_tools/merged"),
)


def main() -> int:
    load_env_file()
    root = runs_dir() / "trading-lfm25-26b"
    samples = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    report: dict = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "samples": samples,
        "checkpoints": {},
    }

    def log(msg: str) -> None:
        print(msg, flush=True)

    for name, rel in CHECKPOINTS:
        path = root / rel
        if not path.exists():
            log(f"SKIP {name}: missing {path}")
            report["checkpoints"][name] = {"error": "missing", "path": str(path)}
            continue
        log(f"=== Rescue eval {name} @ {path} ===")
        results = run_evals(str(path), list(FINANCE_EVALS), max_samples=samples, log_callback=log)
        report["checkpoints"][name] = {
            "path": str(path),
            "scores": {
                r.task_id: {"score": r.score, "metric": r.metric, "name": r.task_name}
                for r in results
            },
        }
        for r in results:
            log(f"  {r.task_name}: {r.score:.1f}%")

    out = root / "rescue_eval.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    log(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
