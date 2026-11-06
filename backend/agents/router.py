"""Router graph: supervisor builds an agent plan → chat | run_agent_plan (one or many specialists)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Literal, Optional

from .state import RouterState
from tools.runner import run_tools_for_turn

_STEP_BUCKET = 80


def _approval_pending(reply_l: str, tool_used: Any) -> bool:
    """True when the specialist stopped for HITL, including a nested tool result."""
    if any(
        phrase in reply_l
        for phrase in (
            "awaiting user confirmation",
            "awaiting approval",
            "paused for confirmation",
        )
    ):
        return True
    if not isinstance(tool_used, dict):
        return False
    if tool_used.get("pending_approval"):
        return True
    result = tool_used.get("result")
    if isinstance(result, dict):
        return bool(result.get("pending_approval") or result.get("ask"))
    if isinstance(result, str):
        compact = "".join(result.split()).lower()
        return '"pending_approval":true' in compact
    return False


def classify_specialist_outcome(agent: str, reply: str, tool_used: Any) -> str:
    """blocked while an approval is open; error on a failed step; otherwise complete.

    An approval payload has ok:false. That must not win over the pending flag,
    or resume treats the step as a failure and drops the wait.
    """
    reply_l = (reply or "").lower()
    if _approval_pending(reply_l, tool_used):
        return "blocked"
    tool_ok = True
    if isinstance(tool_used, dict):
        result = tool_used.get("result")
        if isinstance(result, dict) and result.get("ok") is False:
            tool_ok = False
        elif isinstance(result, str) and '"ok":false' in "".join(result.lower().split()):
            tool_ok = False
    failed = (not tool_ok) or ("is not armed" in reply_l) or reply_l.startswith(f"**{agent}** failed:")
    return "error" if failed else "complete"


# Read-only specialists Ask/Plan may still run (yfinance quotes). Writes stay blocked.
_ASK_PLAN_SAFE_TOOLS = frozenset({"finance"})


def _plan_step_tool(step: dict) -> str:
    return str(step.get("tool") or step.get("agent") or "").strip().lower()


def _workspace_linked() -> bool:
    try:
        from tools.workspace_io import status as ws_status

        return bool((ws_status() or {}).get("path"))
    except Exception:
        return False

def _asks_for_edit(goal: str) -> bool:
    try:
        from tools.coding_harness import _EDIT_ASK, report_only_goal

        return bool(_EDIT_ASK.search(goal or "")) and not report_only_goal(goal or "")
    except Exception:
        return True

def apply_supervisor_gates(
    decision: Optional[dict],
    *,
    tools: Optional[list] = None,
    resume_agents: Optional[list] = None,
    mode: Optional[str] = None,
    coding_mode: bool = False,
) -> dict:
    """Apply resume, the custom-agent allow-list, then Plan/Ask.

    Plan and Ask drop write specialists last so a resumed task cannot reopen writes.
    Read-only finance (market-data) is kept so Ask can answer quote/YTD questions.
    Architect keeps the plan; the write gate blocks execution of those writes.
    """
    from agents.execution_policy import mode_label
    from custom_agents.context import filter_supervisor_plan

    out = dict(decision or {})
    agents = [item for item in (out.get("agents") or []) if isinstance(item, dict)]
    if (
        not agents
        and out.get("run_agent")
        and str(out.get("goal") or "").strip()
        and (out.get("agent") or out.get("skill") or out.get("tool"))
    ):
        from agents.supervisor import _sanitize_plan_entry

        ent = _sanitize_plan_entry(
            out.get("tool") or out.get("agent"),
            str(out.get("goal")).strip(),
            str(out.get("goal")).strip(),
            skill=out.get("skill"),
        )
        if ent:
            agents = [ent]
    mode_name = mode_label(mode)
    if resume_agents is not None and mode_name not in ("ask", "plan"):
        agents = [item for item in resume_agents if isinstance(item, dict)]
    if tools is not None:
        agents = filter_supervisor_plan(agents, list(tools))
    if mode_name in ("ask", "plan"):
        allowed = set(_ASK_PLAN_SAFE_TOOLS)
        if mode_name == "ask" and coding_mode:
            # QA-49: Ask answers code questions about the linked folder read-only.
            allowed.add("coding")
        kept = [item for item in agents if _plan_step_tool(item) in allowed]
        if mode_name == "ask" and agents and not kept and (coding_mode or _workspace_linked()):
            # The plan wanted a writer (swe, shell, skill). In Ask that becomes a
            # read-only coding pass, so it doesn't stop after "Let me start ...".
            goal0 = str(agents[0].get("goal") or out.get("goal") or "").strip()
            tool0 = _plan_step_tool(agents[0])
            codeish = tool0 in ("swe", "coding", "code", "subagent", "skill") or (tool0 == "shell" and len(goal0.split()) > 3)
            if goal0 and codeish and not _asks_for_edit(goal0):
                kept = [{"tool": "coding", "agent": "coding", "goal": goal0}]
        agents = kept
    out["agents"] = agents
    out["run_agent"] = bool(agents)
    if agents:
        out["agent"] = agents[0].get("tool") or agents[0].get("agent") or agents[0].get("skill")
        out["goal"] = agents[0].get("goal")
    else:
        out["agent"] = None
        out["goal"] = None
    return out


async def _scheduled_node(state: RouterState) -> RouterState:
    """The user named a time. The plan waits on the scheduler instead of running now."""
    return {
        "reply": state.get("reply") or "Scheduled.",
        "route": "scheduled",
        "supervisor_decision": state.get("supervisor_decision") or {},
    }


async def _supervisor_node(state: RouterState) -> RouterState:
    from .orchestrator_schedule import schedule_from_turn

    deferred = schedule_from_turn(state)
    if deferred:
        return {
            "supervisor_decision": {
                "run_agent": False,
                "agents": [],
                "agent": None,
                "goal": None,
                "reasoning": "The user named a time, so the orchestrator scheduled the turn.",
                "next_steps": "",
                "scheduled": {
                    "id": deferred.get("id"),
                    "next_run_at": deferred.get("next_run_at"),
                },
            },
            "goal": deferred.get("task") or (state.get("message") or ""),
            "reply": deferred.get("reply") or "Scheduled.",
            "route": "scheduled",
        }

    from .supervisor import compute_supervisor_decision

    message = (state.get("message") or "").strip()
    api_key = state["api_key"]
    provider = state.get("provider") or "openai"
    existing = state.get("supervisor_decision")
    recent_turns = []
    chat_id = state.get("chat_id") or ""
    if chat_id:
        try:
            from memory.chat_log import recent_chat_turns

            recent_turns = recent_chat_turns(chat_id, 8)
        except Exception:
            recent_turns = []
    thread = {}
    try:
        from agents.agent_state import load_state
        from memory.thread_context import infer_thread_from_turns, merge_thread, thread_from_state

        thread = merge_thread(thread_from_state(load_state(chat_id)), infer_thread_from_turns(recent_turns))
    except Exception:
        thread = {}
    from observability.spans import span

    with span("prometheus", provider=provider):
        if isinstance(existing, dict) and (existing.get("agents") or existing.get("agent") or existing.get("run_agent") is False):
            decision = existing
        else:
            decision = await asyncio.to_thread(
                compute_supervisor_decision,
                api_key,
                provider,
                message,
                coding_mode=bool(state.get("coding_mode")),
                coding_project_context=(state.get("coding_project_context") or ""),
                recent_turns=recent_turns,
                thread=thread,
                run_id=state.get("run_id") or (state.get("agent_state") or {}).get("run_id"),
            )
    tools = state.get("custom_agent_tools")
    resume_id = (state.get("resume_task_id") or "").strip()
    resume_agents = None
    resume_task = None
    if resume_id:
        from agents.tasks import get_task, remaining_plan

        resume_task = get_task(resume_id)
        if resume_task:
            resume_agents = remaining_plan(resume_task)
    decision = apply_supervisor_gates(
        decision,
        tools=list(tools) if tools is not None else None,
        resume_agents=resume_agents,
        coding_mode=bool(state.get("coding_mode")),
    )
    agents = decision.get("agents") or []
    goal = (
        (agents[0].get("goal") if agents else None)
        or (decision.get("goal") or "")
        or message
    ).strip()
    from config import get_workspace_root
    from .agent_state import begin_run, load_state
    from .task_spec import build_task_spec

    spec = build_task_spec(
        message,
        decision,
        coding_mode=bool(state.get("coding_mode")),
        workspace_root=get_workspace_root() or None,
    )
    if resume_task and decision.get("run_agent"):
        from .agent_state import resume_run

        ast = resume_run(
            state.get("chat_id") or resume_task.get("chat_id"),
            resume_task,
            preferred_run_id=state.get("run_id"),
        )
    elif agents or decision.get("run_agent"):
        ast = begin_run(state.get("chat_id"), spec, agents, run_id=state.get("run_id"))
    else:
        ast = load_state(state.get("chat_id"))
    if agents or decision.get("run_agent"):
        try:
            from agents.run_control import get_run, start_run

            rid = ast.get("run_id")
            rec = get_run(rid) if rid else None
            if rec and rec.get("status") == "cancelled":
                pass
            else:
                start_run(
                    chat_id=state.get("chat_id") or "",
                    task_id=ast.get("task_id") or "",
                    run_id=rid,
                )
        except Exception:
            logging.getLogger("prometheus.router").warning("start_run attach failed", exc_info=True)
    return {
        "supervisor_decision": decision,
        "goal": goal,
        "task_spec": spec,
        "agent_state": ast,
        "run_id": ast.get("run_id"),
        "task_id": ast.get("task_id"),
    }


def recent_turns_for_chat(chat_id: str) -> list[dict]:
    """Tail used for retrieval and tools. The full log is not copied."""
    if not chat_id:
        return []
    from config import get_memory_query_recent_turns
    from memory.chat_log import recent_chat_turns

    try:
        return recent_chat_turns(chat_id, max(10, get_memory_query_recent_turns()))
    except Exception:
        return []


async def _chat_node(state: RouterState) -> RouterState:
    from agents.models import get_llm_client
    from config import get_chat_history_limit, get_llm_api_key, get_openai_api_key
    from memory import get_memory_store, run_retrieval_pipeline
    from memory.chat_log import prompt_history

    message = (state.get("message") or "").strip()
    paths = state.get("attachment_paths") or []
    if not message and paths:
        message = "Please summarize or answer based on the attached documents."

    chat_id = state.get("chat_id") or ""
    # The model history is prompt_history. Retrieval and tools only need the tail.
    recent_turns = recent_turns_for_chat(chat_id)
    if message and not paths:
        from agents.host_queries import run_host_query

        host = await asyncio.to_thread(run_host_query, message, recent_turns, state.get("run_id"))
        if host:
            clock_text, clock_tool = host
            out: RouterState = {"reply": clock_text, "route": "shell"}
            if clock_tool:
                out["tool_used"] = clock_tool
            return out

    api_key = state["api_key"]
    provider = state.get("provider") or "openai"
    client = get_llm_client(provider)
    max_history = get_chat_history_limit()
    if chat_id:
        history, history_checkpoint, history_offset = prompt_history(chat_id, max_history)
    else:
        history, history_checkpoint, history_offset = None, None, 0

    from memory.prompt_assembly import assemble_turn_context
    from tools.project_rules import load_project_rules
    from .agent_state import structured_view
    from .task_spec import format_task_spec_for_prompt
    from observability.spans import span

    from tools.web_search import resolve_web_search_query

    wq = resolve_web_search_query(
        message=message or "",
        explicit=state.get("web_search_query") or "",
        decision=state.get("supervisor_decision"),
    ) or None
    allowed = state.get("custom_agent_tools")

    def _retrieve() -> tuple[str, int]:
        memory_context = ""
        hit_n = 0
        with span("retrieval", chat_id=chat_id, route="chat") as sp:
            try:
                store = get_memory_store()
                if len(store) > 0:
                    try:
                        openai_api_key = get_openai_api_key()
                    except ValueError:
                        openai_api_key = get_llm_api_key()
                    task_state = {"goal": state.get("goal"), "route": "chat"}
                    memory_context, hits = run_retrieval_pipeline(
                        store,
                        openai_api_key,
                        current_message=message,
                        recent_turns=recent_turns,
                        task_state=task_state,
                        top_k=8,
                        include_raw_top_n=3,
                        max_memory_raw_chars=1800,
                    )
                    hit_n = len(hits)
                    sp.set(hits=hit_n, store_size=len(store))
                    try:
                        from observability.metrics import incr, observe

                        incr("retrieval.calls")
                        observe("retrieval.hits", float(hit_n))
                    except Exception:
                        pass
            except Exception as exc:
                sp.fail(str(exc))
        return memory_context, hit_n

    def _tools() -> tuple[str, object]:
        with span("tools", chat_id=chat_id):
            return run_tools_for_turn(
                message or "",
                recent_turns=recent_turns or [],
                web_search_query=wq,
                allowed_tools=set(allowed) if allowed is not None else None,
                provider=provider,
                api_key=api_key,
            )

    # Retrieval embeds over the network; tools may hit weather or web search.
    # Neither result feeds the other, so wait for them together.
    (memory_context, _hit_n), (tool_system, tool_used) = await asyncio.gather(
        asyncio.to_thread(_retrieve),
        asyncio.to_thread(_tools),
    )

    from memory.thread_context import format_thread_context, infer_thread_from_turns, merge_thread, thread_from_state

    ast = state.get("agent_state") or {}
    thread = merge_thread(thread_from_state(ast), infer_thread_from_turns(recent_turns))
    pack = assemble_turn_context(
        user_message=message,
        history=history,
        memory_context=memory_context or "",
        tool_system=tool_system or "",
        task_spec_text=format_task_spec_for_prompt(state.get("task_spec") or {}),
        agent_state_text=structured_view(ast),
        custom_agent_system=(state.get("custom_agent_system") or "").strip(),
        project_rules=load_project_rules() or "",
        untrusted_tools=bool(wq),
        thread_context_text=format_thread_context(thread),
        history_checkpoint=history_checkpoint,
        history_prefix_offset=history_offset,
    )
    system_content = pack.system or None
    chat_for_switch = str(state.get("chat_id") or "").strip()
    if chat_for_switch:
        from agents.model_switch import consume_switch_handoff, format_handoff_system_block

        switch_block = format_handoff_system_block(consume_switch_handoff(chat_for_switch) or {})
        if switch_block:
            system_content = (
                f"{switch_block}\n\n{system_content}".strip()
                if system_content
                else switch_block
            )
    folder_note = ""
    try:
        from tools.workspace_read import coding_workspace_note

        folder_note = coding_workspace_note(state.get("coding_project_context") or "")
    except Exception:
        folder_note = ""
    if folder_note:
        system_content = ((system_content or "") + folder_note).strip()
    try:
        from config import get_workspace_root
        from tools.coding_harness import harness_context

        opened = harness_context(message or "", state.get("active_file"), get_workspace_root() or None)
        if opened:
            system_content = ((system_content or "") + "\n\n" + opened).strip()
    except Exception:
        pass
    with span("llm", provider=provider, route="chat") as sp:
        reply = await asyncio.to_thread(
            client.chat,
            api_key,
            pack.user_message or message or "Hello.",
            paths if paths else None,
            pack.history or None,
            system_content,
        )
        sp.set(**{k: pack.stats.get(k) for k in ("system_tokens", "stable_tokens", "dynamic_tokens")})
    out: RouterState = {"reply": reply, "route": "chat"}
    if tool_used:
        out["tool_used"] = tool_used
    return out


def _emit_supervisor_step(state: RouterState) -> None:
    """Emit supervisor's next_steps as step 0 so the UI shows the plan."""
    on_step = state.get("on_step")
    if not on_step:
        return
    decision = state.get("supervisor_decision") or {}
    reasoning = decision.get("reasoning") or ""
    next_steps = decision.get("next_steps") or "Running agent."
    agents = decision.get("agents") or []
    if len(agents) > 1:
        chain = " → ".join((x.get("agent") or "?") for x in agents)
        next_steps = f"{next_steps}\n\nAgents: {chain}"
    on_step(0, reasoning, "prometheus", next_steps, None, False)


