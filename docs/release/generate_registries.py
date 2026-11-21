"""PR-00 inventory generator from pinned worktree."""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMMIT = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
OUT = ROOT / "docs" / "release"
OUT.mkdir(parents=True, exist_ok=True)

route_re = re.compile(
    r"@(?:app|router)\.(get|post|put|patch|delete|websocket|head|options)\(\s*['\"]([^'\"]*)"
)

def rel(p: Path) -> str:
    return str(p.relative_to(ROOT)).replace("\\", "/")

surfaces: list[dict] = []

# HTTP routes
for p in (ROOT / "backend").rglob("*.py"):
    r = rel(p)
    if any(x in r for x in ("/tests/", "/__pycache__/", "/benchmarks/")):
        continue
    text = p.read_text(encoding="utf-8", errors="replace")
    prefix = ""
    if r.endswith("custom_agents/api.py"):
        m = re.search(r'APIRouter\(\s*prefix\s*=\s*[\'"]([^\'"]+)', text)
        if m:
            prefix = m.group(1).rstrip("/")
    for i, line in enumerate(text.splitlines(), 1):
        m = route_re.search(line)
        if not m:
            continue
        method = m.group(1).upper()
        path = m.group(2)
        if prefix:
            if path in ("", "/"):
                full = prefix
            elif path.startswith("/"):
                full = prefix + path
            else:
                full = prefix + "/" + path
        else:
            full = path
        sid = f"http.{method.lower()}.{full.strip('/').replace('/', '.').replace('{', '').replace('}', '') or 'root'}"
        surfaces.append({
            "surface_id": sid,
            "family": "http",
            "entrypoint": f"{method} {full}",
            "source_path": r,
            "source_line": i,
            "source_commit": COMMIT,
            "current_policy": "UNKNOWN_UNTIL_AUDITED",
            "requires_approval": "POLICY_DECISION_PENDING",
            "test_ids": [],
            "status": "inventoried_from_source_unverified",
        })

# Slash builtins
slash_path = ROOT / "backend/tools/slash_commands.py"
slash_text = slash_path.read_text(encoding="utf-8")
m = re.search(r"BUILTIN_SLASH\s*=\s*\[(.*?)\]\s*\n\n", slash_text, re.S)
builtin_names = re.findall(r'"name":\s*"([^"]+)"', m.group(1) if m else "")
for name in builtin_names:
    surfaces.append({
        "surface_id": f"slash.{name}",
        "family": "slash",
        "entrypoint": f"/{name}",
        "source_path": "backend/tools/slash_commands.py",
        "source_commit": COMMIT,
        "current_policy": "UNKNOWN_UNTIL_AUDITED",
        "requires_approval": "POLICY_DECISION_PENDING",
        "test_ids": [],
        "status": "inventoried_from_source_unverified",
    })

# Tauri IPC
tauri_cmds = [
    ("pick_workspace_folder", "src-tauri/src/lib.rs"),
    ("backend_health_hint", "src-tauri/src/lib.rs"),
    ("api_token", "src-tauri/src/lib.rs"),
    ("set_theme_icon", "src-tauri/src/theme_icon.rs"),
]
for name, sp in tauri_cmds:
    surfaces.append({
        "surface_id": f"tauri.{name}",
        "family": "tauri_ipc",
        "entrypoint": f"invoke:{name}",
        "source_path": sp,
        "source_commit": COMMIT,
        "current_policy": "UNKNOWN_UNTIL_AUDITED",
        "requires_approval": "POLICY_DECISION_PENDING",
        "test_ids": [],
        "status": "inventoried_from_source_unverified",
    })

# Skill tool runtimes
skills_dir = ROOT / ".agents/skills"
for d in sorted(skills_dir.iterdir() if skills_dir.exists() else []):
    skill = d / "SKILL.md"
    if not skill.exists():
        continue
    text = skill.read_text(encoding="utf-8", errors="replace")
    tm = re.search(r"^tools:\s*(.+)$", text, re.M)
    tools = (tm.group(1).strip() if tm else "")
    surfaces.append({
        "surface_id": f"skill.{d.name}",
        "family": "skill",
        "entrypoint": f"skill:{d.name}",
        "tools": tools or None,
        "source_path": rel(skill),
        "source_commit": COMMIT,
        "current_policy": "UNKNOWN_UNTIL_AUDITED",
        "requires_approval": "POLICY_DECISION_PENDING",
        "test_ids": [],
        "status": "inventoried_from_source_unverified",
    })

