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


_DEFAULT_BRIEF_CHARS = 8000
_LOCAL_BRIEF_CHARS = 2500


def _import_task_brief():
    from memory.task_brief import build_task_brief, render_task_brief

    return build_task_brief, render_task_brief


def _brief_budget(source: dict) -> int:
    raw = source.get("max_chars")
    if raw is not None:
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            pass
    provider = str(source.get("provider") or "").strip().lower()
    try:
        from memory.task_brief import brief_chars_for_provider

        return brief_chars_for_provider(provider)
    except Exception:
        if provider in {"local", "npu"}:
            return _LOCAL_BRIEF_CHARS
        return _DEFAULT_BRIEF_CHARS


def _usable_brief(text: object) -> str:
    cleaned = str(text or "").strip()
    if not cleaned or "(empty —" in cleaned:
        return ""
    return cleaned


def _render_intermediate(render_task_brief, built: object) -> str:
    """Older two-step API: render the object returned by build."""
    try:
        return _usable_brief(render_task_brief(built))
    except Exception:
        return ""


def _snapshot_brief(build_task_brief, render_task_brief, source: dict, budget: int) -> str:
    """Prefer build_task_brief(snapshot, max_chars=...). Fall back to build(source) + render(obj)."""
    try:
        built = build_task_brief(source, max_chars=budget)
    except TypeError:
        try:
            built = build_task_brief(source)
        except Exception:
            return ""
        if isinstance(built, str):
            return _usable_brief(built)
        return _render_intermediate(render_task_brief, built)
    except Exception:
        return ""
    if isinstance(built, str):
        return _usable_brief(built)
    return _render_intermediate(render_task_brief, built)


def _chat_brief(render_task_brief, chat_id: str, budget: int) -> str:
    """render_task_brief(chat_id, max_chars=...) loads the stored canonical state."""
    try:
        return _usable_brief(render_task_brief(chat_id, max_chars=budget))
    except TypeError:
        return ""
    except Exception:
        return ""


def _join_briefs(snapshot_text: str, persisted: str) -> str:
    snap = (snapshot_text or "").strip()
    held = (persisted or "").strip()
    if not held:
        return snap
    if not snap:
        return held
    if held in snap:
        return snap
    if snap in held:
        return held
    return snap + "\n\n" + held


def load_task_brief_text(source: Optional[dict] = None) -> str:
    """Canonical task brief. Empty when memory.task_brief is not importable yet.

    The live API is build_task_brief(snapshot, max_chars=...) -> str and
    render_task_brief(chat_id, max_chars=...) -> str. A two-step build(dict)
    then render(obj) still works for callers that have not moved.
    """
    if not isinstance(source, dict):
        source = {}
    try:
        build_task_brief, render_task_brief = _import_task_brief()
    except Exception:
        return ""
    budget = _brief_budget(source)
    text = _snapshot_brief(build_task_brief, render_task_brief, source, budget)
    chat_id = str(source.get("chat_id") or "").strip()
    if not chat_id:
        return text
    return _join_briefs(text, _chat_brief(render_task_brief, chat_id, budget))


def format_delegation_context(
    *,
    completion: Optional[list[str]] = None,
    constraints: Optional[list[str]] = None,
    files_touched: Optional[list[str]] = None,
    decisions: str = "",
    task_brief: str = "",
) -> str:
    """Goal, constraints, files, decisions, and completion criteria for one subagent."""
    blocks: list[str] = []
    limits = [str(item).strip() for item in (constraints or []) if str(item).strip()]
    if limits:
        blocks.append("Constraints:\n" + "\n".join(f"- {item}" for item in limits))
    files = [str(item).strip() for item in (files_touched or []) if str(item).strip()]
    if files:
        blocks.append("Files already touched:\n" + "\n".join(f"- {item}" for item in files))
    decided = (decisions or "").strip()
    if decided:
        blocks.append("Decisions:\n" + decided)
    done = [str(item).strip() for item in (completion or []) if str(item).strip()]
    if done:
        blocks.append("Completion criteria:\n" + "\n".join(f"- {item}" for item in done))
    brief = (task_brief or "").strip()
    if brief:
        blocks.append("Task brief:\n" + brief)
    if not blocks:
        return ""
    return (
        "Delegation context for this step. Finish only when the completion criteria are met.\n\n"
        + "\n\n".join(blocks)
    )


def brief_for_subagent(
    goal: str,
    skill_name: Optional[str] = None,
    workspace_root: Optional[str] = None,
    *,
    completion: Optional[list[str]] = None,
    constraints: Optional[list[str]] = None,
    files_touched: Optional[list[str]] = None,
    decisions: str = "",
    task_brief: str = "",
) -> tuple[str, list[str]]:
    """Attach the skill catalog, the playbooks, and the delegation context."""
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
    context = format_delegation_context(
        completion=completion,
        constraints=constraints,
        files_touched=files_touched,
        decisions=decisions,
        task_brief=task_brief,
    )
    if catalog or body or context:
        parts.append(_SKILL_FOLLOW)
    if context:
        parts.append(context)
    return "\n\n".join(part for part in parts if part), names


_SKILL_FOLLOW = (
    "You are a subagent. Do this goal by following the skill playbooks above. "
    "Read another listed skill before improvising a procedure that one of them already covers."
)
_SKILL_SYSTEM = (
    "You are a subagent launched by the orchestrator. "
    "Follow the skill playbook in the user message and finish the goal. "
    "Reply in markdown."
)
_SKILL_FILE_MARKS = ("\n\nWORKSPACE SKILLS (", "\n\nACTIVE SKILLS (")
_SKILL_FIT_SUFFIX = "\n[truncated]"