def _wrap_on_step_for_plan(
    on_step: Optional[Callable],
    bucket_index: int,
    agent_key: str,
) -> Optional[Callable]:
    if not on_step:
        return None
    label = {
        "desktop": "Desktop",
        "coding": "Coding",
        "shell": "Shell",
        "finance": "Finance",
        "google": "Google",
        "browser": "Browser",
        "mcp": "Plugins",
    }.get(agent_key, agent_key)
    off = bucket_index * _STEP_BUCKET

    def wrapped(step, thought, action, description, result, done, screenshot_base64=None):
        desc = (description or "").strip()
        prefixed = f"[{label}] {desc}" if desc else f"[{label}]"
        on_step(step + off, thought, action, prefixed, result, done, screenshot_base64)

    return wrapped


def _remember_prior_snippet(snippets: list[str], title: str, reply: str) -> None:
    """Keep the last three specialist replies. Older ones are not sent onward."""
    snippets.append(f"**{title}:**\n{(reply or '')[:8000]}")
    del snippets[:-3]


async def _run_agent_plan_node(state: RouterState) -> RouterState:
    """Launch one or more subagents. Each one reads a skill and does that goal."""
    from config import get_workspace_root
    from tools.coding_scope import bind_coding_scope, reset_coding_scope

    token = bind_coding_scope(
        str(state.get("message") or ""),
        coding_mode=bool(state.get("coding_mode")),
        workspace_root=get_workspace_root() or None,
    )
    try:
        return await _run_agent_plan_body(state)
    finally:
        reset_coding_scope(token)


