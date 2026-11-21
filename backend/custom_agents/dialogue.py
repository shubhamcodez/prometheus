"""Custom-agent scope questions, then a handoff to another custom agent.

Subagents stay temporary. A custom agent is one the user created. Until its
scope is filled in, it asks follow-up questions. After that, "ask <name> to …"
runs that other agent and brings the report back.
"""
from __future__ import annotations

import re
from typing import Optional

from custom_agents.scope_lifecycle import (
    ScopePhase,
    advance_scope,
    phase_from_scope,
    scope_key,
    scope_question,
)

_ENOUGH = re.compile(
    r"(?i)^\s*(?:please\s+)?(?:that(?:'s| is) enough|scope is clear|stop asking|go ahead and start)\s*[.!]?\s*$"
)
_ASK = re.compile(r"(?is)^(?:please\s+)?(?:ask|tell|have)\s+(.+)$")


def scope_turn(agent: dict, message: str) -> Optional[str]:
    """Return the next scope question, or None when this agent may do work."""
    if agent.get("scope_ready", True):
        return None
    from custom_agents.store import set_scope

    scope = dict(agent.get("scope") or {})
    phase = phase_from_scope(scope, ready=False)
    text = (message or "").strip()
    if not text:
        return scope_question(phase) or scope_question(ScopePhase.NEED_OUTCOME)
    if _ENOUGH.search(text):
        phase = advance_scope(phase, skip_to_ready=True)
        set_scope(agent["id"], ready=True, scope=scope)
        agent["scope_ready"] = True
        agent["scope"] = scope
        return _ready_text(agent, scope)
    key = scope_key(phase)
    if key:
        scope[key] = text[:500]
    phase = advance_scope(phase, filled_key=key, scope=scope)
    if phase != ScopePhase.READY:
        set_scope(agent["id"], ready=False, scope=scope)
        agent["scope"] = scope
        return scope_question(phase)
    set_scope(agent["id"], ready=True, scope=scope)
    agent["scope_ready"] = True
    agent["scope"] = scope
    return _ready_text(agent, scope)


def _ready_text(agent: dict, scope: dict) -> str:
    name = agent.get("name") or "This agent"
    lines = [f"{name} is ready.", ""]
    labels = {"outcome": "Outcome", "boundary": "Boundary", "cadence": "Schedule"}
    for key, label in labels.items():
        value = str(scope.get(key) or "").strip()
        if value:
            lines.append(f"{label}: {value}")
    lines.append("")
    lines.append("Ask me to do that, or ask another agent by name.")
    return "\n".join(lines).strip()


def _peer(agent: dict, message: str) -> Optional[tuple[dict, str]]:
    match = _ASK.match((message or "").strip())
    if not match:
        return None
    rest = match.group(1).strip()
    from custom_agents.store import list_agents

    peers = [item for item in list_agents() if item.get("id") != agent.get("id")]
    peers.sort(key=lambda item: len(str(item.get("name") or "")), reverse=True)
    low = rest.lower()
    for peer in peers:
        name = str(peer.get("name") or "").strip()
        if not name:
            continue
        prefix = name.lower() + " to "
        if low.startswith(prefix):
            task = rest[len(prefix) :].strip()
            if task:
                return peer, task
    return None


def _peer_prompt(peer: dict, task: str, caller: str, *, provider: str = "", chat_id: str = "") -> str:
    """Hand the peer the task, its boundary, and completion criteria."""
    from agents.skill_subagent import format_delegation_context, load_task_brief_text
    from custom_agents.context import build_agent_system_prompt

    scope = dict(peer.get("scope") or {})
    constraints: list[str] = []
    boundary = str(scope.get("boundary") or "").strip()
    if boundary:
        constraints.append(boundary)
    cadence = str(scope.get("cadence") or "").strip()
    if cadence:
        constraints.append("Cadence: " + cadence)
    criteria = [
        "Finish the task the caller named.",
        "Report the result to the caller.",
        "Do not ask a third agent.",
    ]
    outcome = str(scope.get("outcome") or "").strip()
    if outcome:
        criteria.append("Outcome: " + outcome)
    brief = load_task_brief_text(
        {
            "original_request": task,
            "message": task,
            "goal": task,
            "constraints": constraints,
            "success_criteria": criteria,
            "scope": scope,
            "provider": provider,
            "chat_id": chat_id,
        }
    )
    base = build_agent_system_prompt(peer, task) or f"You are {peer.get('name') or 'the agent'}."
    context = format_delegation_context(
        completion=criteria,
        constraints=constraints,
        decisions=f"Asked by {caller}.",
        task_brief=brief,
    )
    return (
        base
        + "\n\nYou were asked by "
        + caller
        + ". Do the task. Report the result. Do not ask a third agent.\n\n"
        + context
    )


