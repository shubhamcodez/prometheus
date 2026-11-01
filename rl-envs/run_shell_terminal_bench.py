#!/usr/bin/env python3
"""Run the local Terminal-Bench-style shell RL env.

Examples::

    python rl-envs/run_shell_terminal_bench.py
    python rl-envs/run_shell_terminal_bench.py --task fix-greeter
    python rl-envs/run_shell_terminal_bench.py --list

Uses a temp workdir per episode. Does not install Harbor / Terminal-Bench 2.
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

from envs.shell_terminal_bench import ShellTerminalBench, load_tasks  # noqa: E402


def _catalog_path() -> Path:
    return ROOT / "catalog.json"


def list_tasks() -> int:
    catalog = json.loads(_catalog_path().read_text(encoding="utf-8"))
    print("Catalog envs:")
    for row in catalog.get("envs") or []:
        print(f"  - {row.get('id')}: {row.get('notes')}")
    print("\nTasks (shell-terminal-bench):")
    for task in load_tasks():
        print(f"  - {task.id} [{task.kind}] success={task.success}  {task.goal[:80]}")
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
            print(f"Unknown shell task: {task_id}", file=sys.stderr)
            return 2
    scores: list[float] = []
    for _episode in range(episodes):
        for task in chosen:
            env = ShellTerminalBench(task)
            try:
                result = env.run_scripted()
                print(
                    f"[{task.id}] success={result['success']} score={result['score']:.0f} "
                    f"steps={result['steps']} return={result['return']:.3f} "
                    f"via={(result.get('history') or [{}])[-1].get('via', '?')}"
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
    parser = argparse.ArgumentParser(description="Prometheus shell Terminal-Bench-lite RL runner")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--task", default=None)
    parser.add_argument("--episodes", type=int, default=1)
    args = parser.parse_args(argv)
    if args.list:
        return list_tasks()
    return run(args.task, max(1, args.episodes))


if __name__ == "__main__":
    raise SystemExit(main())