async def _run_agent_plan_body(state: RouterState) -> RouterState:
    from agents.skill_subagent import run_subagent
    from tools.web_search import augment_goal_with_web_search

    decision = state.get("supervisor_decision") or {}
    plan = decision.get("agents") or []
    if not plan:
        return {"reply": "No agent plan to run.", "route": "chat"}

    _emit_supervisor_step(state)
    on_step = state.get("on_step")
    api_key = state["api_key"]
    provider = state.get("provider") or "openai"

    route_by_agent = {
        "desktop": "run_desktop",
        "coding": "run_coding",
        "shell": "run_shell",
        "finance": "run_finance",
        "google": "run_google",
        "browser": "run_browser",
    }

    sections: list[str] = []
    prev_snippets: list[str] = []
    last_tool: Optional[dict] = None
    last_route = "run_multi_agent"

    run_id = state.get("run_id") or (state.get("agent_state") or {}).get("run_id")
    for idx, item in enumerate(plan):
        from agents.run_control import (
            finish_child,
            is_cancelled,
            pop_steer,
            register_child,
            stop_reason as run_stop_reason,
        )

        if is_cancelled(run_id):
            sections.append("_Stopped by user._")
            break
        halt = run_stop_reason(run_id) if run_id else None
        if halt:
            sections.append(f"_{halt}_")
            break
        tool = str(item.get("tool") or item.get("agent") or "").strip()
        skill_name = str(item.get("skill") or "").strip()
        base_goal = (item.get("goal") or "").strip()
        if not base_goal or not (tool or skill_name):
            continue
        steer = pop_steer(run_id)
        if steer:
            base_goal = f"{base_goal}\n\nUser steer (follow this): {steer}"
            from tools.coding_scope import note_coding_request

            note_coding_request(steer)
        child_name = skill_name or tool or "subagent"
        child_id = register_child(
            run_id,
            name=child_name,
            agent=tool or skill_name,
            line=" ".join(base_goal.split())[:180],
        )

        if idx > 0 and prev_snippets:
            ctx = (
                "\n\n---\n**Earlier agents in this run (context; use facts below):**\n\n"
                + "\n\n".join(prev_snippets)
            )
            full_goal = base_goal + ctx
        else:
            full_goal = base_goal

        if idx == 0:
            goal_run, ws_tool = augment_goal_with_web_search(dict(state) | {"goal": full_goal})
            if ws_tool:
                last_tool = ws_tool
        else:
            goal_run = full_goal
            ws_tool = None

        loaded_skills = [skill_name] if skill_name else []
        wrapped = _wrap_on_step_for_plan(on_step, idx, tool or skill_name or "subagent")

        from .agent_state import mark_plan_step, record_action_signature, record_error
        from observability.spans import span

        ast = state.get("agent_state") or {}
        agent = tool or skill_name or "subagent"
        try:
            with span("subagent", skill=skill_name, tool=tool, index=idx, run_id=run_id or ""):
                reply, tu = await asyncio.to_thread(
                    run_subagent,
                    goal_run,
                    skill_name,
                    tool=tool,
                    api_key=api_key,
                    provider=provider,
                    on_step=wrapped,
                    run_id=run_id,
                    chat_id=state.get("chat_id"),
                    project_context=state.get("coding_project_context") or None,
                    google_session_id=state.get("google_session_id"),
                    custom_agent_tools=state.get("custom_agent_tools"),
                    coding_mode=bool(state.get("coding_mode")),
                    active_file=state.get("active_file"),
                )
        except Exception as e:
            reply = f"**{agent}** failed: {e}"
            tu = None
            ast = record_error(ast, str(e))
        step_status = classify_specialist_outcome(str(agent), reply or "", tu)
        if step_status == "blocked":
            finish_child(run_id, child_id, "blocked")
        else:
            finish_child(run_id, child_id, "error" if step_status == "error" else "complete")

        ast = record_action_signature(ast, f"{agent}|{idx}|{base_goal[:80]}")
        plan_index = item.get("index")
        if not isinstance(plan_index, int):
            plan_index = idx
        ast = mark_plan_step(
            ast,
            plan_index,
            step_status,
            finding=(reply or "")[:400],
        )
        try:
            from memory.thread_context import desktop_unfinished
            from .agent_state import record_thread_turn

            unfinished = step_status != "complete"
            if tool == "desktop":
                unfinished = unfinished or desktop_unfinished(reply or "")
            ast = record_thread_turn(
                ast,
                route=str(agent),
                goal=base_goal,
                reply=reply or "",
                unfinished=unfinished,
            )
        except Exception:
            logging.getLogger("prometheus.router").warning("record_thread_turn failed", exc_info=True)

        if tu:
            last_tool = tu
        elif ws_tool and last_tool is None:
            last_tool = ws_tool

        runtime = {
            "desktop": "Desktop",
            "coding": "Coding",
            "shell": "Shell",
            "finance": "Finance",
            "google": "Google",
            "browser": "Browser",
            "mcp": "Plugins",
        }.get(agent, str(agent))
        if loaded_skills:
            title = "Subagent · " + ", ".join(f"/{name}" for name in loaded_skills)
        else:
            title = f"Subagent · {runtime}"
        sections.append(f"### {title}\n\n{reply}")
        _remember_prior_snippet(prev_snippets, title, reply or "")
        last_route = route_by_agent.get(str(agent), last_route)
        if step_status == "blocked":
            break

    if not sections:
        return {"reply": "No agent steps completed.", "route": "chat"}

    combined = "\n\n".join(sections)
    ast = state.get("agent_state") or {}
    from .control_loop import classify_failure, should_replan, should_stop, verify_success_criteria
    from agents.hitl import list_pending

    verify = verify_success_criteria(ast, combined)
    stop, stop_reason = should_stop(ast)
    replan, replan_why = should_replan(ast)
    failure_class = None
    if not verify.get("ok") or stop:
        failure_class = classify_failure(
            (ast.get("errors") or [None])[-1] if ast.get("errors") else None,
            verify,
            stop_reason or replan_why,
        )
    if replan and not stop:
        budget = dict(ast.get("budget") or {})
        budget["replans"] = int(budget.get("replans") or 0) + 1
        ast["budget"] = budget
        from .agent_state import save_state

        save_state(ast)
        combined += (
            f"\n\n_Control policy: stalled ({replan_why}). "
            "No automatic replan was run — retry with a narrower goal if needed._"
        )

    out: RouterState = {
        "reply": combined,
        "route": "run_multi_agent" if len(sections) > 1 else last_route,
        "agent_state": ast,
        "run_id": ast.get("run_id") or state.get("run_id"),
        "failure_class": failure_class,
        "pending_approvals": list_pending(state.get("chat_id")),
    }
    if last_tool:
        out["tool_used"] = last_tool
    return out