# SWE tools
swe = (ROOT / "backend/agents/swe_tools.py").read_text(encoding="utf-8")
swe_names = []
for block in re.finditer(r'\{\s*"name"\s*:\s*"([a-zA-Z0-9_]+)"', swe):
    swe_names.append(block.group(1))
# unique preserve order
seen = set()
swe_unique = []
for n in swe_names:
    if n not in seen:
        seen.add(n)
        swe_unique.append(n)
for name in swe_unique:
    surfaces.append({
        "surface_id": f"swe_tool.{name}",
        "family": "swe_tool",
        "entrypoint": f"swe:{name}",
        "source_path": "backend/agents/swe_tools.py",
        "source_commit": COMMIT,
        "current_policy": "UNKNOWN_UNTIL_AUDITED",
        "requires_approval": "POLICY_DECISION_PENDING",
        "test_ids": [],
        "status": "inventoried_from_source_unverified",
    })

# Chat/tool HTTP helpers already in routes; add named chat-side tools from runner references
chat_tools = [
    ("python_sandbox", "backend/tools/python_sandbox.py", "chat_tool"),
    ("web_search", "backend/tools/web_search.py", "chat_tool"),
    ("web_research", "backend/tools/web_research.py", "chat_tool"),
    ("weather", "backend/tools/weather.py", "chat_tool"),
    ("github_issues", "backend/tools/github_issues.py", "chat_tool"),
    ("shell_runner", "backend/tools/shell_runner.py", "host_tool"),
    ("code_exec", "backend/tools/code_exec.py", "sandbox_tool"),
    ("workspace_run", "backend/tools/workspace_run.py", "host_tool"),
    ("office_check", "backend/tools/office_check.py", "checker"),
    ("finance_data", "backend/tools/finance_data.py", "data_tool"),
    ("google_workspace", "backend/tools/google_workspace.py", "integration_tool"),
]
for name, sp, fam in chat_tools:
    surfaces.append({
        "surface_id": f"{fam}.{name}",
        "family": fam,
        "entrypoint": name,
        "source_path": sp,
        "source_commit": COMMIT,
        "current_policy": "UNKNOWN_UNTIL_AUDITED",
        "requires_approval": "POLICY_DECISION_PENDING",
        "test_ids": [],
        "status": "inventoried_from_source_unverified",
    })

# Dedup by entrypoint+family
dedup = {}
for s in surfaces:
    key = (s.get("family"), s.get("entrypoint"))
    dedup[key] = s
surfaces = list(dedup.values())
surfaces.sort(key=lambda s: (s["family"], s["entrypoint"]))

