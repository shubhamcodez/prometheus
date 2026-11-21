"""State schemas for LangGraph flows (router graph)."""
from __future__ import annotations

from typing import Optional, TypedDict


class RouterState(TypedDict, total=False):
    """State for the main send_message router graph."""

    message: str
    attachment_paths: list[str]
    chat_id: Optional[str]
    api_key: str
    provider: str  # "openai" or "xai"
    route: str  # "chat" | "run_desktop" | "run_coding" | "run_shell" | "run_finance" | "run_google" | "run_multi_agent"
    classification: dict
    supervisor_decision: dict
    goal: str
    reply: str
    on_step: Optional[object]  # optional callback for agent step streaming
    tool_used: Optional[dict]  # when chat used a tool: {"name", "input", "result"}
    web_search_query: Optional[str]  # optional query from UI (+ globe); also parsed from message in tools
    google_session_id: Optional[str]  # prometheus_google_sid for Calendar/Gmail agent
    coding_mode: bool  # UI: force coding agent + optional project folder snapshot
    coding_project_context: str  # bounded text from tools.project_repository
    active_file: Optional[dict]  # file open in the coding editor
    run_id: Optional[str]
    thread_id: Optional[str]  # LangGraph durable thread (S1 ainvoke wiring)
    task_spec: dict
    agent_state: dict
    failure_class: Optional[str]
    pending_approvals: list
    custom_agent_id: Optional[str]
    custom_agent_system: Optional[str]
    custom_agent_tools: Optional[list]
    resume_task_id: Optional[str]
    task_id: Optional[str]
    orchestrator_fire: bool  # scheduled run: do not parse another clock from the task
    delegation_conflicts: list  # writer steps that disagreed on the same files
    admission_transport: Optional[str]
    admission_trigger: Optional[str]
