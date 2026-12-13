"""Phase 4a: Typed Skill-DAG Pre-Flight & Multi-Step Plan Repair (ADR-0001).

Parses typed ``SkillContract`` metadata from ``SKILL.md`` frontmatter, prevents
downstream computation/plotting steps (``coding`` / ``code-task`` / ``swe-fix``
/ ``office-files``) from being clobbered into ``google`` when their goals
reference upstream Gmail/Calendar data, infers ``depends_on`` dataflow edges,
and evaluates pre-flight ``requires_state`` preconditions.
"""
from __future__ import annotations

import re
from typing import Any, Optional, Sequence

from ontology.schema import SkillContract

_COMPUTE_PLOT_CODE_SIGNALS = re.compile(
    r"(?i)\b("
    r"plot|chart|graph|histogram|scatter|heatmap|matplotlib|pyplot|pandas|numpy|"
    r"dataframe|regression|correlation|calculate|compute|python|javascript|"
    r"script|sandbox|xlsx|pptx|docx|spreadsheet|presentation|slides|"
    r"apply_patch|pytest|unittest|refactor|fix\s+the\s+bug"
    r")\b|\.(?:py|js|ts|xlsx|pptx|docx)\b"
)

_DIRECT_GOOGLE_ACTUATION_RE = re.compile(
    r"(?i)^\s*(?:please\s+)?(?:"
    r"send\s+(?:an?\s+)?email|compose\s+(?:an?\s+)?email|draft\s+(?:an?\s+)?email|"
    r"create\s+(?:a\s+)?(?:calendar\s+)?event|add\s+(?:an?\s+)?event\s+to\s+(?:my\s+)?calendar|"
    r"schedule\s+(?:a\s+)?meeting|delete\s+(?:the\s+)?event|cancel\s+(?:the\s+)?event|"
    r"trash\s+(?:the\s+)?email|archive\s+(?:the\s+)?email|mark\s+as\s+read"
    r")\b"
)

_UPSTREAM_REF_RE = re.compile(
    r"(?i)\b(from\s+step|earlier\s+step|previous\s+step|from\s+the\s+(?:inbox|calendar|gmail|emails?|events?|quote|fetch)|using\s+the\s+(?:fetched|retrieved|earlier|above)|based\s+on\s+the)\b"
)


def _csv_tuple(raw: str) -> tuple[str, ...]:
    if not raw:
        return ()
    items = [part.strip() for part in str(raw).replace("|", ",").split(",")]
    return tuple(dict.fromkeys(it for it in items if it))


def skill_contract_from_meta(skill_name: str, meta: dict[str, Any], tool: str = "") -> SkillContract:
    return SkillContract(
        skill_name=(skill_name or "").strip(),
        tool=(tool or str(meta.get("tools") or meta.get("tool") or "")).strip().lower(),
        domain_concepts=_csv_tuple(str(meta.get("domain_concepts") or "")),
        inputs=_csv_tuple(str(meta.get("inputs") or "")),
        produces=_csv_tuple(str(meta.get("produces") or "")),
        actions_used=_csv_tuple(str(meta.get("actions_used") or "")),
        requires_state=_csv_tuple(str(meta.get("requires_state") or "")),
        verifiers=_csv_tuple(str(meta.get("verifiers") or "")),
    )


def skill_contract_from_record(record: dict[str, Any]) -> SkillContract:
    existing = record.get("contract")
    if isinstance(existing, SkillContract):
        return existing
    if isinstance(existing, dict):
        return SkillContract(
            skill_name=str(existing.get("skill_name") or record.get("name") or ""),
            tool=str(existing.get("tool") or record.get("tool") or ""),
            domain_concepts=tuple(existing.get("domain_concepts") or ()),
            inputs=tuple(existing.get("inputs") or ()),
            produces=tuple(existing.get("produces") or ()),
            actions_used=tuple(existing.get("actions_used") or ()),
            requires_state=tuple(existing.get("requires_state") or ()),
            verifiers=tuple(existing.get("verifiers") or ()),
        )
    return SkillContract(
        skill_name=str(record.get("name") or ""),
        tool=str(record.get("tool") or ""),
        domain_concepts=tuple(record.get("domain_concepts") or ()),
        inputs=tuple(record.get("inputs") or ()),
        produces=tuple(record.get("produces") or ()),
        actions_used=tuple(record.get("actions_used") or ()),
        requires_state=tuple(record.get("requires_state") or ()),
        verifiers=tuple(record.get("verifiers") or ()),
    )


