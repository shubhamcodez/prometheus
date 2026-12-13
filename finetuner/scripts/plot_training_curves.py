"""Write training-curve PNGs from a run directory's latest checkpoint.

Example:
    .\\.venv\\Scripts\\python.exe scripts\\plot_training_curves.py --run-dir PATH
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from finetuner.training.common import latest_checkpoint
from finetuner.training.curves import write_training_figures


def trainer_state_path(run_dir: Path) -> Path:
    checkpoint = latest_checkpoint(run_dir)
    if checkpoint:
        path = Path(checkpoint) / "trainer_state.json"
        if path.is_file():
            return path
    direct = run_dir / "trainer_state.json"
    if direct.is_file():
        return direct
    raise FileNotFoundError(f"No trainer_state.json under {run_dir}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--title", default=None)
    parser.add_argument(
        "--max-grad-norm",
        type=float,
        default=1.0,
        help="Draw the gradient-clip reference line at this value. Use 0 to hide it.",
    )
    args = parser.parse_args()
    run_dir = args.run_dir
    state_path = trainer_state_path(run_dir)
    state = json.loads(state_path.read_text(encoding="utf-8"))
    history = state.get("log_history") or []
    clip = args.max_grad_norm if args.max_grad_norm and args.max_grad_norm > 0 else None
    paths = write_training_figures(
        history,
        run_dir / "figures",
        max_grad_norm=clip,
        title=args.title or run_dir.name,
    )
    if not paths:
        print(f"No training metrics in {state_path}", flush=True)
        return 1
    print(f"Source: {state_path}", flush=True)
    for path in paths:
        print(f"Wrote {path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
