"""A subagent the orchestrator launches. It reads SKILL.md, then does that task."""
from __future__ import annotations

from enum import StrEnum
from typing import Any, Optional

from tools.skills import catalog_text, discover_skills, format_selected, select_skills


class SkillRuntime(StrEnum):
    DESKTOP = "desktop"
    CODING = "coding"
    SHELL = "shell"
    FINANCE = "finance"
    GOOGLE = "google"
    BROWSER = "browser"
    MCP = "mcp"


_RUNTIMES = frozenset(r.value for r in SkillRuntime)


def read_skill(name: str, workspace_root: Optional[str] = None) -> Optional[dict]:
    """Return one SKILL.md record, or None when that name is not installed."""
    key = (name or "").strip().lstrip("/").lower()
    if not key:
        return None
    for skill in discover_skills(workspace_root):
        if str(skill.get("name") or "").lower() == key:
            return skill
    return None


def tool_for_skill(name: str, workspace_root: Optional[str] = None) -> str:
    skill = read_skill(name, workspace_root)
    if not skill:
        return ""
    tool = str(skill.get("tool") or "").strip().lower()
    return tool if tool in _RUNTIMES else ""


def brief_for_subagent(
    goal: str,
    skill_name: Optional[str] = None,
    workspace_root: Optional[str] = None,
) -> tuple[str, list[str]]:
    """Attach the skill catalog and the playbooks this goal should follow."""
    skills = discover_skills(workspace_root)
    chosen: list[dict] = []
    named = read_skill(skill_name or "", workspace_root) if skill_name else None
    if named:
        chosen = [named]
    elif skills:
        chosen = select_skills(skills, goal)
    names = [str(item.get("name")) for item in chosen if item.get("name")]
    parts = [(goal or "").strip()]
    catalog = catalog_text(skills)
    body = format_selected(chosen)
    if catalog:
        parts.append(catalog)
    if body:
        parts.append(body)
    if catalog or body:
        parts.append(
            "You are a subagent. Do this goal by following the skill playbooks above. "
            "Read another listed skill before improvising a procedure that one of them already covers."
        )
    return "\n\n".join(part for part in parts if part), names


def _follow_skill_text(
    brief: str,
    api_key: str,
    provider: str,
    run_id: Optional[str] = None,
) -> str:
    """A skill with no declared tool is still work: the subagent follows the markdown."""
    from agents.models import chat_completion_limit_kwargs, get_llm_client
    from config import get_routing_model

    rid = run_id
    if not rid:
        try:
            from agents.run_control import current_run_id

            rid = current_run_id()
        except Exception:
            rid = None
    if rid:
        try:
            from agents.run_control import stop_reason

            halt = stop_reason(rid)
            if halt:
                return halt
        except Exception:
            pass

    mod = get_llm_client(provider)
    client = mod._client(api_key)
    model = get_routing_model(provider) or getattr(mod, "CHAT_MODEL", "gpt-4o")
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a subagent launched by the orchestrator. "
                    "Follow the skill playbook in the user message and finish the goal. "
                    "Reply in markdown."
                ),
            },
            {"role": "user", "content": brief},
        ],
        **chat_completion_limit_kwargs(provider, model, 900),
    )
    text = (resp.choices[0].message.content or "").strip()
    if rid:
        try:
            from agents.run_control import charge_model_call

            halt = charge_model_call(rid, (brief or "")[:4000], text)
            if halt:
                return halt
        except Exception:
            pass
    return text


def run_subagent(
    goal: str,
    skill_name: str = "",
    *,
    tool: str = "",
    api_key: str,
    provider: str = "openai",
    on_step: Any = None,
    run_id: Optional[str] = None,
    chat_id: Optional[str] = None,
    project_context: Optional[str] = None,
    google_session_id: Optional[str] = None,
    custom_agent_tools: Optional[list] = None,
    workspace_root: Optional[str] = None,
    coding_mode: bool = False,
    active_file: Optional[dict] = None,
) -> tuple[str, Optional[dict]]:
    """Do one goal by reading a skill. The skill's tool, when it declares one, is how the work runs."""
    from agents.execution_policy import mcp_tool_scope

    with mcp_tool_scope(custom_agent_tools):
        return _run_subagent(
            goal,
            skill_name,
            tool=tool,
            api_key=api_key,
            provider=provider,
            on_step=on_step,
            run_id=run_id,
            chat_id=chat_id,
            project_context=project_context,
            google_session_id=google_session_id,
            custom_agent_tools=custom_agent_tools,
            workspace_root=workspace_root,
            coding_mode=coding_mode,
            active_file=active_file,
        )


def _run_subagent(
    goal: str,
    skill_name: str = "",
    *,
    tool: str = "",
    api_key: str,
    provider: str = "openai",
    on_step: Any = None,
    run_id: Optional[str] = None,
    chat_id: Optional[str] = None,
    project_context: Optional[str] = None,
    google_session_id: Optional[str] = None,
    custom_agent_tools: Optional[list] = None,
    workspace_root: Optional[str] = None,
    coding_mode: bool = False,
    active_file: Optional[dict] = None,
) -> tuple[str, Optional[dict]]:
    brief, names = brief_for_subagent(goal, skill_name or None, workspace_root)
    chosen = (skill_name or (names[0] if names else "")).strip()
    runtime = (tool or "").strip().lower()
    if runtime not in _RUNTIMES:
        runtime = tool_for_skill(chosen, workspace_root) if chosen else ""
        if not runtime and names:
            runtime = tool_for_skill(names[0], workspace_root)
    if runtime == "desktop":
        from agents.computer_use.budget import implied_duration, parse_duration, steps_for_budget
        from agents.desktop_agent import run_desktop_agent

        # QA-47: read the time budget from the user's goal, not the skill text in the brief.
        dur = parse_duration(goal) or implied_duration(goal)
        reply = run_desktop_agent(
            brief,
            steps_for_budget(dur, 25),
            on_step,
            api_key=api_key,
            provider=provider,
            duration_sec=dur,
            run_id=run_id,
            chat_id=chat_id,
        )
        return reply or "", None
    if runtime == "coding":
        from agents.coding_agent import run_coding_agent

        return run_coding_agent(
            brief,
            on_step,
            api_key,
            provider,
            project_context=project_context,
            workspace_root=workspace_root,
            run_id=run_id,
            coding_mode=coding_mode,
            active_file=active_file,
        )
    if runtime == "shell":
        from agents.shell_agent import run_shell_agent

        return run_shell_agent(
            brief,
            on_step,
            api_key,
            provider,
            chat_id=chat_id,
            run_id=run_id,
        )
    if runtime == "finance":
        from agents.finance_agent import run_finance_agent

        return run_finance_agent(brief, on_step, api_key, provider, run_id)
    if runtime == "google":
        from agents.google_workspace_agent import run_google_workspace_agent

        return run_google_workspace_agent(
            brief,
            google_session_id,
            on_step,
            api_key,
            provider,
            chat_id,
            run_id,
            custom_agent_tools,
        )
    if runtime == "browser":
        from agents.browser_use.agent import run_browser_agent

        reply = run_browser_agent(
            brief,
            on_step=on_step,
            api_key=api_key,
            provider=provider,
            run_id=run_id,
            chat_id=chat_id,
        )
        return reply or "", None
    if runtime == "mcp":
        from plugins.runtime import run_plugin_task

        reply, meta = run_plugin_task(goal)
        return reply or "", meta
    reply = _follow_skill_text(brief, api_key, provider, run_id)
    return reply, None
