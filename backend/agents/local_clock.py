"""This machine's clock. Date and time questions run one shell command and show it."""
from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Optional

_DIRECT = re.compile(
    r"(?ix)"
    r"\bwhat\s+date\s+is\s+(?:it|today)\b"
    r"|\bwhat\s+day\s+is\s+(?:it|today)\b"
    r"|\bwhat\s+time\s+is\s+it\b"
    r"|\bwhat(?:'s| is|s)\s+(?:the\s+)?(?:current\s+)?(?:date|time)\b"
    r"|\btoday'?s\s+date\b"
    r"|\bcurrent\s+(?:date|time)\b"
    r"|\bdate\s+today\b"
    r"|\btime\s+right\s+now\b"
    r"|\braw\s+date\b"
    r"|\bdate\s+(?:output|line|command)\b"
    r"|\bsystem\s+date\b"
    r"|\bwhat\s+date\s+did\b"
    r"|\bpaste\s+the\s+raw\b"
)

_NUDGE = re.compile(
    r"(?ix)"
    r"^(?:now|and\??|do it|run it|go ahead)\s*[.!?]*$"
    r"|\buse\s+a\s+tool\b"
    r"|\byou\s+said\s+that\s+again\b"
    r"|\bwe\s+are\s+on\s+agent\s+mode\b"
)

_NOT_CLOCK = re.compile(
    r"(?ix)\b(?:remind|schedule|scheduling|meeting|calendar|appointment|inbox|email|every\s+day|every\s+morning)\b"
)

_PRIOR = re.compile(
    r"(?ix)\b(?:today'?s\s+date|current\s+date|current\s+time|local\s+clock|system\s+date|raw\s+date|what\s+date|what\s+time|what\s+day)\b"
)


def format_local_clock(moment: datetime | None = None) -> str:
    """One line a person can read, plus the ISO timestamp from this machine."""
    current = moment or datetime.now().astimezone()
    if current.tzinfo is None:
        current = current.astimezone()
    hour = current.strftime("%I").lstrip("0") or "12"
    clock = f"{hour}:{current.strftime('%M')} {current.strftime('%p')}"
    tz = current.tzname() or "local"
    date = f"{current.strftime('%A')}, {current.strftime('%B')} {current.day}, {current.year}"
    iso = current.isoformat(timespec="seconds")
    return f"{date}, {clock} {tz} ({iso})"


def clock_prompt_block(moment: datetime | None = None) -> str:
    return (
        "LOCAL CLOCK (this machine, authoritative):\n"
        f"{format_local_clock(moment)}\n"
        "When the user asks what date or time it is, answer from this clock. "
        "Do not say you lack a clock, and do not offer to run a command for it."
    )


def asks_for_clock(message: str, recent_turns: Optional[list] = None) -> bool:
    """True when the turn is asking for this machine's date or time."""
    text = (message or "").strip()
    if not text or len(text) > 400:
        return False
    if _NOT_CLOCK.search(text):
        return False
    if _DIRECT.search(text):
        return True
    if _NUDGE.search(text) and _prior_clock(recent_turns):
        return True
    return False


def _prior_clock(recent_turns: Optional[list]) -> bool:
    for turn in recent_turns or []:
        if not isinstance(turn, dict):
            continue
        content = str(turn.get("content") or "")
        if _NOT_CLOCK.search(content) and not _DIRECT.search(content):
            continue
        if _DIRECT.search(content) or _PRIOR.search(content):
            return True
    return False


def clock_reply(
    message: str,
    recent_turns: Optional[list] = None,
    *,
    now: datetime | None = None,
) -> Optional[str]:
    """The clock line, or None when this turn is not a clock question."""
    if not asks_for_clock(message, recent_turns):
        return None
    return format_local_clock(now)


def clock_command() -> str:
    """One read-only command that prints the local date and time."""
    return "Get-Date" if os.name == "nt" else "date"


def shell_run_record(command: str, result: dict) -> dict:
    """A terminal row the chat can paint: the command, then its output."""
    error = result.get("error")
    ok = result.get("ok")
    if ok is None:
        ok = result.get("returncode") == 0 and not error
    return {
        "terminal": True,
        "ok": bool(ok),
        "display": (command or "shell")[:240],
        "stdout": str(result.get("stdout") or "")[:700],
        "stderr": str(result.get("stderr") or "")[:180],
        "error": (str(error)[:240] if error else None),
        "returncode": result.get("returncode"),
        "runtime": result.get("shell") or "shell",
    }


def shell_tool_payload(command: str, result: dict, *, goal: str = "") -> dict:
    """Tool log the chat renders as a shell block, plus terminal rows."""
    from canonical_json import canonical_json

    stdout = str(result.get("stdout") or "")
    stderr = str(result.get("stderr") or "")
    record = shell_run_record(command, result)
    body = {
        "ok": record["ok"],
        "command": command,
        "stdout": stdout.strip(),
        "stderr": stderr.strip(),
        "returncode": result.get("returncode"),
        "error": result.get("error"),
    }
    return {
        "name": "shell",
        "input": (command or goal)[:2000],
        "result": canonical_json(body),
        "runs": [record],
    }


def run_clock_shell(run_id: str | None = None) -> tuple[str, dict]:
    """Run the date command and return its output plus the shell card."""
    from agents.execution_policy import assert_allowed
    from tools.shell_runner import run_shell_command

    command = clock_command()
    blocked = assert_allowed("shell")
    if blocked:
        return blocked, {"name": "shell", "input": command, "result": "blocked"}
    result = run_shell_command(command, run_id=run_id)
    tool = shell_tool_payload(command, result)
    stdout = str(result.get("stdout") or "").strip()
    stderr = str(result.get("stderr") or "").strip()
    if stdout:
        reply = stdout
    elif stderr:
        reply = stderr
    else:
        reply = str(result.get("error") or "The date command returned no output.")
    return reply, tool
