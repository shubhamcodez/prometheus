"""Named lifecycle machines: states, legal transitions, and one transition API.

Call sites should parse/compare via these enums and change state only through
``transition`` / helper functions — not by assigning free-form status strings.
"""
from __future__ import annotations

from agents.lifecycles._base import (
    IllegalTransition,
    UnknownState,
    can_transition,
    parse_state,
    transition,
)
from agents.lifecycles.approval import (
    ActionRisk,
    ApprovalStatus,
    classify_risk_label,
    resolve_approval_status,
)
from agents.lifecycles.browser import BrowserPhase, set_browser_phase
from agents.lifecycles.chat_title import ChatTitlePhase, chat_title_is_placeholder, classify_chat_title
from agents.lifecycles.chess import ChessPhase, parse_chess_phase
from agents.lifecycles.coding import CodingRoute, classify_coding_route
from agents.lifecycles.control import FailureClass, ReplanReason, StopReason
from agents.lifecycles.desktop import DesktopArm, DesktopPhase, set_desktop_phase
from agents.lifecycles.dream import (
    DreamJobPhase,
    DreamRunMode,
    classify_dream_mode,
    set_dream_job,
)
from agents.lifecycles.google_auth import GoogleAuthStatus, google_status_payload
from agents.lifecycles.hardware import HardwareProbeStatus, set_probe_status
from agents.lifecycles.mode import (
    AutonomyLevel,
    RunMode,
    autonomy_authorization_table,
    autonomy_needs_approval,
    parse_autonomy,
    parse_run_mode,
    run_mode_blocks_host_exec,
    run_mode_blocks_writes,
    run_mode_force_hitl,
)
from agents.lifecycles.model_job import (
    LocalModelJobStatus,
    RuntimeHealth,
    classify_runtime_health,
    set_model_job_status,
    set_runtime_health,
)
from agents.lifecycles.model_switch import ModelSwitchGate, classify_model_switch_gate
from agents.lifecycles.office import OfficeCheckOutcome, set_office_check
from agents.lifecycles.product import A2aTaskState, IssueQueueStatus, set_a2a_state, set_issue_status
from agents.lifecycles.run import ChildRunStatus, RunStatus, finish_run_status, start_run_status
from agents.lifecycles.shell_session import ShellSessionPhase, classify_shell_session
from agents.lifecycles.spend import SpendPhase, classify_spend_phase
from agents.lifecycles.browser_sandbox import (
    BrowserSandboxPhase,
    parse_browser_sandbox_phase,
    set_browser_sandbox_phase,
)
from agents.lifecycles.sandbox_page import SandboxPage, set_sandbox_page
from agents.lifecycles.schedule import OfferPhase, ScheduleFireStatus
from agents.lifecycles.specialist import SpecialistOutcome, classify_specialist_outcome
from agents.lifecycles.stream import StreamPhase, set_stream_phase
from agents.lifecycles.supervisor import SupervisorRoute, classify_supervisor_decision
from agents.lifecycles.swe import (
    SwePhase,
    SweTodoStatus,
    SweWriteMode,
    classify_swe_write_mode,
    set_swe_phase,
    set_swe_todo_status,
)
from agents.lifecycles.task import (
    AgentThreadStatus,
    PlanStepStatus,
    TaskStatus,
    advance_plan_step,
    derive_task_status,
    is_open_task,
    normalize_task_status,
)
from agents.lifecycles.voice import VoicePhase, set_voice_phase

__all__ = [
    "A2aTaskState",
    "ActionRisk",
    "AgentThreadStatus",
    "ApprovalStatus",
    "AutonomyLevel",
    "autonomy_authorization_table",
    "autonomy_needs_approval",
    "BrowserPhase",
    "BrowserSandboxPhase",
    "ChatTitlePhase",
    "ChessPhase",
    "ChildRunStatus",
    "CodingRoute",
    "DesktopArm",
    "DesktopPhase",
    "DreamJobPhase",
    "DreamRunMode",
    "FailureClass",
    "GoogleAuthStatus",
    "HardwareProbeStatus",
    "IllegalTransition",
    "IssueQueueStatus",
    "LocalModelJobStatus",
    "ModelSwitchGate",
    "OfferPhase",
    "OfficeCheckOutcome",
    "PlanStepStatus",
    "ReplanReason",
    "RunMode",
    "RunStatus",
    "RuntimeHealth",
    "SandboxPage",
    "ScheduleFireStatus",
    "ShellSessionPhase",
    "SpendPhase",
    "SpecialistOutcome",
    "StopReason",
    "StreamPhase",
    "SupervisorRoute",
    "SwePhase",
    "SweTodoStatus",
    "SweWriteMode",
    "TaskStatus",
    "UnknownState",
    "VoicePhase",
    "advance_plan_step",
    "can_transition",
    "chat_title_is_placeholder",
    "classify_chat_title",
    "classify_coding_route",
    "classify_dream_mode",
    "classify_model_switch_gate",
    "classify_risk_label",
    "classify_runtime_health",
    "classify_shell_session",
    "classify_spend_phase",
    "classify_specialist_outcome",
    "classify_supervisor_decision",
    "classify_swe_write_mode",
    "derive_task_status",
    "finish_run_status",
    "google_status_payload",
    "is_open_task",
    "normalize_task_status",
    "parse_autonomy",
    "parse_browser_sandbox_phase",
    "parse_chess_phase",
    "parse_run_mode",
    "parse_state",
    "resolve_approval_status",
    "run_mode_blocks_host_exec",
    "run_mode_blocks_writes",
    "run_mode_force_hitl",
    "set_a2a_state",
    "set_browser_phase",
    "set_browser_sandbox_phase",
    "set_desktop_phase",
    "set_dream_job",
    "set_issue_status",
    "set_model_job_status",
    "set_office_check",
    "set_probe_status",
    "set_runtime_health",
    "set_sandbox_page",
    "set_stream_phase",
    "set_swe_phase",
    "set_swe_todo_status",
    "set_voice_phase",
    "start_run_status",
    "transition",
]