# Built-in fallback contracts when a workspace override omits optional frontmatter.
BUILTIN_SKILL_CONTRACTS: dict[str, SkillContract] = {
    "google-workspace": SkillContract(
        skill_name="google-workspace",
        tool="google",
        domain_concepts=("calendar", "gmail", "email", "inbox", "meeting", "schedule"),
        inputs=("UserPrompt",),
        produces=("CalendarEvents", "EmailList", "GoogleMutationReceipt"),
        actions_used=(
            "google.calendar.read",
            "google.gmail.read",
            "google.calendar.write",
            "google.gmail.send",
        ),
        requires_state=("GoogleOAuth",),
        verifiers=("api_status_ok",),
    ),
    "market-data": SkillContract(
        skill_name="market-data",
        tool="finance",
        domain_concepts=("finance", "stocks", "equities", "tickers", "valuation", "ytd"),
        inputs=("UserPrompt",),
        produces=("MarketBundle", "QuoteSummary"),
        actions_used=("finance",),
        requires_state=(),
        verifiers=("yfinance_bundle_non_empty",),
    ),
    "code-task": SkillContract(
        skill_name="code-task",
        tool="coding",
        domain_concepts=("python", "javascript", "plotting", "analysis", "refactor", "sandbox"),
        inputs=("UserPrompt", "MarketBundle", "CalendarEvents", "EmailList", "WorkspaceFiles"),
        produces=("ComputedResult", "PlotArtifact", "RepoPatch"),
        actions_used=("workspace_read", "sandbox_exec", "workspace_write"),
        requires_state=(),
        verifiers=("sandbox_exit_zero", "swe_tests_and_lsp"),
    ),
    "swe-fix": SkillContract(
        skill_name="swe-fix",
        tool="coding",
        domain_concepts=("bugfix", "regression", "pytest", "localization", "patch"),
        inputs=("UserPrompt", "WorkspaceFiles", "FailingTest"),
        produces=("RepoPatch", "VerifiedTestRun"),
        actions_used=("workspace_read", "workspace_write", "sandbox_exec"),
        requires_state=("WorkspaceLinked",),
        verifiers=("swe_tests_and_lsp", "critic_pass"),
    ),
    "office-files": SkillContract(
        skill_name="office-files",
        tool="coding",
        domain_concepts=("pptx", "docx", "xlsx", "slides", "spreadsheet", "document"),
        inputs=("UserPrompt", "ComputedResult", "MarketBundle", "CalendarEvents", "EmailList"),
        produces=("OfficeDocument",),
        actions_used=("sandbox_exec", "office_check", "workspace_write"),
        requires_state=(),
        verifiers=("office_check",),
    ),
    "shell-task": SkillContract(
        skill_name="shell-task",
        tool="shell",
        domain_concepts=("terminal", "powershell", "bash", "git", "npm", "filesystem"),
        inputs=("UserPrompt",),
        produces=("CommandOutput",),
        actions_used=("shell",),
        requires_state=("ShellEnabled",),
        verifiers=("command_exit_code",),
    ),
    "desktop-control": SkillContract(
        skill_name="desktop-control",
        tool="desktop",
        domain_concepts=("screen", "mouse", "keyboard", "gui", "chess"),
        inputs=("UserPrompt",),
        produces=("ScreenActionReceipt",),
        actions_used=("desktop",),
        requires_state=("DesktopArmed",),
        verifiers=("screen_diff_verify",),
    ),
    "browser-task": SkillContract(
        skill_name="browser-task",
        tool="browser",
        domain_concepts=("website", "form", "booking", "playwright", "dom_refs"),
        inputs=("UserPrompt",),
        produces=("WebPageExtract", "BookingConfirmation"),
        actions_used=("browser.read", "browser.act"),
        requires_state=(),
        verifiers=("snapshot_state_verify",),
    ),
    "plugin-task": SkillContract(
        skill_name="plugin-task",
        tool="mcp",
        domain_concepts=("mcp", "connector", "plugin", "integration"),
        inputs=("UserPrompt",),
        produces=("PluginToolResult",),
        actions_used=("mcp.read", "mcp.write"),
        requires_state=("PluginEnabled",),
        verifiers=("mcp_response_ok",),
    ),
    "handoff": SkillContract(
        skill_name="handoff",
        tool="",
        domain_concepts=("recap", "handoff", "summary", "continuity"),
        inputs=("ConversationHistory",),
        produces=("SessionRecap",),
        actions_used=("read",),
        requires_state=(),
        verifiers=(),
    ),
}


