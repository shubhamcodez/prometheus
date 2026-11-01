"""Terminal-Bench-style shell RL env (local temp workdir, no Harbor).

Episodes score mkdir / write / stdout / fix-script tasks under an isolated
directory. Commands prefer Prometheus ``tools.shell_runner`` guards
(``why_command_blocked``) and ``run_shell_command`` when shell is enabled;
otherwise a Windows-friendly subprocess runs in the same temp workdir.

External heavy suite (documented only): Terminal-Bench 2 + Harbor.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

_ROOT = Path(__file__).resolve().parents[1]
_REPO = _ROOT.parent
_BACKEND = _REPO / "backend"
_DATA = _ROOT / "data" / "shell-terminal-bench.jsonl"

if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


@dataclass(frozen=True)
class TaskSpec:
    id: str
    goal: str
    success: str
    max_steps: int = 6
    kind: str = "shell"
    notes: str = ""


def load_tasks(path: Optional[Path] = None) -> list[TaskSpec]:
    source = Path(path) if path else _DATA
    if not source.is_file():
        return list(_DEFAULT_TASKS)
    out: list[TaskSpec] = []
    for line in source.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            continue
        out.append(
            TaskSpec(
                id=str(row.get("id") or f"task-{len(out)+1}"),
                goal=str(row.get("goal") or ""),
                success=str(row.get("success") or ""),
                max_steps=int(row.get("max_steps") or 6),
                kind=str(row.get("kind") or "shell"),
                notes=str(row.get("notes") or ""),
            )
        )
    return out or list(_DEFAULT_TASKS)


_DEFAULT_TASKS = (
    TaskSpec(
        id="mkdir-notes",
        goal="Create a directory named notes under the workdir",
        success="dir:notes",
        max_steps=4,
    ),
    TaskSpec(
        id="write-hello",
        goal="Write the text hello-rl into a file named hello.txt in the workdir",
        success="file:hello.txt:hello-rl",
        max_steps=4,
    ),
    TaskSpec(
        id="echo-marker",
        goal="Print the exact marker PROMETHEUS-SHELL-OK to stdout",
        success="stdout:PROMETHEUS-SHELL-OK",
        max_steps=3,
    ),
    TaskSpec(
        id="fix-greeter",
        goal="Fix greeter.py so it prints hello world and then run it",
        success="stdout:hello world",
        max_steps=8,
    ),
    TaskSpec(
        id="mkdir-and-write",
        goal="Create out/ and write ready into out/status.txt",
        success="file:out/status.txt:ready",
        max_steps=6,
    ),
)


_BROKEN_GREETER = '''# Broken on purpose for the shell RL task.
print("hello"  # missing paren / string end
'''


class ShellTerminalBench:
    """One shell episode in a disposable workdir."""

    ACTIONS = ("command", "done")

    def __init__(
        self,
        task: TaskSpec | str | dict[str, Any] | None = None,
        *,
        step_penalty: float = -0.04,
        success_reward: float = 1.0,
        prefer_shell_runner: bool = True,
        workdir: Path | str | None = None,
    ) -> None:
        self.step_penalty = float(step_penalty)
        self.success_reward = float(success_reward)
        self.prefer_shell_runner = bool(prefer_shell_runner)
        self._owned_workdir = workdir is None
        self._workdir_override = Path(workdir).resolve() if workdir else None
        self.task = self._coerce_task(task)
        self.workdir: Path | None = None
        self._steps = 0
        self._done = False
        self._last: dict[str, Any] = {}
        self._history: list[dict[str, Any]] = []
        self.reset()

    @staticmethod
    def _coerce_task(task: TaskSpec | str | dict[str, Any] | None) -> TaskSpec:
        if isinstance(task, TaskSpec):
            return task
        catalog = {row.id: row for row in load_tasks()}
        if task is None:
            return catalog.get("mkdir-notes") or _DEFAULT_TASKS[0]
        if isinstance(task, str):
            if task in catalog:
                return catalog[task]
            return TaskSpec(id="custom", goal=task, success="")
        return TaskSpec(
            id=str(task.get("id") or "custom"),
            goal=str(task.get("goal") or ""),
            success=str(task.get("success") or ""),
            max_steps=int(task.get("max_steps") or 6),
            kind=str(task.get("kind") or "shell"),
            notes=str(task.get("notes") or ""),
        )

    def reset(self, task: TaskSpec | str | dict[str, Any] | None = None) -> dict[str, Any]:
        if task is not None:
            self.task = self._coerce_task(task)
        self.close()
        if self._workdir_override is not None:
            self.workdir = self._workdir_override
            self.workdir.mkdir(parents=True, exist_ok=True)
        else:
            self.workdir = Path(tempfile.mkdtemp(prefix="prometheus-shell-rl-"))
        self._steps = 0
        self._done = False
        self._last = {}
        self._history = []
        self._plant_fixtures()
        return self.observe()

    def _plant_fixtures(self) -> None:
        assert self.workdir is not None
        if self.task.id == "fix-greeter" or self.task.success.startswith("stdout:hello world"):
            (self.workdir / "greeter.py").write_text(_BROKEN_GREETER, encoding="utf-8")

    def observe(self) -> dict[str, Any]:
        assert self.workdir is not None
        listing = sorted(p.name for p in self.workdir.iterdir())
        return {
            "task_id": self.task.id,
            "goal": self.task.goal,
            "kind": "shell",
            "workdir": str(self.workdir),
            "listing": listing,
            "steps": self._steps,
            "max_steps": self.task.max_steps,
            "last": dict(self._last),
            "success": self.succeeded(),
            "snapshot": self._snapshot_text(listing),
        }

    def _snapshot_text(self, listing: list[str]) -> str:
        lines = [
            "SHELL WORKDIR (temp episode jail).",
            f"GOAL: {self.task.goal}",
            f"CWD: {self.workdir}",
            f"LISTING: {', '.join(listing) if listing else '(empty)'}",
        ]
        if self._last:
            lines.append(f"LAST_RC: {self._last.get('returncode')}")
            out = str(self._last.get("stdout") or "").strip()
            err = str(self._last.get("stderr") or "").strip()
            if out:
                lines.append(f"STDOUT: {out[:2000]}")
            if err:
                lines.append(f"STDERR: {err[:1000]}")
            if self._last.get("error"):
                lines.append(f"ERROR: {self._last.get('error')}")
        return "\n".join(lines)

    def succeeded(self) -> bool:
        assert self.workdir is not None
        rule = (self.task.success or "").strip()
        if not rule:
            return False
        if rule.startswith("dir:"):
            name = rule.split(":", 1)[1].strip().replace("\\", "/")
            return (self.workdir / name).is_dir()
        if rule.startswith("file:"):
            # file:rel/path:expected-content
            rest = rule[len("file:") :]
            if ":" in rest:
                rel, expected = rest.split(":", 1)
            else:
                rel, expected = rest, ""
            path = self.workdir / rel.replace("\\", "/")
            if not path.is_file():
                return False
            if not expected:
                return True
            try:
                text = path.read_text(encoding="utf-8")
            except Exception:
                return False
            return expected in text
        if rule.startswith("stdout:"):
            needle = rule.split(":", 1)[1]
            blob = str(self._last.get("stdout") or "")
            return needle in blob
        return False

    def score(self) -> float:
        return 1.0 if self.succeeded() else 0.0

    def step(self, action: dict[str, Any] | str | None) -> tuple[dict[str, Any], float, bool]:
        if self._done:
            return self.observe(), 0.0, True
        self._steps += 1

        if isinstance(action, str):
            action = {"action": "command", "command": action}
        action = action or {}
        act = str(action.get("action") or "command").strip().lower()
        if act in {"", "done"}:
            self._done = True
            reward = self.success_reward if self.succeeded() else self.step_penalty
            return self.observe(), reward, True

        command = str(action.get("command") or action.get("text") or "").strip()
        self._last = self._run_command(command)
        self._history.append({"command": command, **self._last})

        won = self.succeeded()
        hit_cap = self._steps >= self.task.max_steps
        self._done = won or hit_cap
        reward = self.success_reward if won else self.step_penalty
        return self.observe(), reward, self._done

    def _run_command(self, command: str) -> dict[str, Any]:
        assert self.workdir is not None
        if not command:
            return {
                "ok": False,
                "returncode": -1,
                "stdout": "",
                "stderr": "",
                "error": "empty command",
                "via": "local",
            }

        blocked = self._block_reason(command)
        if blocked:
            return {
                "ok": False,
                "returncode": -1,
                "stdout": "",
                "stderr": "",
                "error": f"Command blocked: {blocked}",
                "via": "guard",
            }

        if self.prefer_shell_runner:
            got = self._try_shell_runner(command)
            if got is not None:
                return got
        return self._local_subprocess(command)

    def _block_reason(self, command: str) -> str | None:
        try:
            from tools.shell_runner import why_command_blocked

            return why_command_blocked(command)
        except Exception:
            return None

    def _try_shell_runner(self, command: str) -> dict[str, Any] | None:
        try:
            from tools import shell_runner
        except Exception:
            return None
        if not shell_runner.is_shell_enabled():
            return None
        prev = os.environ.get("PROMETHEUS_SHELL_WORKDIR")
        os.environ["PROMETHEUS_SHELL_WORKDIR"] = str(self.workdir)
        try:
            result = shell_runner.run_shell_command(command, timeout_sec=30.0)
        finally:
            if prev is None:
                os.environ.pop("PROMETHEUS_SHELL_WORKDIR", None)
            else:
                os.environ["PROMETHEUS_SHELL_WORKDIR"] = prev
        if not isinstance(result, dict):
            return None
        # If shell_runner ignored our workdir (coding scope), fall back.
        err = str(result.get("error") or "")
        if "disabled" in err.lower():
            return None
        out = {
            "ok": bool(result.get("ok")),
            "returncode": int(result.get("returncode") or -1),
            "stdout": str(result.get("stdout") or ""),
            "stderr": str(result.get("stderr") or ""),
            "error": result.get("error"),
            "via": "shell_runner",
            "shell": result.get("shell"),
        }
        return out

    def _local_subprocess(self, command: str) -> dict[str, Any]:
        assert self.workdir is not None
        if sys.platform == "win32":
            exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
            argv = [
                exe,
                "-NoLogo",
                "-NoProfile",
                "-Command",
                command,
            ]
        else:
            shell = shutil.which("bash") or shutil.which("sh") or "/bin/sh"
            argv = [shell, "-lc", command]
        try:
            completed = subprocess.run(
                argv,
                cwd=str(self.workdir),
                capture_output=True,
                text=True,
                timeout=30,
                encoding="utf-8",
                errors="replace",
            )
            return {
                "ok": completed.returncode == 0,
                "returncode": completed.returncode,
                "stdout": completed.stdout or "",
                "stderr": completed.stderr or "",
                "error": None,
                "via": "local",
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "returncode": -1,
                "stdout": "",
                "stderr": "",
                "error": "timeout",
                "via": "local",
            }
        except Exception as exc:
            return {
                "ok": False,
                "returncode": -1,
                "stdout": "",
                "stderr": "",
                "error": str(exc),
                "via": "local",
            }

    def run_scripted(self) -> dict[str, Any]:
        self.reset()
        total = 0.0
        for command in self._scripted_commands():
            obs, reward, done = self.step({"action": "command", "command": command})
            total += reward
            if done:
                break
        if not self._done:
            obs, reward, _ = self.step({"action": "done"})
            total += reward
        return {
            "task_id": self.task.id,
            "success": self.succeeded(),
            "score": self.score(),
            "steps": self._steps,
            "return": total,
            "obs": self.observe(),
            "history": list(self._history),
        }

    def _scripted_commands(self) -> list[str]:
        tid = self.task.id
        win = sys.platform == "win32"
        if tid == "mkdir-notes":
            return ["New-Item -ItemType Directory -Force -Path notes" if win else "mkdir -p notes"]
        if tid == "write-hello":
            if win:
                return ["Set-Content -Path hello.txt -Value 'hello-rl' -Encoding utf8"]
            return ["printf 'hello-rl' > hello.txt"]
        if tid == "echo-marker":
            return ["Write-Output PROMETHEUS-SHELL-OK" if win else "echo PROMETHEUS-SHELL-OK"]
        if tid == "fix-greeter":
            py = "print('hello world')\n"
            if win:
                # PowerShell here-string into greeter.py, then run.
                return [
                    "@'\n" + py + "'@ | Set-Content -Path greeter.py -Encoding utf8",
                    f"{sys.executable} greeter.py",
                ]
            return [
                "printf \"%s\\n\" \"print('hello world')\" > greeter.py",
                f"{sys.executable} greeter.py",
            ]
        if tid == "mkdir-and-write":
            if win:
                return [
                    "New-Item -ItemType Directory -Force -Path out | Out-Null; "
                    "Set-Content -Path out/status.txt -Value 'ready' -Encoding utf8"
                ]
            return ["mkdir -p out && printf 'ready' > out/status.txt"]
        return []

    def close(self) -> None:
        if self._owned_workdir and self.workdir is not None:
            try:
                shutil.rmtree(self.workdir, ignore_errors=True)
            except Exception:
                pass
        if self._owned_workdir:
            self.workdir = None
