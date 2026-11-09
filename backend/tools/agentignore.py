"""Shareable deny list for paths the model must not read.

Built-in rules always block secret filenames. A repo `.agentignore` and a
user file at `<data>/agentignore` add gitignore-style rules. `!` un-ignores
a rule from those files. It cannot un-ignore a built-in secret name.
Read, grep, and the host shell all call `deny_reason` before any content
is returned.
"""
from __future__ import annotations

import os
import re
import stat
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
_IGNORE_MAX = 256_000
_IGNORE_LINE_MAX = 1_024
_DENY_ALL = re.compile("^.*$")
_BUILTIN_RULES: list[tuple[bool, re.Pattern[str]]] | None = None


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


def _read_ignore(path: Path) -> str | None:
    """Ignore text, or None when the file is too large to trust a partial read."""
    try:
        if not path.is_file():
            return ""
        if path.stat().st_size > _IGNORE_MAX:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for line in text.splitlines():
        if len(line) > _IGNORE_LINE_MAX:
            return None
    return text


def global_ignore_file() -> Path:
    try:
        from config import data_root

        return data_root() / "agentignore"
    except Exception:
        return Path.home() / ".prometheus" / "agentignore"


def _file_stamp(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
    except OSError:
        return (0, 0)
    if not stat.S_ISREG(st.st_mode):
        return (0, 0)
    return (int(st.st_mtime_ns), int(st.st_size))


_RULES_CACHE: dict[tuple, list[tuple[bool, re.Pattern[str]]]] = {}
_RULES_CACHE_MAX = 16


def rules_for(root: Path | None) -> list[tuple[bool, re.Pattern[str]]]:
    """Compiled ignore rules. Rebuilt when an ignore file's time or size changes."""
    gpath = global_ignore_file()
    root_key = ""
    repo_stamp = (0, 0)
    if root is not None:
        root_key = os.path.normcase(str(Path(root)))
        repo_stamp = _file_stamp(Path(root) / ".agentignore")
    key = (root_key, _file_stamp(gpath), repo_stamp)
    cached = _RULES_CACHE.get(key)
    if cached is not None:
        return cached
    global_text = _read_ignore(gpath)
    repo_text = _read_ignore(Path(root) / ".agentignore") if root is not None else ""
    if global_text is None or repo_text is None:
        compiled = [(False, _DENY_ALL)]
    else:
        chunks = ["\n".join(_DEFAULT_RULES), global_text]
        if repo_text:
            chunks.append(repo_text)
        compiled = _parse("\n".join(chunks))
    _RULES_CACHE[key] = compiled
    while len(_RULES_CACHE) > _RULES_CACHE_MAX:
        _RULES_CACHE.pop(next(iter(_RULES_CACHE)))
    return compiled


def _builtin_rules() -> list[tuple[bool, re.Pattern[str]]]:
    global _BUILTIN_RULES
    if _BUILTIN_RULES is None:
        _BUILTIN_RULES = _parse("\n".join(_DEFAULT_RULES))
    return _BUILTIN_RULES


def _collapse_rel(text: str) -> str:
    """Drop `.` and `..` so `src/../.env` is the same path as `.env`."""
    parts: list[str] = []
    for part in text.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


def _builtin_secret(text: str) -> bool:
    for _neg, rx in _builtin_rules():
        if rx.match(text):
            return True
    return False


def path_denied(rel: str, rules: list[tuple[bool, re.Pattern[str]]] | None = None, *, root: Path | None = None) -> bool:
    """True when `rel` must not be read. `rel` is workspace-relative, slash-separated."""
    text = (rel or "").replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    collapsed = _collapse_rel(text)
    # A repo or user `!.env` is applied later and must not clear this.
    if collapsed and _builtin_secret(collapsed):
        return True
    if not collapsed or text.endswith("/"):
        return False
    active = rules if rules is not None else rules_for(root)
    denied = False
    for neg, rx in active:
        if rx.match(collapsed):
            denied = not neg
    return denied


def deny_reason(rel: str, *, root: Path | None = None, rules: list[tuple[bool, re.Pattern[str]]] | None = None) -> str | None:
    if path_denied(rel, rules, root=root):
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
