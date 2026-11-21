"""Honest owner / policy / test mapping for callable surfaces (G0).

Owners are **module owners** from the product map (AGENTS.md / Master Spec style
ids such as ``runtime-security``), never invented people. Policies are derived
from known code gates (loopback token, run-mode HITL, capability gateway,
unattended tool strip, voice no-actuation, sandbox confinement).

Anything that cannot be grounded in the current tree stays
``UNKNOWN_UNTIL_AUDITED`` with an explicit residual reason.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

UNKNOWN = "UNKNOWN_UNTIL_AUDITED"

# Module owners (not people). Keep stable; CI and docs refer to these ids.
OWNER_HTTP_API = "http-api"
OWNER_CHAT = "chat-admission"
OWNER_RUNTIME = "runtime-security"
OWNER_CODING = "coding-swe"
OWNER_DESKTOP = "desktop-control"
OWNER_BROWSER = "browser-runtime"
OWNER_GOOGLE = "google-workspace"
OWNER_MEMORY = "memory-privacy"
OWNER_VOICE = "voice-session"
OWNER_CUSTOM = "custom-agents"
OWNER_PLUGINS = "plugins-mcp"
OWNER_TAURI = "tauri-shell"
OWNER_HARNESS = "harness-improve"
OWNER_OBS = "observability"
OWNER_PERSONAL = "personal-social"
OWNER_ARTIFACTS = "artifacts"
OWNER_FINANCE = "finance-data"
OWNER_SLASH = "slash-commands"
OWNER_AUTH = "auth-secrets"
OWNER_SETTINGS = "settings-config"
OWNER_AUTOMATION = "automation-triggers"
OWNER_REMOTE = "remote-a2a"
OWNER_LEARNING = "learning-pilot"

# Policies grounded in existing runtime code.
POLICY_LOOPBACK = "loopback_token_auth"
POLICY_GATEWAY = "capability_gateway_run_mode_hitl"
POLICY_ASK_DENY = "ask_plan_architect_deny_writes"
POLICY_UNATTENDED = "unattended_tool_strip_ceiling"
POLICY_VOICE = "voice_no_actuation"
POLICY_SANDBOX = "sandbox_confined_execution"
POLICY_ARMED = "screen_control_armed_plus_hitl"
POLICY_GOOGLE = "google_oauth_plus_send_delete_hitl"
POLICY_MCP = "mcp_ssrf_classifier_plus_gateway"
POLICY_OFFICE = "office_checker_gate"
POLICY_SIDECAR = "sidecar_identity_handshake"
POLICY_READ = "authenticated_read_only"
POLICY_SETTINGS = "settings_schema_repair_defaults"
POLICY_LEARNING = "learning_consent_owner_scope"
POLICY_SLASH_MODE = "slash_run_mode_or_read"
POLICY_UNKNOWN = UNKNOWN


@dataclass(frozen=True)
class SurfaceAttestation:
    owner: str
    current_policy: str
    effect_class: str
    requires_approval: str
    test_ids: tuple[str, ...] = ()
    attestation: str = "family_default"
    residual: str = ""
    migration_outcome: str = "inventoried_0.2.0"

    def as_dict(self) -> dict[str, Any]:
        return {
            "owner": self.owner,
            "current_policy": self.current_policy,
            "effect_class": self.effect_class,
            "requires_approval": self.requires_approval,
            "test_ids": list(self.test_ids),
            "attestation": self.attestation,
            "residual": self.residual,
            "migration_outcome": self.migration_outcome,
        }


def _t(
    owner: str,
    policy: str,
    effect: str,
    approval: str,
    tests: Iterable[str] = (),
    *,
    attestation: str = "family_default",
    residual: str = "",
) -> SurfaceAttestation:
    return SurfaceAttestation(
        owner=owner,
        current_policy=policy,
        effect_class=effect,
        requires_approval=approval,
        test_ids=tuple(tests),
        attestation=attestation,
        residual=residual,
    )


# Exact surface_id overrides for launch-critical / well-known paths.
_SURFACE_OVERRIDES: dict[str, SurfaceAttestation] = {
    # Chat admission
    "http.post.chat.send-message": _t(
        OWNER_CHAT, POLICY_GATEWAY, "conversation_write", "run_mode_hitl",
        ("tests.test_f08_f09_admission_commit", "tests.test_f08_f09_surface_turns"),
        attestation="surface_attested",
    ),
    "http.post.chat.send-message.stream": _t(
        OWNER_CHAT, POLICY_GATEWAY, "conversation_write", "run_mode_hitl",
        ("tests.test_f08_f09_admission_commit", "tests.test_f08_f09_surface_turns"),
        attestation="surface_attested",
    ),
    "http.post.chat.send-message-with-files": _t(
        OWNER_CHAT, POLICY_GATEWAY, "file_upload", "run_mode_hitl",
        ("tests.test_f08_f09_admission_commit",),
        attestation="surface_attested",
    ),
    "http.post.chat.slash": _t(
        OWNER_CHAT, POLICY_SLASH_MODE, "conversation_write", "slash_handler",
        ("tests.test_f08_f09_surface_turns", "tests.test_product_surfaces"),
        attestation="surface_attested",
    ),
    "http.post.chat.append": _t(
        OWNER_CHAT, POLICY_LOOPBACK, "conversation_write", "server_owned_commit",
        ("tests.test_f08_f09_admission_commit",),
        attestation="surface_attested",
        residual="client-append residuals tracked under F08/F09",
    ),
    # Host execution
    "http.post.workspace.run": _t(
        OWNER_RUNTIME, POLICY_ASK_DENY, "untrusted_execution", "run_mode_plus_gateway",
        ("tests.test_path_guards", "tests.test_pr03_containment", "tests.test_launch_hardening"),
        attestation="surface_attested",
    ),
    "host_tool.shell_runner": _t(
        OWNER_RUNTIME, POLICY_ASK_DENY, "untrusted_execution", "run_mode_plus_gateway",
        ("tests.test_unattended_ceiling", "tests.test_pr03_containment", "tests.test_pr05_capability_gateway"),
        attestation="surface_attested",
    ),
    "host_tool.workspace_run": _t(
        OWNER_RUNTIME, POLICY_ASK_DENY, "untrusted_execution", "run_mode_plus_gateway",
        ("tests.test_path_guards", "tests.test_pr03_containment"),
        attestation="surface_attested",
    ),
    "sandbox_tool.code_exec": _t(
        OWNER_CODING, POLICY_SANDBOX, "untrusted_execution", "sandbox_only",
        ("tests.test_code_sandbox", "tests.test_coding_scope"),
        attestation="surface_attested",
    ),
    "chat_tool.python_sandbox": _t(
        OWNER_CODING, POLICY_SANDBOX, "untrusted_execution", "sandbox_only",
        ("tests.test_code_sandbox",),
        attestation="surface_attested",
    ),
    # Desktop / browser / google
    "skill.desktop-control": _t(
        OWNER_DESKTOP, POLICY_ARMED, "high_impact", "armed_plus_hitl",
        ("tests.test_computer_use", "tests.test_desktop_approval_qa44"),
        attestation="surface_attested",
    ),
    "skill.browser-task": _t(
        OWNER_BROWSER, POLICY_GATEWAY, "active_read", "run_mode_plus_pay_buy_delete_refuse",
        ("tests.test_browser_network_hardening", "tests.test_f11_f12_swe_browser", "tests.test_browser_sandbox"),
        attestation="surface_attested",
        residual="F13 packaged Chromium smoke still Partial",
    ),
    "skill.google-workspace": _t(
        OWNER_GOOGLE, POLICY_GOOGLE, "external_write", "send_delete_hitl",
        ("tests.test_product_surfaces",),
        attestation="surface_attested",
    ),
    "integration_tool.google_workspace": _t(
        OWNER_GOOGLE, POLICY_GOOGLE, "external_write", "send_delete_hitl",
        ("tests.test_product_surfaces",),
        attestation="surface_attested",
    ),
    "skill.plugin-task": _t(
        OWNER_PLUGINS, POLICY_MCP, "external_write", "gateway_mcp_ceiling",
        ("tests.test_plugins", "tests.test_pr05_capability_gateway"),
        attestation="surface_attested",
        residual="per-tool MCP names: see dynamic.mcp_runtime_tools (explicit_unknown); default deny until approve",
    ),
    "skill.shell-task": _t(
        OWNER_RUNTIME, POLICY_ASK_DENY, "untrusted_execution", "run_mode_plus_gateway",
        ("tests.test_unattended_ceiling", "tests.test_pr05_capability_gateway"),
        attestation="surface_attested",
    ),
    "skill.code-task": _t(
        OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
        ("tests.test_coding_harness", "tests.test_coding_scope"),
        attestation="surface_attested",
    ),
    "skill.swe-fix": _t(
        OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
        ("tests.test_swe_harness", "tests.test_f11_f12_swe_browser"),
        attestation="surface_attested",
    ),
    "skill.office-files": _t(
        OWNER_ARTIFACTS, POLICY_OFFICE, "local_write", "office_checker",
        ("tests.test_f27_artifacts",),
        attestation="surface_attested",
    ),
    "skill.market-data": _t(
        OWNER_FINANCE, POLICY_READ, "active_read", "none_read",
        ("tests.test_agent_gates",),
        attestation="surface_attested",
    ),
    "skill.handoff": _t(
        OWNER_SLASH, POLICY_READ, "pure_read", "none",
        ("tests.test_product_surfaces",),
        attestation="surface_attested",
    ),
    "checker.office_check": _t(
        OWNER_ARTIFACTS, POLICY_OFFICE, "pure_read", "none",
        ("tests.test_f27_artifacts",),
        attestation="surface_attested",
    ),
    "data_tool.finance_data": _t(
        OWNER_FINANCE, POLICY_READ, "active_read", "none_read",
        ("tests.test_agent_gates",),
        attestation="surface_attested",
    ),
    "chat_tool.web_search": _t(
        OWNER_CHAT, POLICY_READ, "active_read", "none_read",
        ("tests.test_web_research", "tests.test_launch_hardening"),
        attestation="surface_attested",
    ),
    "chat_tool.web_research": _t(
        OWNER_CHAT, POLICY_READ, "active_read", "none_read",
        ("tests.test_web_research",),
        attestation="surface_attested",
    ),
    "chat_tool.weather": _t(
        OWNER_CHAT, POLICY_READ, "active_read", "none_read",
        ("tests.test_launch_hardening",),
        attestation="family_default",
    ),
    "chat_tool.github_issues": _t(
        OWNER_CHAT, POLICY_READ, "active_read", "none_read",
        ("tests.test_launch_hardening",),
        attestation="family_default",
    ),
    # Tauri / sidecar
    "tauri.api_token": _t(
        OWNER_TAURI, POLICY_SIDECAR, "pure_read", "os_session",
        ("tests.test_sidecar_handshake", "tests.test_sidecar_handshake_e2e", "tests.test_launch_hardening"),
        attestation="surface_attested",
        residual="packaged Tauri installer E2E still open (F28)",
    ),
    "tauri.backend_health_hint": _t(
        OWNER_TAURI, POLICY_SIDECAR, "pure_read", "os_session",
        ("tests.test_sidecar_handshake",),
        attestation="surface_attested",
    ),
    "tauri.pick_workspace_folder": _t(
        OWNER_TAURI, POLICY_LOOPBACK, "pure_read", "os_session",
        ("tests.test_folder_grants",),
        attestation="surface_attested",
    ),
    "tauri.set_theme_icon": _t(
        OWNER_TAURI, POLICY_LOOPBACK, "local_write", "os_session",
        (),
        attestation="family_default",
        residual="no dedicated theme-icon unit; low risk IPC",
    ),
    # Approvals / agent control
    "http.post.agent.approve": _t(
        OWNER_RUNTIME, POLICY_GATEWAY, "high_impact", "human_confirm_deny",
        ("tests.test_product_surfaces", "tests.test_desktop_approval_qa44"),
        attestation="surface_attested",
    ),
    "http.post.agent.cancel": _t(
        OWNER_RUNTIME, POLICY_LOOPBACK, "pure_read", "none",
        ("tests.test_lifecycles",),
        attestation="surface_attested",
    ),
    "http.post.agent.steer": _t(
        OWNER_RUNTIME, POLICY_LOOPBACK, "pure_read", "none",
        ("tests.test_lifecycles",),
        attestation="family_default",
    ),
    # Voice
    "http.post.voice.session": _t(
        OWNER_VOICE, POLICY_VOICE, "conversation_write", "voice_session",
        ("tests.test_voice", "tests.test_f29_f30_voice_improve"),
        attestation="surface_attested",
    ),
    "http.post.voice.turn": _t(
        OWNER_VOICE, POLICY_VOICE, "conversation_write", "voice_session",
        ("tests.test_voice", "tests.test_f29_f30_voice_improve"),
        attestation="surface_attested",
    ),
    "http.post.voice.recall": _t(
        OWNER_VOICE, POLICY_VOICE, "pure_read", "voice_session",
        ("tests.test_voice",),
        attestation="surface_attested",
    ),
    "http.post.voice.remember": _t(
        OWNER_VOICE, POLICY_VOICE, "local_write", "voice_session",
        ("tests.test_voice",),
        attestation="surface_attested",
    ),
    # Memory privacy
    "http.delete.memory.facts.fact_id": _t(
        OWNER_MEMORY, POLICY_READ, "local_write", "tombstone",
        ("tests.test_secrets_privacy", "tests.test_memory_bank"),
        attestation="surface_attested",
    ),
    "http.post.memory.dream": _t(
        OWNER_MEMORY, POLICY_READ, "local_write", "dreaming_consent_default_off",
        ("tests.test_memory_dreaming",),
        attestation="surface_attested",
    ),
    # Plugins
    "http.delete.plugins.plugin_id": _t(
        OWNER_PLUGINS, POLICY_MCP, "local_write", "user_settings",
        ("tests.test_plugins",),
        attestation="surface_attested",
    ),
    "http.post.plugins.plugin_id.enable": _t(
        OWNER_PLUGINS, POLICY_MCP, "local_write", "user_settings",
        ("tests.test_plugins",),
        attestation="family_default",
    ),
    # Auth
    "http.get.auth.google.login": _t(
        OWNER_AUTH, POLICY_GOOGLE, "external_write", "oauth_browser",
        ("tests.test_launch_hardening",),
        attestation="surface_attested",
    ),
    "http.get.auth.google.callback": _t(
        OWNER_AUTH, POLICY_GOOGLE, "external_write", "oauth_browser",
        ("tests.test_launch_hardening",),
        attestation="surface_attested",
    ),
    "http.get.auth.google.status": _t(
        OWNER_AUTH, POLICY_GOOGLE, "pure_read", "none",
        ("tests.test_launch_hardening",),
        attestation="surface_attested",
    ),
    # Settings / capability gateway
    "http.get.settings.runtime": _t(
        OWNER_SETTINGS, POLICY_SETTINGS, "pure_read", "none",
        ("tests.test_pr05_capability_gateway", "tests.test_settings_yaml_f25"),
        attestation="surface_attested",
    ),
    "http.post.settings.capability-gateway": _t(
        OWNER_SETTINGS, POLICY_SETTINGS, "local_write", "settings_toggle",
        ("tests.test_pr05_capability_gateway",),
        attestation="surface_attested",
    ),
    # Remote / A2A
    "http.post.remote.send": _t(
        OWNER_REMOTE, POLICY_GATEWAY, "conversation_write", "remote_token",
        ("tests.test_launch_hardening",),
        attestation="family_default",
        residual="remote auth matrix not fully OS-proven",
    ),
    "http.post.a2a": _t(
        OWNER_REMOTE, POLICY_GATEWAY, "external_write", "a2a_ceiling",
        ("tests.test_f23_capabilities",),
        attestation="family_default",
    ),
    "http.post.a2a.tasks": _t(
        OWNER_REMOTE, POLICY_GATEWAY, "external_write", "a2a_ceiling",
        ("tests.test_f23_capabilities",),
        attestation="family_default",
    ),
    # Automation
    "http.post.automation.webhooks.token": _t(
        OWNER_AUTOMATION, POLICY_UNATTENDED, "conversation_write", "webhook_token",
        ("tests.test_f26_triggers", "tests.test_orchestrator_schedule"),
        attestation="surface_attested",
    ),
    # Slash high-risk
    "slash.shell": _t(
        OWNER_RUNTIME, POLICY_ASK_DENY, "untrusted_execution", "run_mode_plus_gateway",
        ("tests.test_unattended_ceiling", "tests.test_pr03_containment"),
        attestation="surface_attested",
    ),
    "slash.improve": _t(
        OWNER_HARNESS, POLICY_READ, "local_write", "human_promote",
        ("tests.test_harness_improve", "tests.test_f29_f30_voice_improve"),
        attestation="surface_attested",
    ),
    "slash.undo": _t(
        OWNER_CHAT, POLICY_LOOPBACK, "local_write", "checkpoint_restore",
        ("tests.test_f08_f09_admission_commit",),
        attestation="surface_attested",
        residual="local /undo restore may still client-append (F09)",
    ),
    "slash.schedule": _t(
        OWNER_AUTOMATION, POLICY_UNATTENDED, "local_write", "user_clock_only",
        ("tests.test_orchestrator_schedule", "tests.test_f26_triggers"),
        attestation="surface_attested",
    ),
    "slash.loop": _t(
        OWNER_AUTOMATION, POLICY_UNATTENDED, "local_write", "session_loop_store",
        ("tests.test_f26_triggers",),
        attestation="surface_attested",
    ),
    "slash.ask": _t(
        OWNER_SLASH, POLICY_ASK_DENY, "pure_read", "mode_switch",
        ("tests.test_agent_gates", "tests.test_pr05_capability_gateway"),
        attestation="surface_attested",
    ),
    "slash.plan": _t(
        OWNER_SLASH, POLICY_ASK_DENY, "pure_read", "mode_switch",
        ("tests.test_agent_gates",),
        attestation="surface_attested",
    ),
    "slash.architect": _t(
        OWNER_SLASH, POLICY_ASK_DENY, "staged_write", "mode_switch",
        ("tests.test_agent_gates",),
        attestation="surface_attested",
    ),
    # SWE mutating tools
    "swe_tool.apply_patch": _t(
        OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
        ("tests.test_swe_harness", "tests.test_f11_f12_swe_browser"),
        attestation="surface_attested",
    ),
    "swe_tool.write_file": _t(
        OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
        ("tests.test_swe_harness", "tests.test_path_guards"),
        attestation="surface_attested",
    ),
    "swe_tool.run_tests": _t(
        OWNER_CODING, POLICY_SANDBOX, "untrusted_execution", "run_mode_hitl",
        ("tests.test_swe_harness",),
        attestation="surface_attested",
    ),
    "swe_tool.run_python": _t(
        OWNER_CODING, POLICY_SANDBOX, "untrusted_execution", "run_mode_hitl",
        ("tests.test_code_sandbox", "tests.test_swe_harness"),
        attestation="surface_attested",
    ),
    "swe_tool.run_script": _t(
        OWNER_CODING, POLICY_ASK_DENY, "untrusted_execution", "run_mode_hitl",
        ("tests.test_swe_harness", "tests.test_pr03_containment"),
        attestation="surface_attested",
    ),
    "swe_tool.run_file": _t(
        OWNER_CODING, POLICY_ASK_DENY, "untrusted_execution", "run_mode_hitl",
        ("tests.test_swe_harness", "tests.test_pr03_containment"),
        attestation="surface_attested",
    ),
    "swe_tool.mcp_call": _t(
        OWNER_PLUGINS, POLICY_MCP, "external_write", "gateway_mcp_ceiling",
        ("tests.test_plugins", "tests.test_pr05_capability_gateway"),
        attestation="surface_attested",
    ),
    "swe_tool.edit_notebook": _t(
        OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
        ("tests.test_path_guards", "tests.test_swe_harness"),
        attestation="surface_attested",
    ),
    "swe_tool.fan_worktrees": _t(
        OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
        ("tests.test_swe_harness",),
        attestation="surface_attested",
    ),
    "swe_tool.record_decision": _t(
        OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
        ("tests.test_product_asks",),
        attestation="surface_attested",
    ),
}

# Prefix rules applied when no exact override matches (order matters).
_PREFIX_RULES: tuple[tuple[str, SurfaceAttestation], ...] = (
    ("http.post.chat.", _t(OWNER_CHAT, POLICY_GATEWAY, "conversation_write", "run_mode_hitl",
                           ("tests.test_f08_f09_admission_commit",), attestation="family_default")),
    ("http.get.chat.", _t(OWNER_CHAT, POLICY_READ, "pure_read", "none",
                          ("tests.test_f08_f09_admission_commit",), attestation="family_default")),
    ("http.delete.chat.", _t(OWNER_CHAT, POLICY_LOOPBACK, "local_write", "user_confirm",
                             ("tests.test_memory_bank",), attestation="family_default")),
    ("http.post.voice.", _t(OWNER_VOICE, POLICY_VOICE, "conversation_write", "voice_session",
                            ("tests.test_voice",), attestation="family_default")),
    ("http.get.voice.", _t(OWNER_VOICE, POLICY_VOICE, "pure_read", "voice_session",
                           ("tests.test_voice",), attestation="family_default")),
    ("http.post.memory.", _t(OWNER_MEMORY, POLICY_READ, "local_write", "privacy_gates",
                             ("tests.test_memory_bank",), attestation="family_default")),
    ("http.get.memory.", _t(OWNER_MEMORY, POLICY_READ, "pure_read", "none",
                            ("tests.test_memory_bank",), attestation="family_default")),
    ("http.delete.memory.", _t(OWNER_MEMORY, POLICY_READ, "local_write", "tombstone",
                               ("tests.test_secrets_privacy",), attestation="family_default")),
    ("http.post.custom-agents.", _t(OWNER_CUSTOM, POLICY_UNATTENDED, "local_write", "profile_scope",
                                    ("tests.test_agent_dialogue", "tests.test_always_on_agents"),
                                    attestation="family_default")),
    ("http.get.custom-agents.", _t(OWNER_CUSTOM, POLICY_READ, "pure_read", "none",
                                   ("tests.test_agent_dialogue",), attestation="family_default")),
    ("http.delete.custom-agents.", _t(OWNER_CUSTOM, POLICY_LOOPBACK, "local_write", "user_confirm",
                                      ("tests.test_agent_dialogue",), attestation="family_default")),
    ("http.post.plugins.", _t(OWNER_PLUGINS, POLICY_MCP, "external_write", "gateway_mcp_ceiling",
                              ("tests.test_plugins",), attestation="family_default")),
    ("http.get.plugins.", _t(OWNER_PLUGINS, POLICY_MCP, "pure_read", "none",
                             ("tests.test_plugins",), attestation="family_default")),
    ("http.delete.plugins.", _t(OWNER_PLUGINS, POLICY_MCP, "local_write", "user_settings",
                                ("tests.test_plugins",), attestation="family_default")),
    ("http.post.agent.", _t(OWNER_RUNTIME, POLICY_GATEWAY, "high_impact", "hitl",
                            ("tests.test_lifecycles", "tests.test_product_surfaces"),
                            attestation="family_default")),
    ("http.get.agent.", _t(OWNER_RUNTIME, POLICY_READ, "pure_read", "none",
                           ("tests.test_lifecycles",), attestation="family_default")),
    ("http.post.learning.", _t(OWNER_LEARNING, POLICY_LEARNING, "local_write", "owner_consent",
                               ("tests.test_learning_s4", "tests.test_s4_pilot_ui"),
                               attestation="family_default")),
    ("http.get.learning.", _t(OWNER_LEARNING, POLICY_LEARNING, "pure_read", "owner_scope",
                              ("tests.test_learning_s4", "tests.test_s4_pilot_ui"),
                              attestation="family_default")),
    ("http.delete.learning.", _t(OWNER_LEARNING, POLICY_LEARNING, "local_write", "owner_consent",
                                 ("tests.test_learning_s4", "tests.test_s4_i08_lineage"),
                                 attestation="family_default")),
    ("http.post.settings.assistance-mode", _t(
        OWNER_LEARNING, POLICY_LEARNING, "local_write", "owner_consent",
        ("tests.test_learning_s4", "tests.test_s4_pilot_ui"),
        attestation="family_default",
    )),
    ("http.post.settings.", _t(OWNER_SETTINGS, POLICY_SETTINGS, "local_write", "settings_write",
                               ("tests.test_settings_yaml_f25",), attestation="family_default")),
    ("http.get.settings.", _t(OWNER_SETTINGS, POLICY_SETTINGS, "pure_read", "none",
                              ("tests.test_settings_yaml_f25",), attestation="family_default")),
    ("http.post.auth.", _t(OWNER_AUTH, POLICY_LOOPBACK, "local_write", "auth_flow",
                           ("tests.test_launch_hardening", "tests.test_secrets_privacy"),
                           attestation="family_default")),
    ("http.get.auth.", _t(OWNER_AUTH, POLICY_LOOPBACK, "pure_read", "none",
                          ("tests.test_launch_hardening",), attestation="family_default")),
    ("http.post.automation.", _t(OWNER_AUTOMATION, POLICY_UNATTENDED, "conversation_write", "trigger_policy",
                                 ("tests.test_f26_triggers",), attestation="family_default")),
    ("http.get.automation.", _t(OWNER_AUTOMATION, POLICY_READ, "pure_read", "none",
                                ("tests.test_f26_triggers",), attestation="family_default")),
    ("http.post.observability.", _t(OWNER_OBS, POLICY_READ, "local_write", "none",
                                    ("tests.test_observability_paths",), attestation="family_default")),
    ("http.get.observability.", _t(OWNER_OBS, POLICY_READ, "pure_read", "none",
                                   ("tests.test_observability_paths",), attestation="family_default")),
    ("http.post.personal.", _t(OWNER_PERSONAL, POLICY_GATEWAY, "external_write", "social_publish_grant",
                               ("tests.test_personal_social",), attestation="family_default")),
    ("http.get.personal.", _t(OWNER_PERSONAL, POLICY_READ, "pure_read", "none",
                              ("tests.test_personal_social",), attestation="family_default")),
    ("http.post.folders.", _t(OWNER_RUNTIME, POLICY_LOOPBACK, "local_write", "folder_grant",
                              ("tests.test_folder_grants",), attestation="family_default")),
    ("http.get.folders.", _t(OWNER_RUNTIME, POLICY_READ, "pure_read", "none",
                             ("tests.test_folder_grants",), attestation="family_default")),
    ("http.post.workspace.", _t(OWNER_RUNTIME, POLICY_ASK_DENY, "untrusted_execution", "run_mode_plus_gateway",
                                ("tests.test_path_guards", "tests.test_pr03_containment"),
                                attestation="family_default")),
    ("http.get.workspace.", _t(OWNER_CODING, POLICY_READ, "pure_read", "workspace_grant",
                               ("tests.test_path_guards",), attestation="family_default")),
    ("http.post.shell.", _t(OWNER_RUNTIME, POLICY_ASK_DENY, "untrusted_execution", "run_mode_plus_gateway",
                            ("tests.test_unattended_ceiling",), attestation="family_default")),
    ("http.get.shell.", _t(OWNER_RUNTIME, POLICY_ASK_DENY, "pure_read", "run_mode",
                           ("tests.test_unattended_ceiling",), attestation="family_default")),
    ("http.delete.shell.", _t(OWNER_RUNTIME, POLICY_ASK_DENY, "local_write", "run_mode",
                              ("tests.test_unattended_ceiling",), attestation="family_default")),
    ("http.post.remote", _t(OWNER_REMOTE, POLICY_GATEWAY, "conversation_write", "remote_token",
                            ("tests.test_launch_hardening",), attestation="family_default")),
    ("http.get.remote", _t(OWNER_REMOTE, POLICY_GATEWAY, "pure_read", "remote_token",
                           ("tests.test_launch_hardening",), attestation="family_default")),
    ("http.post.a2a", _t(OWNER_REMOTE, POLICY_GATEWAY, "external_write", "a2a_ceiling",
                         ("tests.test_f23_capabilities",), attestation="family_default")),
    ("http.get.a2a", _t(OWNER_REMOTE, POLICY_GATEWAY, "pure_read", "a2a_ceiling",
                        ("tests.test_f23_capabilities",), attestation="family_default")),
    ("http.post.canvases", _t(OWNER_ARTIFACTS, POLICY_LOOPBACK, "local_write", "none",
                              ("tests.test_f27_artifacts",), attestation="family_default")),
    ("http.get.canvases", _t(OWNER_ARTIFACTS, POLICY_READ, "pure_read", "none",
                             ("tests.test_f27_artifacts",), attestation="family_default")),
    ("http.delete.canvases", _t(OWNER_ARTIFACTS, POLICY_LOOPBACK, "local_write", "user_confirm",
                                ("tests.test_f27_artifacts",), attestation="family_default")),
    ("http.get.canvas.", _t(OWNER_ARTIFACTS, POLICY_READ, "pure_read", "share_token",
                            ("tests.test_f27_artifacts",), attestation="family_default")),
    ("http.post.bookmarks", _t(OWNER_MEMORY, POLICY_LOOPBACK, "local_write", "none",
                               ("tests.test_memory_bank",), attestation="family_default")),
    ("http.get.bookmarks", _t(OWNER_MEMORY, POLICY_READ, "pure_read", "none",
                              ("tests.test_memory_bank",), attestation="family_default")),
    ("http.delete.bookmarks", _t(OWNER_MEMORY, POLICY_LOOPBACK, "local_write", "none",
                                 ("tests.test_memory_bank",), attestation="family_default")),
    ("swe_tool.", _t(OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
                     ("tests.test_swe_harness",), attestation="family_default")),
    ("skill.", _t(OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
                  ("tests.test_skill_subagent",), attestation="family_default")),
    ("slash.", _t(OWNER_SLASH, POLICY_SLASH_MODE, "pure_read", "slash_handler",
                  ("tests.test_f08_f09_surface_turns", "tests.test_product_surfaces"),
                  attestation="family_default")),
    ("tauri.", _t(OWNER_TAURI, POLICY_SIDECAR, "pure_read", "os_session",
                  ("tests.test_sidecar_handshake",), attestation="family_default")),
    ("chat_tool.", _t(OWNER_CHAT, POLICY_READ, "active_read", "none_read",
                      ("tests.test_launch_hardening",), attestation="family_default")),
    ("host_tool.", _t(OWNER_RUNTIME, POLICY_ASK_DENY, "untrusted_execution", "run_mode_plus_gateway",
                      ("tests.test_pr03_containment",), attestation="family_default")),
)

_FAMILY_DEFAULTS: dict[str, SurfaceAttestation] = {
    "http": _t(
        OWNER_HTTP_API, POLICY_LOOPBACK, "pure_read", "loopback_token",
        ("tests.test_launch_hardening",),
        attestation="family_default",
        residual="generic HTTP fallback — refine when route semantics unclear",
    ),
    "slash": _t(OWNER_SLASH, POLICY_SLASH_MODE, "pure_read", "slash_handler",
                ("tests.test_product_surfaces",), attestation="family_default"),
    "swe_tool": _t(OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
                   ("tests.test_swe_harness",), attestation="family_default"),
    "skill": _t(OWNER_CODING, POLICY_GATEWAY, "local_write", "run_mode_hitl",
                ("tests.test_skill_subagent",), attestation="family_default"),
    "tauri_ipc": _t(OWNER_TAURI, POLICY_SIDECAR, "pure_read", "os_session",
                    ("tests.test_sidecar_handshake",), attestation="family_default"),
    "chat_tool": _t(OWNER_CHAT, POLICY_READ, "active_read", "none_read",
                    ("tests.test_launch_hardening",), attestation="family_default"),
    "host_tool": _t(OWNER_RUNTIME, POLICY_ASK_DENY, "untrusted_execution", "run_mode_plus_gateway",
                    ("tests.test_pr03_containment",), attestation="family_default"),
    "sandbox_tool": _t(OWNER_CODING, POLICY_SANDBOX, "untrusted_execution", "sandbox_only",
                       ("tests.test_code_sandbox",), attestation="family_default"),
    "integration_tool": _t(OWNER_GOOGLE, POLICY_GOOGLE, "external_write", "send_delete_hitl",
                           ("tests.test_product_surfaces",), attestation="family_default"),
    "data_tool": _t(OWNER_FINANCE, POLICY_READ, "active_read", "none_read",
                    ("tests.test_agent_gates",), attestation="family_default"),
    "checker": _t(OWNER_ARTIFACTS, POLICY_OFFICE, "pure_read", "none",
                  ("tests.test_f27_artifacts",), attestation="family_default"),
}

# Surfaces that still cannot be fully attested from static inventory alone.
# Honest UNKNOWN only for dynamic-only expansion (G0 introspection residual).
_EXPLICIT_UNKNOWNS: dict[str, str] = {
    "dynamic.mcp_runtime_tools": (
        "Plugin MCP tool names are discovered at runtime via list_tools / enabled "
        "plugin targets; catalog may print a subset. Default deny until "
        "approve_mcp_tool. Gated by skill.plugin-task and swe_tool.mcp_call — "
        "per-tool YAML expansion is intentionally not pinned."
    ),
    "dynamic.workspace_file_slash": (
        "Workspace file-based slash commands under .agents/commands, "
        ".prometheus/commands, .cursor/commands, .claude/commands are discovered "
        "per linked workspace via discover_commands — names cannot be pinned."
    ),
}

# Launch-slice surfaces that must never remain UNKNOWN (G0 / S0 containment).
LAUNCH_CRITICAL_SURFACE_IDS: frozenset[str] = frozenset({
    "http.post.chat.send-message",
    "http.post.chat.send-message.stream",
    "http.post.chat.send-message-with-files",
    "http.post.chat.slash",
    "http.post.workspace.run",
    "host_tool.shell_runner",
    "host_tool.workspace_run",
    "sandbox_tool.code_exec",
    "skill.desktop-control",
    "skill.browser-task",
    "skill.google-workspace",
    "skill.plugin-task",
    "skill.shell-task",
    "tauri.api_token",
    "http.post.agent.approve",
    "http.post.voice.session",
    "http.post.voice.turn",
    "slash.shell",
    "slash.ask",
    "slash.plan",
    "slash.architect",
    "swe_tool.apply_patch",
    "swe_tool.write_file",
    "swe_tool.mcp_call",
    "swe_tool.run_script",
    "integration_tool.google_workspace",
})

# Effect classes treated as mutating / executable for CI gap rules.
MUTATING_EFFECTS: frozenset[str] = frozenset({
    "local_write",
    "external_write",
    "high_impact",
    "untrusted_execution",
    "conversation_write",
    "file_upload",
    "staged_write",
})


def attest_surface(
    *,
    surface_id: str,
    family: str = "",
    entrypoint: str = "",
) -> SurfaceAttestation:
    """Return the best honest attestation for one inventory row."""
    sid = (surface_id or "").strip()
    if sid in _EXPLICIT_UNKNOWNS:
        reason = _EXPLICIT_UNKNOWNS[sid]
        return _t(
            UNKNOWN, POLICY_UNKNOWN, "unknown", "POLICY_DECISION_PENDING",
            (),
            attestation="explicit_unknown",
            residual=reason,
        )
    if sid in _SURFACE_OVERRIDES:
        return _SURFACE_OVERRIDES[sid]
    for prefix, rule in _PREFIX_RULES:
        if sid.startswith(prefix):
            return rule
    fam = (family or "").strip()
    if fam in _FAMILY_DEFAULTS:
        return _FAMILY_DEFAULTS[fam]
    # Truly unknown — no family, no override.
    return _t(
        UNKNOWN, POLICY_UNKNOWN, "unknown", "POLICY_DECISION_PENDING",
        (),
        attestation="explicit_unknown",
        residual=f"no owner/policy rule for surface_id={sid!r} family={fam!r} entrypoint={entrypoint!r}",
    )


def launch_critical_ids() -> frozenset[str]:
    return LAUNCH_CRITICAL_SURFACE_IDS
