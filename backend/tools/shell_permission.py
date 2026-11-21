"""Argv-aware shell risk classification.

Authorization must not treat an unknown or mutating command as a read just
because a substring list missed it. Unknown commands are high-impact
(deny-unknown / require approval). This is not a full shell parser.
"""
from __future__ import annotations

import os
import re
import shlex
from agents.lifecycles.approval import ActionRisk

# Split pipelines / chains. Not a full shell grammar.
_SEGMENT_SPLIT = re.compile(r"(?:&&|\|\||[;|\n])")
# Redirect / file write operators that are not comparison tokens.
_REDIRECT = re.compile(r"(?:^|[\s\d])>{1,2}\s*[^=]|<{1,2}\s*|Out-File\b|Set-Content\b|Add-Content\b|Tee-Object\b", re.I)

_READ_BASENAMES = frozenset(
    {
        "ls",
        "dir",
        "cat",
        "type",
        "get-content",
        "gc",
        "get-childitem",
        "gci",
        "pwd",
        "get-location",
        "gl",
        "whoami",
        "hostname",
        "uname",
        "date",
        "get-date",
        "echo",
        "write-output",
        "write-host",
        "printf",
        "head",
        "tail",
        "wc",
        "findstr",
        "select-string",
        "rg",
        "grep",
        "find",
        "where",
        "where.exe",
        "which",
        "env",
        "printenv",
        "get-variable",
        "gv",
        "tree",
        "stat",
        "file",
        "du",
        "df",
        "free",
        "uptime",
        "id",
        "groups",
        "true",
        "false",
        "test",
        "basename",
        "dirname",
        "realpath",
        "readlink",
        "nl",
        "od",
        "hexdump",
        "sha256sum",
        "md5sum",
        "certutil",
        "get-filehash",
        "get-ciminstance",
        "gcim",
        "get-wmiobject",
        "gwmi",
        "get-process",
        "gps",
        "get-service",
        "gsv",
        "get-computerinfo",
        "systeminfo",
        "ver",
        "help",
        "man",
        "whatis",
        "apropos",
        "cal",
        "time",
        "measure-object",
        "select-object",
        "sort-object",
        "format-list",
        "format-table",
        "out-string",
        "convertto-json",
        "convertfrom-json",
    }
)

_GIT_READ = frozenset(
    {
        "status",
        "log",
        "diff",
        "show",
        "branch",
        "tag",
        "remote",
        "rev-parse",
        "describe",
        "ls-files",
        "ls-tree",
        "blame",
        "shortlog",
        "config",
        "help",
        "version",
        "--version",
        "-v",
    }
)
_GIT_HIGH = frozenset({"push"})
_GIT_WRITE = frozenset(
    {
        "add",
        "commit",
        "checkout",
        "switch",
        "restore",
        "reset",
        "merge",
        "rebase",
        "cherry-pick",
        "clean",
        "mv",
        "rm",
        "pull",
        "fetch",
        "clone",
        "init",
        "am",
        "revert",
        "tag",
        "notes",
        "submodule",
        "worktree",
        "stash",
    }
)

_HIGH_BASENAMES = frozenset(
    {
        "rm",
        "rmdir",
        "rd",
        "del",
        "erase",
        "remove-item",
        "ri",
        "format",
        "format.com",
        "shutdown",
        "stop-computer",
        "restart-computer",
        "reboot",
        "mkfs",
        "mkfs.ext4",
        "dd",
        "cipher",
        "diskpart",
        "reg",
        "regedit",
        "bcdedit",
        "schtasks",
        "sc",
        "sc.exe",
        "netsh",
        "takeown",
        "icacls",
        "chmod",
        "chown",
        "chgrp",
        "sudo",
        "doas",
        "su",
        "pkexec",
    }
)

# Interpreters and package managers can mutate the host; never auto-read.
_WRITE_BASENAMES = frozenset(
    {
        "mv",
        "move",
        "move-item",
        "mi",
        "cp",
        "copy",
        "copy-item",
        "cpi",
        "mkdir",
        "md",
        "ni",
        "new-item",
        "touch",
        "tee",
        "tee-object",
        "set-content",
        "add-content",
        "out-file",
        "clear-content",
        "rename",
        "rename-item",
        "ren",
        "attrib",
        "pip",
        "pip3",
        "npm",
        "npx",
        "pnpm",
        "yarn",
        "bun",
        "cargo",
        "go",
        "dotnet",
        "poetry",
        "uv",
        "conda",
        "python",
        "python3",
        "py",
        "node",
        "nodejs",
        "deno",
        "perl",
        "ruby",
        "php",
        "lua",
        "r",
        "rscript",
        "bash",
        "sh",
        "zsh",
        "fish",
        "pwsh",
        "powershell",
        "powershell.exe",
        "cmd",
        "cmd.exe",
        "docker",
        "podman",
        "kubectl",
        "helm",
        "terraform",
        "ansible",
        "make",
        "cmake",
        "ninja",
        "msbuild",
        "sed",
        "awk",
        "perl",
        "curl",
        "wget",
        "invoke-webrequest",
        "iwr",
        "invoke-restmethod",
        "irm",
        "invoke-expression",
        "iex",
        "start-process",
        "start",
        "nohup",
        "xargs",
        "install",
        "apt",
        "apt-get",
        "yum",
        "dnf",
        "brew",
        "choco",
        "winget",
        "scoop",
        "msiexec",
        "tar",
        "unzip",
        "expand-archive",
        "compress-archive",
        "git",
        "gh",
        "svn",
        "hg",
    }
)

