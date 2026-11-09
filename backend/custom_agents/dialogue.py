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


def delegate_turn(agent: dict, message: str, *, api_key: str, provider: str) -> Optional[str]:
    """Run another custom agent and return its report to this one."""
    found = _peer(agent, message)
    if not found:
        return None
    peer, task = found
    if not peer.get("scope_ready", True):
        return f"{peer.get('name')} is still clarifying its own scope, so I did not hand this over."
    from agents.models import get_llm_client
    from memory.chat_log import append_chat_log

    caller = agent.get("name") or "another agent"
    prompt = _peer_prompt(
        peer,
        task,
        caller,
        provider=provider,
        chat_id=str(agent.get("chat_id") or ""),
    )
    incoming = f"From {caller}: {task}"
    chat_id = str(peer.get("chat_id") or "")
    if chat_id:
        try:
            append_chat_log("user", incoming, chat_id=chat_id)
        except Exception:
            pass
    rid = None
    try:
        from agents.run_control import current_run_id, stop_reason

        rid = current_run_id()
        if rid and stop_reason(rid):
            return stop_reason(rid)
    except Exception:
        rid = None
    client = get_llm_client(provider)
    system_for_model, user_for_model = fit_peer_prompt(prompt, incoming, provider=provider)
    reply = client.chat(api_key, user_for_model, system_content=system_for_model).strip() or "No report."
    if rid:
        try:
            from agents.run_control import charge_model_call

            halt = charge_model_call(rid, incoming[:4000], reply)
            if halt:
                return halt
        except Exception:
            pass
    if chat_id:
        try:
            append_chat_log("assistant", reply, chat_id=chat_id)
        except Exception:
            pass
    return f"{peer.get('name')} reports:\n\n{reply}"


def agent_preamble(agent: Optional[dict], message: str, *, api_key: str = "", provider: str = "openai") -> Optional[str]:
    """Scope question or a peer report. None lets the normal turn continue."""
    if not agent:
        return None
    if not agent.get("scope_ready", True):
        return scope_turn(agent, message)
    if not api_key:
        return None
    return delegate_turn(agent, message, api_key=api_key, provider=provider)