def get_skill_contract(skill_name: str, workspace_root: Optional[str] = None) -> Optional[SkillContract]:
    name = (skill_name or "").strip().lstrip("/").lower()
    if not name:
        return None
    try:
        from tools.skills import discover_skills

        for rec in discover_skills(workspace_root):
            if str(rec.get("name") or "").lower() == name:
                contract = skill_contract_from_record(rec)
                if contract.inputs or contract.produces or contract.domain_concepts:
                    return contract
                break
    except Exception:
        pass
    return BUILTIN_SKILL_CONTRACTS.get(name)


def should_preserve_coding_step(
    named_tool: Optional[str],
    skill_name: Optional[str],
    goal_text: str,
) -> bool:
    """True when a step targets coding/office/SWE computation and must NOT be clobbered into ``google``.

    Single-step direct Google actions (e.g. ``_sanitize_plan_entry('coding', 'send an email to ada@example.com', ...)``)
    have no computation/plotting/code/office signal and DO directly ask for a Google op,
    so they return ``False`` and continue rerouting to ``google``.
    """
    tool_low = (named_tool or "").strip().lower()
    skill_low = (skill_name or "").strip().lstrip("/").lower()
    is_coding_target = tool_low in {"coding", "code", "swe"} or skill_low in {
        "code-task",
        "swe-fix",
        "office-files",
    }
    if not is_coding_target:
        return False
    text = (goal_text or "").strip()
    if not text:
        return False
    if _DIRECT_GOOGLE_ACTUATION_RE.search(text):
        return False
    if skill_low in {"swe-fix", "office-files"}:
        return True
    if _COMPUTE_PLOT_CODE_SIGNALS.search(text):
        return True
    if _UPSTREAM_REF_RE.search(text) and any(
        w in text.lower() for w in ("analyze", "summarize", "count", "aggregate", "compare", "table", "json", "csv")
    ):
        return True
    return False


def check_state_predicate(predicate: str, *, google_session_id: Optional[str] = None) -> tuple[bool, str]:
    p = (predicate or "").strip()
    if not p:
        return True, ""
    if p == "DesktopArmed":
        from agents.execution_policy import gui_is_armed

        ok = gui_is_armed()
        return ok, "" if ok else "Settings -> Screen control is Off (DesktopArmed=False)."
    if p == "ShellEnabled":
        from tools.shell_runner import is_shell_enabled

        ok = is_shell_enabled()
        return ok, "" if ok else "Host shell commands are disabled (ShellEnabled=False)."
    if p == "WorkspaceLinked":
        from config import get_workspace_root

        root = (get_workspace_root() or "").strip()
        ok = bool(root and Path(root).is_dir()) if root else False
        return ok, "" if ok else "No workspace folder is linked (WorkspaceLinked=False)."
    if p == "GoogleOAuth":
        try:
            from auth.google_oauth import google_auth_status

            st = google_auth_status(google_session_id)
            ok = bool(st.get("connected"))
            return ok, "" if ok else "Google Workspace OAuth session is not connected (GoogleOAuth=False)."
        except Exception:
            return False, "Google Workspace OAuth status unavailable."
    if p == "PluginEnabled":
        try:
            from plugins.store import list_plugins

            ok = any(bool(row.get("enabled")) for row in list_plugins())
            return ok, "" if ok else "No personal MCP plugin is currently enabled (PluginEnabled=False)."
        except Exception:
            return False, "Plugin store unavailable."
    return True, ""


