#!/usr/bin/env python3
"""Run the local general-use RL env (stop / cancel / finish / mode gates).

Examples::

    python rl-envs/run_general_use.py
    python rl-envs/run_general_use.py --task cancel-mid-run
    python rl-envs/run_general_use.py --list

No Docker / Harbor. External suites stay pointers in catalog.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parent / "backend"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from envs.general_use import GeneralUse, load_tasks  # noqa: E402


def _catalog_path() -> Path:
    return ROOT / "catalog.json"


def list_tasks() -> int:
    catalog = json.loads(_catalog_path().read_text(encoding="utf-8"))
    print("Catalog envs:")
    for row in catalog.get("envs") or []:
        print(f"  - {row.get('id')}: {row.get('notes')}")
    print("\nTasks (general-use):")
    for task in load_tasks():
        print(
            f"  - {task.id} [{task.kind}/{task.mode}] success={task.success}  {task.goal[:80]}"
        )
    print("\nExternal suites (not vendored):")
    for row in catalog.get("external_suites") or []:
        print(f"  - {row.get('name')}: {row.get('fit')}")
        print(f"    {row.get('url')}")
    return 0


def run(task_id: str | None, episodes: int) -> int:
    tasks = load_tasks()
    chosen = list(tasks)
    if task_id:
        chosen = [t for t in chosen if t.id == task_id]
        if not chosen:
            print(f"Unknown general-use task: {task_id}", file=sys.stderr)
            return 2
    scores: list[float] = []
    for _episode in range(episodes):
        for task in chosen:
            env = GeneralUse(task)
            try:
                result = env.run_scripted()
                print(
                    f"[{task.id}] success={result['success']} score={result['score']:.0f} "
                    f"steps={result['steps']} return={result['return']:.3f}"
                )
                scores.append(float(result["score"]))
            finally:
                env.close()
    if scores:
        print(f"mean_success {sum(scores) / len(scores):.3f}  n={len(scores)}")
        if min(scores) < 1.0:
            return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Prometheus general-use (stop/cancel/gates) RL runner"
    )
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--task", default=None)
    parser.add_argument("--episodes", type=int, default=1)
    args = parser.parse_args(argv)
    if args.list:
        return list_tasks()
    return run(args.task, max(1, args.episodes))


if __name__ == "__main__":
    raise SystemExit(main())
