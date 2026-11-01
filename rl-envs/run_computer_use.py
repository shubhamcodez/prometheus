#!/usr/bin/env python3
"""Run the local computer-use RL / eval envs.

Examples (from repo root or this folder)::

    python rl-envs/run_computer_use.py
    python rl-envs/run_computer_use.py --task help-desk-hours
    python rl-envs/run_computer_use.py --list
    python rl-envs/run_computer_use.py --env desktop
    python rl-envs/run_computer_use.py --env sandbox --policy random --episodes 3

Scripted browser policy needs only the Prometheus backend on ``sys.path``.
Desktop ``--live`` needs Armed GUI and is skipped by default.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parent / "backend"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from envs.computer_use_sandbox import ComputerUseSandbox, load_tasks  # noqa: E402
from envs.desktop_click_target import DesktopClickTarget  # noqa: E402


def _catalog_path() -> Path:
    return ROOT / "catalog.json"


def list_tasks() -> int:
    catalog = json.loads(_catalog_path().read_text(encoding="utf-8"))
    print("Catalog envs:")
    for row in catalog.get("envs") or []:
        print(f"  - {row.get('id')}: {row.get('notes')}")
    print("\nTasks (computer-use-lite):")
    for task in load_tasks():
        print(f"  - {task.id} [{task.kind}] success={task.success}  {task.goal[:80]}")
    print("\nExternal suites (not vendored):")
    for row in catalog.get("external_suites") or []:
        print(f"  - {row.get('name')}: {row.get('fit')}")
        print(f"    {row.get('url')}")
    return 0


def _random_browser_action(obs: dict) -> dict:
    """Cheap random policy: click a random enabled-looking control ref."""
    import re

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
        refs.append((ref, role, name))
    if not refs:
        return {"action": "done"}
    ref, role, name = random.choice(refs)
    if role in {"textbox", "combobox"} and name.lower() in {"from", "to", "date", "cabin", "name", "email"}:
        samples = {
            "from": "SFO",
            "to": "JFK",
            "date": "2026-11-02",
            "cabin": "Economy",
            "name": "Ada Lovelace",
            "email": "ada@example.com",
        }
        if role == "combobox":
            return {"action": "select", "ref": ref, "text": samples.get(name.lower(), "Economy"), "version": version}
        return {
            "action": "type",
            "ref": ref,
            "text": samples.get(name.lower(), "x"),
            "version": version,
        }
    return {"action": "click", "ref": ref, "version": version}


def run_sandbox(task_id: str | None, policy: str, episodes: int) -> int:
    tasks = load_tasks()
    chosen = [t for t in tasks if t.kind == "browser_sandbox"]
    if task_id:
        chosen = [t for t in chosen if t.id == task_id]
        if not chosen:
            print(f"Unknown browser task: {task_id}", file=sys.stderr)
            return 2
    scores = []
    for episode in range(episodes):
        for task in chosen:
            env = ComputerUseSandbox(task)
            if policy == "scripted":
                result = env.run_scripted()
                print(
                    f"[{task.id}] success={result['success']} score={result['score']:.0f} "
                    f"steps={result['steps']} return={result['return']:.3f}"
                )
                scores.append(result["score"])
                continue
            obs = env.reset()
            total = 0.0
            done = False
            while not done:
                action = _random_browser_action(obs)
                obs, reward, done = env.step(action)
                total += reward
            print(
                f"[{task.id} ep{episode}] success={env.succeeded()} score={env.score():.0f} "
                f"steps={obs['steps']} return={total:.3f}"
            )
            scores.append(env.score())
    if scores:
        print(f"mean_success {sum(scores) / len(scores):.3f}  n={len(scores)}")
    return 0 if scores and min(scores) >= 0 else 0


def run_desktop(live: bool, code: str) -> int:
    env = DesktopClickTarget(code=code, live=live)
    try:
        obs = env.reset()
        # Optimal short policy on the simulated panel.
        field = obs["elements"][0]
        button = obs["elements"][1]
        actions = [
            {"action": "click", "x": field["x"] + 8, "y": field["y"] + 8},
            {"action": "type", "text": code, "x": field["x"] + 8, "y": field["y"] + 8},
            {"action": "click", "x": button["x"] + 8, "y": button["y"] + 8},
            {"action": "done"},
        ]
        total = 0.0
        for action in actions:
            obs, reward, done = env.step(action)
            total += reward
            if done:
                break
        print(
            f"[desktop-click-target] live={live} success={env.succeeded()} "
            f"score={env.score():.0f} return={total:.3f}"
        )
        if live and not env.succeeded():
            print(
                "Live window opened; real pyautogui still needs Settings → Desktop GUI control = Armed "
                "and Agent/Draft mode. Simulated scoring above uses the in-memory twin.",
                file=sys.stderr,
            )
        return 0 if env.succeeded() else 1
    finally:
        env.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prometheus computer-use RL env runner")
    parser.add_argument("--list", action="store_true", help="List catalog envs and tasks")
    parser.add_argument(
        "--env",
        choices=("sandbox", "desktop", "all"),
        default="sandbox",
        help="Which local env to run (default: sandbox)",
    )
    parser.add_argument("--task", default=None, help="Task id from computer-use-lite.jsonl")
    parser.add_argument(
        "--policy",
        choices=("scripted", "random"),
        default="scripted",
        help="Browser policy (scripted = product sandbox traveler)",
    )
    parser.add_argument("--episodes", type=int, default=1)
    parser.add_argument("--live", action="store_true", help="Open a Tk click-target window")
    parser.add_argument("--code", default="OK-42", help="Desktop click-target code")
    args = parser.parse_args(argv)

    if args.list:
        return list_tasks()
    if args.env in {"sandbox", "all"}:
        code = run_sandbox(args.task, args.policy, max(1, args.episodes))
        if code:
            return code
    if args.env in {"desktop", "all"}:
        code = run_desktop(args.live, args.code)
        if code:
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
