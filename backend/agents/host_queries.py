"""Read-only facts about this machine. Each one is a real shell command."""
from __future__ import annotations

import os
import re
from typing import Optional

from agents.local_clock import asks_for_clock, clock_command, shell_run_record

_NOT_HOST = re.compile(
    r"\b(?:remind|schedule|scheduling|meeting|calendar|appointment|inbox|email|"
    r"write|draft|edit|fix|bug|refactor|implement|function|unit test|spec file)\b",
    re.IGNORECASE,
)

_SPECS = re.compile(
    r"\b(?:specs|specifications|hardware|system info(?:rmation)?|"
    r"about (?:my|this) (?:pc|computer|machine)|my (?:pc|computer)(?:'s)? specs)\b",
    re.IGNORECASE,
)
_CPU = re.compile(r"\b(?:cpu|processor)\b", re.IGNORECASE)
_RAM = re.compile(
    r"\b(?:how much ram|how much memory|system ram|physical memory|installed ram|ram)\b",
    re.IGNORECASE,
)
_DISK = re.compile(
    r"\b(?:disk space|free space|drive space|hard drive|storage left)\b",
    re.IGNORECASE,
)
_OS = re.compile(
    r"\b(?:operating system|windows version|what os|which os|os version|macos version)\b",
    re.IGNORECASE,
)
_HOSTNAME = re.compile(r"\b(?:hostname|computer name|machine name)\b", re.IGNORECASE)
_USER = re.compile(r"\b(?:who am i|whoami|current user|logged[- ]in user)\b", re.IGNORECASE)
_PY = re.compile(r"\b(?:python version|version of python)\b", re.IGNORECASE)
_NODE = re.compile(r"\b(?:node(?:\.?js)? version|version of node)\b", re.IGNORECASE)
_PSVER = re.compile(r"\b(?:powershell version|pwsh version)\b", re.IGNORECASE)

_NUDGE = re.compile(
    r"^(?:now|and\??|do it|run it|go ahead)\s*[.!?]*$"
    r"|\buse a tool\b"
    r"|\byou said that again\b"
    r"|\bwe are on agent mode\b",
    re.IGNORECASE,
)


def _windows() -> bool:
    return os.name == "nt"


def _specs_command() -> str:
    if _windows():
        return (
            "$os = Get-CimInstance Win32_OperatingSystem; "
            "$cs = Get-CimInstance Win32_ComputerSystem; "
            "$cpu = @(Get-CimInstance Win32_Processor)[0]; "
            "$disks = @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3'); "
            "Write-Output ('Computer: ' + $cs.Name); "
            "Write-Output ('User: ' + $cs.UserName); "
            "Write-Output ('OS: ' + $os.Caption + ' ' + $os.Version); "
            "Write-Output ('CPU: ' + $cpu.Name); "
            "Write-Output ('Cores: ' + $cpu.NumberOfCores + ' physical, ' + $cpu.NumberOfLogicalProcessors + ' logical'); "
            "Write-Output ('RAM GB: ' + [math]::Round($cs.TotalPhysicalMemory/1GB, 1)); "
            "foreach ($d in $disks) { Write-Output ('Disk ' + $d.DeviceID + ' free GB ' + [math]::Round($d.FreeSpace/1GB, 1) + ' of ' + [math]::Round($d.Size/1GB, 1)) }"
        )
    return (
        "printf 'Computer: '; hostname; printf 'User: '; whoami; uname -srvm; "
        "echo '--- cpu ---'; (lscpu || sysctl -n machdep.cpu.brand_string) 2>/dev/null | sed -n '1,12p'; "
        "echo '--- memory ---'; (free -h || vm_stat) 2>/dev/null; "
        "echo '--- disks ---'; df -h"
    )


def _commands_for(text: str) -> list[str]:
    head = (text or "").strip().split("\n\n", 1)[0]
    if not head or len(head) > 500 or _NOT_HOST.search(head):
        return []
    if asks_for_clock(head):
        return [clock_command()]
    if _SPECS.search(head):
        return [_specs_command()]
    commands: list[str] = []
    if _CPU.search(head):
        if _windows():
            commands.append(
                "(Get-CimInstance Win32_Processor | Select-Object -First 1 Name, NumberOfCores, NumberOfLogicalProcessors, MaxClockSpeed | Format-List | Out-String).Trim()"
            )
        else:
            commands.append("(lscpu || sysctl -n machdep.cpu.brand_string) 2>/dev/null")
    if _RAM.search(head):
        if _windows():
            commands.append("[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB, 1)")
        else:
            commands.append("(free -h || vm_stat) 2>/dev/null")
    if _DISK.search(head):
        if _windows():
            commands.append(
                "Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { '{0} free GB {1} of {2}' -f $_.DeviceID, [math]::Round($_.FreeSpace/1GB, 1), [math]::Round($_.Size/1GB, 1) }"
            )
        else:
            commands.append("df -h")
    if _OS.search(head):
        if _windows():
            commands.append(
                "(Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version | Format-List | Out-String).Trim()"
            )
        else:
            commands.append("uname -srvm")
    if _HOSTNAME.search(head):
        commands.append("hostname")
    if _USER.search(head):
        commands.append("whoami")
    if _PY.search(head):
        commands.append("python --version")
    if _NODE.search(head):
        commands.append("node --version")
    if _PSVER.search(head):
        if _windows():
            commands.append("$PSVersionTable.PSVersion.ToString()")
        else:
            commands.append("pwsh -NoProfile -Command '$PSVersionTable.PSVersion.ToString()'")
    return commands


def host_commands(message: str, recent_turns: Optional[list] = None) -> list[str]:
    """Commands that answer this turn from this machine, or an empty list."""
    found = _commands_for(message or "")
    if found:
        return found
    head = (message or "").strip()
    if not head or len(head) > 400 or not _NUDGE.search(head):
        return []
    for turn in reversed(recent_turns or []):
        if not isinstance(turn, dict):
            continue
        prior = _commands_for(str(turn.get("content") or ""))
        if prior:
            return prior
    return []


def run_host_query(
    message: str,
    recent_turns: Optional[list] = None,
    run_id: str | None = None,
) -> Optional[tuple[str, dict]]:
    """Run the machine command and return its output plus the shell card."""
    commands = host_commands(message, recent_turns)
    if not commands:
        return None
    from agents.execution_policy import assert_allowed

    if assert_allowed("shell"):
        return None
    from canonical_json import canonical_json
    from tools.shell_runner import run_shell_command

    pairs: list[tuple[str, dict]] = []
    chunks: list[str] = []
    for command in commands:
        result = run_shell_command(command, run_id=run_id)
        pairs.append((command, result))
        stdout = str(result.get("stdout") or "").strip()
        stderr = str(result.get("stderr") or "").strip()
        shown = stdout or stderr or str(result.get("error") or "(no output)")
        chunks.append(shown if len(commands) == 1 else f"$ {command}\n{shown}")
    runs = [shell_run_record(command, result) for command, result in pairs]
    last_command, last = pairs[-1]
    body = {
        "ok": all(bool(item.get("ok")) for item in runs),
        "command": last_command if len(pairs) == 1 else "\n".join(command for command, _result in pairs),
        "stdout": "\n\n".join(chunks),
        "stderr": str(last.get("stderr") or "").strip(),
        "returncode": last.get("returncode"),
        "error": last.get("error"),
    }
    tool = {
        "name": "shell",
        "input": (last_command if len(pairs) == 1 else (message or last_command))[:2000],
        "result": canonical_json(body),
        "runs": runs,
    }
    return "\n\n".join(chunks), tool