def fit_peer_prompt(
    system: str,
    user: str,
    *,
    provider: str = "",
    inference_plan: dict | None = None,
) -> tuple[str, str]:
    """Clip the peer system on the copy a local or NPU chat call sends.

    The user line already starts with the caller and the task. Skill bodies
    and knowledge files are what overflow a small window, so those are cut
    from the end. A cut ends with ``[truncated]``. Cloud and an unreliable
    plan return the same strings. A passed plan does not call
    ``inference_budget``.
    """
    if (provider or "").strip().lower() not in {"local", "npu"}:
        return system, user
    from memory.task_brief import local_context_tokens
    from memory.tokens import clip_to_tokens, estimate_tokens

    window = local_context_tokens(inference_plan)
    if window <= 0:
        return system, user
    sys_text = system or ""
    user_text = user or ""
    budget = window - (window // 4)
    sys_tokens = estimate_tokens(sys_text) if sys_text else 0
    user_tokens = estimate_tokens(user_text) if user_text else 0
    if sys_tokens + user_tokens <= budget:
        return system, user
    if user_tokens <= budget:
        return clip_to_tokens(sys_text, budget - user_tokens, suffix="\n[truncated]"), user
    reserve = min(user_tokens, max(32, budget // 8))
    sys_room = budget - reserve
    if sys_tokens <= sys_room:
        clipped_system = system
    else:
        clipped_system = clip_to_tokens(sys_text, sys_room, suffix="\n[truncated]")
    user_room = budget - (estimate_tokens(clipped_system) if clipped_system else 0)
    return clipped_system, clip_to_tokens(user_text, user_room, suffix="\n[truncated]")


def _run_coro_sync(coro):
    """Run an async peer turn from sync preamble paths (stream and non-stream)."""
    import asyncio
    import concurrent.futures

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    def _in_thread():
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_in_thread).result()


def _typed_peer_reply(
    peer: dict,
    task: str,
    *,
    caller: str,
    grants: list[str],
    api_key: str,
    provider: str,
) -> tuple[str, str]:
    """Real child turn through the router with admitted specialist grants.

    Returns ``(reply, enrolled_run_id)`` so the caller can server-commit once.
    """
    from agents.admission import enroll_internal_transport, finish_enrolled_turn
    from custom_agents.context import build_agent_system_prompt

    peer_profile = dict(peer)
    peer_profile["tools"] = list(grants)
    incoming = f"From {caller}: {task}"
    chat_id = str(peer.get("chat_id") or "")
    system = build_agent_system_prompt(peer_profile, task) or ""
    # Depth cap: child must not ask a third custom agent.
    system = (
        system
        + "\n\nYou were asked by "
        + caller
        + ". Do the task with your admitted tools. Report the result. "
        "Do not ask a third agent."
    )
    enrolled = enroll_internal_transport(
        transport="peer_ask",
        message=incoming,
        chat_id=chat_id,
        task_id=str(peer.get("id") or ""),
        custom_profile=peer_profile,
    )
    peer_run_id = enrolled.run_id

    async def _go():
        from agents.graph_checkpoint import ainvoke_with_config, get_product_router_graph

        graph = get_product_router_graph()
        state = enrolled.apply_to_state(
            {
                "message": incoming,
                "chat_id": chat_id,
                "api_key": api_key or "",
                "provider": provider or "openai",
                "coding_mode": False,
                "coding_project_context": "",
                "custom_agent_id": peer.get("id") or "",
                "custom_agent_system": system,
                "custom_agent_tools": list(grants),
                # Skip schedule re-parse; message is already the delegated task.
                "orchestrator_fire": True,
            }
        )
        return await ainvoke_with_config(graph, state)

    try:
        result = _run_coro_sync(_go())
        return ((result or {}).get("reply") or "").strip(), peer_run_id
    finally:
        finish_enrolled_turn(enrolled)


def _prompt_only_peer_reply(
    peer: dict,
    task: str,
    *,
    caller: str,
    api_key: str,
    provider: str,
) -> str:
    """Single completion when there are no shared specialist grants."""
    from agents.models import get_llm_client

    prompt = _peer_prompt(
        peer,
        task,
        caller,
        provider=provider,
        chat_id=str(peer.get("chat_id") or ""),
    )
    incoming = f"From {caller}: {task}"
    client = get_llm_client(provider)
    system_for_model, user_for_model = fit_peer_prompt(prompt, incoming, provider=provider)
    return client.chat(api_key, user_for_model, system_content=system_for_model).strip() or "No report."


def delegate_turn(agent: dict, message: str, *, api_key: str, provider: str) -> Optional[str]:
    """Hand work to another custom agent with honest capability semantics (F23).

    Shared specialist grants → typed child turn through the router.
    Empty intersection → prompt-only reply, labeled as not tool-executed.
    """
    found = _peer(agent, message)
    if not found:
        return None
    peer, task = found
    if not peer.get("scope_ready", True):
        return f"{peer.get('name')} is still clarifying its own scope, so I did not hand this over."

    from custom_agents.capabilities import (
        format_delegation_header,
        has_specialist_grants,
        intersect_capabilities,
    )
    from memory.chat_log import append_chat_log, commit_turn_pair

    caller = agent.get("name") or "another agent"
    peer_name = str(peer.get("name") or "Peer")
    grants = intersect_capabilities(agent.get("tools") or [], peer.get("tools") or [])
    incoming = f"From {caller}: {task}"
    chat_id = str(peer.get("chat_id") or "")

    rid = None
    try:
        from agents.run_control import current_run_id, stop_reason

        rid = current_run_id()
        if rid and stop_reason(rid):
            return stop_reason(rid)
    except Exception:
        rid = None

    peer_run_id = f"peer-ask:{peer.get('id') or peer_name}:{rid or 'x'}"
    mode = "typed" if has_specialist_grants(grants) else "prompt_only"
    if mode == "typed":
        try:
            reply, enrolled_rid = _typed_peer_reply(
                peer,
                task,
                caller=caller,
                grants=grants,
                api_key=api_key,
                provider=provider,
            )
            if enrolled_rid:
                peer_run_id = enrolled_rid
        except Exception:
            # Fail closed to an honest prompt-only path rather than a fake report.
            mode = "prompt_only"
            reply = _prompt_only_peer_reply(
                peer, task, caller=caller, api_key=api_key, provider=provider
            )
    else:
        reply = _prompt_only_peer_reply(
            peer, task, caller=caller, api_key=api_key, provider=provider
        )

    if not reply:
        reply = "No report."

    if rid:
        try:
            from agents.run_control import charge_model_call

            halt = charge_model_call(rid, incoming[:4000], reply)
            if halt:
                return halt
        except Exception:
            pass
    if chat_id:
        # Server-owned commit (F09) — same pair helper as schedule wake.
        try:
            commit_turn_pair(
                chat_id,
                user_content=incoming,
                assistant_content=reply,
                run_id=peer_run_id,
            )
        except Exception:
            try:
                append_chat_log("user", incoming, chat_id=chat_id)
                append_chat_log("assistant", reply, chat_id=chat_id)
            except Exception:
                pass
    return format_delegation_header(peer_name, grants, mode=mode) + reply


def agent_preamble(agent: Optional[dict], message: str, *, api_key: str = "", provider: str = "openai") -> Optional[str]:
    """Scope question or a peer report. None lets the normal turn continue."""
    if not agent:
        return None
    if not agent.get("scope_ready", True):
        return scope_turn(agent, message)
    if not api_key:
        return None
    return delegate_turn(agent, message, api_key=api_key, provider=provider)
