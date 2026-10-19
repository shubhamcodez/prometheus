"""Shareable deny list for paths the model must not read.

Built-in rules always block secret filenames. A repo `.agentignore` and a
user file at `<data>/agentignore` add gitignore-style rules. `!` un-ignores.
Read, grep, and the host shell all call `deny_reason` before any content
is returned.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

_DEFAULT_RULES = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "**/.ssh/**",
    "**/.aws/**",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "credentials.json",
    "**/secrets/**",
)

_SECRET_IN_COMMAND = re.compile(
    r"(?i)(?:^|[\s'\"=])(?:"
    r"\.env(?:\.[A-Za-z0-9_-]+)?|"
    r"[^\s'\"]+\.(?:pem|key|p12|pfx)|"
    r"id_rsa|id_ed25519|id_ecdsa|id_dsa|"
    r"credentials\.json"
    r")(?:$|[\s'\"])"
)
_SECRET_DIR_IN_COMMAND = re.compile(r"(?i)(?:^|[\s'\"\\/])\.(?:ssh|aws)(?:[\\/]|$)")


def _rule_to_regex(rule: str) -> re.Pattern[str]:
    pat = rule.replace("\\", "/").strip()
    directory = pat.endswith("/")
    if directory:
        pat = pat[:-1]
    anchored = pat.startswith("/")
    if anchored:
        pat = pat[1:]
    elif "/" not in pat:
        pat = f"**/{pat}"
    out: list[str] = []
    i = 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pat.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        ch = pat[i]
        if ch == "*":
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(ch))
        i += 1
    body = "".join(out)
    if directory:
        body += "(?:/.*)?"
    return re.compile(f"^(?:{body})$", re.I)


def _parse(text: str) -> list[tuple[bool, re.Pattern[str]]]:
    compiled: list[tuple[bool, re.Pattern[str]]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        neg = line.startswith("!")
        rule = line[1:].strip() if neg else line
        if not rule:
            continue
        try:
            compiled.append((neg, _rule_to_regex(rule)))
        except re.error:
            continue
    return compiled


def _read_text(path: Path) -> str:
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return ""


def global_ignore_file() -> Path:
    try:
        from config import data_root

        return data_root() / "agentignore"
    except Exception:
        return Path.home() / ".prometheus" / "agentignore"


def rules_for(root: Path | None) -> list[tuple[bool, re.Pattern[str]]]:
    chunks = ["\n".join(_DEFAULT_RULES), _read_text(global_ignore_file())]
    if root is not None:
        chunks.append(_read_text(Path(root) / ".agentignore"))
    return _parse("\n".join(chunks))


def path_denied(rel: str, rules: list[tuple[bool, re.Pattern[str]]] | None = None, *, root: Path | None = None) -> bool:
    """True when `rel` must not be read. `rel` is workspace-relative, slash-separated."""
    text = (rel or "").replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    if not text or text.endswith("/"):
        return False
    active = rules if rules is not None else rules_for(root)
    denied = False
    for neg, rx in active:
        if rx.match(text):
            denied = not neg
    return denied


def deny_reason(rel: str, *, root: Path | None = None) -> str | None:
    if path_denied(rel, root=root):
        return f"Refused by .agentignore: {rel.replace(chr(92), '/')}"
    return None


def command_deny_reason(command: str, *, root: Path | None = None) -> str | None:
    """Refuse a shell command that names a denied path. Quote-stripping is not a bypass."""
    cmd = (command or "").strip()
    if not cmd:
        return None
    flat = cmd.replace("'", " ").replace('"', " ")
    if _SECRET_IN_COMMAND.search(flat) or _SECRET_DIR_IN_COMMAND.search(flat):
        return "Command names a secret path blocked by .agentignore."
    rules = rules_for(root)
    for token in re.split(r"\s+", flat):
        token = token.strip().strip(",;")
        if not token:
            continue
        rel = token.replace("\\", "/").strip()
        while rel.startswith("./"):
            rel = rel[2:]
        if path_denied(rel, rules):
            return f"Command names a path blocked by .agentignore: {rel}"
        if root is not None:
            try:
                candidate = Path(token).expanduser()
                if not candidate.is_absolute():
                    candidate = (Path(root) / token)
                candidate = candidate.resolve()
                rel_root = candidate.relative_to(Path(root).resolve()).as_posix()
            except (OSError, ValueError):
                continue
            if path_denied(rel_root, rules):
                return f"Command names a path blocked by .agentignore: {rel_root}"
    return None
