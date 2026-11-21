"""File-based slash commands (.agents/commands, .claude/commands, …)."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Optional

from config import get_workspace_root
from tools.skills import _parse_frontmatter, discover_skills

COMMAND_DIRS = (
    ".agents/commands",
    ".prometheus/commands",
    ".cursor/commands",
    ".claude/commands",
)

_CMD_FILE_MAX = 16_000


def _read_command(path: Path) -> str | None:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return handle.read(_CMD_FILE_MAX)
    except OSError:
        return None

_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9:_-]{0,48}$")
_CMD_CACHE: dict[tuple[str, int], tuple[float, list[dict[str, Any]]]] = {}
_CMD_TTL = 8.0
_CMD_MAX = 8


def _load_commands(root: str, max_commands: int, now: float) -> list[dict[str, Any]] | None:
    key = (root, max_commands)
    hit = _CMD_CACHE.get(key)
    if hit is None:
        return None
    if now - hit[0] >= _CMD_TTL:
        _CMD_CACHE.pop(key, None)
        return None
    return [dict(item) for item in hit[1]]


def _store_commands(root: str, max_commands: int, now: float, found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for key, item in list(_CMD_CACHE.items()):
        if now - item[0] >= _CMD_TTL:
            _CMD_CACHE.pop(key, None)
    _CMD_CACHE[(root, max_commands)] = (now, found)
    while len(_CMD_CACHE) > _CMD_MAX:
        oldest = min(_CMD_CACHE, key=lambda item: _CMD_CACHE[item][0])
        _CMD_CACHE.pop(oldest, None)
    return [dict(item) for item in found]


def discover_commands(workspace_root: Optional[str] = None, max_commands: int = 40) -> list[dict[str, Any]]:
    raw = (workspace_root or get_workspace_root() or "").strip()
    if not raw:
        return []
    now = time.monotonic()
    cached = _load_commands(raw, max_commands, now)
    if cached is not None:
        return cached
    root = Path(raw)
    if not root.is_dir():
        return []
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rel in COMMAND_DIRS:
        base = root / rel
        if not base.is_dir():
            continue
        from tools.workspace_io import walk_tree

        for dirpath, _dirnames, filenames in walk_tree(base):
            for name in filenames:
                if not name.endswith(".md"):
                    continue
                path = Path(dirpath) / name
                if path.name.upper() == "SKILL.MD":
                    continue
                text = _read_command(path)
                if text is None:
                    continue
                meta, body = _parse_frontmatter(text)
                cmd_name = (meta.get("name") or path.stem).strip()
                if path.parent != base:
                    ns = path.parent.relative_to(base).as_posix().replace("/", ":")
                    if ":" not in cmd_name:
                        cmd_name = f"{ns}:{cmd_name}"
                key = cmd_name.lower()
                if not _NAME_RE.match(cmd_name) or key in seen:
                    continue
                seen.add(key)
                found.append(
                    {
                        "name": cmd_name,
                        "description": meta.get("description") or (body.splitlines()[0] if body else cmd_name),
                        "path": str(path.relative_to(root)).replace("\\", "/"),
                        "body": body,
                        "argument_hint": meta.get("argument-hint") or meta.get("argument_hint") or "",
                    }
                )
                if len(found) >= max_commands:
                    return _store_commands(raw, max_commands, now, found)
    return _store_commands(raw, max_commands, now, found)


def expand_command(body: str, args: str) -> str:
    text = body or ""
    repl = args or ""
    text = text.replace("$ARGUMENTS", repl)
    text = text.replace("{{args}}", repl)
    text = text.replace("$0", repl)
    if "{{args}}" not in (body or "") and "$ARGUMENTS" not in (body or "") and repl:
        text = text.rstrip() + "\n\nUser arguments: " + repl
    return text.strip()


def resolve_named(name: str, args: str = "", workspace_root: Optional[str] = None) -> dict[str, Any]:
    """Match a skill or file-based command. Returns kind=skill|command|unknown."""
    key = (name or "").strip().lstrip("/").lower()
    if not key:
        return {"ok": False, "kind": "unknown", "error": "empty name"}
    for cmd in discover_commands(workspace_root):
        if str(cmd.get("name") or "").lower() == key:
            return {
                "ok": True,
                "kind": "command",
                "name": cmd["name"],
                "prompt": expand_command(cmd.get("body") or "", args),
                "description": cmd.get("description") or "",
            }
    for skill in discover_skills(workspace_root):
        if str(skill.get("name") or "").lower() == key:
            playbook = (skill.get("body") or "").strip()
            user = (args or "").strip()
            prompt = f"Follow skill /{skill['name']}.\n\n{playbook}"
            if user:
                prompt += f"\n\nUser request: {user}"
            return {
                "ok": True,
                "kind": "skill",
                "name": skill["name"],
                "prompt": prompt,
                "description": skill.get("description") or "",
            }
    return {"ok": False, "kind": "unknown", "error": f"no command or skill named /{key}"}


BUILTIN_SLASH = [
    {"name": "help", "description": "Show the chat manual"},
    {"name": "stop", "description": "Cancel the current run"},
    {"name": "compact", "description": "Summarize earlier turns"},
    {"name": "handoff", "description": "Session dump, or push/pull a branch", "argument_hint": "push remote [branch]"},
    {"name": "recap", "description": "Task, last result, next step"},
    {"name": "btw", "description": "Side question (no agent plan)", "argument_hint": "question"},
    {"name": "side", "description": "Alias for /btw"},
    {"name": "search-memory", "description": "Search old chats", "argument_hint": "query"},
    {"name": "introduce", "description": "Fill the user profile"},
    {"name": "diff", "description": "Git status + diff of the linked folder"},
    {"name": "review", "description": "Read-only diff review, or post to a host", "argument_hint": "gitlab group/repo 7 comment"},
    {"name": "rewind", "description": "Drop the last assistant reply"},
    {"name": "undo", "description": "Restore files (incl. reversible shell edits) or /undo prompt", "argument_hint": "prompt"},
    {"name": "usage", "description": "Recent token totals"},
    {"name": "init", "description": "Write AGENTS.md if missing"},
    {"name": "doctor", "description": "Setup checkup (never prints secrets)"},
    {"name": "improve", "description": "Contrast the last turn and promote reusable harness edits"},
    {"name": "export", "description": "Download this chat as Markdown"},
    {"name": "rename", "description": "Rename this chat", "argument_hint": "title"},
    {"name": "status", "description": "Set the live status of the current run", "argument_hint": "tests running"},
    {"name": "copy", "description": "Copy the last assistant reply"},
    {"name": "context", "description": "Token estimate for this chat"},
    {"name": "ask", "description": "Ask mode: answer without editing", "argument_hint": ""},
    {"name": "plan", "description": "Plan mode, /plan show, or /plan name", "argument_hint": "show|name ROADMAP.md|task"},
    {"name": "architect", "description": "Propose, then pause before the editor writes", "argument_hint": "task"},
    {"name": "editor", "description": "Run the editor model on the paused architect proposal", "argument_hint": "optional note"},
    {"name": "fan", "description": "Split the repo into isolated worktrees", "argument_hint": "count"},
    {"name": "worktree", "description": "Isolated branch worktrees: new, list, merge, discard, prune", "argument_hint": "new|list|merge|discard|prune name"},
    {"name": "repos", "description": "Link another repo into this session", "argument_hint": "add name path"},
    {"name": "decision", "description": "Append one line to DECISIONS.md", "argument_hint": "text"},
    {"name": "hook", "description": "Rewrite a tool call and optionally ask first", "argument_hint": "write_file ask Confirm"},
    {"name": "loop", "description": "Repeat a check-in", "argument_hint": "8h batch prompt"},
    {"name": "schedule", "description": "Run a turn later, or list and cancel scheduled runs", "argument_hint": "in 30m check the build"},
    {"name": "facts", "description": "List facts, or /facts revert", "argument_hint": "revert"},
    {"name": "dream", "description": "Nightly memory pass: status, on/off, now, or revert", "argument_hint": "status|on|off|now|revert"},
    {"name": "queue", "description": "List or add issue-queue items", "argument_hint": "fix login | fix logout"},
    {"name": "profile", "description": "Save or switch a settings profile", "argument_hint": "save work"},
    {"name": "encrypt", "description": "Encrypt or decrypt chat files on disk", "argument_hint": "on|off"},
    {"name": "wake", "description": "Create a webhook that wakes this chat", "argument_hint": "prompt"},
    {"name": "ci", "description": "Watch GitHub Actions and wake on failure", "argument_hint": "watch owner/repo | list | stop id"},
    {"name": "hunk", "description": "List or approve diff hunks before the next write", "argument_hint": "approve path id"},
    {"name": "mcp", "description": "Approve one MCP tool on a server", "argument_hint": "approve server tool"},
    {"name": "shell", "description": "Keep a shell open and send it a line", "argument_hint": "command"},
    {"name": "tasks", "description": "Durable tasks and active runs"},
    {"name": "goal", "description": "Done-condition; critic runs after each turn", "argument_hint": "condition"},
    {"name": "model", "description": "Show or switch provider"},
    {"name": "cd", "description": "Show or relink the workspace"},
    {"name": "effort", "description": "Reasoning effort for the current provider"},
    {"name": "spend", "description": "Token spend cap: low|medium|high|max"},
    {"name": "notify", "description": "Desktop alerts when a run finishes"},
    {"name": "commands", "description": "List skills and file-based commands"},
    {"name": "skill", "description": "Run a SKILL.md playbook", "argument_hint": "name"},
]


def catalog(workspace_root: Optional[str] = None) -> dict[str, Any]:
    skills = discover_skills(workspace_root)
    commands = discover_commands(workspace_root)
    return {
        "ok": True,
        "builtins": list(BUILTIN_SLASH),
        "skills": [{"name": s["name"], "description": s.get("description") or ""} for s in skills],
        "commands": [
            {
                "name": c["name"],
                "description": c.get("description") or "",
                "argument_hint": c.get("argument_hint") or "",
            }
            for c in commands
        ],
    }