def _earliest_mark(text: str, marks: tuple[str, ...]) -> int:
    hits = [text.find(mark) for mark in marks]
    found = [idx for idx in hits if idx >= 0]
    return min(found) if found else -1


def _split_skill_files(brief: str) -> tuple[str, str, str]:
    """Split a subagent brief into the task, the skill files, and the tail.

    The tail is the follow-up sentence and the delegation context. Those stay
    whole. The catalog and the selected playbook are the file dump.
    """
    text = brief or ""
    dump_at = _earliest_mark(text, _SKILL_FILE_MARKS)
    if dump_at < 0:
        return text, "", ""
    follow_at = text.rfind("\n\n" + _SKILL_FOLLOW)
    if follow_at > dump_at:
        return text[:dump_at], text[dump_at:follow_at], text[follow_at:]
    deleg = text.find("\n\nDelegation context for this step.", dump_at)
    if deleg > dump_at:
        return text[:dump_at], text[dump_at:deleg], text[deleg:]
    return text[:dump_at], text[dump_at:], ""


def fit_skill_prompt(
    system: str,
    brief: str,
    *,
    provider: str,
    inference_plan: dict | None = None,
) -> tuple[str, str]:
    """Clip skill files on the local or NPU copy of a no-tool skill step.

    Reply headroom is ``context_tokens // 4``. The goal stays at the front.
    The playbook catalog and the selected playbook are the file dump. A cut
    of that dump ends with ``[truncated]``. The follow-up sentence and the
    delegation context stay whole. When the goal already fills the room, the
    file dump is left off and the goal is not shortened.

    Cloud and an unreliable plan return the same strings. A passed plan does
    not call ``inference_budget``. No plan uses
    ``inference_budget(allow_probe=False)`` and does not load a model.
    """
    if (provider or "").strip().lower() not in {"local", "npu"}:
        return system, brief
    from memory.task_brief import local_context_tokens
    from memory.tokens import clip_to_tokens, estimate_tokens

    window = local_context_tokens(inference_plan)
    if window <= 0:
        return system, brief
    sys_text = system or ""
    user_text = brief or ""
    room = window - (window // 4)
    if estimate_tokens(sys_text) + estimate_tokens(user_text) <= room:
        return system, brief
    prefix, dump, tail = _split_skill_files(user_text)
    if not dump:
        return system, brief
    dump_budget = room - (
        estimate_tokens(sys_text) + estimate_tokens(prefix) + estimate_tokens(tail)
    )
    if dump_budget <= 0:
        return system, prefix + tail
    if estimate_tokens(dump) <= dump_budget:
        return system, brief
    clipped = clip_to_tokens(dump, dump_budget, suffix=_SKILL_FIT_SUFFIX)
    return system, prefix + clipped + tail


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
    system_for_model, brief_for_model = fit_skill_prompt(_SKILL_SYSTEM, brief, provider=provider)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_for_model},
            {"role": "user", "content": brief_for_model},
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
    completion: Optional[list[str]] = None,
    constraints: Optional[list[str]] = None,
    files_touched: Optional[list[str]] = None,
    decisions: str = "",
    task_brief: str = "",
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
            completion=completion,
            constraints=constraints,
            files_touched=files_touched,
            decisions=decisions,
            task_brief=task_brief,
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
    completion: Optional[list[str]] = None,
    constraints: Optional[list[str]] = None,
    files_touched: Optional[list[str]] = None,
    decisions: str = "",
    task_brief: str = "",
) -> tuple[str, Optional[dict]]:
    brief, names = brief_for_subagent(
        goal,
        skill_name or None,
        workspace_root,
        completion=completion,
        constraints=constraints,
        files_touched=files_touched,
        decisions=decisions,
        task_brief=task_brief,
    )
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

        reply, meta = run_coding_agent(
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
        # V4-CM-01 product wire: coding step that asks for preview browser verify
        # runs the in-process sandbox fixture (not Playwright / not S3 Go).
        try:
            from cross_modal.product_wire import (
                run_preview_from_handoff,
                take_preview_handoff,
                wants_preview_browser_verify,
            )

            if wants_preview_browser_verify(goal) and isinstance(meta, dict) and meta.get("cross_modal"):
                handoff = take_preview_handoff(run_id or str((meta.get("cross_modal") or {}).get("run_id") or ""))
                if handoff is not None:
                    wire = run_preview_from_handoff(handoff, agent_trace=(goal or "")[:500])
                    note = (
                        f"\n\n**Preview browser:** verified (`{wire.code}`, task_id={wire.task_id})."
                        if wire.ok
                        else f"\n\n**Preview browser:** failed (`{wire.code}`): {wire.detail or wire.code}"
                    )
                    reply = (reply or "") + note
                    meta = dict(meta)
                    meta["preview_browser"] = wire.as_dict()
        except Exception:
            pass
        return reply, meta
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

        # The plugin name stays in the goal. The brief would also include the skill catalog.
        mcp_goal = goal
        extra = format_delegation_context(
            completion=completion,
            constraints=constraints,
            files_touched=files_touched,
            decisions=decisions,
            task_brief=task_brief,
        )
        if extra:
            mcp_goal = f"{goal}\n\n{extra}"
        reply, meta = run_plugin_task(mcp_goal)
        return reply or "", meta
    reply = _follow_skill_text(brief, api_key, provider, run_id)
    return reply, None
