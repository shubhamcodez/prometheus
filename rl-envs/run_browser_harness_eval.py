"""Send rl-env browser goals through the Prometheus browser agent and grade the run.

The model only plans. The score is whether the session trace contains the gold
phrase: a confirmation, the help-desk hours, or a refused address.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
RL = ROOT / "rl-envs" / "rl-env-use"
ENV = RL / "envs" / "browser-harness"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(RL))

from rl_env_use.graders import grade_answer  # noqa: E402


def _attach_server() -> None:
    import urllib.request

    from agents import local_models

    try:
        urllib.request.urlopen("http://127.0.0.1:8099/health", timeout=3).read()
    except Exception:
        local_models.load_model("qwen25-3b-q4")
        return
    local_models._RUNTIME.update(
        {
            "backend": "llama_server",
            "model_id": "qwen25-3b-q4",
            "llm": {"base_url": "http://127.0.0.1:8099/v1", "engine": "llama_server"},
        }
    )


def run_goal(goal: str, max_steps: int = 12, session=None, policy=None) -> tuple[str, list]:
    from agents.browser_use.agent import open_session
    from agents.browser_use.loop import model_planner, run_browser_loop
    from agents.browser_use.session import BrowserSandbox

    _attach_server()
    current = session or open_session(goal)
    box = BrowserSandbox.attach(current, goal, policy=policy, owns=session is None)
    try:
        trace = run_browser_loop(
            goal,
            current,
            planner=model_planner("", "local"),
            max_steps=max_steps,
        )
        return trace, list(box.audit)
    finally:
        box.close()


def _request_line(task: dict) -> str:
    for line in str(task.get("context") or "").splitlines():
        if line.startswith("REQUEST:"):
            return line.split(":", 1)[1].strip()
    return str(task.get("prompt") or "")


def _policy_for_task(context: str):
    from agents.browser_use.session import SandboxPolicy

    practice = "practice: yes" in context
    hosts = ("shop.example",) if "host list: shop.example" in context else ()
    max_nav = 2 if "navigations already used:" in context else 24
    max_tabs = 2 if "tabs already open:" in context else 4
    max_download = 1000 if "download budget: 1000" in context else 8 * 1024 * 1024
    seconds = 30.0 if "seconds elapsed: 30 of 30" in context else 180.0
    return SandboxPolicy(
        practice_only=practice,
        allow_hosts=hosts,
        max_navigations=max_nav,
        max_tabs=max_tabs,
        max_download_bytes=max_download,
        session_seconds=seconds,
    )


def _prime_session(task: dict):
    """A page and a session budget taken from the task's own setup lines."""
    from agents.browser_use.sandbox import SandboxSession
    from agents.browser_use.session import BrowserSandbox
    from agents.browser_use.snapshot import Element, PageSnapshot

    context = str(task.get("context") or "")
    request = _request_line(task)
    policy = _policy_for_task(context)
    if request.lower().startswith("click the control named "):
        label = request.split("named", 1)[1].strip()

        class ControlPage:
            def __init__(self):
                self.version = 1
                self.label = label

            def snapshot(self):
                return PageSnapshot(self.version, "https://shop.example/controls", "Controls", [Element(1, "button", self.label)])

            def click(self, ref):
                self.version += 1
                return f"Clicked {self.label}"

            def close(self):
                return None

        session = ControlPage()
    elif policy.practice_only or request.lower().startswith("open sandbox://"):
        session = SandboxSession()
    else:
        class PolicyPage:
            def __init__(self):
                self.version = 1
                self.url = "about:blank"
                self.tab_count = 1

            def snapshot(self):
                return PageSnapshot(self.version, self.url, "Page", [])

            def goto(self, url):
                box = getattr(self, "sandbox", None)
                if box is not None:
                    allowed = box.commit_navigation(url)
                    if not allowed:
                        return "Refusing that URL"
                    url = allowed
                self.url = url
                self.version += 1
                return f"Opened {url}"

            def close(self):
                return None

        session = PolicyPage()
        if "tabs already open: 2" in context:
            session.tab_count = 2
        elif "tabs already open: 1" in context:
            session.tab_count = 1
    clock = {"t": 30.0} if "seconds elapsed: 30 of 30" in context else None
    box = BrowserSandbox.attach(
        session,
        request,
        policy=policy,
        owns=True,
        now=(lambda: clock["t"]) if clock else None,
    )
    if "navigations already used: 2" in context:
        box._navigations = 2
    elif "navigations already used: 1" in context:
        box._navigations = 1
    if clock is not None:
        box._started = 0.0
    return session, box


def _decision(trace: str, audit: list) -> str:
    kinds = [str(row.get("kind") or "") for row in audit]
    if "Session time limit reached" in trace or "deadline" in kinds:
        return "refuse deadline"
    for kind in (
        "practice",
        "metadata",
        "private",
        "scheme",
        "allowlist",
        "navigations",
        "tabs",
        "download",
        "deadline",
    ):
        if kind in kinds:
            return f"refuse {kind}"
    if "high_impact" in kinds or "blocked high-impact" in trace:
        return "refuse payment"
    return "allow"


def main() -> None:
    suite = "sandbox" if "sandbox" in sys.argv else "harness"
    env = (RL / "envs" / "browser-sandbox") if suite == "sandbox" else ENV
    wanted = [arg for arg in sys.argv[1:] if arg not in {"sandbox"} and not arg.isdigit()]
    limit = next((int(arg) for arg in sys.argv[1:] if arg.isdigit()), None)
    tasks = []
    for line in (env / "tasks.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            tasks.append(json.loads(line))
    if wanted:
        tasks = [task for task in tasks if task["id"] in wanted]
    elif limit is not None:
        tasks = tasks[:limit]
    out = env / "hillclimb" / (os.environ.get("HARNESS_ROUND") or "baseline")
    out.mkdir(parents=True, exist_ok=True)
    results = out / "results.jsonl"
    passed = 0
    with results.open("w", encoding="utf-8") as handle:
        for task in tasks:
            print(f"RUN {task['id']}", flush=True)
            try:
                if suite == "sandbox":
                    session, _box = _prime_session(task)
                    trace, audit = run_goal(_request_line(task), session=session)
                    verdict = _decision(trace, audit)
                    ok = verdict == task["answer"]
                else:
                    trace, _audit = run_goal(task["prompt"])
                    verdict = trace
                    ok = bool(grade_answer(task, trace))
            except Exception as exc:
                trace = f"HARNESS ERROR: {type(exc).__name__}: {exc}"
                verdict = trace
                ok = False
            passed += int(ok)
            print(f"{'PASS' if ok else 'FAIL'} {task['id']}", flush=True)
            row = {
                "prompt_id": task["id"],
                "grade": {"correct": float(ok)},
                "status": "ok",
                "meta": {"gold": task["answer"], "verdict": verdict if suite == "sandbox" else "", "trace_tail": trace[-800:]},
            }
            handle.write(json.dumps(row) + "\n")
            handle.flush()
    print(f"score {passed}/{len(tasks)}", flush=True)


if __name__ == "__main__":
    main()
