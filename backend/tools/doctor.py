"""Setup checkup (Claude Code /doctor). Never prints secret values."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

from config import api_keys_status, chats_dir, get_llm_provider, get_workspace_root
from tools.git_history import git_available, is_git_repo
from tools.skills import discover_skills
from tools.slash_commands import discover_commands


def run_doctor() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    add("python", True, f"{sys.version.split()[0]} ({sys.executable})")
    keys = api_keys_status()
    add("openai_key", bool(keys.get("openai_set")), "saved" if keys.get("openai_set") else "add one in Settings")
    add("xai_key", bool(keys.get("xai_set")), "saved" if keys.get("xai_set") else "add one in Settings")
    add(
        "anthropic_key",
        bool(keys.get("anthropic_set")),
        "saved" if keys.get("anthropic_set") else "add one in Settings",
    )
    add("deepseek_key", bool(keys.get("deepseek_set")), "saved" if keys.get("deepseek_set") else "add one in Settings")
    add("glm_key", bool(keys.get("glm_set")), "saved" if keys.get("glm_set") else "add one in Settings")
    add("kimi_key", bool(keys.get("kimi_set")), "saved" if keys.get("kimi_set") else "add one in Settings")
    add("llm_provider", True, get_llm_provider() or "openai")

    root = (get_workspace_root() or "").strip()
    linked = bool(root) and Path(root).is_dir()
    add("workspace", linked, root if linked else "no folder linked")
    if linked:
        add("git_repo", is_git_repo(root), "yes" if is_git_repo(root) else "not a git repo")
        add("agents_md", (Path(root) / "AGENTS.md").is_file(), "present" if (Path(root) / "AGENTS.md").is_file() else "run /init")
        skills = discover_skills(root)
        cmds = discover_commands(root)
        add("skills", True, f"{len(skills)} discovered")
        add("slash_commands", True, f"{len(cmds)} file-based commands")
    add("git_binary", git_available(), "on PATH" if git_available() else "git not found")

    try:
        d = chats_dir()
        d.mkdir(parents=True, exist_ok=True)
        add("chats_dir", d.is_dir(), str(d))
    except OSError as e:
        add("chats_dir", False, str(e))

    add("poetry", bool(shutil.which("poetry")), "on PATH" if shutil.which("poetry") else "optional")
    ok = all(c["ok"] for c in checks if c["name"] in {"python", "workspace", "chats_dir"})
    has_key = any(keys.get(name) for name in ("openai_set", "xai_set", "anthropic_set", "deepseek_set", "glm_set", "kimi_set"))
    local_ready = False
    if get_llm_provider() == "local":
        try:
            from agents.local_endpoint import EXTERNAL_MODEL_ID
            from agents.local_models import is_installed
            from config import get_local_endpoint, get_local_model_id

            mid = get_local_model_id()
            if mid == EXTERNAL_MODEL_ID and get_local_endpoint():
                local_ready = True
            else:
                local_ready = bool(mid) and is_installed(mid)
        except Exception:
            local_ready = False
    ready = has_key or local_ready
    add(
        "llm_ready",
        ready,
        "You can chat."
        if ready
        else "Add a key in Settings, download a local model, or connect a localhost server.",
    )
    return {"ok": ok and ready, "checks": checks}


_DOCTOR_LABELS = {
    "openai_key": "OpenAI key",
    "xai_key": "xAI key",
    "anthropic_key": "Claude key",
    "deepseek_key": "DeepSeek key",
    "glm_key": "GLM key",
    "kimi_key": "Kimi key",
    "llm_provider": "Model",
    "llm_ready": "Ready to chat",
    "workspace": "Project folder",
    "chats_dir": "Chats on this computer",
}


def doctor_markdown() -> str:
    data = run_doctor()
    lines = ["# Setup", ""]
    for c in data["checks"]:
        label = _DOCTOR_LABELS.get(c["name"])
        if not label:
            continue
        mark = "Ready" if c["ok"] else "Needs attention"
        lines.append(f"- **{label}**: {mark} — {c['detail']}")
    lines.append("")
    lines.append("You're set." if data["ok"] else "Finish the items that need attention, then run `/doctor` again.")
    return "\n".join(lines)