_RISK_RANK = {
    ActionRisk.READ.value: 0,
    ActionRisk.WRITE.value: 1,
    ActionRisk.HIGH_IMPACT.value: 2,
}


def _basename(token: str) -> str:
    name = (token or "").strip().strip("\"'").replace("\\", "/")
    if "/" in name:
        name = name.rsplit("/", 1)[-1]
    return name.lower()


def _segments(command: str) -> list[str]:
    return [part.strip() for part in _SEGMENT_SPLIT.split(command or "") if part.strip()]


def _argv(segment: str) -> list[str]:
    text = (segment or "").strip()
    if not text:
        return []
    posix = os.name != "nt"
    try:
        parts = shlex.split(text, posix=posix)
    except ValueError:
        parts = text.split()
    return [p for p in parts if p]


def _git_verb(argv: list[str]) -> str:
    """First non-option git verb, skipping ``-C path`` / ``-c key=val`` pairs."""
    skip_next = False
    for token in argv[1:]:
        if skip_next:
            skip_next = False
            continue
        low = token.lower()
        if low in {"-c", "-C"} or low.startswith("--git-dir") or low.startswith("--work-tree"):
            if "=" not in token:
                skip_next = True
            continue
        if token.startswith("-"):
            continue
        return low
    return ""


def _git_risk(argv: list[str]) -> str:
    sub = _git_verb(argv)
    if not sub:
        return ActionRisk.READ.value
    if sub in _GIT_HIGH:
        return ActionRisk.HIGH_IMPACT.value
    if sub == "stash":
        # ``git stash list|show`` are reads; bare stash / push / drop / pop mutate.
        after: list[str] = []
        seen_stash = False
        skip_next = False
        for token in argv[1:]:
            if skip_next:
                skip_next = False
                continue
            low = token.lower()
            if low in {"-c", "-C"} or low.startswith("--git-dir") or low.startswith("--work-tree"):
                if "=" not in token:
                    skip_next = True
                continue
            if token.startswith("-"):
                continue
            if not seen_stash and low == "stash":
                seen_stash = True
                continue
            if seen_stash:
                after.append(low)
                break
        if after and after[0] in {"list", "show"}:
            return ActionRisk.READ.value
        return ActionRisk.WRITE.value
    if sub in _GIT_WRITE:
        return ActionRisk.WRITE.value
    if sub in _GIT_READ:
        return ActionRisk.READ.value
    return ActionRisk.HIGH_IMPACT.value


def _segment_risk(segment: str) -> str:
    if _REDIRECT.search(segment or ""):
        # Redirect alone is at least a write; destructive basenames elevate below.
        floor = ActionRisk.WRITE.value
    else:
        floor = ActionRisk.READ.value
    argv = _argv(segment)
    if not argv:
        return ActionRisk.HIGH_IMPACT.value
    base = _basename(argv[0])
    if not base:
        return ActionRisk.HIGH_IMPACT.value
    if base in {"git", "git.exe"}:
        risk = _git_risk(argv)
    elif base in _HIGH_BASENAMES:
        risk = ActionRisk.HIGH_IMPACT.value
    elif base in _WRITE_BASENAMES:
        risk = ActionRisk.WRITE.value
    elif base in _READ_BASENAMES:
        risk = ActionRisk.READ.value
    else:
        # Deny-unknown: never treat as an auto-approved read.
        risk = ActionRisk.HIGH_IMPACT.value
    if _RISK_RANK[risk] < _RISK_RANK[floor]:
        return floor
    return risk


def _worse(left: str, right: str) -> str:
    if _RISK_RANK.get(right, 0) > _RISK_RANK.get(left, 0):
        return right
    return left


def classify_shell_risk(command: str) -> str:
    """Return ActionRisk value: read | write | high_impact."""
    cmd = (command or "").strip()
    if not cmd:
        return ActionRisk.HIGH_IMPACT.value
    worst = ActionRisk.READ.value
    parts = _segments(cmd)
    if not parts:
        return ActionRisk.HIGH_IMPACT.value
    for segment in parts:
        worst = _worse(worst, _segment_risk(segment))
    return worst


def classify_shell_command(command: str) -> str:
    """Alias used by HITL / autonomy gates."""
    return classify_shell_risk(command)


def is_unknown_shell_command(command: str) -> bool:
    """True when every segment falls through deny-unknown (not on a known list)."""
    for segment in _segments(command or ""):
        argv = _argv(segment)
        if not argv:
            return True
        base = _basename(argv[0])
        if base in {"git", "git.exe"}:
            continue
        if base in _READ_BASENAMES or base in _WRITE_BASENAMES or base in _HIGH_BASENAMES:
            continue
        return True
    return False