# Write YAML manually (no PyYAML required for write)
def yaml_escape(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    if s == "" or any(c in s for c in ":#{}[]&*!|>'\"%@`") or s.lower() in ("true","false","null"):
        return json.dumps(s)
    return s

def dump_surfaces(rows: list[dict]) -> str:
    lines = [
        "schema_version: 1",
        "purpose: PR-00 callable surface registry generated from pinned source tree",
        f"source_commit: {COMMIT}",
        f"generated_at: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "completeness_note: >",
        "  Inventoried from FastAPI route decorators, BUILTIN_SLASH, Tauri invoke handlers,",
        "  .agents/skills/*/SKILL.md, SWE TOOL_CATALOG names, and known tool modules.",
        "  Dynamic plugin MCP tools and workspace file-based slash commands are NOT fully",
        "  expanded here; treat those as open until runtime introspection lands in PR-01.",
        "  Policy/approval/test owners remain UNKNOWN_UNTIL_AUDITED.",
        "must_expand_via_runtime_introspection: true",
        f"counts:",
        f"  total: {len(rows)}",
    ]
    by_fam = {}
    for s in rows:
        by_fam[s["family"]] = by_fam.get(s["family"], 0) + 1
    for fam in sorted(by_fam):
        lines.append(f"  {fam}: {by_fam[fam]}")
    lines.append("surfaces:")
    for s in rows:
        lines.append(f"- surface_id: {yaml_escape(s['surface_id'])}")
        for k in ("family", "entrypoint", "tools", "source_path", "source_line", "source_commit",
                  "current_policy", "requires_approval", "status"):
            if k in s and s[k] is not None:
                lines.append(f"  {k}: {yaml_escape(s[k])}")
        lines.append("  test_ids: []")
    return "\n".join(lines) + "\n"

(OUT / "callable-surface-registry.yaml").write_text(dump_surfaces(surfaces), encoding="utf-8")

# Triggers grounded in code
triggers = [
    {
        "id": "chat_interactive",
        "kind": "interactive",
        "unattended": False,
        "source": "POST /chat/send-message(+stream|/with-files); POST /chat/slash",
        "source_path": "backend/main.py",
        "notes": "Primary user turn admission",
    },
    {
        "id": "voice_session",
        "kind": "interactive",
        "unattended": False,
        "source": "POST /voice/session|/voice/turn|/voice/recall|/voice/remember",
        "source_path": "backend/tools/voice_session.py",
        "notes": "Speech-to-speech; no shell/desktop/file writes during voice",
    },
    {
        "id": "tauri_shell",
        "kind": "interactive",
        "unattended": False,
        "source": "Tauri invoke handlers + sidecar spawn",
        "source_path": "src-tauri/src/lib.rs",
        "notes": "Desktop window IPC; api_token and folder picker",
    },
    {
        "id": "orchestrator_schedule",
        "kind": "scheduled",
        "unattended": True,
        "source": "agents.orchestrator_schedule.run_due; memory/orchestrator_schedules.json",
        "source_path": "backend/agents/orchestrator_schedule.py",
        "notes": "Clock phrases /schedule; quiet hours hold",
    },
    {
        "id": "custom_agent_routine",
        "kind": "scheduled",
        "unattended": True,
        "source": "custom_agents.scheduler.tick / scheduler_loop",
        "source_path": "backend/custom_agents/scheduler.py",
        "notes": "Standing routines; drops desktop/browser/mcp/send/delete when scheduled",
    },
    {
        "id": "session_loop",
        "kind": "scheduled",
        "unattended": True,
        "source": "tools.session_loops.run_due_loops_sync; memory/session_loops.json",
        "source_path": "backend/tools/session_loops.py",
        "notes": "/loop while backend is up",
    },
    {
        "id": "parked_prompt",
        "kind": "scheduled",
        "unattended": True,
        "source": "session_loops parked prompts via lifespan tick",
        "source_path": "backend/tools/session_loops.py",
        "notes": "Due parked prompts fire with loops",
    },
    {
        "id": "webhook_wake",
        "kind": "external_event",
        "unattended": True,
        "source": "POST /automation/webhooks/{token}; /wake slash",
        "source_path": "backend/main.py",
        "notes": "Chat wake via webhook token",
    },
    {
        "id": "ci_watch",
        "kind": "external_event",
        "unattended": True,
        "source": "/ci watch; tools product wave2 CI watcher",
        "source_path": "backend/tools/product_wave2.py",
        "notes": "GitHub Actions failure wake",
    },
    {
        "id": "issue_queue",
        "kind": "external_event",
        "unattended": True,
        "source": "/queue; automation queue endpoints",
        "source_path": "backend/tools/product_asks.py",
        "notes": "Issue queue items",
    },
    {
        "id": "phone_remote",
        "kind": "remote",
        "unattended": True,
        "source": "GET/POST /remote(+ /send)",
        "source_path": "backend/main.py",
        "notes": "Remote send surface",
    },
    {
        "id": "a2a_peer",
        "kind": "delegation",
        "unattended": True,
        "source": "POST /a2a(+ /tasks)",
        "source_path": "backend/main.py",
        "notes": "Agent-to-agent task handoff",
    },
    {
        "id": "custom_agent_peer_ask",
        "kind": "delegation",
        "unattended": False,
        "source": "ask <name> to … via custom_agents/dialogue.py",
        "source_path": "backend/custom_agents/dialogue.py",
        "notes": "Peer custom agent run + report",
    },
    {
        "id": "memory_dreaming",
        "kind": "system",
        "unattended": True,
        "source": "GET/POST /memory/dream*; /dream slash",
        "source_path": "backend/main.py",
        "notes": "Nightly memory pass when enabled",
    },
    {
        "id": "harness_improve",
        "kind": "system",
        "unattended": False,
        "source": "/improve → harness/improve.py → promote.py",
        "source_path": "backend/harness/improve.py",
        "notes": "Only writer for harness promotion",
    },
    {
        "id": "observability_eval",
        "kind": "system",
        "unattended": False,
        "source": "POST /observability/evals/run|/optimization/run",
        "source_path": "backend/main.py",
        "notes": "Eval/optimize jobs; not production chat admission",
    },
    {
        "id": "manual_approval_resume",
        "kind": "manual",
        "unattended": False,
        "source": "POST /agent/approve; HITL pending_approvals",
        "source_path": "backend/agents/hitl.py",
        "notes": "Human confirm/deny resumes blocked steps",
    },
]

tlines = [
    "schema_version: 1",
    "purpose: PR-00 trigger registry grounded in pinned source (policies still provisional)",
    f"source_commit: {COMMIT}",
    f"generated_at: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
    "completeness_note: >",
    "  Families below were located in the live tree. Starter YAML rows for social_publish,",
    "  ai_comment, metrics_maintenance, and harness_optimizer remain candidates until a",
    "  dedicated module owner is attested. Every trigger still needs idempotency, misfire,",
    "  quiet-hours, retry, and approval policy audit (Gate G0).",
    "must_audit_policies: true",
    f"counts:",
    f"  total: {len(triggers)}",
    "triggers:",
]
for t in triggers:
    tlines.append(f"- id: {t['id']}")
    tlines.append(f"  kind: {t['kind']}")
    tlines.append(f"  unattended: {'true' if t['unattended'] else 'false'}")
    tlines.append(f"  trust_ceiling: READ_ONLY_DEFAULT_UNLESS_EXPLICIT_GRANT")
    tlines.append(f"  source: {json.dumps(t['source'])}")
    tlines.append(f"  source_path: {t['source_path']}")
    tlines.append(f"  source_commit: {COMMIT}")
    tlines.append(f"  notes: {json.dumps(t['notes'])}")
    for field in ("idempotency_key", "recurrence", "timezone", "misfire_policy",
                  "quiet_hours", "retry_policy", "approval_policy", "cancellation"):
        tlines.append(f"  {field}: DEFINE")
    tlines.append("  policy_tests: []")
    tlines.append("  status: inventoried_from_source_unverified")

(OUT / "trigger-registry.yaml").write_text("\n".join(tlines) + "\n", encoding="utf-8")

# counts summary json
summary = {
    "source_commit": COMMIT,
    "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "surface_count": len(surfaces),
    "surfaces_by_family": {},
    "trigger_count": len(triggers),
    "http_routes": sum(1 for s in surfaces if s["family"] == "http"),
    "slash_builtins": len(builtin_names),
    "swe_tools": len(swe_unique),
    "skills": sum(1 for s in surfaces if s["family"] == "skill"),
    "tauri_commands": len(tauri_cmds),
}
for s in surfaces:
    summary["surfaces_by_family"][s["family"]] = summary["surfaces_by_family"].get(s["family"], 0) + 1
(OUT / "pr00-inventory-summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
print(json.dumps(summary, indent=2))

# G0: re-apply owner/policy/test attestation so a raw regenerate does not
# re-open UNKNOWN_UNTIL_AUDITED blankets. Fail closed if launch-critical gaps return.
try:
    import sys

    sys.path.insert(0, str(ROOT / "backend"))
    from surfaces.registry import dump_enriched_yaml, validate_registry

    dump_enriched_yaml(OUT / "callable-surface-registry.yaml")
    check = validate_registry(OUT / "callable-surface-registry.yaml")
    print(json.dumps({"g0_enrich": {"ok": check["ok"], "errors": check["errors"][:10]}}, indent=2))
    if not check["ok"]:
        raise SystemExit(2)
except ImportError as exc:
    print(json.dumps({"g0_enrich": {"skipped": str(exc)}}))