def _route_after_start(state: RouterState) -> Literal["chat", "supervisor"]:
    message = (state.get("message") or "").strip()
    paths = state.get("attachment_paths") or []
    if not message and paths:
        return "chat"
    return "supervisor"


def _route_after_supervisor(state: RouterState) -> Literal["chat", "run_agent_plan", "scheduled"]:
    decision = state.get("supervisor_decision") or {}
    if decision.get("scheduled"):
        return "scheduled"
    if not decision.get("run_agent"):
        return "chat"
    agents = decision.get("agents") or []
    if not agents:
        return "chat"
    return "run_agent_plan"


def create_router_graph():
    """Build the graph: start → [chat | supervisor] → [chat | run_agent_plan | scheduled] → END."""
    from langgraph.graph import END, StateGraph

    builder = StateGraph(RouterState)

    builder.add_node("supervisor", _supervisor_node)
    builder.add_node("chat", _chat_node)
    builder.add_node("run_agent_plan", _run_agent_plan_node)
    builder.add_node("scheduled", _scheduled_node)

    builder.add_conditional_edges(
        "__start__",
        _route_after_start,
        path_map={"chat": "chat", "supervisor": "supervisor"},
    )
    builder.add_conditional_edges(
        "supervisor",
        _route_after_supervisor,
        path_map={"chat": "chat", "run_agent_plan": "run_agent_plan", "scheduled": "scheduled"},
    )
    builder.add_edge("chat", END)
    builder.add_edge("run_agent_plan", END)
    builder.add_edge("scheduled", END)

    return builder.compile()
