#!/usr/bin/env python3
"""Run the local MiniWoB-style / sandbox browser RL env.

Examples::

    python rl-envs/run_browser_mini_wob.py
    python rl-envs/run_browser_mini_wob.py --task enter-text
    python rl-envs/run_browser_mini_wob.py --list
    python rl-envs/run_browser_mini_wob.py --policy random --episodes 2

No BrowserGym install, no Playwright, no network for mini_wob + sandbox tasks.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parent / "backend"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from envs.browser_mini_wob import BrowserMiniWob, load_tasks  # noqa: E402


def _catalog_path() -> Path:
    return ROOT / "catalog.json"


def list_tasks() -> int:
    catalog = json.loads(_catalog_path().read_text(encoding="utf-8"))
    print("Catalog envs:")
    for row in catalog.get("envs") or []:
        print(f"  - {row.get('id')}: {row.get('notes')}")
    print("\nTasks (browser-mini-wob):")
    for task in load_tasks():
        print(f"  - {task.id} [{task.kind}] success={task.success}  {task.goal[:80]}")
    print("\nExternal suites (not vendored):")
    for row in catalog.get("external_suites") or []:
        print(f"  - {row.get('name')}: {row.get('fit')}")
        print(f"    {row.get('url')}")
    return 0


def _random_action(obs: dict) -> dict:
    text = str(obs.get("snapshot") or "")
    version = int(obs.get("version") or 1)
    refs = []
    for line in text.splitlines():
        match = re.match(r"\[(\d+)\]\s+(\w+)\s+\"([^\"]+)\"", line.strip())
        if not match:
            continue
        ref, role, name = int(match.group(1)), match.group(2), match.group(3)
        if role == "text" or "disabled" in line:
            continue
        low = name.lower()
        if any(w in low for w in ("buy", "pay", "delete", "purchase")):
            continue
        refs.append((ref, role, name))
    if not refs:
        return {"action": "done"}
    ref, role, name = random.choice(refs)
    if role in {"textbox"}:
        samples = {
            "answer": "HELLO",
            "username": "ada",
            "password": "sparrow",
            "qty": "1",
        }
        return {
            "action": "type",
            "ref": ref,
            "text": samples.get(name.lower(), "x"),
            "version": version,
        }
    if role == "combobox":
        return {"action": "select", "ref": ref, "text": "Blue", "version": version}
    return {"action": "click", "ref": ref, "version": version}


def run(task_id: str | None, policy: str, episodes: int) -> int:
    tasks = load_tasks()
    chosen = list(tasks)
    if task_id:
        chosen = [t for t in chosen if t.id == task_id]
        if not chosen:
            print(f"Unknown browser task: {task_id}", file=sys.stderr)
            return 2
    scores: list[float] = []
    for episode in range(episodes):
        for task in chosen:
            env = BrowserMiniWob(task)
            if policy == "scripted":
                result = env.run_scripted()
                print(
                    f"[{task.id}] success={result['success']} score={result['score']:.0f} "
                    f"steps={result['steps']} return={result['return']:.3f}"
                )
                scores.append(float(result["score"]))
                continue
            obs = env.reset()
            total = 0.0
            done = False
            while not done:
                action = _random_action(obs)
                obs, reward, done = env.step(action)
                total += reward
            print(
                f"[{task.id} ep{episode}] success={env.succeeded()} score={env.score():.0f} "
                f"steps={obs['steps']} return={total:.3f}"
            )
            scores.append(env.score())
    if scores:
        print(f"mean_success {sum(scores) / len(scores):.3f}  n={len(scores)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prometheus MiniWoB-style browser RL runner")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--task", default=None)
    parser.add_argument("--policy", choices=("scripted", "random"), default="scripted")
    parser.add_argument("--episodes", type=int, default=1)
    args = parser.parse_args(argv)
    if args.list:
        return list_tasks()
    return run(args.task, args.policy, max(1, args.episodes))


if __name__ == "__main__":
    raise SystemExit(main())