from pathlib import Path  # noqa: E402


def check_plan_preconditions(
    steps: Sequence[dict[str, Any]],
    *,
    workspace_root: Optional[str] = None,
    google_session_id: Optional[str] = None,
) -> dict[str, Any]:
    """Evaluate typed ``requires_state`` preconditions across every step in ``steps``."""
    missing: list[dict[str, Any]] = []
    for idx, step in enumerate(steps or ()):
        if not isinstance(step, dict):
            continue
        skill = str(step.get("skill") or "").strip()
        tool = str(step.get("tool") or step.get("agent") or "").strip().lower()
        contract = get_skill_contract(skill, workspace_root)
        if contract is None and tool:
            from agents.supervisor import _TOOL_SKILLS

            mapped = _TOOL_SKILLS.get(tool, "")
            contract = get_skill_contract(mapped, workspace_root)
        if contract is None:
            continue
        for req in contract.requires_state:
            ok, reason = check_state_predicate(req, google_session_id=google_session_id)
            if not ok:
                missing.append(
                    {
                        "step_index": idx,
                        "skill": contract.skill_name,
                        "tool": tool or contract.tool,
                        "precondition": req,
                        "reason": reason,
                    }
                )
    return {"ok": len(missing) == 0, "missing": missing}


def validate_and_repair_plan_dag(
    steps: Sequence[dict[str, Any]],
    user_message: str = "",
    *,
    workspace_root: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Attach inferred ``depends_on`` dataflow edges and preserve mixed-domain step contracts."""
    out: list[dict[str, Any]] = []
    produced_by_step: list[tuple[int, set[str]]] = []

    for idx, raw_step in enumerate(steps or ()):
        if not isinstance(raw_step, dict):
            continue
        step = dict(raw_step)
        skill = str(step.get("skill") or "").strip()
        tool = str(step.get("tool") or step.get("agent") or "").strip().lower()
        goal = str(step.get("goal") or "").strip()
        contract = get_skill_contract(skill, workspace_root)
        if contract is None and tool:
            from agents.supervisor import _TOOL_SKILLS

            contract = get_skill_contract(_TOOL_SKILLS.get(tool, ""), workspace_root)

        deps: list[int] = [
            int(d)
            for d in (step.get("depends_on") or [])
            if isinstance(d, int) and 0 <= d < idx
        ]
        inputs = set(contract.inputs) if contract else set()
        produces = set(contract.produces) if contract else set()

        for prev_idx, prev_produces in produced_by_step:
            shared = (inputs & prev_produces) - {"UserPrompt"}
            if shared and prev_idx not in deps:
                # Connect dataflow when downstream goal either mentions upstream domain or follows a data fetcher.
                prev_tool = str(out[prev_idx].get("tool") or out[prev_idx].get("agent") or "").lower()
                if prev_tool in {"google", "finance", "browser", "mcp"} or _UPSTREAM_REF_RE.search(goal):
                    deps.append(prev_idx)

        if idx > 0 and _UPSTREAM_REF_RE.search(goal) and (idx - 1) not in deps:
            deps.append(idx - 1)

        if deps:
            step["depends_on"] = sorted(set(deps))
        if contract is not None and contract.produces and "produces" not in step:
            step["produces"] = list(contract.produces)
        out.append(step)
        produced_by_step.append((len(out) - 1, produces))

    return out
