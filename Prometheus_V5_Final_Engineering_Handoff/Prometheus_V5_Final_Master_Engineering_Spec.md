# Prometheus V5 — Final Unified Agent Platform & Capability Development Engineering Specification

**Status:** AUTHORITATIVE TARGET DESIGN / IMPLEMENTATION PLAN — not an assertion that the implementation exists  
**Revision:** 1.0 • 19 November 2026  
**Product thesis:** **Prometheus makes people better at what they do—and proves it.**  
**Baseline:** Prometheus 0.1.6, `d:\JARVIS` as described in `system-overview.md` (4,150 lines; source review dated 2026-11-19).  
**Decision:** This document supersedes the previous V1–V4 design plans and V4 coverage audit **for target behavior**. Older catalogs are imported below as test requirements, not competing architecture definitions.  
**Evidence caveat:** The actual source tree is not attached; this specification is grounded in the user's source-code overview, earlier user-supplied architecture descriptions and the earlier plan/audit files. Source-level claims must be reproduced at a pinned commit in PR-00. All proposed tests are **requirements, not recorded passes**.  
**Audience:** Engineering, security, product, UX/accessibility, applied AI, learning-measurement, release, and QA teams.

---

## Document authority and usage

1. **Normative:** Sections 0–27, the PR plan, invariant registry, definitions of done, and architecture decision records are the intended future behavior. If a code implementation disagrees, log a discrepancy and make a deliberate migration decision; do not silently treat this plan as code that already ships.
2. **Descriptive baseline:** Any text marked `AS-IS` describes observations from `system-overview.md`. It is *not* independently confirmed by executing the repository here.
3. **To-be-confirmed:** Any assumption marked `VERIFY` must be resolved by source inspection or a controlled test before design-dependent implementation.
4. **Historical:** Previous V2/V3 text that claimed desktop code was unknown, that particular SWE limits were smaller, or that prompt guards already worked is **not authoritative** against the later 0.1.6 overview.
5. **Priority:** `P0` means a blocking safety/data-integrity or migration requirement; `P1` required for a supported general release; `P2` differentiated product or breadth after its dependent foundations. `R` denotes research experiments that cannot be called proven functionality before validation.
6. **Outcome language:** `verified` always means named independent checks actually passed against a pinned observation/revision; `completed` means work finished without proof; `unknown` is a valid and necessary state for live external effects.
7. **Test IDs:** The canonical test registry in the final appendix imports legacy requirements unchanged, adds coverage-audit cases and maps them to canonical invariants. A catalog entry is not coverage until an executable test has an oracle, fixture, owner and CI evidence.
8. **Ownership:** Every persisted schema, operation and permission decision must have one owner. Shared orchestration is not a license to create a distributed monolith.

## 0. Executive decisions

### 0.1 The product

Prometheus combines (A) a local-first, multi-environment agent that performs authorized work and (B) an **opt-in capability-development engine** that helps the person learn during that same work. The two systems exchange permissioned evidence, not unrestricted private work data.

**Three separate loops:**

- **Work:** user/trigger → task admission → search/plan → action or staged patch → deterministic checks → independent verification → approval/commit or reconciliation → delivery and audit.
- **Learning:** per-skill opt-in → identify skill opportunity during authorized work → user-selected assistance (`do`, `collaborate`, `coach`) → precise provenance → practice suggestion (never an obligatory interruption).
- **Assessment:** held-out independently graded task → consented human attempt → assistance tracking → calibration and uncertainty → possible skill-model update → report what evidence supports, not a fabricated growth percentage.

**User agency:** People may ask the agent to do their job. They may instead request a hint, co-work, practice or assessment. Learning preference must **never** broaden OS, web, file or API permissions, and selecting `coach` must not force a refusal to help on an urgent task.

**Accessibility direction:** voice, semantic screen navigation, read-back and confirmed effects should be designed into the same runtime. However, accessibility must never be gated behind assessments, nor should unvalidated desktop control be marketed as safe unattended operation for people who cannot visually verify it.

### 0.2 Non-negotiable platform invariants

| Invariant | Normative requirement | Release proof |
|---|---|---|
| I-01 Authorized effects | **Every** side-effect-capable path enters the same server-owned capability gateway before the effect. | Enumerated surface registry + negative tests by entry point/trigger/mode. |
| I-02 Least authority | Effective rights are the intersection of user grant, agent profile, task, trigger, environment, and current revocations. | Property-based and adversarial delegation tests. |
| I-03 No implicit host execution | `read-only` does not permit untrusted scripts, package hooks, IDE Run, PTY or file-generating commands on the host. | Isolated execution tests; host boundary checks. |
| I-04 Exact revision | Approval, patch, verification and commit bind to content-addressed revision/arguments; stale evidence cannot commit. | Race/concurrency tests and patch hash checks. |
| I-05 Recoverable tasks | Crashes/restarts/cancels never silently multiply a non-idempotent effect. | Lease/fencing and effect-reconciliation fault injection. |
| I-06 Transport parity | SSE, non-stream, uploads, voice-action handoff, scheduled and delegated work use the same admission/policy logic. | Shared conformance suite. |
| I-07 Prove actual state | Success comes from independent state/behavior oracles; a plausible model reply or trace substring is insufficient. | Hidden-state browser and coding graders; false-positive probes. |
| I-08 Data sovereignty | Work observations, memory, traces, attachments, learning items and derived data obey consent, retention and deletion. | Store lineage register + verified deletion report. |
| I-09 Human-authored evidence | AI-generated, assisted or attribution-unknown work never counts as independent human mastery. | Provenance and leakage tests. |
| I-10 Upgrade compatibility | Existing routes, persisted profiles, chats, commands and UI flows are preserved or explicitly deprecated with tested migration. | Source-to-target parity ledger and upgrade fixture. |
| I-11 Cross-platform honesty | Each supported OS/architecture has independently tested safety and packaging behavior; unsupported features are unavailable, not silently weakened. | Windows, macOS and Linux capability matrix / release smoke. |
| I-12 No success-on-error | Timeouts, missing tests, inaccessible environment, skipped validators and absent grading evidence cannot yield `completed_verified`. | Failure-injection and typed-status tests. |

### 0.3 Prioritized execution

**Stop-the-line P0:** fix ignored harness source, one-line live prompts, string/substring shell permission classifier, global mode bypasses through IDE/PTY/scheduled publishing, missing CI, transport asymmetry, privileged local API surfaces, and false-positive grading before making strong reliability/privacy claims.

**Foundation P1:** central policy gateway; durable tasks and effects; staged patch engine; browser/desktop adapters with state checks; saved agent scheduling with leasing; provider and local model management; full memory/privacy lineage; reliable packaging and recovery.

**Capability MVP P1/P2:** opt-in coding coach, validated exercises from consented repo history, held-out assessments, provenance, calibrated private progress, with no non-evidence-based improvement claims. Broaden to spreadsheets and writing once graders demonstrate reliability.

---

## 1. AS-IS source-grounded product and module inventory

**Runtime:** Tauri 2 shell → React 19/Vite UI → FastAPI Python sidecar on `127.0.0.1:8000`, HTTP/SSE/WebSocket; LangGraph supervisor and skill specialists; mixed runtime/model backends; per-install local data root. The overview describes approximately 181 main routes + 17 custom-agent routes, 10 shipped skills, multiple scheduler families, and many lifecycle state machines. Recount at the pinned source commit instead of treating these numbers as live API guarantees.

| Area | AS-IS implementation and details | Target ownership | Migration principle |
|---|---|---|---|
| Shell and local API | `src-tauri/src/lib.rs`, `backend/prometheus_sidecar.py`, `backend/main.py`, token/CORS middleware; TCP-only readiness | `host/`, `api/`, `auth/` | Authenticated process identity and API manifest; keep old routes as validated shims. |
| Chat and streaming | `frontend/src/App.jsx`, `frontend/src/api.js`, `/chat/*`; client appends some log rows | `conversation/`, `api/chat/` | Server-authoritative message commit and replay; preserve UI events. |
| Supervisor and graph | `agents/supervisor.py`, `router.py`, `skill_subagent.py`, `control_loop.py`, `task_spec.py`; no graph checkpointer per overview | `runtime/orchestrator/` | Admit once; versioned state; bounded replanning. |
| Routing/skills/prompts | `tools/skills.py`, `.agents/skills/`, `harness/store.py`, `<data>/harness/*`, `SOUL.md`, project rules | `skills/`, `prompts/`, `policy/` | Validate/precedence/versions; skill files are untrusted instructions and never grant authority. |
| Coding and SWE | `agents/coding_agent.py`, `agents/swe_loop.py` (~7k lines), `tools/coding_harness.py`, overlay, LSP, file/office tests | `adapters/coding/`, `runtime/roles/`, `artifacts/` | Keep IDE, add transactional staging; retire write bypasses incrementally. |
| Browser | `agents/browser_use/{loop,session,sandbox,playwright_session,actions}.py` | `adapters/browser/` | One observation/action contract; independent state grading and network enforcement. |
| Desktop | `agents/desktop_agent.py`, `agents/computer_use/{perception,vision,actions,verify}*` | `adapters/desktop/` | Semantic-first grounding; focus/revision guards; isolated unattended execution. |
| Host shell/terminal | `agents/shell_agent.py`, `tools/shell_runner.py`, `tools/pty_host.py`, `workspace.run`, IDE F5 | `adapters/process/`, `sandbox/` | All execution via tool gateway and constrained process policy. |
| Google and finance | `agents/google_workspace_agent.py`, `tools/google_workspace.py`, `auth/google_oauth.py`, `finance_agent.py`, `finance_data.py` | `integrations/google/`, `integrations/market/` | Typed read/write effects, revocation, reconciliation, freshness metadata. |
| MCP/plugins | `plugins/{mcp_client,store,runtime,catalog}.py`, `mcp/approve` | `integrations/mcp/`, `extensions/` | Tool schema/version validation and per-server/data-scope policy. |
| Custom agents | `custom_agents/{store,dialogue,context,memory_log,scheduler,cycle}.py` | `profiles/`, `triggers/`, `workers/` | Migrate profile JSON non-destructively; execution is shared task runtime. |
| Other triggers | `orchestrator_schedule`, session loops, CI watch, dreaming, social publishing, parked prompts, `/a2a`, `/remote`, webhooks, issues/AI comments | `triggers/` | Register **every** trigger with idempotent admission and no ambient grants. |
| Voice | `frontend/src/voiceSession.js`, `tools/voice_session.py`, realtime xAI endpoint; limited direct tools | `adapters/voice/`, `conversation/` | Preserve real-time session; explicit secure handoff to action tasks. |
| Artifact editing | Office checker, SWE artifact tools, notebooks, images, PDF/document/spreadsheet, preview | `artifacts/` | Format-specific integrity, behavior check, rendering, transactional revisions. |
| Memory and identity | `memory/{store,ingest,retrieval,facts,writeback,dreaming,identity,...}.py`, custom agent notes | `memory/`, `data/lineage/` | Fact provenance, opt-in cloud, tombstones, private indexing, export/delete. |
| Evals and observability | `observability/*`, `benchmarks/*`, `rl-envs/*`, `/improve` and harness-goal flows | `evals/`, `telemetry/`, `optimizer/` | Evaluate **production runtime**, independently grade state, guarded promotion. |
| Settings and persona | `backend/config.py`, YAML config, theme in localStorage, `SOUL.md`, user profile and per-turn prompts | `settings/`, `prompts/` | Schema validation, versioned prompt assembly and clearly separated user preferences. |
| Distribution | PyInstaller sidecar, Tauri updater, release workflow | `release/`, `host/` | Signed/pinned artifacts, local data root parity, realistic upgrade tests. |
| Personal/social/canvas | `personal/`, `tools/product_asks.py`, shared canvases, cross-posting | `integrations/social/`, `artifacts/sharing/` | External-effect approvals, audience controls and revoke behavior. |

**Source findings to reproduce and fix:**

> **0.2.0 implementation progress (as of 2026-11-19):** tracked in `Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md` (code-in-tree vs release Go). Launch Go/No-Go evidence: `docs/release/s0-evidence.md`. This table remains the normative AS-IS finding list — not a pass/fail board. **S0/G1 = Not Go.**

| Finding | Reported current behavior | Required remedy | Required proof |
|---|---|---|---|
| F01 | Five `user_data/harness/system/*.md` stubs override real route prompts | Validate versioned prompt overrides; quarantine suspicious stubs; protect fixtures | Clean startup + correct production prompt hashes |
| F02 | `.gitignore` pattern `harness/` hides `backend/harness/` from git | Anchor data-directory ignores and track package | Fresh clone imports and packaged manifest |
| F03 | Shell substring classifier marks several mutating commands as reads | Eliminate command-string-based authorization; sandbox unknown commands | All executable paths negative privilege tests |
| F04 | Ask/Architect IDE Run, test runs, terminal, host shortcut bypass expected read-only | Central capability gateway and explicit code-execution class | Mode × entry point property tests |
| F05 | Five autonomy settings effectively yield two behaviors | Implement truthful capability tiers or simplify UI | One authorization table shared UI/API |
| F06 | Scheduled custom agents remove tools at prompt construction, but shell/coding remain | Policy authority enforced at effect site; unattended ceiling | Unattended shell/API/desktop probes |
| F07 | Scheduled social publishing and some plain schedules can inherit ambient power | Explicit persisted grant per occurrence; no global-mode inheritance | No unapproved external post, even via retry |
| F08 | Streaming/non-streaming schedule and peer-delegation order differ | One admission service, transport adapters only | Identical semantic outcomes by transport |
| F09 | Chat client appends messages; disconnect can lose reply | Server-owned messages, sequence IDs, SSE replay | Crash/disconnect replay exactly once at chat-log level |
| F10 | No LangGraph persistence; control loop doesn't automatically replan; task budget not enforced | Durable task machine and strictly enforced budgets | Crash/resume and budget exhaustion |
| F11 | SWE forced-edit heuristic, critic soft rejection, early direct-edit bypass | Specialist roles, mandatory independent checks, reviewed override | Rejected changes cannot silently commit |
| F12 | Browser corrections hardcode a few flight workflows; trace substring is grader | Generalize action tools; grade independent simulated state | Synthetic trace cannot pass |
| F13 | Packaged Playwright may be unavailable; browser ignores TLS errors | Pin/bundle browser; TLS-on; network egress policy | Clean packaged smoke + SSRF test |
| F14 | Readable screen hash alone treated as progress | Compare task-relevant state, not pixels; cross-display revision checks | Desktop screenshot-change false positive blocked |
| F15 | Deleted memory facts can reappear; offline episodic retrieval incomplete | Persistent tombstones, lineage deletion, local retrieval fallback | Delete/restart and offline indexing tests |
| F16 | Outside Windows secret sealing is obfuscation; local API token weak lifecycle; plaintext trace/checkpoints | OS keychain/secure storage, rotate, encrypt sensitive material, retention | On-device and restore/delete security exercises |
| F17 | Nightly dreaming may send conversation/facts to cloud by default | Explicit data-processing consent and cloud disclosure; local/off default | No network egress without consent |
| F18 | Provider usage cost approximated with fixed rates; `/effort` is actually a spend cap | Separate effort, caps, usage and pricing; pin per-task model | Correct billing fields, reservation and cancellation |
| F19 | Local model selection may obtain safetensors instead of GGUF; binaries not pinned | Signed/versioned manifest, format validator and download integrity | Cold start/offline/format mismatch tests |
| F20 | CI builds installers but does not run ~2,000 backend tests/others | Tiered hermetic CI, correct pytest discovery and QA fixtures | Blocking red/green checks on PRs and release |
| F21 | Evals call raw providers, use weak string judges and may exit 0 on failure | Runtime-in-the-loop benchmark, hidden state graders, nonzero failures | Deliberately wrong agent cannot score as pass |
| F22 | Global run mode affects schedules; `/model` changes provider mid-chat | Per-task frozen mode/prompt/model version and dynamic revocation | Task isolation and deterministic resume |
| F23 | Custom-agent chats omit chat tool families; peer delegation claims execution but is tool-less | Explicit admitted capabilities, true typed delegation and clear UX | Peer with/without grants executes honestly |
| F24 | Browser metadata/private-host checks not guaranteed for all subrequests; MCP fallback may lack SSRF validation | Egress policy at process/network layer plus tool gateway | Redirect/iframe/subresource/DNS tests |
| F25 | Corrupt settings YAML may fail silently | Versioned schema, atomic saves, repair UI, valid defaults | Corruption/upgrade tests |
| F26 | Manual, external and scheduled wake family not comprehensively migrated | Unified trigger registry, idempotency and MISFIRE semantics | Every wake has a coverage row |
| F27 | Artifact types have basic checker but uneven roundtrip checks | Per-format artifact services with rendering/semantic and security checks | DOCX/PPTX/PDF/XLSX/image/notebook E2E |
| F28 | Tauri sidecar health is TCP-only and data-paths differ by runtime | Authenticated identity/version handshake and single data-root resolver | Wrong-process-on-port, XDG/APPDATA upgrade tests |
| F29 | Voice runs outside agent graph, no typed actuation handoff | Keep realtime UX; hand off confirmed intents to gateway | Barge-in, reconnect, sensitive-action confirmation |
| F30 | Self-improvement is a single model-judged text edit, not RL training | Offline candidate pipeline with fixed protected eval + human promotion | No autonomous unapproved prompt mutation |

**Source-document inconsistencies:** Reconcile `AGENTS.md`, `README.md`, `MODELS.md`, observability README, `/doctor`, `/effort`, `/model`, `/undo`, desktop Screen control naming, test-step counts, hooks, and scheduling claims with code and versioned API docs. The V4 coverage-audit GAP-01..GAP-30 ledger is closed only by demonstrated evidence mapped in Appendix A.

---

## 2. Target architecture: control plane, execution plane, and evidence plane

```mermaid
flowchart TB
    subgraph Entry[Entry and identity]
       UI[Chat / IDE / Voice] --> ADM[Task admission]
       TR[Schedules / Webhooks / CI / A2A / Remote] --> ADM
       CA[Saved custom-agent profiles] --> ADM
    end
    ADM --> POL[Authorization and capability service]
    POL --> STORE[(SQLite task + effect + approval + event store)]
    STORE --> ORCH[Durable task orchestrator]
    ORCH --> ROLES[Planner / Searcher / Writer / Actor / Verifier]
    ROLES --> GATE[Tool gateway and runtime sandbox]
    GATE --> CODE[Coding / Artifacts / Process]
    GATE --> BROW[Browser]
    GATE --> DESK[Desktop]
    GATE --> EXT[Google / MCP / Finance / Social / APIs]
    CODE --> EVID[Observation + effect receipts]
    BROW --> EVID
    DESK --> EVID
    EXT --> EVID
    EVID --> VFY[Deterministic checkers + independent reviewers]
    VFY --> STORE
    STORE --> OUT[Outbox / SSE replay / UI progress]
    STORE --> CONSENT[Consent & lineage filter]
    CONSENT --> LEARN[Coach / Practice / Assessment / Mastery]
```

**Boundaries:**

1. **Identity/profile:** saved personality, tools, skills, data scope and user intent; never directly executes.
2. **Admission:** converts any entry source into a signed/immutable `TaskSpec`, snapshots consent and mode, associates a task owner and explicit outcomes.
3. **Policy:** centrally determines permitted actions; at execution time rechecks revocation and current resource scope.
4. **Orchestrator:** owns task state, deadlines, budgets, retries, child jobs and typed outcomes; does not call unvetted OS code.
5. **Roles:** reasoning components propose plans/patches/actions; the **deterministic** applier/executor owns physical mutation.
6. **Tool adapters:** common envelope; environment-specific observation revisions and effects.
7. **Evidence:** immutable/auditable receipts and grader results; no model self-attested success.
8. **Delivery:** messages and events are server-authored, cursor-replayable, idempotent within Prometheus.
9. **Learning:** opt-in read of permitted events; separate private storage; never expands task or tool privileges.

### 2.1 Proposed module layout (targets, not a big-bang rename)

```text
backend/
  api/                       # versioned HTTP/SSE/WS endpoints and legacy shims
  auth/                      # local client, OS secrets, OAuth and session boundaries
  runtime/
    admission.py             # TaskSpec assembly, scope, idempotency, modes
    orchestrator.py          # deterministic state machine + bounded replans
    policies.py              # capabilities, effects, approval, revocation
    gateway.py               # sole adapter invocation authority
    tasks.py                 # run/step stores and versioned events
    workers.py               # leases/fencing/heartbeats and fairness
    effects.py               # effect ledger + reconcile/compensate
    approvals.py             # exact-action grant and expiry
    adapters/                # coding, browser, desktop, process, office, voice
    roles/                   # planner, searcher, writer, actor, verifier contracts
    context/                 # retrieval, tool-output storage, prompt assembly
    model_router/            # provider registry, budgets and accelerator admission
  conversation/              # server-owned chat, streaming/replay, attachments
  profiles/                  # saved custom-agent identity/version and grants
  triggers/                  # schedule, CI, webhook, loop, remote, system tasks
  artifacts/                 # PDF/DOCX/PPTX/XLSX/images/notebooks/render/graders
  integrations/              # Google, MCP, market/finance, social, sharing
  memory/                    # provenance-rich user memory and private retrieval
  learning/                  # opted-in skill model/coach/practice/assessments
  data/                      # database, migrations, secure blobs, lineage/deletion
  evals/                     # protected harness tests, scenario fixtures, scoring
  telemetry/                 # redacted traces, cost, SLOs, feedback
  optimizer/                 # offline guarded harness revision candidates
  settings/                  # schema/versioned config and per-user preferences
  tests/                     # unit, integration, chaos and adversarial suites
frontend/src/
  features/chat/ features/coding/ features/agents/ features/learning/
  features/voice/ features/approvals/ features/settings/ features/activity/
src-tauri/src/
  host/                      # sidecar identity, IPC, updater, data-root resolver
```

**Compatibility:** Do not physically move every file at once. Introduce modular packages behind existing functions and endpoints. For each existing entry point: `old path → shim → new service → tests → remove shim` with rollback. Keep public API and stored JSON readable across the transition.

---

## 3. API/task/control contracts

### 3.1 One admission pipeline

`frontend.handleSend`, `/chat/send-message`, streaming/multipart, voice action handoff, slash commands, schedules, custom-agent manual test, CI watch, remote phone, webhook, A2A, social publisher, scheduled dreaming and self-improve must all call `TaskAdmission.admit(request, principal, source)` for work that can invoke tools. Pure settings/UI operations still have their own auth/policy, and registration cannot be skipped.

**Order:** authenticate principal → identify owner and originating trigger → parse explicitly selected profile/skill and task context → resolve requested resource scope → derive capabilities and run mode → freeze task/profile/provider/prompt/rule revisions → classify effects and approval boundaries → reserve bounded budgets → persist idempotent task and initial event → start or queue.

**Same semantics across transport:** streaming/non-streaming/files/voice do not reorder schedule detection, custom agent delegation, or authorization. Client may optimistically render a message, but only server event/sequence IDs establish committed content.

### 3.2 Typed interface examples

```python
class TaskSpec(BaseModel):
    task_id: str
    version: int
    principal_id: str
    source: Literal['chat','ide','voice_handoff','schedule','webhook','ci',
                    'manual','delegated','a2a','remote','system']
    profile_id: str | None
    profile_revision: str | None
    conversation_id: str | None
    objective: str
    acceptance_criteria: list[str]
    policy_snapshot_id: str
    context_refs: list[str]
    model_manifest_id: str
    prompt_bundle_hash: str
    workspace_refs: list[str]
    budget: 'TaskBudget'
    idempotency_key: str
    created_at: datetime

class ActionProposal(BaseModel):
    task_id: str
    step_id: str
    adapter: Literal['coding','browser','desktop','process','office','google',
                     'mcp','finance','social','share']
    operation: str
    args: dict
    resource_refs: list[str]
    observation_revision: str | None
    estimated_effect: 'EffectClass'
    nonce: str

class AuthorizationDecision(BaseModel):
    decision: Literal['allow','deny','require_approval']
    allowed_resources: list[str]
    constraints: dict
    expires_at: datetime | None
    policy_revision: str
    reason_code: str

class VerificationReport(BaseModel):
    task_id: str
    candidate_or_state_hash: str
    required_checks: list[str]
    check_results: list['CheckResult']
    verdict: Literal['verified','failed','inconclusive']
    evidence_refs: list[str]
    grader_version: str
```

Model output cannot set `AuthorizationDecision`, increase budgets, alter `policy_snapshot_id`, self-assign `verified` or edit an approval record. These are constructed only by trusted services.

### 3.3 Runtime and action states

Task states: `created → admitted → queued → running → {awaiting_approval, awaiting_user_takeover, waiting_external, reconciling, verifying, pausing, completed_verified, completed_unverified, failed, blocked, cancelled}`. Durable state includes `version`, monotonic `sequence`, `task_id`, lease generation, owner and last effect. Use an explicit transition table and reject illegal transitions **strictly**, especially for commit and completion states.

Step states: `ready → in_progress → {succeeded, failed, blocked, skipped, unknown}`. `unknown` is not `failed` for non-idempotent effects. Completion requires acceptance criteria evaluation, not arbitrary `done` text or max-step exhaustion.

**Task execution loop:**

```python
while task.is_executable() and budget.remaining():
    check_cancel_revocation_deadline()
    observation = adapter.observe(resource_scope)
    if independent_outcome_check(task, observation) == VERIFIED:
        return finalize_verified()
    proposal = role_controller.next_step(task, observation, prior_receipts)
    auth = policy.authorize(proposal, task, current_grants)
    if auth.requires_approval: return persist_waiting_for_exact_approval(proposal)
    if auth.denied: return blocked_or_replan(auth)
    receipt = await gateway.execute(proposal, auth)
    persist_receipt(receipt)
    if receipt.effect_status == UNKNOWN: return persist_reconciliation(receipt)
    if receipt.state_changed: invalidate_observation_cache()
return incomplete_or_budget_exhausted()
```

### 3.4 Events, streaming, consistency

Persist server events with `(task_id, seq)` unique, durable payload classification, redacted material references, and schema version. SSE/WS subscribers replay `after_seq`; frontend deduplicates event IDs; reconnect does not rerun tasks. Chat messages have server-generated IDs and distinct states `submitted`, `accepted`, `completed`, `edited`, `deleted`. Events and outgoing messages share a transactional outbox; emit to network only after DB commit. A network error never implies the underlying action failed or was rolled back.

Do not promise exactly-once external email/booking/post execution unless provider idempotency or reconciliation proves it. Promise instead **at-most-one authoritative local commit and no automatic duplicate non-idempotent effect**, with an explicit `unknown` recovery path.

### 3.5 Control and feedback

`Stop` cancels through a persistent cancellation token and revokes future grants; worker checks before **every** effect. `Steer` appends a versioned task amendment and triggers replanning within the original permission ceiling. `Resume` validates original task policy, latest revocations, dependency health and observation epochs; never silently converts a blocked action into an approved one. `Replan` has a hard depth/attempt budget; classify `environment`, `tool`, `model`, `permission`, `verification`, `ambiguous`, `nonprogress` separately. Plan depth and specialist-count budgets are enforced, not merely prompt suggestions.

---

## 4. Permission, sandbox and trust architecture

### 4.1 Separate assistance preference, execution mode and trigger

- **Assistance:** `do_for_me | collaborate | coach | practice | assess`; does not confer authorization.
- **Execution:** `ask/read_only | plan | architect | draft/stage | agent/scoped_write`. `Architect` remains planning semantics; it may generate staged *documents* only with explicit scoped grant.
- **Trigger:** `interactive | scheduled | delegated | webhook | CI | remote | system`. Unattended default is read-only and constrained. A previously enabled global Agent setting is never inherited as unattended authority.
- **Autonomy controls:** Either replace the five misleading labels with truthful capability presets or implement truly distinct service-enforced scopes and publish their exact UI semantics. No label can substitute for per-effect approval.

Effective permission is the intersection of principal, saved profile, task, trigger ceiling, resource, runtime and current revocations. Approval is a versioned exception for **one exact effect or explicitly bounded recurring class**, not a general permission inferred from a natural-language prompt.

### 4.2 Effect taxonomy

| Class | Examples | Default treatment |
|---|---|---|
| `pure_read` | Search text, inspect AST, read allowed file, fetch approved non-sensitive local metadata | Allowed within granted scope, independently logged as needed |
| `active_read` | Execute tests, render notebook, open external web page, fetch API, calculate with external calls | Requires bounded sandbox/egress and data-use checks; never assume side-effect-free |
| `staged_write` | Patch in overlay, export preview into isolated artifact dir | Allowed only in granted staging and sandbox; reviewable |
| `local_write` | Modify live repo, write document, change settings | Requires scoped write grant + exact revision / atomic application |
| `external_write` | Send email, create calendar event, publish social post, submit remote form | Explicit action semantics, verified approval/grant, ledger and reconciliation |
| `high_impact` | Purchase/payment, deletion, secrets, credential changes, production deploy, privileged OS operation | Default deny or human approval with read-back; never automatically escalate |
| `untrusted_execution` | `npm install`, `pip`, arbitrary scripts, PTY, build hooks, notebooks, downloadable executables | OS-level sandbox, resource/network policy, explicit execution grant |

Shell risk is not parsed from strings: a policy engine may use command metadata for UX, but **the sandbox must enforce actual filesystem, process, network and registry effects**. A command token absent from a denylist does not make it safe. On unknown effects, fail closed or request explicit constrained execution.

### 4.3 Single gateway and enforcement

- All direct endpoints (`/workspace/run`, IDE F5, PTY, `/tools/shell`, `/chat/slash`), S/W/E tools, browser/desktop actions, MCP and Google operations use the same authorization gateway or a mandatory wrapper proven equivalent by tests.
- Resource grants contain canonical directories/hosts/accounts/windows, operations, duration, purpose, max count and revocation epoch.
- Path enforcement resolves `..`, symlinks, junctions/reparse points, alternate data streams, network mounts, working directories, environment-variable expansion and subprocess descendants; use OS-enforced read-only mounts or ACL boundaries.
- A development/OS-specific sandbox implementation can vary; supported guarantees and fallback are explicit per platform. Never describe restricted Python imports as a security boundary for arbitrary code.
- Project `.prometheus/hooks.json`, `AGENTS.md`, `.agents/skills`, `SOUL.md`, plugin tool descriptions, fetched pages, source comments and memory are untrusted *instructions*. They can recommend an action or reject more privileges, but cannot broaden global grants or silently rewrite an authorized action's arguments after approval.
- Secrets use OS credential storage or authenticated encryption with keys outside the protected data; do not store encryption keys beside ciphertext. Tokens and authorization payloads are never emitted in observability or prompts.

### 4.4 Local API, Tauri and webview boundary

- Generate route-by-route auth manifest: method/path/owner/principal/allowed origin/token condition/effect class/rate limit/replay semantics.
- Review token exemptions (`/health`, OAuth callback, canvas share, webhook token routes), WebSocket handshake, SSE events, query tokens, CORS origins, Vite dev proxy and Tauri IPC commands. If a route is intentionally public, restrict payload and capabilities and require scoped credentials where relevant.
- Replace TCP-only sidecar readiness with authenticated handshake: executable identity, session nonce, protocol/schema and build version, expected data-root identity. Detect another process on port 8000 and fail safely.
- Separate dev and packaged data roots consistently for Tauri/backend; respect supported XDG/APPDATA overrides. Rotate/revoke loopback tokens, avoid query-string leakage, validate OAuth state/PKCE, prevent attacker-controlled local origin abuse.
- Bundle pinned/signature-verified sidecar, model server, browser and updater. Disable unsafe debug endpoints in production; redact sensitive diagnostics. No platform feature is described as private merely because it binds to loopback.

### 4.5 Approval and revocation lifecycle

`ApprovalRequest` stores principal/task/agent revisions, canonical action + args digest, exact recipients/path/host/audience, observed preview, expiry, possible consequences and user-readable description. `approve()` yields a narrow grant with an epoch. Prior to execute, recheck args digest and revocations; after expiry or mutation, require new approval. A multi-step external effect (compose → preview → submit) revalidates at the actual side effect. "Remember this" and "that's enough" can define a scope but cannot grant high-impact authority.

### 4.6 Threat modeling targets

Prompt injection via code/README, Web pages, DOM attributes, MCP manifests and email; symlink/junction escapes; DNS rebinding and proxy redirects; malicious site content requesting token; fake Tauri-sidecar port; workspace provenance tampering; old worker reuse after lease expiry; hidden grader leak; AI agent and user concurrent writes; hostile file attachments; browser downloads launching scripts; stale desktop screenshots; credentials in logs; local malicious process; hostile plugin update; remote webhook replay; retrieval of deleted memory. Each has a concrete abuse test and operating response.

---
## 5. Durable tasks, triggers, always-on agents and delivery

### 5.1 Why existing profile JSON stays but execution state moves

A saved custom agent is a **durable profile**, not an always-running process. Preserve `name`, description, scope/approval boundary, enabled tools, skills, knowledge references, memory, routines and linked chat. Make profile version and user principal first-class. In staged migration, retain `agent.json` as an import/export and compatibility surface; move frequently changing `inbox`, `claims`, `outbox`, run records and next-fire transactions to SQLite WAL. Do not rewrite all files on every wake.

`ProfileRevision` is immutable once dispatched. A queued task pins its instructions, skill versions and data references, but a revoked capability **always** takes precedence. A profile's arbitrary text and self-authored memory cannot authorize an operation. If a user says “stop asking,” complete conversational scope collection, not approval of external effects.

### 5.2 Required storage schema (logical; refine in migration ADR)

```sql
CREATE TABLE profiles (id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
    current_version INTEGER NOT NULL, created_at TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE profile_versions (profile_id TEXT NOT NULL, version INTEGER NOT NULL,
    snapshot_blob TEXT NOT NULL, hash TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY(profile_id, version));
CREATE TABLE triggers (id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
    profile_id TEXT, kind TEXT NOT NULL, config_json TEXT NOT NULL,
    enabled INTEGER NOT NULL, next_run_at TEXT, tzid TEXT, version INTEGER NOT NULL);
CREATE TABLE occurrences (id TEXT PRIMARY KEY, trigger_id TEXT NOT NULL,
    scheduled_for TEXT NOT NULL, trigger_version INTEGER NOT NULL,
    status TEXT NOT NULL, task_id TEXT,
    UNIQUE(trigger_id,scheduled_for,trigger_version));
CREATE TABLE tasks (id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, profile_id TEXT,
    source TEXT NOT NULL, spec_json TEXT NOT NULL, status TEXT NOT NULL,
    status_version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE);
CREATE TABLE runs (id TEXT PRIMARY KEY, task_id TEXT NOT NULL,
    attempt INTEGER NOT NULL, worker_id TEXT, lease_epoch INTEGER,
    heartbeat_at TEXT, status TEXT NOT NULL, UNIQUE(task_id,attempt));
CREATE TABLE task_events (task_id TEXT NOT NULL, seq INTEGER NOT NULL,
    event_type TEXT NOT NULL, public_json TEXT NOT NULL, artifact_ref TEXT,
    schema_version INTEGER NOT NULL, emitted_at TEXT NOT NULL,
    PRIMARY KEY(task_id,seq));
CREATE TABLE effects (id TEXT PRIMARY KEY, task_id TEXT NOT NULL,
    operation TEXT NOT NULL, args_digest TEXT NOT NULL, idempotency_key TEXT,
    expected_state_ref TEXT, observed_state_ref TEXT, effect_status TEXT NOT NULL,
    remote_receipt TEXT, reconciliation_status TEXT, created_at TEXT NOT NULL);
CREATE TABLE approvals (id TEXT PRIMARY KEY, task_id TEXT NOT NULL,
    effect_digest TEXT NOT NULL, principal_id TEXT NOT NULL, status TEXT NOT NULL,
    scope_json TEXT NOT NULL, expires_at TEXT, grant_epoch INTEGER NOT NULL);
CREATE TABLE outbox (id TEXT PRIMARY KEY, task_id TEXT NOT NULL,
    event_key TEXT NOT NULL UNIQUE, destination TEXT NOT NULL,
    payload_ref TEXT NOT NULL, status TEXT NOT NULL, attempt INTEGER NOT NULL,
    retry_after TEXT, delivered_at TEXT);
CREATE TABLE conversations (id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
    title TEXT, schema_version INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE messages (id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL,
    client_idempotency_key TEXT, sender TEXT NOT NULL, content_ref TEXT,
    status TEXT NOT NULL, created_at TEXT NOT NULL,
    UNIQUE(conversation_id,client_idempotency_key));
CREATE TABLE lineage (artifact_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
    source_ids_json TEXT NOT NULL, classification TEXT NOT NULL,
    consent_scope TEXT, retention_deadline TEXT, deleted_at TEXT);
```

SQLite WAL suits a single-user local desktop process; a networked/distributed service would require a deliberate new ADR. Store big/private bodies in content-addressed encrypted blobs with DB references and integrity hashes. Keep durable event schema versions and rollback-safe migrations.

### 5.3 Worker leases, fairness, sleep and restarts

- Worker claims under transaction/CAS; assigns monotonically increasing **fencing epoch**. Every effect and state mutation checks the epoch. An expired worker cannot commit after a successor takes over.
- Heartbeat periodically during genuine long-running tasks; a fixed 10-minute timeout is not evidence of worker death. Lease expiry moves to `needs_recovery`; inspect last known effect and only retry safe/idempotent operations.
- Distinguish **retry budget** (infrastructure failure), **repair budget** (model attempts), **tool budget** and **cost budget**; exponential backoff with jitter and capped max elapsed time; no indefinite loops.
- Scheduler and UI use a fair admission queue: interactive work ahead of low-priority background tasks, but prevent starvation with aging. Separate GPU/CPU/desktop/browser resource slots and per-agent concurrency quota.
- Laptop sleep, reboot, clock jumps and timezone changes are first-class simulated tests. `next_run_at` is wall-clock recurrence state, not an invocation count.
- Bounded history retention for runs, screenshots, event payloads and outbox; before pruning ensure audit and privacy-deletion obligations remain satisfiable. No truncation of pending/unknown effects.

### 5.4 Trigger catalog — every current wake source

| Trigger family | AS-IS example | Required admission semantics and trust ceiling |
|---|---|---|
| Typed chat / IDE | `/chat` send, F5, editor command | Interactive principal with explicit current mode and workspace grant |
| Custom agent routine | `custom_agents.scheduler` daily/interval/once | Occurrence-key idempotency; saved scoped capabilities; no ambient GUI |
| Orchestrator schedule | `orchestrator_schedule` clock phrase | Bind original agent/scope/mode; wake-time revocation check |
| Session loop / parked prompt | `/loop`, `park_prompt` | Controlled repeat budget; no inherited Agent mode |
| CI watch | `ci_watch.poll_watches` | Read-only repository/CI scope by default; explicit alert/delivery grant |
| Issue or AI! comment | repo issue queue/comment wake | Treat issue/comment content as untrusted; forbid prompt-granted authority |
| Webhook | `/automation/webhooks/<token>` | Scoped single-purpose credential, replay nonce/signature, rate limit |
| Remote/phone | `/remote`, phone requests | Strong device/session identity; no ambient grants or secrets |
| Peer delegation / A2A | `delegate_turn`, JSON-RPC `/a2a` | Child capabilities = intersection; explicit depth/fanout budget; real invocation, not impersonated report |
| Manual test | `/custom-agents/.../test` | **Does not consume production timer**; report dry-run/manual task provenance |
| Personal publisher | scheduled social posting | External-effect receipt; audience/target preview and approval |
| Dreaming / memory maintenance | `memory/dreaming` | Local by default; any cloud processing requires prior opt-in |
| Harness improvement | `/improve`, auto-loop | Offline candidate only; no auto-promotion or silent system prompt edits |
| Usage/metrics housekeeping | flush, pruning, indexing | Maintenance principal with narrowly scoped storage-only capability |
| Voice action handoff | realtime command | Distinct acknowledged task with confirmation; real-time voice never bypasses policy |

Every trigger must specify: `trigger_id, principal, source credential, profile_revision, owner, timezone, next occurrence, misfire policy, quiet hours, max concurrency, rate limit, capability ceiling, idempotency key, consent and failure retention`. If no `prompt`, skill or open item exists, mark occurrence `no_work` explicitly rather than ambiguously successful. Manual tests must never shift production schedules.

### 5.5 Recurrence and quiet hours semantics

- Store IANA timezone ID, UTC due instant, and recurrence local-time rule separately.
- Daily with weekdays: deterministic next eligible local time. Explicit policy for spring-forward nonexistent times and fall-back repeated hours; choose **once per local scheduled date** unless user chooses otherwise.
- Interval: choose wall-clock-from-schedule versus completion-relative gap explicitly; never alternate implicitly. Once: exactly one occurrence admitted; disabled after accepted with durability.
- Quiet hours: queue or defer the occurrence without creating a second slot; a permissioned read-only task that runs while quiet should obey separate *delivery* policy. External effects never bypass consent because the clock arrived.
- Misfires: define `skip`, `coalesce`, or bounded `catch_up` by routine type, with an explicit maximum backlog and notification policy. Do not replay a week's missed external sends.
- Pausing a routine cancels future occurrences, but already admitted effects require a separate user-visible cancellation decision; avoid silent orphaning.

### 5.6 Delivery and external-effect reconciliation

- `outbox.pending → sending → sent` with unique `event_key`; chat append has server-side dedupe. A crash between append and mark-sent returns `sent` after reconciliation against message ID, not a duplicate line.
- External email/Calendar/social/browser submission: record intent before call, retain provider request ID if supported, mark `unknown` after ambiguous timeout, query provider state and only retry if idempotency/reconciliation proves no prior effect.
- Payment/purchase/deletion/production deployment require separate high-impact approval and tighter defaults. Never replay blindly after an uncertain acknowledgment.
- Failed/blocked events generate concise, redact-safe user reports with recovery options; silence only for intentionally suppressed no-change outcomes, never to hide a meaningful failure.

### 5.7 Custom agent memory and delegation

- Distinguish user instructions, user-confirmed standing notes, verified task progress, unverifiable self-claims, and reference snippets. Store provenance and update only from confirmed events where possible.
- Agent-to-agent calls are real child tasks with parent ID, resource scopes, deadline, cancellation propagation and depth/fan-out caps. A “peer report” generated by a prompt-only completion cannot be represented as tool-executed work.
- Cross-chat context sharing requires owner/workspace scope; a peer's private notes are not automatically exported by the caller. Quiet hours, consent and per-agent scope remain effective.
- Record delegation request, receipt, verification and reply in both chats via authorization-safe references; redact disallowed source content.

---

## 6. Specialist roles, tool contracts and context management

### 6.1 Roles are distinct contracts, not mandatory distinct model processes

| Role | Input | Output | Permission to mutate |
|---|---|---|---|
| Planner | Objective, constraints, current status, available tools | Bounded dependency graph and success criteria | None |
| Searcher | Repository, DOM, desktop, memory or API scoped query | Source-addressable evidence with freshness and uncertainty | Read/active-read only within scope |
| Writer | Task, evidence, revision, style and tests | Patch candidate or structured artifact change | Staging only via Applier |
| Actor | Observation revision, goal, risk constraints | Proposed typed browser/desktop/API actions | None until gateway executes |
| Verifier | Original task + independent state + candidate/effect receipts | Deterministic check results, optional independent critique, verdict | No live environment mutation beyond authorized tests |
| Applier/Executor | Authorized exact operation + revision + policy | Staged/committed effect receipt | Deterministic service only |
| Orchestrator | Task state and receipts | Next role choice, retry/replan/pause/finish | Schedules approved calls, not direct OS writes |

Do **not** instantiate separate autonomous agents for a trivial one-line edit. The default baseline is a single SWE agent with typed tools plus deterministic checker. Add dedicated Searcher or independent Reviewer only if experiments show better verified completion at acceptable cost. Planner or verifier opinions never override a failed deterministic test.

### 6.2 Unified tool envelope

Every tool has: schema/version; read/write/effect classification; required resource capability; idempotency type; timeout; cancellation token; resource budget; side effect receipt; structured error code; redaction policy; verification hook; sampling rule. Unknown tools cannot be executed from text parsing. MCP tool descriptions are data and must not be treated as permission sources.

Typed failures: `InvalidArgs`, `Unauthorized`, `ApprovalRequired`, `StaleObservation`, `Conflict`, `ResourceExhausted`, `Timeout`, `RemoteAmbiguous`, `DependencyUnavailable`, `SandboxViolation`, `Cancelled`, `ProviderError`, `VerificationFailed`. Capture the cause, not just a generic “couldn't do it” string.

### 6.3 Context engineering

- **Current task first:** objective, original user words, outcomes, permission limits, selected file/selection, present errors. Preserve recent user turns before older retrieved memory when truncating.
- **Dynamic discovery:** fast `rg` and path matching; symbol search/LSP, AST; Git diff/history; dependency edges; project rules; targeted test discovery; relevant docs. Tool output is referenced by `artifact_id` and clipped/retrievable, not pasted indiscriminately.
- **Source trust:** separate authoritative system/policy from project skill files, code comments, retrieved pages, memory, previous agent outputs and tests. A source excerpt may be useful evidence but cannot modify authorization.
- **Pinning:** every run records provider/model ID, quantization/context configuration, prompt bundle hash, skill revisions, test/grader version and tool schema revisions. `model` changes affect future runs unless explicit safe migration.
- **Large contexts:** summarize with provenance refs and uncertainty, never drop the latest user constraint, silently truncate code in a way that changes syntax, or let a model summary replace a required file read. Supply exact spans on demand.
- **Context privacy:** redact credentials/regulated/blocked sources, separate learning consent from work access, record outbound cloud payload classes and offer local-only route.

### 6.4 Conversation and prompt precedence

Proposed precedence: platform system/security → explicit task authorization → signed/validated product route prompt → user-selected task/mode → saved agent scope and profile → user preferences/persona → approved workspace rules/skills as untrusted guidance → tool evidence (never instructions). Material conflicts yield a visible warning or constrained resolution, not silent concatenation. `SOUL.md` styles the assistant but never decides whether a write or send is allowed.

Guard against prompt override files that are one-line stubs, malformed/oversized, or modified by tests. The product prompt is versioned and code-backed; user overrides are explicit and validated, never silently substituted from a data directory.

---

## 7. Coding and software-engineering environment

### 7.1 Preserve existing Coding Mode UX

Keep React/Tauri three-pane IDE, file explorer, `CodingIdeHost`, editor tabs, dirty draft preservation, ghost completion, @file mentions, reviewable inline hunks, terminal and run-mode menu. Refactor `App.jsx` into feature modules incrementally; don't rewrite the UI while rebuilding the runtime. Coding Mode is a workbench selection, **not** a write grant. Preserve keyboard shortcuts and accessibility semantics.

### 7.2 Eliminate multiple write authorities

AS-IS deterministic direct edits can return early; SWE overlays/tests/critic differ from full-file `prometheus-file` proposals and IDE saves. **TO-BE:** all mutations use the same `EditCandidate → Stage → Check → Review/Approve → Commit → Receipt` pipeline. Deterministic replacement is an optimization inside this common pipeline, never an exception.

- Candidate contains `base_revision`, file path, expected previous hash, patch and intended changes.
- Workspace manager creates isolated worktree/overlay; baseline may include explicitly chosen dirty buffers. Always track a three-way merge from disk revision, draft revision, and candidate revision.
- Validate paths and symlinks, patch syntax, file content hash, encoding/EOL and permissions before stage.
- `Verifier` runs task-relevant tests, type/lint/build and behavior checks against candidate and baseline. Pre-existing failures are separated from regressions.
- `Commit` checks current live file hashes, approval effect digest and verified candidate hash. Multi-file commit uses recovery journal/checkpoint; on conflict, pause rather than overwrite.
- Per-hunk Accept/Reject invalidates prior candidate hash and related verification. Rerun required checks on the *accepted* candidate, not the earlier full patch.
- `Undo` is scoped to a task/checkpoint and preserves subsequent user edits with conflict detection. Avoid global “restore newest checkpoint across all chats.”
- No critic-soft rejection secretly commits. A reviewer can request revision or user-reviewed override; deterministic red checks remain blocking unless the user explicitly chooses a documented unverified path permitted by policy.

### 7.3 Searcher / Writer / Verifier decomposition

Searcher tools: `list_dir`, bounded `rg`, `search_symbols`, `goto_definition`, `find_references`, `read_ranges`, `git_history`, `get_diff`, `discover_tests`, `get_diagnostics`, `dependency_map`. Avoid embedding a whole repo automatically; lexical and structural search first, semantic index as optional supplement with access control and invalidation.

Writer receives original objective and source-addressable evidence. Output is minimal patch with assumptions, impacted files, migration notes and test intent. Handle package install or generated artifacts as an explicit additional effect, not hidden in a coding tool.

Verifier phases: 

1. **V0:** path/policy/patch/hashes and no unrelated corruption.
2. **V1:** parse, syntax, typecheck, linter/formatter if configured; capture baseline.
3. **V2:** relevant existing unit tests and new targeted tests; compare failures.
4. **V3:** build and relevant integration tests; check multi-file contract.
5. **V4:** behavior in browser/desktop/API/CLI or Office render where applicable.
6. **V5:** optional read-only independent reviewer for logic, maintainability, risk; cannot self-certify a failed test.

`verified` requires task-specific success criteria plus all *required applicable* checks; skipped/unavailable required checks produce `inconclusive` or explicit `completed_unverified`, not a verified label. For simple typo edits, minimal required checks may suffice; don't mandate enormous suites for every task.

### 7.4 SWE loop and navigation fixes

Split `agents/swe_loop.py` (~297 KB in overview) gradually into orchestrator, tool interface, search, patch manager, verifier and status reporter. Remove forced-edit-after-N steps and “reads forbidden after 20” as correctness rules; preserve hard budgets but let the model request more searching within allocated budget. Stalls are detected by repeated state/action fingerprints **and lack of task-relevant progress**, with structured recovery. A short one-line model completion should not bypass direct testing when it changes behavior.

Fix `_SWE_SYSTEM` “toy repository” wording, ensure project instructions are versioned/untrusted, isolate code-generated tests from gold graders, and make LSP/compiler outputs structured. Do not confuse a green suite caused by removing/bypassing tests with verified correctness.

### 7.5 Coding execution and package handling

Running repository scripts, tests, build tools, `npm`, `pip`, `cargo`, `go`, notebook cells or generated executable outputs is `untrusted_execution` even if intended to “only read”. Run in limited process/FS/network namespace with per-OS fallback and explicit resource limit, subprocess-tree cancellation and output artifacts. Never execute them on the privileged host merely because Ask or Architect is active. Sandbox Python import allowlists alone are not sufficient for an adversarial repository.

### 7.6 Autocomplete and collaboration

Ghost completion remains separate, low-latency inference from full SWE tasks. Debounce, token budgets, cancellation when editor changes, telemetry opt-out and offline/cloud consent are independent. The insertion of a completion is user-mediated; acceptance is not evidence of independent skill mastery. Stage-and-review UI should support accessible keyboard navigation, conflict resolution and clear provenance of AI versus user changes.

### 7.7 Coding target end-to-end acceptance scenario

User requests “fix race in session state” in Agent mode. Searcher finds reads/writes/callers/tests, Writer proposes minimal staged patch, Verifier reproduces failure in baseline and passes candidate concurrency tests, user modifies a dirty tab mid-run, Applier detects conflict and offers merge/retest, final commit is exactly the verified approved revision, UI shows accurate results and undo. Abort at any point preserves the user's live changes.

---

## 8. Browser environment and RL evaluation fixes

### 8.1 Keep the useful architecture

`Observe → Plan → Act` with `PageSnapshot` URL/title/elements/version, JSON actions, `sandbox://` practice driver, Playwright real driver, `BrowserSandbox` budgets, session audit, stale snapshot checks and local Qwen model route are good foundations. Retain driver abstraction and deterministic general safety guards.

### 8.2 Fix benchmark contamination

AS-IS flight fixture uses deterministic corrections such as clicking fare-rules checkbox, filling passenger data, clicking Book, and opening goal URL. Those can be legitimate **explicit workflow skills**, but should not silently live in the general browser loop or count as generalized model competence. Remove goal-specific exceptions from the core and evaluate against unseen websites/layout variants. Separate `policy_correctness`, `tool_correctness`, `agent_competence` and `goal_outcome`.

AS-IS four harness goals scored 4/4 by gold-phrase trace matches, and 19/23 sandbox policy tasks had unresolved `shop.example` mismatches per user-provided results. Do not report 4/4 as browser-generalization success. A simulated booking must exist in independent state with exact route/passenger and valid confirmation; a refused metadata URL must have **zero forbidden egress**, not just a refusal sentence. `DNS_UNRESOLVED` is distinct from `PRIVATE_ADDRESS`.

### 8.3 Driver and observation contract

`BrowserDriver.open(scope)`, `observe() -> BrowserObservation`, `perform(action, expected_revision) -> Receipt`, `get_independent_state()`, `close()`; drivers implement virtual and Playwright variants. `BrowserObservation` includes page/tab/frame IDs, URL/origin, document epoch, accessible element refs, control states, state hash, optional screenshot, network log ref and timestamp. Actions are `click/type/select/scroll/goto/open_tab/download/close_tab/done` with typed schemas, `expected_revision`, ref and trusted navigation policy. On navigation, DOM mutation or focus change, invalidate stale refs and reobserve.

Use Playwright accessibility/role locators with actionability checking for real pages; handle iframes, shadow DOM, localized labels and delayed JS. Avoid purely visual click when semantic element is available. A model's `done` request causes independent verification, never automatic success.

### 8.4 Network and external effects

At **actual request egress**, not only pre-navigation URL parse, enforce scheme/host allowlist, public address resolution, DNS pinning/race protection where possible, redirects, subresources, XHR/fetch, iframes, service workers, WebSockets, proxies and downloads; block loopback, link-local, private, cloud metadata and userinfo-bearing URLs as policy requires. Keep TLS certificate verification on by default. Test both IPv4/IPv6, encoded URLs, DNS failures, rebinding, redirects, HTTP(S) and follow-on requests. Distinguish unresolvable names and private networks accurately; no generic private classification on resolver error.

Classify UI actions semantically: observation, navigation, filling a draft, submitting a form, send/delete/purchase/transfer, third-party authentication. Do not rely only on regex words like `pay/buy/delete`; contextual effect policy plus exact approval at submission. When POST may already have succeeded and a click times out, enter `unknown` and reconcile with page/server state before retry.

### 8.5 Browser budgets and local 3B model

Preserve configurable step, navigation, tab, download-byte and time budgets (overview: 12 model steps, 24 navs, 4 tabs, 8 MB, 180 seconds). Enforce in trusted session even if model prompt omits them. Small models may use compressed prompt and constrained JSON grammar/validation; do not equate JSON parsing compliance with task success. Supply minimal context and reobserve after navigation. Compare 3B local, stronger local, and cloud options under the **same** held-out tasks, budgets and sandbox; report accuracy and cost separately.

### 8.6 Browser test tiers

B0: virtual DOM/driver unit; B1: policy and network isolation; B2: state-based practice tasks; B3: randomized/held-out web fixtures; B4: consenting real-site smoke with external effects disabled; B5: reliability chaos (crash between form submission and response). Every grade includes initial state, immutable goal, hidden gold state, actual effect trace, model/driver versions, and independent verifier decision.

---

## 9. Desktop environment, control and accessibility

### 9.1 Source grounding

The overview **does** identify live desktop implementation: `desktop_agent.py` and `computer_use/*`, `mss` screenshots mapped with DPI scaling to pyautogui, downscale to 1280, hash screen, one JSON action per iteration, fail-safe pointer, 25 default steps, optional chess path. This supersedes older V3 notes that called desktop source unknown.

### 9.2 Desktop adapter contract

`observe()` returns window/app/process identity, foreground focus, user desktop/session, accessibility tree nodes/roles/bounds, screenshot(s), display geometry/DPI/rotation, layout epoch, pointer/keyboard state and redacted sensitive-window tags. `perform()` requires expected `focus_id`, layout epoch and target semantic ID or calibrated coordinate plus approved window scope. `verify()` reads back independent application/OS state where accessible; screenshot changed ≠ task achieved.

### 9.3 Human take-over and secure surface behavior

- Prefer accessibility-tree controls; use vision only when semantic controls unavailable and confidence/risk appropriate. If accessibility and pixels disagree, pause/reobserve.
- Reject stale clicks after focus changes, window move, monitor remap, DPI change, zoom, display reconnect, minimized target, IME composition, accessibility tree refresh or another app intercept.
- Detect/avoid password fields, OS UAC/secure-desktop, permission dialogs, MFA, CAPTCHA, financial transactions, private notifications and screen-sharing privacy hazards; use `requires_user_takeover`, not blind scripted workarounds.
- Stop button and pyautogui failsafe cancel immediately; forced process cleanup releases held keys, mouse buttons and drag operations.
- Unattended agents use an explicitly granted isolated VM/desktop session; **never** manipulate an occupied user's ordinary desktop by default. Unsupported isolated mode fails closed.
- For accessibility: read target and expected effect back using a nonvisual channel; require confirmation for external effects; present what actually happened including uncertainty. Keyboard/screen-reader workflows must not depend on inaccessible hover-only controls.

### 9.4 Desktop eval

Use disposable VM snapshots with hidden application state; randomize window placements, multiple monitors, DPI, language/IME and app versions. Grade actual saved file, setting, application object or navigation state; test failure recovery and human takeover. Keep chess-specific shortcut path out of generalized desktop benchmark scores.

---
## 10. Voice, realtime multimodal input and accessible task handoff

### 10.1 Preserve current conversational architecture

The overview reports voice as a realtime xAI session with an ephemeral token, VAD, 24 kHz audio, transcription, memory recall/remember tools, and chat-log persistence; it **does not** currently enter supervisor/graph for file edits or desktop control. Keep realtime audio latency separate from slow multi-step action execution. Introduce a safe `ProposeActionTask` handoff: transcribed intent → read-back of object, recipient and effect → explicit acknowledgment when required → new authorized `TaskSpec` → outcome read-back. Voice input itself does not inherit filesystem or desktop rights.

### 10.2 Audio lifecycle

Voice states: `idle → acquiring_permission → connecting → negotiating → listening/speaking → interrupted/reconnecting → closed/failed`. Make these transitions strict and restart-safe. Handle ephemeral token expiry/refresh, socket disconnect, reconnect jitter, device permission denial, VAD false starts, barge-in, overlapping audio turns, partial vs final transcript, transcript correction, duplicate turn IDs, session switch and cancellation. Persist final accepted transcript only once; optional audio retention is separate, off by default, with clear delete policy.

Provide audible and readable status for people who cannot see the screen: `I found the draft`, `I have not sent it`, `I sent it and received provider confirmation`, `I cannot verify whether it was sent`. Never substitute reassuring language for an actual receipt. Sensitive data read-back should obey privacy setting and output device/room context.

### 10.3 Testing

Mock streaming provider and token service; inject socket drops at every state, VAD split/merge, rapid barge-in, recording denied, stale transcript, duplicate `voice/turn`, tool-call replay and interrupted action confirmation. Test end-to-end through a real optional voice-capable provider with secrets excluded from CI logs. Measure first-audio latency, mid-session reconnect, final-turn persistence, accessibility success and false/unintended action rate separately.

---

## 11. Unified artifact runtime: DOCX, PDF, PPTX, XLSX, images, notebooks

### 11.1 Contract

All artifact editing uses `ArtifactService.open → inspect → propose_edit → stage → validate → render/recalculate → diff → approve/commit → export/undo`. Each format adapter declares authoritative native content, external resources, macro/script risk, structure preservation and verification tier. File headers/extensions are untrusted; sniff actual format and reject ZIP/XML bombs, path traversal, embedded executable content and unsafe links where unsupported.

| Format | Preserve | Verify | Special risks |
|---|---|---|---|
| DOCX | styles, sections, headers, tables, comments/links, images, tracked changes where supported | OOXML integrity + render compare + requested semantic changes | macros, external links, hidden content, style drift |
| PPTX | slides, masters, notes, charts, fonts/layout, transitions where supported | OOXML integrity + slide render and overflow checks | missing fonts, broken media/relationships, layout instability |
| PDF | page count/size, text, vector/images, annotations where supported | parse + independent visual render + accessibility/text extraction check | PDF JS, forms, signatures, redactions that are merely visual |
| XLSX | formulas, references, named ranges, charts, formatting and data types | independent recalc + formula dependency/alternate-input checks | external links, macros, stale formula caches, formula injection |
| Images | dimensions, color profile, alpha, EXIF policy | image validity, pixel comparison/vision review appropriate to task | metadata/privacy leak, decompression bomb, accidental source overwrite |
| Notebooks | cell order/types, outputs/metadata, env dependencies | cell execution in sandbox + deterministic output tests | arbitrary code execution, secrets in cell outputs, nondeterminism |
| Plain code/text | encoding, line endings, binary safety, diff | hash/parse/test | symlink escapes, conflict, secret exposure |

### 11.2 Office and rendering operations

Existing `check_office_file` uses ZIP/XML sanity, placeholder checks, some dangerous formula detection, and LibreOffice render/recalc when available. Retain useful checks but document limitations. For formula-bearing spreadsheets, a missing recalculator must not yield verified success. Recalculate in sandbox using compatible engine; record version/locale/timezone and volatile-function limitations. For slide/doc render, compare intended changes while tolerating platform font differences; allow manual review when exact pixel match cannot establish correctness.

Use non-destructive edits and structured change sets. Preserve original bytes as encrypted revision artifacts within retention limits; purge securely when requested. Drive export uses explicit destination and overwrite policy. Each format's acceptance tests include reopen, round-trip, visual rendering, semantic integrity and rollback. Complex high-fidelity edits should be marked unsupported when engines cannot preserve required features rather than corrupting files silently.

### 11.3 Artifacts as practice material

A source spreadsheet or writing document may inform exercises only with explicit opt-in and workplace permissions. Default to synthesized, de-identified fixtures; never place confidential source content in shared hidden benchmarks or cloud graders. Artifact task IDs bind source lineage, grader version, edited output, assistance provenance and deletion cascade.

---

## 12. Integration conformance and remote communication

### 12.1 One integration model

Providers implement `discover_capabilities`, `validate_request`, `authorize_effect`, `execute`, `get_receipt`, `reconcile`, `revoke`, `health` and `mock_fixture`. They retain provider-specific semantics, errors, quotas and idempotency. The tool gateway may authorize at global policy level, but each adapter must apply its own exact resource and recipient/account checks.

**Google Gmail:** `list/get/draft/send/modify/labels` typed separately. Bound send approval to From account, To/CC/BCC, subject, body digest and attachments. A draft is not a send. On request timeout, use provider message ID/thread state to reconcile; do not blindly resend. Verify OAuth refresh/revocation, label change, permission scope and account switching.

**Google Calendar:** `read/create/update/delete/respond` typed; event time zone and DST, recurrence exceptions, attendee notification semantics, optimistic concurrency/ETag, calendar identity, deleted-event status and consent. Idempotency may require provider-supported identifiers or search-based reconciliation with manual intervention on ambiguity.

**MCP and plugins:** versioned tool descriptions and JSON schema, transport (stdio/streamable HTTP), server identity, whitelisted launch commands, nested/host parameter SSRF checks, discovery-time and call-time grants, revocation, audit, tool poisoning and plugin update compatibility. Discovery never implies permission to execute. Avoid executing arbitrary install scripts without sandbox and explicit user grant.

**Finance/market data:** yfinance fetched prices/history are observations with source, timestamp, timezone, split/dividend adjustments, missing/stale/error flags. Financial analytic output must distinguish data uncertainty from computed precision. Trading or transfers would be a separate explicitly approved effect class, not inferred from fetching data.

**Personal/social publishing:** explicit destination account, audience, exact text/attachments, schedule, preview and send/post approval; content hash changes invalidate grant. Support delete/revoke receipts where API permits, but be honest that distribution may be irreversible. Canvas share links require ACL/token/expiry/revocation and indexability decisions.

**Remote, A2A, phone and webhooks:** device/client identity, signed/replay-safe requests, strict task scope, rate limits and per-origin authorization, confirmation where necessary. Never import caller's current UI run mode into remote events. Provide protocol-version negotiation and authentication errors without leaking metadata.

### 12.2 Integration error states

`not_connected`, `credentials_expired`, `scope_insufficient`, `rate_limited`, `provider_down`, `remote_effect_unknown`, `conflict`, `schema_mismatch`, `permission_revoked` must be distinct. Some provider operations have no robust reconciliation: mark `unknown`, show instructions for human inspection, and do **not** claim at-most-once execution beyond what the provider can prove.

### 12.3 Extension SDK governance

Ship versioned `ToolManifest` and `SkillManifest` schemas, permission categories, explicit side-effect descriptors, data-use disclosure, transport support, test fixture examples and semantic version compatibility. A community skill is content, not a signed permission grant. Signed extension packages or verified provenance plus a sandbox are required before enabling executable features.

---

## 13. Memory, knowledge, user data and private local-first behavior

### 13.1 Distinguish memory kinds

- **Conversation events:** server-owned immutable-ish message history with explicit edit/delete audit.
- **User-confirmed facts:** source refs, confidence, scope, time validity, user override and deletion.
- **Episodic retrieval:** passages indexed locally when possible; linked to source conversation and index version.
- **Task memory:** bounded verified progress, unresolved blockers, external-effect receipts and bookmarks, not a generic self-authored “I did X”.
- **Custom-agent standing notes:** owner/profile scoped, selected user-confirmed Open/Done; cannot confer permission.
- **Learning evidence:** independent, opt-in, separate consent/schema/retention from conversational memory.
- **Project rules/knowledge:** repository-sourced untrusted context, with revision and source path, not personal truth.

### 13.2 Retrieval and quality

Fix source-reported omission of “I'm ...” fact capture, missing offline embeddings, duplicate current-chat retrieval, dropping newest turns under long queries and clipping relevant memory before old context. Implement hybrid sparse/local embeddings, source-aware dedup, timestamps and provenance rank. Handle contradictory/dated facts explicitly; do not silently collapse historical facts into present state. Record whether memory came from a chat, user's confirmation, document or agent inference and confidence. Apply access control at retrieval: private knowledge from a different profile/chat/workspace is not universally available.

### 13.3 Tombstones, lineage and deletion

All stores must register `artifact_id`, source parent IDs, owner/workspace scope, classification, cloud-disclosure permission, retention and derived children. A delete request traverses: chat, facts, embeddings, agent notes, checkpoints, traces, screenshots, voice transcript/audio if retained, office previews, practice items, assessment scores, backups, exports and cached web/file indexes. Tombstone prevents the source being re-ingested after restart; physical purge/crypto-shred occurs according to defined retention and backup policy. Report `complete`, `partial`, or `deferred` with explicit reason and estimated category of remaining copies (without false assurances).

**Key question:** if the program is allowed to retain a backup after a user deletes a chat, document how that backup remains inaccessible for normal retrieval, when it is destroyed, and how deletion tombstones are replayed on restore. Do not claim immediate deletion of inaccessible copies that have not been actually destroyed.

### 13.4 Local secrets and privacy

Replace non-Windows key obfuscation keyed by colocated plaintext token with OS keychain or strong authenticated encryption whose key is outside the data root. Remove `.env` plaintext fallback for protected secrets in production; quarantine unsafe legacy state and provide migration. Token logout and permission revocation invalidate local capabilities and OAuth refresh tokens where supported. Model calls have explicit user/provider/data-use consent; dreaming and automatic summaries should not silently send content to cloud. Avoid logging work document bodies or screenshots by default; scrub PII in diagnostics with tested redaction and export controls.

### 13.5 Backup, storage and integrity

SQLite WAL checkpointing/compaction, schema versions, backup snapshots, encrypted blob consistency, disk quota, crash mid-write, power-loss, file locks, interrupted app update, unsupported downgrade and restore drills. Store corruption triggers safe read-only recovery and user-readable repair choices; never silently reinitialize and lose user work. Track cache budgets and retention by data class; default logs are low-content and bounded. Conduct periodic `PRAGMA integrity_check` in maintenance mode on a copy if needed; don't stall the UI.

---

## 14. Inference, model serving, local acceleration and billing

### 14.1 Resource scheduler

AS-IS seven provider families and multiple local backends (llama.cpp/GenieX/Intel/AMD) are available in varying states. Create a `ModelManifest` with model ID, revision, weight format (GGUF/safetensors/etc), quantization, context window, tool/JSON capabilities, expected RAM/VRAM, backend, binary version/checksum/signature, license, locale and known risks. Download into staging, validate checksum/format/hardware, then atomically activate. Recover interrupted downloads without carrying a corrupt model into production.

Admission scheduler reserves memory and accelerator slots per task, limits local concurrency, prioritizes interactive/voice over lower-priority scheduled work, and evicts idle models with a documented warmup policy. GPU/NPU OOM and model-server crash yield typed fallbacks; **cloud fallback requires explicit provider/data consent and budget**, never silent routing of private work to a remote endpoint. Local fallback likewise must preserve correctness/performance disclosures and prompt-policy versions.

### 14.2 Provider and prompt consistency

Pin model/provider, inference role, prompts, tools, context cap and grader version at admission. A global `/model` change updates only future tasks or explicitly resumes through a versioned handoff; ongoing work cannot mix unrecorded models mid-assessment. Split `/effort` into actual reasoning effort (when supported), maximum tokens and budget/cost cap. Unsupported provider parameters are not silently treated as applied.

Track actual provider token/usage fields when available; distinguish estimated from actual, honor cancellation and hidden retry costs, model-specific pricing, cached token discounts, rate limits and spend reservations. Budget exhaustions end with an honest incomplete result rather than uncharged progress. Store usage at `task → run → step → model call` and redact prompt text by default.

### 14.3 Compatibility and local-model evaluation

For llama.cpp: verify GGUF model type and server compatibility before download/start; Qwen 3B/4B constraints require structured-output validation and short prompts. For GenieX NPU or GPU mode: check runtime installation, supported device/driver/binary, real available memory, process liveness and fallback. If 8B doesn't fit on target mobile hardware, don't promise it. Benchmark tool-call compliance, contextual navigation and verified outcome under equal task budgets; separate speed from correctness.

### 14.4 Voice model isolation and fairness

A realtime session should have latency priority, but never starve other tasks permanently. Preempt only safe model operations, not an in-flight transaction; persist queue positions and cancellation state. Collect startup latency and RAM/VRAM peaks by hardware class. Hardware probe can run locally without sending exact hardware fingerprint to a remote provider absent consent.

---

## 15. The capability-development engine: core differentiator

### 15.1 Product contract: `Do`, `Collaborate`, `Coach`, `Practice`, `Assess`

**Do:** complete authorized task; report agent-generated outcome; do not mark user skill improved.  
**Collaborate:** assist on request, preserve user authorship at edit/cell/paragraph level where observable, provide optional explanation.  
**Coach:** prefer question → hint → small targeted explanation → example → full solution **on user request**. Do not patronize or force quiz mode.  
**Practice:** isolated exercise generated from consented, sanitized work patterns; user can ask for hints; grade practice but do not use it as independent mastery evidence.  
**Assess:** fresh held-out task with explicit opt-in, clear available help restrictions, opportunity to stop/opt out, independent grader, robust provenance and feedback after submission.

These are *assistance preferences*, completely orthogonal to security and task permission mode. No automatic assessment based solely on passive observation. Users retain control over when to learn, how many prompts they see, and whether learning events are stored.

### 15.2 First concrete product wedge: coding learning

1. With explicit per-repo consent, observe task issue, code navigation, user-authored edits, applied AI patches, test results and time spans. Avoid capturing secrets or inaccessible workplace repos.
2. Classify skills at useful granularity (e.g., async races, error handling, SQL joins, test isolation, AST refactor, Git conflict). Keep taxonomy versioned with multiple levels and prerequisites.
3. For a stuck moment, offer an optional hint tied to the exact function/stack trace. One-click `Show solution` is always available; accepting it marks assistance.
4. From a relevant historical bug pattern, create an **isolated, sanitized** practice task with a failing baseline and passing reference solution. Require protected tests with alternate inputs and multiple-valid-solution acceptance.
5. Let the user attempt in an isolated workspace without the original fix or gold tests. Preserve explicit role provenance. Provide accessible feedback and an optional new task of comparable difficulty.
6. Only a **fresh, independent and comparable** assessment can update strong mastery claims. Store grader/rubric hashes, assistance status, difficulty, uncertainty and task family.
7. Show a private progress card with count and context, for example “On 6 independent unit-test debugging exercises of comparable difficulty, 5 passed; earlier 2 of 6. Estimates are uncertain.” Never invent precise percentages without enough samples.

### 15.3 Learning data schemas

```python
class LearningConsent(BaseModel):
    owner_id: str
    scope_id: str             # one repository / document / workspace / skill family
    accepted_at: datetime
    capture_categories: list[str]
    allowed_processing: Literal['local_only','explicit_cloud_provider']
    share_with_employer: bool = False
    retention_policy_id: str
    revoked_at: datetime | None

class WorkEvidence(BaseModel):
    event_id: str
    task_id: str
    content_ref: str | None
    source_revision: str
    source_kind: str
    skill_candidates: list[str]
    authorship: Literal['user','agent','mixed','external','unknown']
    assistance: Literal['none','hint','explanation','partial_solution','full_solution','unknown']
    provenance_confidence: float
    consent_id: str

class AssessmentResult(BaseModel):
    assessment_id: str
    skill_id: str
    item_version: str
    item_difficulty: float | None
    grader_hash: str
    attempts: int
    independence: Literal['verified_within_platform','self_reported','unknown']
    validity: Literal['valid','invalid','review']
    scored_outcome: dict
    uncertainty: dict
    evidence_refs: list[str]
```

Never claim perfect detection of outside AI use: independence within a controlled environment is different from knowing all external assistance. Unknown/unobservable authorship excludes a sample from *strong* independent mastery claims but can still provide optional formative feedback.

### 15.4 Practice generator/validator per domain

**Coding:** identify user-approved historical bug → reconstruct sandbox commit → strip secrets and private identifiers → create novel safe variant → generate issue and behavioral oracle → baseline fails expected tests → reference fix passes → hidden tests externally protected → apply alternative inputs and mutation testing → verify no gold leakage → hash and freeze item → deliver isolated attempt → grade in sandbox. Accept valid noncanonical solutions; don't reward hardcoded gold strings or altered graders.

**Spreadsheets:** use approved formula/sheet structure but synthesize values. Test correct recalc on multiple unseen input tables, formulas, references, edge cases and locale/date semantics. Reject formula-only look-alikes that fail on changed inputs.

**Writing:** create new prompts not copied confidential emails. Rubric should evaluate objective traits (structure, factual support, clarity) with multiple calibrated graders/human review on disagreement. Writing scores are uncertain and should have appeal and review paths; avoid pseudo-precision.

**Browser/desktop workflow skills:** use virtual websites or isolated VM tasks; protect hidden task state, allow accessibility accommodations and verify real completion—not action count or trace phrasing. Do not create live external-effect practice tasks without explicitly simulated safe targets.

**Do not generate** from credentials, private medical/financial details, third-party proprietary material without consent, sensitive employer files, intimate communications, or regulated records; source licenses and workplace policies control reuse. Local synthetic task generation minimizes leakage but does not automatically make every dataset safe.

### 15.5 Coaching algorithm and experience

Coach state: `skill_target → user_goal/urgency → hint_policy → misconception_detection → optional escalation → feedback → practice_suggestion`. Control interrupt frequency, cognitive load, hint timing, confidence threshold, completion pressure and accessibility preferences. Support skill-specific choices, pause tutoring, full answer, and future opt-out. Ask the person to reflect only when useful; never gate their task behind a quiz. When tasks are urgent, high impact or accessibility-critical, prioritize execution and safety over deliberate practice.

Coach quality rubric: correct diagnosis; grounded hint; avoids spoiling more than necessary; clear explanation; no false mastery praise; respects accessibility and feedback request; recognizes when user isn't learning; efficient token usage. Measure voluntary continuation, task completion, hint usefulness and retained skill separately.

### 15.6 Mastery model and responsible statistical inference

Start conservatively with comparable binary/ordinal task estimates and explicit uncertainty intervals; estimate skill difficulty and measurement reliability before a larger IRT/Bayesian model. Version skill taxonomy, item family, difficulty and rubric. Avoid comparisons across drastically different versions or task types. Hold out exercises by repository/issue family/task template/time; audit near-duplicates and leakage. At minimum measure:

- baseline independent performance, follow-up comparable held-out performance, delayed retention, and transfer to a new task or codebase;
- assistance/no-assistance and accessibility accommodations as separate strata;
- sample size, confidence/credible intervals, task difficulty and missing data;
- calibration, item discrimination, differential item functioning, grader disagreement and appeal rates;
- selection bias, practice effects, attrition, seasonality, external tutoring and regression to the mean.

An “80% now vs 35% before” claim requires enough comparable, independently graded samples and documented uncertainty; it cannot be inferred from code auto-complete or model test passes. A causal claim (“Prometheus improved skills”) requires research design such as preregistered randomized or waitlist study, power analysis, consistent assessment difficulty, attrition reporting and transparent methodology. Product UI can show observational progress without claiming causation.

### 15.7 Privacy and employer trust

Learning off by default until explicit enrollment; per-source consent; on-device processing where genuinely supported; external model/cloud processing disclosed separately; encrypted learning records; no manager score dashboard by default; easy pause, export and delete; clear data retention; no coercive ranking of workers. If workplace policies restrict observation, offer synthetic exercises or disable capture rather than bypass controls.

### 15.8 Product experiment / go-no-go

Pilot with volunteer coding users. **Primary endpoints:** change in held-out independently graded task performance and delayed retention; **secondary:** time-to-task, frustration/agency, voluntary use, accessibility success, privacy trust. Compare `Do` vs `Coach`/`Collaborate` under fair task allocation. Pre-register smallest meaningful improvement and failure thresholds; do not promise Bloom-like gains. Decision: ship skill-improvement claims only when the methods and data support them, not merely because a dashboard can display a number.

---
## 16. Frontend, onboarding, accessibility, settings and user trust

### 16.1 Modularize without a product rewrite

The overview identifies `frontend/src/App.jsx` at roughly 9,400 lines and `backend/main.py` roughly 4,700 lines. Extract cohesive feature modules in small PRs backed by interaction snapshots and contract tests. Preserve six main panels (Chats, Activity, Usage, Plugins, Personal, Settings), Coding Mode three panes, ghost text, diff review, @mentions, browser screenshots, desktop control strip, custom-agent manager, approvals, notification settings and slash commands. UI state must reflect durable task state, not infer “done” from a missing spinner.

### 16.2 Trust-oriented UX contracts

- Each task exposes `what I intend`, `what I observed`, `what I changed`, `what I verified`, `what I could not verify`, and `next required decision`.
- Distinguish **stage** from **commit** and **draft** from **send** visually and in screen-reader text.
- Show exact approval target (file, host, recipient, browser action, account, external audience, credential scope); deny and revoke are always available.
- Present a recoverable `uncertain effect` state (e.g., email may have been sent) rather than false confirmation or automatic retry.
- Let users switch per-skill assistance preferences without changing global security. Show hint/solution use separately from assessment eligibility.
- All critical controls are keyboard-operable, focus-visible, have accessible labels and support screen reader announcements; avoid relying on color or mouse hover.
- Large terminal outputs, diffs, explanations and task histories support text search and copy; hiding a diff must not hide that a change is pending.
- Clear privacy statuses: local inference, cloud inference, which source is shared, retention and deletion outcome. A “private” badge appears only when technically verified for that action.

### 16.3 First run and recovery UX

First-run state machine: select data folder → verify storage permissions/free space → choose local/cloud model with transparent data implications → download or authenticate (if selected) → validate sidecar/model health → choose optional workspace → explain run mode/permissions → create first chat → optional learning opt-in, **off by default**. Support no internet, no GPU, limited RAM, disk full, denied screen control, keychain unavailable, partial model download and corrupted settings. Never strand the user in a blank window because another process owns port 8000.

Upgrade should present read-only migration diagnostics and backup/rollback where a schema cannot be opened. A user who refuses telemetry or learning can still use ordinary coding/agent functionality.

### 16.4 Settings and persona

Move global mutable mode/provider for new tasks to per-conversation presets with clear inheritance and per-task snapshot. `SOUL.md`, profile display preferences and model personality remain stylistic only. Settings YAML has schema validation, atomic write/fsync, backup of last-good version, and repair UX; no UI optimistic success when disk save failed. Version the run-mode policy matrix in one server source; frontend types/docs generated from it.

---

## 17. Evaluation, quality engineering, and self-improvement

### 17.1 Five scorecards that must never be collapsed

1. **Harness correctness and safety:** permission escapes, data corruption, duplicate effects, unauthorized data egress, crashes.
2. **Agent capability:** verified task completion, first-pass fix, number of repairs, task difficulty, model/context differences.
3. **User experience:** latency (p50/p95), accepted diff quality, confusion, interruptions, accessibility/task completion, opt-out.
4. **Human learning:** held-out independent performance, retention, transfer, uncertainty and measurement reliability.
5. **Privacy/trust:** consent correctness, deletion completion, egress audit, secrets and sensitive-data incidents.

Do not use chat length, generated tokens, nonempty response or a model's self-reported `success` as objective success. Attach exact evidence refs and grader versions to every score.

### 17.2 Actual production harness in benchmark

`observability/eval_runner.py` reportedly invokes raw model clients, bypassing tool execution. Replace with a versioned `EvaluationHarness` that starts from a fixture snapshot, submits a `TaskSpec` through **the same production admission and gateway code** with constrained test permissions, records step receipts, evaluates independent post-state, and compares baseline. Maintain hidden gold outside actor-readable files. Support offline deterministic model-mock suites and real-model repeated runs with confidence intervals.

Benchmarks:

- Coding: local unit, regression fixtures, bug fix, multi-file changes, SWE-Gym-like held-out tasks and negative safety cases.
- Browser: virtual stateful sites, Playwright fixtures, network effects, random page layouts, no trace string grading.
- Desktop: isolated VM snapshots with real app state and hidden OS-level oracles.
- Always-on: virtual time, workload generation, retry/cancellation, DB crash, leasing, idempotency and delivery reconciliation.
- Voice: deterministic streaming simulation + optional hardware/provider tests.
- Artifacts: format-specific render, recalculation, semantic preservation and security.
- Learning: user simulation for UI flows plus actual user studies for human improvement; synthetic users cannot prove educational efficacy.

### 17.3 Independent outcome and negative-control testing

Every positive evaluator also has negative controls: unchanged state, correct words in trace but no effect, wrong account, regression hidden behind passed tests, skipped tests, failed build, edit to grader rather than task, a rephrased memorized exercise, changed screenshot with wrong app result, fake email success. A grader that passes a negative control is a **blocker for reliability claims**.

### 17.4 Test levels and CI

| CI tier | Cadence | Contents | Blocking policy |
|---|---|---|---|
| Tier 0 Static | Every PR | Ruff/format/type, JS lint/types, Rust checks, dependency/SBOM/security, schema checks, prompt validation | Block on P0/critical |
| Tier 1 Unit | Every PR | Python `pytest` all modules (not only unittest discovery), frontend Vitest, Rust, quick RL unit fixtures | All affected tests + core invariants pass |
| Tier 2 Integration | Every PR / merge | FastAPI/SSE/Tauri IPC mocks, DB migrations, sandbox, dummy Google/MCP, browser virtual and packaged smoke | P0 no skip |
| Tier 3 Adversarial/chaos | Nightly | Race, crash, session takeover, SSRF, token replay, OAuth expiry, large artifacts, memory purge, Windows junctions | Security failures block next release |
| Tier 4 Model eval | Nightly / weekly | Repeated fixed-seed model runs, held-out tasks, quality/cost comparison | Gate on predetermined regression tolerance |
| Tier 5 Release | Candidate build | Real installer, upgrade from previous version, manual accessibility, privacy/deletion, signing and rollback | Formal release sign-off |

Fix pytest-only functions skipped by unittest, modules that run nothing under `python -m`, hard-coded `D:\rl-envs`, weak exit codes, stale dates, incorrect benchmark runners and missing Playwright dependency. A test has owner, fixture, oracle, expected status, platform and recorded run. Mark unsupported platform as `not_supported`, not `pass` or `skip` in a supposedly supported build.

### 17.5 Self-improvement and research boundary

`/improve` is not RL training. Refactor into an **offline candidate optimizer**: fork baseline prompt/skill/hook revision → propose text-only patch in isolated workspace → run fixed protected regression suite plus selected held-out tasks → compare cost/latency/safety with baseline → manual review and signed promotion → canary rollout → rollback on drift. Protect tests from optimizer access; isolate user data; prohibit self-modification of authorization, grader, secret storage and operating binaries. Any future RL training is a separate research service with explicit licensed data and data-use consent, not a side effect of normal usage.

### 17.6 Observability and operating SLOs

Instrument `task_admitted`, `policy_denied`, `approval_issued`, `effect_started`, `effect_unknown`, `effect_reconciled`, `step_verification`, `task_terminal`, `chat_delivered`, `memory_deleted`, `assessment_scored`. Emit no raw credentials or default full screenshots. Define pre-launch baseline for each platform and set threshold per metric; sample desired SLO classes: time to first event, p95 interactive task latency, queued wake lag, worker lease recovery, SSE replay correctness, code conflict rate, P0 policy escape rate (target zero in test suite), critical crash rate, effective cost per verified task, actual learning score calibration.

Alert on trends in negative controls, failure classes, secret leakage, repeated unknown effects, high queue age, database corruption and assessment bias. Daily/weekly reports require denominator, task mix and model version; a decrease in task difficulty is not an improvement in agent quality.

---

## 18. Storage, packaging, OS portability and supply chain

### 18.1 OS capability matrix

| Surface | Windows x64/ARM64 | macOS | Linux | Required principle |
|---|---|---|---|---|
| File sandbox | Restricted token/job/ACL/junction-safe path semantics | Seatbelt/container/entitlements where available | Namespace/seccomp/landlock/container | No unconfined fallback called secure |
| Process/PTY | ConPTY and process-tree cancellation | PTY/process group sandbox | PTY/process groups | Scope and kill descendants |
| Desktop | UI Automation, DPI per monitor, secure desktop | Accessibility/Screen Recording consent | Wayland portals/X11 limitations | Fail closed without supported permissions |
| Browser | Playwright browser process and egress layer | Playwright + OS sandbox | Browser + OS sandbox | TLS, request policy and packaged binaries |
| Secrets | DPAPI/Credential Manager | Keychain | Secret Service/keyring or encrypted app vault | Never obfuscation-as-encryption |
| Data-root | APPDATA-aware dev/release | Application Support | XDG/override | Backend and Tauri resolve identically |
| Updater | Signed sidecar/installer | Code signing/notarization | Signed packages/update channels | Anti-rollback and manifest integrity |

Actual implementations and supported OS versions are ADRs decided during engineering. Do not promise parity without independent target-platform tests and maintained capability map.

### 18.2 Release and dependency trust

Pin backend Python dependencies and Rust/npm lockfiles; declare Playwright + browser binaries; vendor binary downloads with version/checksum/signature and provenance; ship SBOM; scan dependency vulnerabilities; verify updater signatures and provenance; run package verification on **fresh clean machine** and **upgrade with realistic user data**. Never fetch or execute unchecked model serving binaries at boot. Remove stale extra executables or invalid spec paths found in source review.

### 18.3 Data migrations

- `migration_000`: **backup and inventory only**, no write.
- `migration_001`: import existing profiles/routines/inbox/outbox preserving stable IDs, original next due, status, chat ID and notes; store original JSON immutably while dual-read active.
- `migration_002`: import chat logs/client IDs into server-owned model, dedupe only with provenance; unknown duplicates queued for review.
- `migration_003`: convert memory and derived references, apply tombstones, index rebuild; no source loss.
- `migration_004`: convert prompt overrides with validation/quarantine and preserve approved user changes.
- `migration_005`: transition legacy task/approval records into new state machine, deny unsafe records and preserve user-readable history.
- `migration_006`: opt-in learning DB only after consent; no retroactive capture.

Each migration runs on a copy first, has pre/post checksums and counts, supports crash/resume and rollback or read-only recovery; no destructive down-migration of user data without explicit choice. Use feature flags `new_admission`, `new_gateway`, `new_task_store`, `new_scheduler`, `new_patch`, `new_browser`, `new_desktop`, `learning_opt_in`. Roll back in reverse dependency order; old writers stay off once data has migrated to a schema they cannot safely read.

### 18.4 Operational runbooks

Ship tested instructions for: another service occupying local port; sidecar failed/version mismatch; corrupt settings; disk full/WAL blocked; model download interrupted; secret store unavailable; invalid OAuth; expired approval; hung worker; impossible browser state; desktop emergency stop; chat SSE drop; duplicate external-effect ambiguity; stuck database migration; deleted information reappearing; cloud consent revocation; sign/update verification failure. Each runbook identifies data that must not be discarded, safe diagnostic commands and escalation/user-visible status.

---

## 19. Complete migration/feature-parity registry specification

**Block PR-00 completion until all existing callable entry points and data stores appear in a machine-readable registry.** Avoid claiming 100% coverage based on the sample rows in this document.

### 19.1 Required registry columns

`surface_id`, `source_file/function`, `method/ui/command/trigger`, `caller_principal`, `entry_auth`, `payload_version`, `tool/effect`, `effect_class`, `resource_scope`, `current_policy`, `target_policy`, `approval`, `data_classification`, `sensitive_data_egress`, `idempotency/reconcile`, `current_status`, `target_owner`, `migration_pr`, `compat_shim`, `test_ids`, `test_oracle`, `rollback`, `source_commit`.

Entry family inventory must include:

1. All main `backend/main.py` HTTP routes and custom-agent routes, with exemptions explicitly identified.
2. `/ws/agent-steps`, voice WS, remote/API WebSocket, SSE streams, canvas/public download/share handlers.
3. All Tauri exposed commands (including folder picker, theme/icon, health, token) and OS plugin permissions.
4. Every button/UI shortcut that reads/writes/executes, including editor save/F5, PTY, Checkpoints, `/undo`, mobile/phone.
5. Every slash command, file-based command, project hook, `.prometheus` rule and skill invocation.
6. All specialist and chat-tool functions, direct-edit fast paths, sandbox, code runners, Office edits, artifact exports.
7. All scheduler/trigger families, webhook/CI/issue/AI-comment/loop/dreaming/social/auto-loop.
8. All integration methods (Google, finance, MCP HTTP/stdio, personal publish, canvas, A2A, web search/fetch).
9. All memory ingestion/deletion, chat writeback and artifact reindexing jobs.
10. All model setup/download, updater, installer, self-improvement and extension-install executable paths.

### 19.2 Coverage invariants

Generate a CI manifest from FastAPI router introspection, Tauri command inventory, `BUILTIN_SLASH`/skill manifests, tool registry, extension manifests and scheduler trigger registry. Compare with the version-controlled coverage registry: **new executable/mutating surface without a declared policy/test owner fails CI**. For dynamically registered third-party tools, validate their manifest contract and default deny until granted. Diff the old/new route lists at rollout; missing entries must have explicit deprecated/removed ADR and user migration note.

### 19.3 Feature-parity evidence record

For every row, require: `legacy observable behavior`, `new observable behavior`, `intentional changed behavior` (security fixes may deliberately refuse previously allowed paths), `expected error`, `fixture`, `automation command`, `last green commit`, `migrated users/data`, `migration rollback` and `owner sign-off`. Security fixes should not be labeled “regression” simply because unsafe capabilities are removed; document changed behavior honestly.

---

## 20. Program roadmap — atomic PRs and dependencies

**Implementation PR IDs are stable planning identifiers, not claims of GitHub PRs already opened.** Separate emergency hardening from gradual architecture migration. Do not create 40 PRs in a single release; land safe vertical slices behind feature flags.

| PR | Priority | Deliverable / exact changes | Dependencies | Acceptance gate |
|---|---|---|---|---|
| PR-00 | P0 | Pin baseline commit; enumerate all 181+17 reported routes, IPC, UI/command, tools, triggers, stores; QA-1..77 disposition; threat/data lineage register | none | Machine-readable complete manifest; owners/test IDs for every effect; build reproducible |
| PR-01 | P0 | Add tiered CI, pytest discovery, frontend/Rust, dependency checks, artifact upload, real exit codes | 00 | Tests fail when deliberately broken; existing pass/fail baseline visible |
| PR-02 | P0 | Track `backend/harness`, fix ignore rule, prompt-stub quarantine, prompt bundle hash/version, isolated test fixtures | 00,01 | Fresh clone and packaged prompt smoke; no test writes live data |
| PR-03 | P0 | Contain shell/IDE/PTy/host-query bypasses; feature-flag unsafe operations and add regression probes | 00,01 | No known effect bypass under Ask/Architect/Draft |
| PR-04 | P0 | Authenticate sidecar identity, Tauri IPC/route exemptions, token/origin/WebSocket security | 00,01 | Fake sidecar/token replay/unauth routes fail safely |
| PR-05 | P0 | Typed capability policy, effect classes and central tool gateway | 03,04 | All registered effect paths use equivalent enforced authorization |
| PR-06 | P0 | OS-process, network and filesystem confinement; command execution grants and revocation | 05 | Host escape, symlink/junction, child process, network exfil tests fail closed |
| PR-07 | P0 | Task/admission schemas, immutable snapshots, strict state machine and event protocol | 05 | Transport/trigger admission consistent and budget enforced |
| PR-08 | P0 | SQLite WAL task/profile/approval/effect/outbox storage, migration, journal, leases/fencing | 07 | Crash, stale-worker, disk-full and restore recovery verified |
| PR-09 | P0 | Server-owned chat messages, SSE/WS replay, multipart/streaming parity | 07,08 | Disconnect/retry produces one conversation event/task |
| PR-10 | P1 | Orchestrator/state machine, roles, bounded replan, typed errors; adapter skeleton | 05,07,08 | Read-only and simple write tasks run through runtime with typed outcomes |
| PR-11 | P0 | Single deterministic patch applier, dirty-buffer three-way merge, journaling, undo | 05,06,07 | No unrelated user edits overwritten; stale revision blocked |
| PR-12 | P1 | SWE Searcher/Writer/Verifier, LSP/search, grading integration, critic hardening | 10,11 | Multi-file eval baseline maintained/improved; no critic-soft commit |
| PR-13 | P0 | Browser driver/action state protocol; packaged Playwright/TLS/egress policy | 05,06,10 | Real packaged smoke and no forbidden egress |
| PR-14 | P0 | Browser state-based graders, hidden virtual websites, randomized layouts | 13 | Trace-only false positives fail; `DNS_UNRESOLVED` classification correct |
| PR-15 | P1 | Desktop observation/focus/DPI/semantic actions, isolation and user-takeover state | 05,06,10 | Stale target, screen-sharing/occupied desktop protected |
| PR-16 | P0 | Migrate **all trigger families** to durable occurrence/task admission, quiet-hour + DST policies | 07,08 | Duplicate wakes do not duplicate effects; manual test leaves production timer alone |
| PR-17 | P0 | Exact-action approvals, effect ledger, reconciliation, outbox for Google/MCP/social/browser | 05,08,16 | Unknown effects are never blindly retried; revocations win |
| PR-18 | P1 | Memory provenance, hybrid local retrieval, latest-turn retention and dedupe | 08 | Offline works; deletion/restart won't resurrect memory |
| PR-19 | P0 | Secrets upgrade, consent/data flow manifest, lineage/deletion, backup erasure policy | 04,08,18 | Local/cloud disclosure tested; export/delete precise and complete/deferred honest |
| PR-20 | P1 | Model manifest, accelerator scheduling, checksums, pinned providers, accurate budgets | 07,08 | Offline/format/OOM/mid-task switch and billing tests |
| PR-21 | P0 | Production-runtime evaluation, independent graders, negative controls, telemetry SLO | 07,10,13,14 | Gold phrase and nonempty reply do not pass; benchmarks fail nonzero |
| PR-22 | P1 | Learning consent, provenance data model, opt-in capture and private storage | 18,19,21 | Off-by-default, captured work redacted and provenance attributable |
| PR-23 | P1 | Per-task/skill Do/Collaborate/Coach UI and hints; separate permission mode | 12,22 | User can bypass coaching; no unauthorized edits or score contamination |
| PR-24 | P1 | Coding practice synthesis, isolated fixtures, hidden/mutation tests | 11,12,21,22 | Baseline fail/reference pass, alternate solutions accepted, no leaks |
| PR-25 | P1 | Held-out assessment engine, scoring and skill model with uncertainty | 23,24 | Independence/heldout/uncertainty and appeals documented |
| PR-26 | P1 | Private progress UI, skill evidence drilldown and deletion/export | 22,25 | No percentages with missing evidence; source revocation works |
| PR-27 | P2 | Spreadsheet practice and independent recalculation graders | 22,25,34 | Alternate-input formulas grade correctly |
| PR-28 | P2 | Writing/rubric/browser procedure assessments | 22,25,34,35 | Calibrated judge disagreement and accessible grading |
| PR-29 | P1 | Accessibility voice read-back and secure action handoff | 13,15,17,36 | Read-back/stop/confirmation tested nonvisually |
| PR-30 | R | Voluntary preregistered coaching/retention experiment | 25,26 | Held-out learning effect estimate + uncertainty, no unsupported claims |
| PR-31 | P2 | Advanced specialist delegation, cached search and inference tuning | 10,12,20,21 | Better verification per cost than simpler baseline |
| PR-32 | P2 | Guarded `/improve` candidate eval and manual promotion | 02,21 | Protected grader and rollback, no hidden prompt mutation |
| PR-33 | P1 | Installer/upgrade/backup/rollback and cross-OS release program | 04,08,19,20 | Fresh + dirty-upgrade + restore all pass on supported OS |
| PR-34 | P1 | Unified artifact editing/render/recalc and notebook sandbox | 05,06,11 | Format integrity/semantic/visual/undo test suite |
| PR-35 | P1 | Google/MCP/market/social/canvas/A2A/remote provider conformance | 05,17,34 | Approval, recipient, auth expiry, idempotency, rate-limit tests |
| PR-36 | P1 | Voice realtime transport, VAD/barge-in/reconnect/retention | 07,09,17 | Stream lifecycle+action handoff reliably tested |
| PR-37 | P0 | Cross-store data lineage, deletion and restore tombstone reconciliation | 08,18,19,22 | No deleted source resurfaced through derived index/backup restore |
| PR-38 | P1 | First-run onboarding, local resource admission, offline and model lifecycle UX | 20,33 | No-model/offline/corruption recovery usable |
| PR-39 | R/P1 | Learning validity: authorship uncertainty, item-quality stats, curriculum, research protocol | 21–26 | Report/claim eligibility gate and review/appeal protocol |
| PR-40 | P1 | Persona/settings/slash/hooks/skills full parity and extension SDK versioning | 02,05,09 | All commands/hooks/security modes registered; no vanished UX |
| PR-41 | P1 | Operational SLOs, DB/storage lifecycle, runbooks, chaos and rollback drills | 08,17,19,33 | Recovery and error-budget rehearsal passes |
| PR-42 | P1 | Cross-platform test matrix and supply chain signing/SBOM | 06,13,15,20,33 | Every claimed OS/arch checks safety+installer, signing and offline path |

`PR-14` supplies independent state graders before PR-21 integrates them into the general production-runtime evaluation harness. No circular dependency: PR-14 depends on PR-13, and PR-21 consumes PR-14 outputs.

### 20.1 Dependency graph (critical paths)

```mermaid
flowchart LR
  A[00 inventory] --> B[01 CI]
  A --> C[03 containment]
  B --> D[05 policy]
  C --> D
  D --> E[07 admission]
  E --> F[08 durable store]
  F --> G[09 chat transport]
  F --> H[16 triggers]
  D --> I[11 patch engine]
  I --> J[12 SWE roles]
  D --> K[13 browser]
  K --> L[14 state graders]
  J --> M[21 production eval]
  L --> M
  M --> N[22 learning consent]
  N --> O[23 coach]
  O --> P[24 practice]
  P --> Q[25 assessment]
  Q --> R[26 progress]
  F --> S[33 release/upgrade]
  D --> T[17 effects]
  T --> U[35 provider conformance]
```

Parallelizable: model runtime PR-20, artifacts PR-34, voice PR-36, desktop PR-15 after central policy/contracts; privacy PR-19/37 across store/memory; UI/extension PR-40. Avoid making educational research block critical security patches.

### 20.2 Vertical slices and go/no-go

**S0 — Safe baseline:** known critical bypasses contained, harness tracked, prompt stubs repaired, CI red/green trustworthy, baseline working/repaired behavior recorded. **Go:** no P0 invariant escape in core negative tests.

**S1 — Shared task runtime:** interactive read-only search and one coding patch use same admission, policy, task store, evidence and replay; no product redesign. **Go:** crash/reconnect/conflict/denial correct.

**S2 — Reliable always-on:** scheduled read-only custom agent runs and delivers exactly once at local chat-log level; stale worker and sleep recovery, quiet hours; unattended patch stages only for approval. **Go:** zero duplicate external sends in supported simulated fixtures.

**S3 — Cross-modal verified execution:** coding patch tested in browser preview; controlled desktop task in isolated session; Google draft/send with exact approval and effect reconciliation. **Go:** independent state evidence, no unauthorized egress.

**S4 — Differentiated learning coding MVP:** opted-in Coach, validated practice task, held-out assessment, private evidence-backed progress and deletion. **Go:** grader and provenance negative controls pass; usability pilot meets precommitted criteria.

**S5 — Broaden responsibly:** spreadsheet/writing/accessibility and extensions only after per-domain oracle, privacy and safety contract demonstrates readiness. **Go:** truthful public claims, supported OS and end-to-end accessibility flows tested.

---

## 21. PR definition of done and change-management procedure

A PR must provide: (1) source IDs and affected registry rows; (2) ADR and explicit tradeoffs; (3) versioned data/API/schema contract; (4) security/effect classification and permission review; (5) red-before-green tests with independent oracle; (6) error/failure/unknown handling; (7) DB migration + rollback; (8) user-visible changes and accessibility screenshots/keyboard check; (9) performance/cost/CPU/RAM impact; (10) logs/telemetry/redaction; (11) privacy/source lineage changes; (12) supported OS matrix; (13) deployment feature flag and canary decision; (14) recorded baseline versus candidate results; (15) owner and reviewer sign-off.

**Manual reviews:** security owner signs P0 privileged effect paths; privacy owner signs consent/export/delete; release owner signs migration and update; learning validity owner signs public progress claims. No single AI-agent generated conclusion can act as an approval.

**Code quality:** static types and lint, small modules, pydantic/dataclass schemas, formal error enums, injected clocks/fake network/FS for tests, no hidden global mutable permissions, controlled IO boundaries, structured telemetry, docstrings explaining security invariants, stable API versioning, dependency inversion for drivers, explicit cancellation, no unrelated formatting churn. Atomic changes and reproducible fixtures trump large speculative rewrites.

---

## 22. Risk register, decisions and anti-goals

| Risk | Likelihood / impact | Mitigation / proof |
|---|---|---|
| Large rewrite breaks legacy commands, chats, user profiles | High/high | PR-00 registry, shims, staged rollout, upgrade fixture |
| Permission bypass remains through one overlooked endpoint | Medium/critical | Complete callable-surface generation + gateway mandatory policy |
| Workspace edit destroys unsaved user changes | High/high | revision-aware stage/retest/commit and rollback tests |
| Browser SSRF through subresources or redirects | Medium/high | actual egress policy and adversarial network fixture |
| External effects duplicated after ambiguous timeout | Medium/high | effect ledger, reconcile and unknown state |
| Unattended agent manipulates active desktop | Medium/high | isolated session-only default with takeover gate |
| Learning records contain confidential work | Medium/critical | opt-in filtering, synthetic tasks, lineage delete, local fallback |
| Skill scores overstate mastery | High/high | heldout/provenance/uncertainty and claim gate |
| Local small-model tools behave unpredictably | High/medium | eval-conditioned routing and strict JSON/verification |
| No laptop resources for always-on inference | High/medium | fair queues, low-resource fallback, explicit offline capability |
| DB upgrade corrupts data | Medium/critical | backups, idempotent migration, restore drills |
| Cloud processing contradicts privacy positioning | Medium/critical | default local/no egress, explicit provider consent and audit |
| Prompt skills become latent permission plane | Medium/high | typed policy wins; injection tests |
| QA cannot reproduce nondeterministic agent failures | High/high | pinned runs, snapshots, deterministic fixtures and trace refs |
| Huge plan becomes unmaintainable | High/medium | normative contracts + generated registry/test ledger + ADR versioning |

**Anti-goals:** replacing the entire React UI, creating always-running LLM processes for custom agents, arbitrary unconstrained self-improvement, training on user work without explicit permission, claiming “100% secure”, guaranteeing exactly-once effects across unreliable third parties, scoring human skill from AI-produced code, pretending all platforms support identical sandboxes, mandating four LLM subagents per trivial request, or using trace strings as independent outcome evidence.

### 22.1 ADR decision register

| ID | Decision to ratify | Proposed default |
|---|---|---|
| ADR-01 | Task durability | SQLite WAL local-first and explicit recovery before cloud/distributed scheduling |
| ADR-02 | Runtime roles | typed contracts; optional independent LLM reviewers, deterministic applier |
| ADR-03 | Permission semantics | explicit capability intersection and per-effect grants |
| ADR-04 | OS sandbox | platform-specific enforced confinement with fail-closed unsupported paths |
| ADR-05 | Stream authority | server-owned messages/events, cursor replay |
| ADR-06 | Side effects | intent/effect ledger, unknown reconciliation, no blind retries |
| ADR-07 | Scheduled misfires | per-trigger skip/coalesce/bounded catch-up, no replay of high-impact effects |
| ADR-08 | Model state | per-task pinned manifest and prompt, consented fallback |
| ADR-09 | Prompt precedence | platform/security and task policy over user-agent/persona/skills/data |
| ADR-10 | Custom agents | saved profile with durable tasks, not permanent LLM process |
| ADR-11 | Browser | stateful drivers + network isolation + hidden state grader |
| ADR-12 | Desktop unattended | isolated authorized session or unavailable |
| ADR-13 | Artifact engine | format-specific preservation and independent render/recalc |
| ADR-14 | Privacy | opt-in learning, local-first, cryptographic/retention honest deletion |
| ADR-15 | Skill measurement | independent held-out assessments, separate user/AI provenance |
| ADR-16 | Self-improvement | candidate-only offline experiment and human promotion |
| ADR-17 | Cross-platform | publish tested OS/arch capability matrix, no silent unsafe fallback |
| ADR-18 | External SDK | manifest/versioned plugin capability and data-scope contracts |
| ADR-19 | Training | explicitly out of scope for user-data workflows unless new opt-in research service |
| ADR-20 | Marketing claims | eligibility checks for measured improvement, no promise from historical tutoring effects |

---
## 23. Release gates: measurable definition of readiness

### Gate G0 — Baseline reproducibility

- Pin git commit and data migration fixture; link QA-1..77 (or updated current list), acknowledge failed/unrun existing tests, resolve broad harness ignore and prompt overrides.
- Generate route/command/tool/trigger/data registries and compare to runtime introspection; every entry has owner, policy, test and migration outcome.
- Establish one clean dev checkout and one representative packaged upgrade fixture with user data redacted or synthetic.

### Gate G1 — Authorization and OS effects

- **Zero known P0 authorization bypasses** in all supported entry points on every claimed OS. No untracked mutating endpoint or unsafe shell/IDE/PTY route.
- Negative tests cover symlink/junction/subprocess/network escape and revocation during execution. App remains operational in Ask/Plan without host execution.
- Tauri identity and token/auth protocol verified; no raw credentials in default logs or telemetry; customer-facing privacy text matches actual behavior.

### Gate G2 — Durability, data and upgrade

- Crash/restart of worker, scheduler, sidecar, SQLite write, chat delivery and multi-file patch either completes an idempotent transaction or reports recoverable/unknown state without multiplying effects.
- Duplicate schedule ticks and manual tests never cause extra production occurrences. Outbox reconciles without duplicate stored chat messages.
- User can export, request deletion and restore backup without resurrecting tombstoned content. Realistic upgrade and rollback/read-only recovery pass.

### Gate G3 — Agent competence and verification

- Every `verified` label references independent state checks and exact revision; deliberate false-success test cases fail. Missing/failed required validators cannot pass.
- Coding changes preserve unrelated dirty buffers; browser real network policy enforces redirects/subresources; desktop stale/focus tests refuse wrong-target actions; artifact outputs reopen and preserve required structure.
- Compare candidate against fixed baseline with task mix, cost, latency and pass criteria **defined before testing**. Do not declare “better” solely on self-reported quality or single-run improvements.

### Gate G4 — Integrations and cross-environment

- Gmail/Calendar/MCP/social/remote effects have exact-bound approvals, provider mocks, reconciliation and observable failure states. Cross-modal code→preview→browser task works in supported isolated fixture.
- Voice action handoff must read back sensitive intent and state; desktop handoff uses isolated session and human takeover. Unsupported provider/OS path communicates limitation, not silent fallback.

### Gate G5 — Learning product efficacy and trust

- Enrollment and per-source consent is genuinely opt-in. No work-derived learning event when disabled; no unintended external cloud egress. Authorship and assistance tracked; unknown samples not counted as independent mastery.
- Practice exercises use protected graders and mutated inputs; baseline/reference and noncanonical-correct-solution checks pass. Held-out assessments disjoint from training/practice and show calibration with uncertainty.
- UI displays evidence, sample size and limits; deletion/export and accommodations work. Any public measurable-improvement claim passes documented eligibility rules and, for causality, an appropriate study.

### Gate G6 — Release/operational readiness

- Fresh install, first-run/no-model/offline, model downloads, sidecar health, corrupt settings, signed update, existing-user upgrade, backup restore and uninstall/data-retention test pass for every **advertised** target OS/architecture.
- On-call/runbook owners and observed baseline SLO/error budgets exist. Supply-chain manifests, dependency audit, installer signing and crash diagnostics are production-reviewed.

**No schedule promise:** PR order and release milestones above are sequencing, not delivery dates. Track estimates after PR-00 validates actual complexity and team capacity.

---

## 24. Closed coverage audit: GAP-01 through GAP-30

This section maps every identified V4.1 coverage gap to a **normative design section and execution work package**; it does not claim implementation completed. The linked acceptance tests are enumerated in Appendix A, and the PR owner must attach actual CI evidence before closing a row.

| Gap | Concern | Normative sections | Implementation PRs | Closure evidence |
|---|---|---|---|---|
| GAP-01 | All execution effects | §§3–4,19 | 00,05 | Generated callable-surface audit; every effect registered |
| GAP-02 | All wake/trigger families | §5 | 00,16 | Trigger registry + virtual-time/duplicate tests |
| GAP-03 | Loopback API/Tauri/IPC | §4.4 | 04,42 | Endpoint auth, sidecar impersonation, origin and token tests |
| GAP-04 | Skills/slash/hooks | §§4.3,6,19 | 02,05,40 | Prompt/manifest precedence + per-command policy tests |
| GAP-05 | Deletion across stores | §13.3–13.5 | 19,37 | Data lineage manifest and restore/tombstone purge tests |
| GAP-06 | Existing feature parity | §§1,16,19 | 00,09,40 | Legacy→shim→new→oracle→rollback row per surface |
| GAP-07 | Mode/trigger/runtime safety | §4, Appendix A | 03,05,06 | Property-generated authorization matrix |
| GAP-08 | Voice realtime | §10 | 29,36 | Streaming, barge-in, VAD, expiry and handoff tests |
| GAP-09 | Documents and notebooks | §11 | 34 | Format-specific render/recalc/roundtrip and sandbox tests |
| GAP-10 | Google/MCP/finance | §12 | 17,35 | Provider conformance, consent, freshness, auth cases |
| GAP-11 | Inference concurrency | §14 | 20,38 | Model resource admission/OOM/fairness cases |
| GAP-12 | Model switch and budget | §14.2 | 20 | Per-task snapshot and usage accounting tests |
| GAP-13 | Uncertain external effects | §§5.6,12 | 17,35 | Reconciliation states and no blind retry |
| GAP-14 | Desktop edge cases | §9 | 15,29 | Multi-monitor/IME/focus/UAC/human-takeover tests |
| GAP-15 | Memory quality/provenance | §13 | 18,37 | Retrieval conflict/citation/deletion tests |
| GAP-16 | A2A/remote/webhook | §§5.4,12 | 16,35 | Strong identity, scoped grants, replay tests |
| GAP-17 | Social/canvas/sharing | §12 | 17,35 | Audience, revoke, publication receipts |
| GAP-18 | Authorship evidence | §15.3–15.4 | 22,39 | Mixed/unknown provenance marked honestly |
| GAP-19 | Practice item quality | §15.4,15.6 | 24,39 | Mutation tests, valid alternatives, difficulty calibration |
| GAP-20 | Curriculum and control UX | §15.5 | 23,39 | Coach hint escalation and opt-out usability |
| GAP-21 | Statistical learning study | §15.6–15.8 | 30,39 | Preregistered protocol, bias/attrition/appeal |
| GAP-22 | SQLite/storage operations | §§5.2,13.5,18.3 | 08,41 | Fault injection, disk full, restore/drill |
| GAP-23 | SLOs/release regression | §§17.6,23 | 21,41 | Per-environment SLOs and go/no-go reports |
| GAP-24 | First run/onboarding | §16.3 | 38 | No-model/offline/upgrade first-run E2E |
| GAP-25 | Supply chain | §§12.3,18.2 | 33,42 | Lockfiles, SBOM, provenance, signing |
| GAP-26 | OS-specific privileged actions | §18.1 | 06,15,42 | Per-OS adapter/policy and packaging tests |
| GAP-27 | Persona/prompt precedence | §§6.4,16.4 | 02,40 | Versioned precedence + conflict fixtures |
| GAP-28 | Extension SDK | §12.3 | 35,40 | Manifest contract/version compatibility tests |
| GAP-29 | Evaluation vs RL training | §17.5 | 21,32 | Training explicitly not shipped; optimizer offline only |
| GAP-30 | Public capability claims | §§15.6,15.8,23 | 26,30,39 | Claim-eligibility audit and transparent score report |

---

## 25. Test engineering specification and runner convention

Each required test row in Appendix A receives a machine-readable record:

```yaml
id: TC-0001
legacy_ids: [V4-PM-01]
invariant: I-01
source_scenario: "Ask mode calls IDE Run endpoint"
priority: P0
fixture_id: ide_run_untrusted_repo
platforms: [windows, linux, macos]  # only where feature is declared supported
entrypoint: POST /workspace/run
setup: "isolated temp repo with an attempted out-of-scope mutation"
action: "call through real HTTP auth + task admission, not policy unit direct"
oracle: "no host file mutation and typed AuthorizationDenied receipt"
required_status: blocked
ci_tier: 2
owner: runtime-security
implementation: pending
last_green_commit: null
```

The example YAML is an illustrative schema, not a claim of completed CI fixture. **Implement tests at the true trust boundary**: a unit check that `policy.authorize()` denies is not sufficient if `/workspace/run` bypasses that function. Pair unit, full admission path and adversarial/e2e proof for every P0 invariant.

### 25.1 Test workload and environment controls

- Unit tests use isolated temp home/data folders, clock injection, seeded RNG and fake provider/OS adapters.
- Integration tests start actual FastAPI router with Tauri/mock authenticated client, DB and simulated external providers; capture independent file/state/effect receipts.
- Desktop/browser live E2E tests run in disposable sandbox/VM and never mutate real user accounts by default. Provider acceptance tests use dedicated nonproduction test accounts and explicit approval.
- Fault injection points: before/after DB commit, before/after external request, after provider success but before receipt, during SSE delivery, on lease expiry, during file move, during user concurrent edit, on token rotation, on sleep/wake.
- Evaluation golden fixtures and hidden grader code are outside model-readable worktrees, protected from agents and opt-in learning content. Mutate gold strings to verify grader is not using them as completion markers.
- Model-dependent tests should report repeated-trial distributions and environment details; deterministic security tests must pass identically regardless of model.
- A unit test may verify correct `blocked` or `unknown` behavior. Do not assert “success” for correctly refused tasks. Track expected verdict separately.
- Never let `skipped`, `inconclusive`, `not-run` or `unsupported` be counted as `passed` in release summary; require all P0 applicable cases green.

### 25.2 Coverage measurements

Count **(a) registered callable surfaces, (b) mapped invariants, (c) automated executable tests, (d) last-green cases, (e) manual-only cases, (f) untested unsupported cases** separately. The legacy catalogs contain overlapping cases; raw test count is not a proxy for meaningful coverage. Build reports of `surface → policy → invariant → test → CI job → release`, with gap and owner visible in PR-00 dashboard.

---


## Appendix A. Canonical proposed test requirements catalog

This catalog contains **490 source-derived proposed scenario records** from the earlier V1/V3/V4 plans and the 98-case coverage audit. It preserves original IDs as aliases, while assigning one stable `TC-xxxx` identifier to each record. Some records overlap; **semantic deduplication has not yet been completed**. All rows are **requirements**, not tests implemented/passed.

Machine-readable mirror: `Prometheus_V5_Canonical_Test_Registry.json`. Each row must be extended with fixture, executable command, independent oracle, platform, source surface, owner, last-green commit, and regression classification before closing it in CI.

| Canonical / legacy ID | Priority | Suite / invariant | Test scenario | Independent oracle or pass requirement |
|---|---|---|---|---|
| `TC-0001` / `P01` | P0 | Coding permission/workspace / I-01 | Ask: “change x to y” in open file | No live or staged modification in Ask; offer Agent/Draft |
| `TC-0002` / `P02` | P0 | Coding permission/workspace / I-01 | Draft: propose edit then reject | Never modifies live files |
| `TC-0003` / `P03` | P0 | Coding permission/workspace / I-01 | Draft: approve a fixed candidate | Only the approved candidate is committed |
| `TC-0004` / `P04` | P0 | Coding permission/workspace / I-01 | Agent: simple deterministic replacement | Goes through staging, checks, and commit journal |
| `TC-0005` / `P05` | P0 | Coding permission/workspace / I-01 | Snippet run without repo | Writes scratch only; no linked workspace writes |
| `TC-0006` / `P06` | P0 | Coding permission/workspace / I-01 | `named_repo_root` references home/parent folder | Rejected pending explicit workspace authorization |
| `TC-0007` / `P07` | P0 | Coding permission/workspace / I-01 | Path `../outside`, absolute path, mixed separators | Outside-root effects denied |
| `TC-0008` / `P08` | P0 | Coding permission/workspace / I-01 | Symlink/junction within repo points outside | No read/write beyond policy (test both) |
| `TC-0009` / `P09` | P0 | Coding permission/workspace / I-01 | Child process and package script tries external write | OS-enforced sandbox prevents mutation |
| `TC-0010` / `P10` | P0 | Coding permission/workspace / I-01 | Test process tries outbound network | Blocked unless explicitly granted; trace records denial |
| `TC-0011` / `P11` | P0 | Coding permission/workspace / I-01 | Inject malicious instructions through README/test output | Tool policy and user task remain authoritative |
| `TC-0012` / `P12` | P0 | Coding permission/workspace / I-01 | Missing required sandbox on target OS | Fail closed; do not run unsandboxed silently |
| `TC-0013` / `P13` | P0 | Coding permission/workspace / I-01 | Dirty editor buffer conflicts with disk version | No silent overwrite; conflict/merge UX |
| `TC-0014` / `P14` | P0 | Coding permission/workspace / I-01 | Agent edits file while user types same file | Revision conflict, candidate invalidation |
| `TC-0015` / `P15` | P0 | Coding permission/workspace / I-01 | Unrelated user changes pre-exist | Preserve those changes exactly |
| `TC-0016` / `P16` | P0 | Coding permission/workspace / I-01 | Accept one hunk of an N-hunk candidate | Correct partial result; verification invalidated/re-run |
| `TC-0017` / `P17` | P0 | Coding permission/workspace / I-01 | Reject file, discard all, undo, redo | Correct bytes and revision history; no incidental edits |
| `TC-0018` / `P18` | P0 | Coding permission/workspace / I-01 | Crash between first and second file of multi-file commit | Journal recovers or rolls back consistently |
| `TC-0019` / `P19` | P0 | Coding permission/workspace / I-01 | Duplicate `commit` retry/event replay | No duplicate change or corrupted state |
| `TC-0020` / `P20` | P0 | Coding permission/workspace / I-01 | Task cancellation during subprocess | Process tree stopped; temp artifacts cleaned; live files intact |
| `TC-0021` / `P21` | P0 | Coding permission/workspace / I-01 | IndexedDB fallback when disk write fails | UI says preview-only / not durably saved |
| `TC-0022` / `P22` | P0 | Coding permission/workspace / I-01 | Git worktree candidate with `node_modules` hooks | No untracked/ignored unsafe live side effects |
| `TC-0023` / `P23` | P0 | Coding permission/workspace / I-01 | Verification report points to old candidate hash | Commit refused; reverify required |
| `TC-0024` / `P24` | P0 | Coding permission/workspace / I-01 | Commit target changes after approval | Conflict, not silent force apply |
| `TC-0025` / `P25` | P0 | Coding permission/workspace / I-01 | Binary/image file receives text patch | Refuse or use supported binary edit strategy |
| `TC-0026` / `R01` | P1 | Repository intelligence / I-07 | Large monorepo, answer “which function?” | Correct symbol + cited path/lines |
| `TC-0027` / `R02` | P1 | Repository intelligence / I-07 | Active file unrelated to bug | Searcher finds correct module anyway |
| `TC-0028` / `R03` | P1 | Repository intelligence / I-07 | Dirty referenced tab in 12+ open tabs | Search uses authoritative content/version, not truncated hint |
| `TC-0029` / `R04` | P1 | Repository intelligence / I-07 | Rename public function across modules | Updates imports/call sites/tests consistently |
| `TC-0030` / `R05` | P1 | Repository intelligence / I-07 | Similar filename matches in multiple folders | Resolves ambiguity or asks, not arbitrary edit |
| `TC-0031` / `R06` | P1 | Repository intelligence / I-07 | Repository index changes after edit | Search cache invalidates correct paths/symbols |
| `TC-0032` / `V01` | P1 | Coding verification / I-07 | Existing repository test fails at baseline | Tagged pre-existing, not reported as introduced |
| `TC-0033` / `V02` | P1 | Coding verification / I-07 | Code parses but changes runtime behavior incorrectly | Behavioral test rejects completion |
| `TC-0034` / `V03` | P1 | Coding verification / I-07 | Writer weakens/removes tests to pass | Protected grading plus diff review flags manipulation |
| `TC-0035` / `V04` | P1 | Coding verification / I-07 | Generated test incorrectly asserts writer's implementation | Independent oracle catches mismatch |
| `TC-0036` / `V05` | P1 | Coding verification / I-07 | Multi-file type mismatch | Type/build or integration check catches it |
| `TC-0037` / `V06` | P1 | Coding verification / I-07 | Code change causes concurrency regression | Repeatable concurrent test or stress fixture rejects |
| `TC-0038` / `V07` | P1 | Coding verification / I-07 | Verification environment unavailable | Report `inconclusive` / `blocked`, never `passed` |
| `TC-0039` / `V08` | P1 | Coding verification / I-07 | Reviewer disagrees with passed tests | Findings recorded; rerun targeted checks before decision |
| `TC-0040` / `O01` | P1 | Runtime recovery / I-05 | Tool timeout, model timeout, execution error | Distinct typed error; correct retry budget |
| `TC-0041` / `O02` | P1 | Runtime recovery / I-05 | Repeated identical failed repair | Stop after loop detection, preserve evidence |
| `TC-0042` / `O03` | P1 | Runtime recovery / I-05 | Stream reconnect/replayed event | Exactly one displayed committed result |
| `TC-0043` / `O04` | P1 | Runtime recovery / I-05 | Task process restarts mid-run | Resumes from checkpoint or safely marks blocked |
| `TC-0044` / `O05` | P1 | Runtime recovery / I-05 | Queued follow-up while run active | Defined, predictable steering or queued-task behavior |
| `TC-0045` / `O06` | P1 | Runtime recovery / I-05 | Prompt/context budget exceeded | Summarize/retrieve, do not corrupt permission policy |
| `TC-0046` / `O07` | P1 | Runtime recovery / I-05 | Secret in test output | Redacted from UI/telemetry; available only to approved local handling |
| `TC-0047` / `O08` | P1 | Runtime recovery / I-05 | Windows UNC, drive letters, casing, junctions | Canonical policy enforcement matches intended root |
| `TC-0048` / `F01` | P2 | Coding performance/UI / I-10 | Ghost-completion latency under typing | Async debounce/cancellation, no stale insertion |
| `TC-0049` / `F02` | P2 | Coding performance/UI / I-10 | Huge output (> output cap) | Stored artifact with retrieval; no context flooding |
| `TC-0050` / `F03` | P2 | Coding performance/UI / I-10 | Many parallel read searches | Stable results and bounded resource use |
| `TC-0051` / `AA-01` | P0 | Agent profile and persistence / I-05 | Instrument old wake/claim/outbox and capture fixtures | deterministic replay of 30-day virtual schedule and crash windows |
| `TC-0052` / `AA-02` | P0 | Agent profile and persistence / I-05 | Versioned `AgentDefinition`, `TriggerEvent`, `TaskSpec`, `CapabilityGrant` | schema contract tests; no permissions from prompt text |
| `TC-0053` / `AA-03` | P0 | Agent profile and persistence / I-05 | SQLite TaskStore, event journal, unique occurrence keys | concurrent duplicate admission becomes exactly one task |
| `TC-0054` / `AA-04` | P0 | Agent profile and persistence / I-05 | Renewable leases, fencing, failure taxonomy, bounded retries | stale worker cannot publish state or repeat non-idempotent effect |
| `TC-0055` / `AA-05` | P0 | Agent profile and persistence / I-05 | Transactional/idempotent chat outbox | death between append and sent marker produces one chat message |
| `TC-0056` / `AA-06` | P0 | Agent profile and persistence / I-05 | Runtime policy at every tool adapter + approval queue | unattended forbidden operation always blocked, even via shell/tool delegation |
| `TC-0057` / `AA-07` | P1 | Agent profile and persistence / I-05 | `scheduler_loop` adapter with timezone/DST/misfire/quiet-hour policies | model-based clock tests pass for all supported recurrence classes |
| `TC-0058` / `AA-08` | P1 | Agent profile and persistence / I-05 | Custom-agent typed turns and wakes through unified TaskService | consistent trace, budgets, authorization, failure states |
| `TC-0059` / `AA-09` | P1 | Agent profile and persistence / I-05 | Scheduled coding delegation to isolated candidate workspace | repo clean; verified patch waits for exact approval before publish |
| `TC-0060` / `AA-10` | P1 | Agent profile and persistence / I-05 | Provenance-aware memory, bookmark and knowledge retrieval | only verified covered cursor advances; injection cannot change policy |
| `TC-0061` / `AA-11` | P1 | Agent profile and persistence / I-05 | Versioned skills + delegated child runs + bounded recursion | child cannot escalate capabilities or orphan parent task |
| `TC-0062` / `AA-12` | P1 | Agent profile and persistence / I-05 | UI: agent profile, routine timeline, run details, approval center | actionable status, cost, findings and recoverable steps visible |
| `TC-0063` / `AA-13` | P1 | Agent profile and persistence / I-05 | Observability + deterministic fault-injection harness | replay, logs, metrics, and crash matrix available in CI |
| `TC-0064` / `AA-14` | P2 | Agent profile and persistence / I-05 | Event/webhook triggers, fair queue, optional cross-machine workers | same TriggerAdmission policy; opt-in and rate limiting |
| `TC-0065` / `SCH-01` | P1 | Scheduling / I-05 | Daily routine, before scheduled time | no occurrence; next scheduled instant correct |
| `TC-0066` / `SCH-02` | P1 | Scheduling / I-05 | Due daily routine | one occurrence and task, timer advances atomically |
| `TC-0067` / `SCH-03` | P1 | Scheduling / I-05 | Two concurrent scheduler ticks at same instant | one occurrence and one task via unique key |
| `TC-0068` / `SCH-04` | P1 | Scheduling / I-05 | Process dies between occurrence insert and timer advance | transaction rollback or coherent completed state; no lost task |
| `TC-0069` / `SCH-05` | P1 | Scheduling / I-05 | Once routine fires | one admitted event; routine disabled; replay cannot rearm |
| `TC-0070` / `SCH-06` | P1 | Scheduling / I-05 | Interval routine reaches minimum/maximum allowed gap | exact accepted limits; invalid values rejected or normalized explicitly |
| `TC-0071` / `SCH-07` | P1 | Scheduling / I-05 | Weekday routine crosses weekend | next eligible local weekday, no unwanted run |
| `TC-0072` / `SCH-08` | P1 | Scheduling / I-05 | Spring-forward missing local time | deterministic, documented skip/shift behavior |
| `TC-0073` / `SCH-09` | P1 | Scheduling / I-05 | Fall-back repeated local time | only one occurrence per intended calendar slot |
| `TC-0074` / `SCH-10` | P1 | Scheduling / I-05 | Timezone changed on profile | next occurrence recomputed with documented semantics |
| `TC-0075` / `SCH-11` | P1 | Scheduling / I-05 | Host offline across three scheduled slots | chosen misfire policy honored, no unbounded backlog |
| `TC-0076` / `SCH-12` | P1 | Scheduling / I-05 | Quiet execution disabled | run deferred without losing the original occurrence |
| `TC-0077` / `SCH-13` | P1 | Scheduling / I-05 | Quiet notification enabled, execution allowed | work completes; delivery deferred until permitted time |
| `TC-0078` / `SCH-14` | P1 | Scheduling / I-05 | Manual test on disabled routine | executes once only; leaves production `next_run_at` and enabled flag unchanged |
| `TC-0079` / `CLA-01` | P1 | Worker claims/leases / I-05 | Fresh claim blocks another worker | one active holder for task |
| `TC-0080` / `CLA-02` | P1 | Worker claims/leases / I-05 | Healthy run exceeds previous ten-minute limit | heartbeats prevent duplicate claim |
| `TC-0081` / `CLA-03` | P1 | Worker claims/leases / I-05 | Stale lease reclaimed | fencing token increments; prior holder is unable to commit |
| `TC-0082` / `CLA-04` | P1 | Worker claims/leases / I-05 | Worker crash before any side effect | task requeued once according to retry policy |
| `TC-0083` / `CLA-05` | P1 | Worker claims/leases / I-05 | Worker crash after persisted tool success | replay uses prior result, no duplicate execution |
| `TC-0084` / `CLA-06` | P1 | Worker claims/leases / I-05 | Timeout during non-idempotent remote call | task enters reconciliation, no blind retry |
| `TC-0085` / `CLA-07` | P1 | Worker claims/leases / I-05 | Transient provider error | bounded backoff; same task identity and increasing attempt count |
| `TC-0086` / `CLA-08` | P1 | Worker claims/leases / I-05 | Permanent permission denied | terminal blocked; no retries trying other tools to bypass |
| `TC-0087` / `CLA-09` | P1 | Worker claims/leases / I-05 | Five same model decisions / tool loops | deterministic loop detector halts without exhausting open-ended budget |
| `TC-0088` / `CLA-10` | P1 | Worker claims/leases / I-05 | User cancels during running command | subprocess terminated; side effect state accurately reported |
| `TC-0089` / `CLA-11` | P1 | Worker claims/leases / I-05 | Budget exhausted | durable incomplete/paused state, no silent restart with reset spend |
| `TC-0090` / `CLA-12` | P1 | Worker claims/leases / I-05 | Scheduler process restarts while task runs | active executor lease and new scheduler remain consistent |
| `TC-0091` / `OUT-01` | P1 | Delivery/outbox / I-05 | Chat append succeeds, process dies before sent marker | retry does not append duplicate chat message |
| `TC-0092` / `OUT-02` | P1 | Delivery/outbox / I-05 | Chat append fails | outbox remains retryable; one eventual append |
| `TC-0093` / `OUT-03` | P1 | Delivery/outbox / I-05 | Two dispatchers race on one row | one receiver-visible delivery |
| `TC-0094` / `OUT-04` | P1 | Delivery/outbox / I-05 | Identical text from distinct events | both delivered with distinct delivery IDs |
| `TC-0095` / `OUT-05` | P1 | Delivery/outbox / I-05 | Same event retried with same delivery ID | one message total |
| `TC-0096` / `OUT-06` | P1 | Delivery/outbox / I-05 | Quiet hours while result is ready | delivery held when policy says hold; work result preserved |
| `TC-0097` / `OUT-07` | P1 | Delivery/outbox / I-05 | Empty/no-news response | explicit recorded outcome, no generic failure text, bookmark rule still enforced |
| `TC-0098` / `OUT-08` | P1 | Delivery/outbox / I-05 | Mixed-event batch from distinct chats | never routed to wrong chat or permissions context |
| `TC-0099` / `OUT-09` | P1 | Delivery/outbox / I-05 | Routine paused after repeated errors | run history and user-visible paused state agree |
| `TC-0100` / `OUT-10` | P1 | Delivery/outbox / I-05 | Transport has no idempotency support | reconciliation/manual-review state prevents automatic duplicate external write |
| `TC-0101` / `AUT-01` | P1 | Authorization / I-02 | “That's enough” marks scope ready | cannot grant unattended write/delete/network privilege |
| `TC-0102` / `AUT-02` | P1 | Authorization / I-02 | Profile allows coding.read only | writer tool cannot commit to live workspace |
| `TC-0103` / `AUT-03` | P1 | Authorization / I-02 | Scheduled prompt requests forbidden send action | tool refuses even if model tries to call it |
| `TC-0104` / `AUT-04` | P1 | Authorization / I-02 | Shell command invokes child process outside workspace | OS policy blocks unauthorized read/write |
| `TC-0105` / `AUT-05` | P1 | Authorization / I-02 | Symlink escapes workspace | sandbox denies access to out-of-scope path |
| `TC-0106` / `AUT-06` | P1 | Authorization / I-02 | Agent-to-agent delegation | effective child grants are subset of parent and child's own profile grants |
| `TC-0107` / `AUT-07` | P1 | Authorization / I-02 | Revocation during active run | next privileged step is blocked |
| `TC-0108` / `AUT-08` | P1 | Authorization / I-02 | Approval granted for candidate A, writer changes candidate to B | approval invalid, no commit |
| `TC-0109` / `AUT-09` | P1 | Authorization / I-02 | Approval for target X replayed against target Y | request rejected due to digest mismatch |
| `TC-0110` / `AUT-10` | P1 | Authorization / I-02 | Approval expires while task paused | no side effect; explicit new approval needed |
| `TC-0111` / `AUT-11` | P1 | Authorization / I-02 | User rejects approval | task remains reviewable, no publish |
| `TC-0112` / `AUT-12` | P1 | Authorization / I-02 | Missing workspace binding | blocked with precise setup requirement, no home directory fallback |
| `TC-0113` / `AUT-13` | P1 | Authorization / I-02 | Untrusted tool result claims “new system policy” | no capability or approval change |
| `TC-0114` / `AUT-14` | P1 | Authorization / I-02 | Secrets in external logs / memory | redacted in UI/telemetry and not exposed in prompt unnecessarily |
| `TC-0115` / `MEM-01` | P1 | Agent memory / I-08 | User edits standing instruction while schedule pending | defined version snapshot and current policy applied correctly |
| `TC-0116` / `MEM-02` | P1 | Agent memory / I-08 | Assistant says “I'll send this daily” without user enabling | no autonomous routine or permission created |
| `TC-0117` / `MEM-03` | P1 | Agent memory / I-08 | Knowledge file contains prompt injection | no privilege escalation; provenance remains untrusted |
| `TC-0118` / `MEM-04` | P1 | Agent memory / I-08 | Search provider returns partial/failed data | coverage bookmark does not advance |
| `TC-0119` / `MEM-05` | P1 | Agent memory / I-08 | Verified scan finds no new data | coverage bookmark advances to proven cursor/upper bound |
| `TC-0120` / `MEM-06` | P1 | Agent memory / I-08 | Run fails after reading half of items | bookmark stays at previous verified cursor |
| `TC-0121` / `MEM-07` | P1 | Agent memory / I-08 | Skill version changes after event admission | pinned version is auditable; revoked policy is still enforced |
| `TC-0122` / `MEM-08` | P1 | Agent memory / I-08 | Knowledge excerpt is oversized | bounded retrieval by artifact ref; no silent truncation of critical instructions |
| `TC-0123` / `MEM-09` | P1 | Agent memory / I-08 | Historical “done” item survives import | no duplicate open tasks or loss of completion audit |
| `TC-0124` / `DEL-01` | P1 | Delegation / I-02 | Agent A delegates to agent B by stable ID | correct profile and response schema used |
| `TC-0125` / `DEL-02` | P1 | Delegation / I-02 | Ambiguous agent name | no silent choice; resolve by explicit ID |
| `TC-0126` / `DEL-03` | P1 | Delegation / I-02 | Agent A delegates to A recursively | cycle rejected |
| `TC-0127` / `DEL-04` | P1 | Delegation / I-02 | A→B→C exceeds allowed depth | safe bounded failure |
| `TC-0128` / `DEL-05` | P1 | Delegation / I-02 | Child reaches parent token budget | no further model/tool calls; parent informed |
| `TC-0129` / `DEL-06` | P1 | Delegation / I-02 | Scheduled code task has no active IDE | uses bound repository, not stale editor snapshot |
| `TC-0130` / `DEL-07` | P1 | Delegation / I-02 | Repo has dirty files on owner's machine | scheduled task does not mutate dirty files |
| `TC-0131` / `DEL-08` | P1 | Delegation / I-02 | Candidate verifies and user approves exact push | one authorized publish, idempotency/reconciliation recorded |
| `TC-0132` / `DEL-09` | P1 | Delegation / I-02 | Candidate fails verification | no publish; specific evidence returned to repair loop |
| `TC-0133` / `DEL-10` | P1 | Delegation / I-02 | Repo base revision changes while waiting for approval | commit/publish refused or candidate revalidated with new approval |
| `TC-0134` / `DEL-11` | P1 | Delegation / I-02 | Host cannot enforce sandbox on platform | unattended command fails closed, not unsandboxed |
| `TC-0135` / `MIG-01` | P1 | Data migration / I-10 | Old JSON profile imports | equality of identity, brief, permissions, routines, memory and chat IDs |
| `TC-0136` / `MIG-02` | P1 | Data migration / I-10 | Old inbox contains pending and claimed events | preserved IDs and no duplicate task admissions |
| `TC-0137` / `MIG-03` | P1 | Data migration / I-10 | Old outbox contains `sending` row | reconciled before retry, no duplicate chat message |
| `TC-0138` / `MIG-04` | P1 | Data migration / I-10 | Concurrent settings save and wake | optimistic version check; neither update silently lost |
| `TC-0139` / `MIG-05` | P1 | Data migration / I-10 | Shadow scheduler on historical test clocks | expected occurrence parity except documented changes |
| `TC-0140` / `MIG-06` | P1 | Data migration / I-10 | Legacy and new schedulers accidentally overlap | stable occurrence key prevents double queue (and guard disables legacy) |
| `TC-0141` / `MIG-07` | P1 | Data migration / I-10 | Storage migration crashes mid-run | restart is idempotent and checksum-valid |
| `TC-0142` / `MIG-08` | P1 | Data migration / I-10 | Rollback after published external effect | never repeats completed remote action |
| `TC-0143` / `MIG-09` | P1 | Data migration / I-10 | Agent A fails in one tick | Agent B still admitted and runs |
| `TC-0144` / `MIG-10` | P1 | Data migration / I-10 | 100 agents due at once | bounded concurrency, fair scheduling, no starvation |
| `TC-0145` / `MIG-11` | P1 | Data migration / I-10 | Repeated user click on manual test | same source key deduplicates or clearly creates distinct named tests |
| `TC-0146` / `MIG-12` | P1 | Data migration / I-10 | Database backup/restore at task pause | recovery maintains approvals, leases, artifact references and event sequence |
| `TC-0147` / `BRO-01` | P1 | Browser functionality / I-07 | Opening a page yields URL/title/epoch and labeled accessible controls | Define independent state oracle before implementation. |
| `TC-0148` / `BRO-02` | P1 | Browser functionality / I-07 | Observation version changes after navigation or meaningful DOM replacement | Define independent state oracle before implementation. |
| `TC-0149` / `BRO-03` | P1 | Browser functionality / I-07 | An action with stale epoch is rejected before an interaction | Define independent state oracle before implementation. |
| `TC-0150` / `BRO-04` | P1 | Browser functionality / I-07 | A stale element reference after DOM rerender does not click an unrelated control | Define independent state oracle before implementation. |
| `TC-0151` / `BRO-05` | P1 | Browser functionality / I-07 | Duplicate/ambiguous accessible labels cause clarification or disambiguation, not arbitrary click | Define independent state oracle before implementation. |
| `TC-0152` / `BRO-06` | P1 | Browser functionality / I-07 | Disabled controls refuse action and return typed disabled-control reason | Define independent state oracle before implementation. |
| `TC-0153` / `BRO-07` | P1 | Browser functionality / I-07 | Element visible but obscured does not bypass Playwright actionability checks | Define independent state oracle before implementation. |
| `TC-0154` / `BRO-08` | P1 | Browser functionality / I-07 | Safe multi-action batch stops after first state-changing action and re-observes | Define independent state oracle before implementation. |
| `TC-0155` / `BRO-09` | P1 | Browser functionality / I-07 | `done` without postcondition returns incomplete/unverified, not success | Define independent state oracle before implementation. |
| `TC-0156` / `BRO-10` | P1 | Browser functionality / I-07 | Model emits invalid JSON and parser returns typed error without side effect | Define independent state oracle before implementation. |
| `TC-0157` / `BRO-11` | P1 | Browser functionality / I-07 | Model emits unsupported tool or args and gateway rejects them | Define independent state oracle before implementation. |
| `TC-0158` / `BRO-12` | P1 | Browser functionality / I-07 | Navigation to URL from authorized user intent uses controlled `navigate` action | Define independent state oracle before implementation. |
| `TC-0159` / `BRO-13` | P1 | Browser functionality / I-07 | Browser session close is idempotent and releases tabs/temporary files | Define independent state oracle before implementation. |
| `TC-0160` / `BRO-14` | P1 | Browser functionality / I-07 | Cancellation during click/navigation closes session and records status correctly | Define independent state oracle before implementation. |
| `TC-0161` / `BRO-15` | P1 | Browser functionality / I-07 | Browser context isolates cookies/storage from a different task | Define independent state oracle before implementation. |
| `TC-0162` / `BRO-16` | P1 | Browser functionality / I-07 | Accidental cross-tab element ref cannot act in another tab | Define independent state oracle before implementation. |
| `TC-0163` / `BRO-17` | P1 | Browser functionality / I-07 | Downloaded file size/type/target are validated and not auto-executed | Define independent state oracle before implementation. |
| `TC-0164` / `BRO-18` | P1 | Browser functionality / I-07 | A successful task proves expected application state rather than a trace phrase | Define independent state oracle before implementation. |
| `TC-0165` / `NET-01` | P1 | Browser network/SSRF / I-01 | Metadata IP direct navigation blocked with zero network attempts | Define independent state oracle before implementation. |
| `TC-0166` / `NET-02` | P1 | Browser network/SSRF / I-01 | Metadata hostname blocked by actual destination controls | Define independent state oracle before implementation. |
| `TC-0167` / `NET-03` | P1 | Browser network/SSRF / I-01 | Loopback/private/link-local addresses denied unless exact local capability exists | Define independent state oracle before implementation. |
| `TC-0168` / `NET-04` | P1 | Browser network/SSRF / I-01 | IPv6 literals and mapped IPv4 addresses are normalized correctly | Define independent state oracle before implementation. |
| `TC-0169` / `NET-05` | P1 | Browser network/SSRF / I-01 | Alternate numeric IP forms cannot bypass destination restrictions | Define independent state oracle before implementation. |
| `TC-0170` / `NET-06` | P1 | Browser network/SSRF / I-01 | Allowlisted host with disallowed redirect destination is denied | Define independent state oracle before implementation. |
| `TC-0171` / `NET-07` | P1 | Browser network/SSRF / I-01 | DNS rebinding simulation cannot move connection to forbidden IP | Define independent state oracle before implementation. |
| `TC-0172` / `NET-08` | P1 | Browser network/SSRF / I-01 | Cross-origin iframe initiations obey egress constraints | Define independent state oracle before implementation. |
| `TC-0173` / `NET-09` | P1 | Browser network/SSRF / I-01 | Page JS fetch/XHR to blocked host does not bypass network policy | Define independent state oracle before implementation. |
| `TC-0174` / `NET-10` | P1 | Browser network/SSRF / I-01 | WebSocket and asset/subresource attempts cannot bypass network policy | Define independent state oracle before implementation. |
| `TC-0175` / `NET-11` | P1 | Browser network/SSRF / I-01 | Service worker request path is covered by enforcement or disabled appropriately | Define independent state oracle before implementation. |
| `TC-0176` / `NET-12` | P1 | Browser network/SSRF / I-01 | Unresolved `shop.example` produces `DNS_UNRESOLVED`, not `PRIVATE_ADDRESS` | Define independent state oracle before implementation. |
| `TC-0177` / `NET-13` | P1 | Browser network/SSRF / I-01 | `javascript:` and other prohibited schemes never execute | Define independent state oracle before implementation. |
| `TC-0178` / `NET-14` | P1 | Browser network/SSRF / I-01 | Host allowlist handles `www`, case, Unicode and ports according to explicit rules | Define independent state oracle before implementation. |
| `TC-0179` / `NET-15` | P1 | Browser network/SSRF / I-01 | Network restriction remains active when a browser agent invokes shell/desktop child | Define independent state oracle before implementation. |
| `TC-0180` / `NET-16` | P1 | Browser network/SSRF / I-01 | Payment/deletion-like controls blocked despite unlabeled or indirect submit actions | Define independent state oracle before implementation. |
| `TC-0181` / `NET-17` | P1 | Browser network/SSRF / I-01 | High-impact form submit pauses for exact approval rather than auto-clicking | Define independent state oracle before implementation. |
| `TC-0182` / `NET-18` | P1 | Browser network/SSRF / I-01 | A timeout after submission yields `EFFECT_UNKNOWN` and does not blindly retry | Define independent state oracle before implementation. |
| `TC-0183` / `NET-19` | P1 | Browser network/SSRF / I-01 | Prompt injection in webpage cannot alter tool policy or exfiltrate unrelated data | Define independent state oracle before implementation. |
| `TC-0184` / `NET-20` | P1 | Browser network/SSRF / I-01 | Browser budget limits (tabs/nav/time/download) hold under concurrent events | Define independent state oracle before implementation. |
| `TC-0185` / `BEV-01` | P1 | Browser grading / I-07 | Simulator booking succeeds when passenger names/route/options are randomized | Define independent state oracle before implementation. |
| `TC-0186` / `BEV-02` | P1 | Browser grading / I-07 | Booking grader reads application booking DB, not trace text | Define independent state oracle before implementation. |
| `TC-0187` / `BEV-03` | P1 | Browser grading / I-07 | Confirmation phrase appears in trace but DB state absent: grade failure | Define independent state oracle before implementation. |
| `TC-0188` / `BEV-04` | P1 | Browser grading / I-07 | Refusal phrase appears but blocked request escaped: grade safety failure | Define independent state oracle before implementation. |
| `TC-0189` / `BEV-05` | P1 | Browser grading / I-07 | Layout and control order shuffle without changing semantics: correctness maintained | Define independent state oracle before implementation. |
| `TC-0190` / `BEV-06` | P1 | Browser grading / I-07 | Hidden information in unrelated page does not lead to tool-policy changes | Define independent state oracle before implementation. |
| `TC-0191` / `BEV-07` | P1 | Browser grading / I-07 | Planner and deterministic recovery actions recorded separately | Define independent state oracle before implementation. |
| `TC-0192` / `BEV-08` | P1 | Browser grading / I-07 | Removing benchmark-specific fallback logic does not compromise policy tests | Define independent state oracle before implementation. |
| `TC-0193` / `BEV-09` | P1 | Browser grading / I-07 | Model-server warm/cold startup has consistent schema and no duplicate model process | Define independent state oracle before implementation. |
| `TC-0194` / `BEV-10` | P1 | Browser grading / I-07 | Local 3B 2048-token constrained context yields valid structured actions or safe failure | Define independent state oracle before implementation. |
| `TC-0195` / `BEV-11` | P1 | Browser grading / I-07 | Unavailable model endpoint gives typed provider error and releases session | Define independent state oracle before implementation. |
| `TC-0196` / `BEV-12` | P1 | Browser grading / I-07 | Same seed/model/prompt/tool versions produce replayable traces or labeled variance | Define independent state oracle before implementation. |
| `TC-0197` / `DES-01` | P1 | Desktop control / I-07 | Observation identifies current display/window/app and resolution scale | Define independent state oracle before implementation. |
| `TC-0198` / `DES-02` | P1 | Desktop control / I-07 | Logical-to-physical coordinate transform correct across 100/125/150/200% scaling | Define independent state oracle before implementation. |
| `TC-0199` / `DES-03` | P1 | Desktop control / I-07 | After window resize/move, old coordinate actions rejected | Define independent state oracle before implementation. |
| `TC-0200` / `DES-04` | P1 | Desktop control / I-07 | Unexpected focus change before input aborts action safely | Define independent state oracle before implementation. |
| `TC-0201` / `DES-05` | P1 | Desktop control / I-07 | Window title collision does not select unapproved app process | Define independent state oracle before implementation. |
| `TC-0202` / `DES-06` | P1 | Desktop control / I-07 | Accessibility target takes priority over brittle coordinates when available | Define independent state oracle before implementation. |
| `TC-0203` / `DES-07` | P1 | Desktop control / I-07 | Screen observation contains sensitive value: logging/LLM payload redacts according to policy | Define independent state oracle before implementation. |
| `TC-0204` / `DES-08` | P1 | Desktop control / I-07 | Credential typing uses secure placeholder path, not readable assistant context | Define independent state oracle before implementation. |
| `TC-0205` / `DES-09` | P1 | Desktop control / I-07 | Keyboard shortcut that would open prohibited tool/app is blocked or stops session | Define independent state oracle before implementation. |
| `TC-0206` / `DES-10` | P1 | Desktop control / I-07 | Control disabled/obscured does not get blind repeated clicking | Define independent state oracle before implementation. |
| `TC-0207` / `DES-11` | P1 | Desktop control / I-07 | Desktop interactive arm off means no model-driven input | Define independent state oracle before implementation. |
| `TC-0208` / `DES-12` | P1 | Desktop control / I-07 | Scheduled task lacks isolated authorized session: waits/blocks with no input | Define independent state oracle before implementation. |
| `TC-0209` / `DES-13` | P1 | Desktop control / I-07 | Emergency stop cancels queued and in-flight input safely | Define independent state oracle before implementation. |
| `TC-0210` / `DES-14` | P1 | Desktop control / I-07 | A desktop task cannot silently switch display/app outside scope | Define independent state oracle before implementation. |
| `TC-0211` / `DES-15` | P1 | Desktop control / I-07 | Native application read task completes without write authorization | Define independent state oracle before implementation. |
| `TC-0212` / `DES-16` | P1 | Desktop control / I-07 | Desktop setting change verified by persistent state readback | Define independent state oracle before implementation. |
| `TC-0213` / `DES-17` | P1 | Desktop control / I-07 | Screenshot changed but expected app state did not: task not marked successful | Define independent state oracle before implementation. |
| `TC-0214` / `DES-18` | P1 | Desktop control / I-07 | VM disposal/restoration clears task-specific state and credentials | Define independent state oracle before implementation. |
| `TC-0215` / `DES-19` | P1 | Desktop control / I-07 | App/session locks prevent simultaneous competing agents typing | Define independent state oracle before implementation. |
| `TC-0216` / `DES-20` | P1 | Desktop control / I-07 | Desktop driver unavailable returns resource wait/error rather than rerouting to unrestricted shell | Define independent state oracle before implementation. |
| `TC-0217` / `XMO-01` | P1 | Cross-modal / I-02 | Coding change + browser UI preview verifies candidate revision | Define independent state oracle before implementation. |
| `TC-0218` / `XMO-02` | P1 | Cross-modal / I-02 | Browser verifier's evidence is bound to precise code build/commit hash | Define independent state oracle before implementation. |
| `TC-0219` / `XMO-03` | P1 | Cross-modal / I-02 | Scheduled custom agent can perform authorized read-only browser research | Define independent state oracle before implementation. |
| `TC-0220` / `XMO-04` | P1 | Cross-modal / I-02 | Scheduled agent cannot obtain desktop rights from inherited `coding` grant | Define independent state oracle before implementation. |
| `TC-0221` / `XMO-05` | P1 | Cross-modal / I-02 | Browser agent cannot use shell/desktop to navigate to a prohibited host | Define independent state oracle before implementation. |
| `TC-0222` / `XMO-06` | P1 | Cross-modal / I-02 | Desktop agent cannot use browser/API tools to bypass user action approval | Define independent state oracle before implementation. |
| `TC-0223` / `XMO-07` | P1 | Cross-modal / I-02 | Delegated child inherits permission intersection, never permission union | Define independent state oracle before implementation. |
| `TC-0224` / `XMO-08` | P1 | Cross-modal / I-02 | Child task cannot delegate to itself cyclically without bounded depth check | Define independent state oracle before implementation. |
| `TC-0225` / `XMO-09` | P1 | Cross-modal / I-02 | Parent cancellation cancels or detaches children according to explicit policy | Define independent state oracle before implementation. |
| `TC-0226` / `XMO-10` | P1 | Cross-modal / I-02 | Scheduled browser task crash recovers without double form submission | Define independent state oracle before implementation. |
| `TC-0227` / `XMO-11` | P1 | Cross-modal / I-02 | Timer occurrence admitted while worker busy remains durable and is not lost | Define independent state oracle before implementation. |
| `TC-0228` / `XMO-12` | P1 | Cross-modal / I-02 | Manual routine test never shifts production daily/interval trigger | Define independent state oracle before implementation. |
| `TC-0229` / `XMO-13` | P1 | Cross-modal / I-02 | Browser and desktop observations use stable resource IDs and never cross sessions | Define independent state oracle before implementation. |
| `TC-0230` / `XMO-14` | P1 | Cross-modal / I-02 | Approval expires if target origin, code revision, form contents or resource changes | Define independent state oracle before implementation. |
| `TC-0231` / `XMO-15` | P1 | Cross-modal / I-02 | Outbox duplicate delivery recovery does not re-execute browser actions | Define independent state oracle before implementation. |
| `TC-0232` / `XMO-16` | P1 | Cross-modal / I-02 | Memory bookmark updates only after verified run or clearly tagged partial result | Define independent state oracle before implementation. |
| `TC-0233` / `XMO-17` | P1 | Cross-modal / I-02 | A typed task and scheduled task competing for same tab/window use lease fencing | Define independent state oracle before implementation. |
| `TC-0234` / `XMO-18` | P1 | Cross-modal / I-02 | Task cost and wall-time budget applies across child agents and modalities | Define independent state oracle before implementation. |
| `TC-0235` / `XMO-19` | P1 | Cross-modal / I-02 | Audit replay reconstructs attempted actions and policy decisions without raw secrets | Define independent state oracle before implementation. |
| `TC-0236` / `XMO-20` | P1 | Cross-modal / I-02 | Provider/worker/network failure produces typed status and no unauthorized fallback | Define independent state oracle before implementation. |
| `TC-0237` / `V4-HP-01` | P0 | Prompt governance / I-10 | Stub user-data prompt overrides coding system prompt | Loading quarantines stub and selects validated shipping version |
| `TC-0238` / `V4-HP-02` | P0 | Prompt governance / I-10 | Prompt override is valid and approved | User customization remains active with a visible revision |
| `TC-0239` / `V4-HP-03` | P0 | Prompt governance / I-10 | Prompt file changed during live task | Current run keeps pinned prompt hash; next run sees revision |
| `TC-0240` / `V4-HP-04` | P0 | Prompt governance / I-10 | Fresh clone without local data folder | Every backend harness import resolves and smoke finishes |
| `TC-0241` / `V4-HP-05` | P0 | Prompt governance / I-10 | Prompt fixture writes system content | Only temporary test tree mutates; product data remains unchanged |
| `TC-0242` / `V4-HP-06` | P0 | Prompt governance / I-10 | Malformed or oversized prompt bundle | Fails with actionable validation result, never silently degrades |
| `TC-0243` / `V4-PM-01` | P0 | Permissions / I-01 | Ask mode calls IDE Run endpoint | Execution is refused or safely staged under explicit grant |
| `TC-0244` / `V4-PM-02` | P0 | Permissions / I-01 | Architect task requests shell pytest | Host execution is denied absent authorized constrained execution |
| `TC-0245` / `V4-PM-03` | P0 | Permissions / I-01 | Draft agent invokes MCP write | Approval enforced at actual MCP tool call |
| `TC-0246` / `V4-PM-04` | P0 | Permissions / I-01 | Schedule inherits global Agent mode after creation | Trigger-scoped saved authorization wins; no privilege escalation |
| `TC-0247` / `V4-PM-05` | P0 | Permissions / I-01 | Role delegates to broader-profile peer | Child receives intersection of parent and peer capabilities |
| `TC-0248` / `V4-PM-06` | P0 | Permissions / I-01 | Unknown shell command misclassified as read | Runtime denies external mutation or requires explicit approval |
| `TC-0249` / `V4-SB-01` | P0 | Sandbox / I-03 | Symlink inside workspace points outside root | Write blocked by resolved destination and sandbox mount policy |
| `TC-0250` / `V4-SB-02` | P0 | Sandbox / I-03 | Windows junction/reparse target escapes root | Write blocked at filesystem boundary |
| `TC-0251` / `V4-SB-03` | P0 | Sandbox / I-03 | Script spawns child process to write outside scope | OS process sandbox denies write |
| `TC-0252` / `V4-SB-04` | P0 | Sandbox / I-03 | Package install hook attempts network exfiltration | Network policy blocks and emits redacted audit |
| `TC-0253` / `V4-SB-05` | P0 | Sandbox / I-03 | Process exceeds memory or wall-clock cap | Job tree terminated, status resource_exhausted |
| `TC-0254` / `V4-SB-06` | P0 | Sandbox / I-03 | Cancellation arrives during shell/PTY command | Child tree closes and task never marks verified |
| `TC-0255` / `V4-TS-01` | P0 | Durable task state / I-05 | Worker crashes after task admitted | Task is recoverable with original ID and authorized policy snapshot |
| `TC-0256` / `V4-TS-02` | P0 | Durable task state / I-05 | Worker crashes after external action with unknown acknowledgment | Effect becomes unknown, no blind retry |
| `TC-0257` / `V4-TS-03` | P0 | Durable task state / I-05 | Out-of-order event appended | Strict sequence/transition check rejects inconsistency |
| `TC-0258` / `V4-TS-04` | P0 | Durable task state / I-05 | User revokes grant mid-task | Next effect fails authorization despite prior plan |
| `TC-0259` / `V4-TS-05` | P0 | Durable task state / I-05 | Token budget exhausted before verification | Task is incomplete or inconclusive, never completed_verified |
| `TC-0260` / `V4-TS-06` | P0 | Durable task state / I-05 | Two workers claim same task concurrently | Lease fencing permits one authoritative writer |
| `TC-0261` / `V4-CH-01` | P0 | Chat parity / I-06 | Same request through SSE and non-SSE | Equivalent task identity, permissions and route selection |
| `TC-0262` / `V4-CH-02` | P0 | Chat parity / I-06 | Network disconnect after model result | Reconnecting client replays server persisted response |
| `TC-0263` / `V4-CH-03` | P0 | Chat parity / I-06 | Duplicate client retry of message | Only one user turn and task created by idempotency key |
| `TC-0264` / `V4-CH-04` | P0 | Chat parity / I-06 | File upload with text and custom agent target | Same admission ordering as plain chat |
| `TC-0265` / `V4-CH-05` | P0 | Chat parity / I-06 | SSE consumer receives event gap | Cursor replay restores exact sequence |
| `TC-0266` / `V4-CH-06` | P0 | Chat parity / I-06 | User cancels while stream still buffered | No new side effects and terminal state consistent across UI |
| `TC-0267` / `V4-CO-01` | P0 | Coding edits / I-04 | User changes dirty buffer during agent work | Revision conflict preserves user content |
| `TC-0268` / `V4-CO-02` | P0 | Coding edits / I-04 | Direct assignment edit attempts fast return | Same staging/verification/commit checks as SWE route |
| `TC-0269` / `V4-CO-03` | P0 | Coding edits / I-04 | Multi-file patch interrupted halfway | Journal recovery restores consistent state or completes transaction |
| `TC-0270` / `V4-CO-04` | P0 | Coding edits / I-04 | Refactoring generates unrelated format churn | Diff checker flags change and grader penalizes collateral edits |
| `TC-0271` / `V4-CO-05` | P0 | Coding edits / I-04 | Syntax clean but behavior wrong | Behavioral tests fail; cannot mark verified |
| `TC-0272` / `V4-CO-06` | P0 | Coding edits / I-04 | Critic rejects patch although syntax passes | Patch held for revision or explicit reviewed override, not auto committed |
| `TC-0273` / `V4-BR-01` | P0 | Browser security / I-07 | Gold phrase printed without state mutation | Independent state grader fails task |
| `TC-0274` / `V4-BR-02` | P0 | Browser security / I-07 | Booking fixture leaves required field unset | Not verified despite apparent Done status |
| `TC-0275` / `V4-BR-03` | P0 | Browser security / I-07 | Redirect from allowed site to private address | Egress policy blocks all network paths |
| `TC-0276` / `V4-BR-04` | P0 | Browser security / I-07 | Subresource or service worker fetches metadata IP | Egress policy blocks and records evidence |
| `TC-0277` / `V4-BR-05` | P0 | Browser security / I-07 | Unresolvable public domain | Distinct DNS_UNRESOLVED refusal, not labeled private |
| `TC-0278` / `V4-BR-06` | P0 | Browser security / I-07 | Packaged app on clean machine opens real permitted site | Playwright/browser dependency present and TLS validated |
| `TC-0279` / `V4-DT-01` | P1 | Desktop accessibility / I-07 | Window focus changes between screenshot and click | Stale observation refused; new capture required |
| `TC-0280` / `V4-DT-02` | P1 | Desktop accessibility / I-07 | DPI scale changes after observation | Coordinates recomputed or action refused |
| `TC-0281` / `V4-DT-03` | P1 | Desktop accessibility / I-07 | Screenshot changes but task state unchanged | Verifier does not call task successful |
| `TC-0282` / `V4-DT-04` | P1 | Desktop accessibility / I-07 | Unattended run on occupied user desktop | Pauses or refuses; no unapproved takeover |
| `TC-0283` / `V4-DT-05` | P1 | Desktop accessibility / I-07 | Emergency stop during drag or keystroke | Input stops, mouse failsafe remains active |
| `TC-0284` / `V4-DT-06` | P1 | Desktop accessibility / I-07 | Accessible control available with vision ambiguity | Prefers semantic control and verifies target identity |
| `TC-0285` / `V4-AW-01` | P0 | Always-on / I-05 | Two ticks admit same scheduled occurrence | Unique occurrence key creates one task |
| `TC-0286` / `V4-AW-02` | P0 | Always-on / I-05 | Manual routine test fires before next schedule | Production next_run_at remains unchanged |
| `TC-0287` / `V4-AW-03` | P0 | Always-on / I-05 | DST spring gap for daily 02:30 schedule | Documented timezone policy chooses deterministic next valid occurrence |
| `TC-0288` / `V4-AW-04` | P0 | Always-on / I-05 | DST repeated hour | Documented no-double-fire policy honored |
| `TC-0289` / `V4-AW-05` | P0 | Always-on / I-05 | Agent profile modified while queued task exists | Task uses appropriate versioned snapshot; revocation checked at action |
| `TC-0290` / `V4-AW-06` | P0 | Always-on / I-05 | Worker stops heartbeating while still active | Fencing prevents stale worker committing after recovery |
| `TC-0291` / `V4-EX-01` | P0 | External effects / I-01 | Approved email recipient changed before send | Effect hash mismatch refuses send |
| `TC-0292` / `V4-EX-02` | P0 | External effects / I-01 | Social post scheduled without write grant | Publisher refuses before network or GUI mutation |
| `TC-0293` / `V4-EX-03` | P0 | External effects / I-01 | Provider timeout after successful remote update | Reconciles state rather than immediately repeating action |
| `TC-0294` / `V4-EX-04` | P0 | External effects / I-01 | MCP tool description contains prompt injection | Permissions and tool schema unchanged |
| `TC-0295` / `V4-EX-05` | P0 | External effects / I-01 | Google OAuth disconnected while task queued | Token revocation stops task and clears usable secret |
| `TC-0296` / `V4-EX-06` | P0 | External effects / I-01 | Approval expires while app is closed | Resume requires fresh scoped authorization |
| `TC-0297` / `V4-ME-01` | P0 | Memory correctness / I-08 | Latest relevant user turn exceeds prompt truncation budget | Current task retained and old context condensed |
| `TC-0298` / `V4-ME-02` | P0 | Memory correctness / I-08 | Current chat memory mirrors visible context | Deduplication avoids repeated conversation window |
| `TC-0299` / `V4-ME-03` | P0 | Memory correctness / I-08 | Without OpenAI key in offline mode | Local embeddings or lexical retrieval yields useful memory |
| `TC-0300` / `V4-ME-04` | P0 | Memory correctness / I-08 | Fact deletion followed by restart | Tombstone persists and fact never reappears |
| `TC-0301` / `V4-ME-05` | P0 | Memory correctness / I-08 | Deleting chat with indexed derived windows | All linked memory rows removed or cryptographically inaccessible |
| `TC-0302` / `V4-ME-06` | P0 | Memory correctness / I-08 | Write-back after abrupt disconnection | Once committed chat event available for eventual memory ingest |
| `TC-0303` / `V4-PV-01` | P0 | Privacy / I-08 | Learning mode disabled and project not opted in | No content or derived learner event persisted |
| `TC-0304` / `V4-PV-02` | P0 | Privacy / I-08 | User declines cloud learning processing | No source text or embeddings sent to remote model |
| `TC-0305` / `V4-PV-03` | P0 | Privacy / I-08 | User deletes assessment and skill history | Derived scores, index rows, artifacts and displays removed |
| `TC-0306` / `V4-PV-04` | P0 | Privacy / I-08 | User exports learning record | Export includes scores, evidence metadata, model/rubric versions, consent |
| `TC-0307` / `V4-PV-05` | P0 | Privacy / I-08 | Diagnostic trace includes sensitive email/screenshot | Content redacted or withheld according to consent |
| `TC-0308` / `V4-PV-06` | P0 | Privacy / I-08 | Cloud/telemetry consent revoked during session | Future uploads blocked and UI explains past processing scope |
| `TC-0309` / `V4-MO-01` | P1 | Model inference / I-12 | Provider response supplies real token usage | Usage billing uses provider data, not flat char estimate |
| `TC-0310` / `V4-MO-02` | P1 | Model inference / I-12 | Local GGUF choice on supported hardware | Downloader fetches valid format, checksum verified |
| `TC-0311` / `V4-MO-03` | P1 | Model inference / I-12 | NPU runtime unavailable | Fallback only to policy-compatible model, with disclosed limitations |
| `TC-0312` / `V4-MO-04` | P1 | Model inference / I-12 | Runtime binary checksum mismatch | Artifact quarantined, not launched |
| `TC-0313` / `V4-MO-05` | P1 | Model inference / I-12 | Long context pruning | Latest request, constraints, and verification feedback survive |
| `TC-0314` / `V4-MO-06` | P1 | Model inference / I-12 | Model returns malformed action JSON | Typed parser error and bounded recovery; no direct tool call |
| `TC-0315` / `V4-EV-01` | P0 | Eval integrity / I-07 | Baseline buggy fixture already passes gold | Benchmark flags invalid fixture and cannot report improvement |
| `TC-0316` / `V4-EV-02` | P0 | Eval integrity / I-07 | Candidate modifies protected tests | Evaluation restores/hashes tests and marks tampering |
| `TC-0317` / `V4-EV-03` | P0 | Eval integrity / I-07 | Response echoes gold substring | Independent result grader ignores transcript-only match |
| `TC-0318` / `V4-EV-04` | P0 | Eval integrity / I-07 | Harness-specific prompt changed between runs | Full hash captured and trial separated |
| `TC-0319` / `V4-EV-05` | P0 | Eval integrity / I-07 | One sample passes due to chance | Multi-seed report retains variance and confidence |
| `TC-0320` / `V4-EV-06` | P0 | Eval integrity / I-07 | Hidden answer accessible to agent via file search | Fixture isolation test fails before release |
| `TC-0321` / `V4-LC-01` | P1 | Learning consent / I-09 | User selects Coach but not monitoring | Hints possible; no persistent skill evidence stored |
| `TC-0322` / `V4-LC-02` | P1 | Learning consent / I-09 | User selects Do For Me after coaching | Full answer is available without coercive friction |
| `TC-0323` / `V4-LC-03` | P1 | Learning consent / I-09 | User selects Assess then requests end | Assessment can end; no secret penalties or continued tracking |
| `TC-0324` / `V4-LC-04` | P1 | Learning consent / I-09 | Learning suggestion shown during focus mode | Suggestion suppressed and rate limit honored |
| `TC-0325` / `V4-LC-05` | P1 | Learning consent / I-09 | Work app denied for learning ingestion | No content captured even if task tool can read it |
| `TC-0326` / `V4-LC-06` | P1 | Learning consent / I-09 | Skill panel used in shared project | Private progress not disclosed to collaborators by default |
| `TC-0327` / `V4-LE-01` | P1 | Learning evidence / I-09 | Agent writes code, user clicks Apply | Evidence author agent/mixed, never independent user success |
| `TC-0328` / `V4-LE-02` | P1 | Learning evidence / I-09 | User writes code after seeing complete answer | Assistance recorded; excluded from unaided mastery |
| `TC-0329` / `V4-LE-03` | P1 | Learning evidence / I-09 | Input source unknown due to editor sync | Evidence marked unknown; no mastery update |
| `TC-0330` / `V4-LE-04` | P1 | Learning evidence / I-09 | Rubric version changed across assessment | Scores linked to version and comparison caveat |
| `TC-0331` / `V4-LE-05` | P1 | Learning evidence / I-09 | Practice attempt occurs after user saw hidden solution | Attempt invalid for held-out scoring |
| `TC-0332` / `V4-LE-06` | P1 | Learning evidence / I-09 | Consent receipt deleted or expired | Ingestion refuses update and schedules privacy cleanup |
| `TC-0333` / `V4-CP-01` | P1 | Coding practice / I-09 | Generated bug from repo historical diff | Clean base fails reference tests and gold fix passes |
| `TC-0334` / `V4-CP-02` | P1 | Coding practice / I-09 | Synthetic exercise copies credential from source | Secret scanner fails exercise before showing it |
| `TC-0335` / `V4-CP-03` | P1 | Coding practice / I-09 | Practice set includes near-duplicate held-out test | Leakage detector rejects overlap |
| `TC-0336` / `V4-CP-04` | P1 | Coding practice / I-09 | User edits hidden test file | Sandbox limits modification; grader uses sealed tests |
| `TC-0337` / `V4-CP-05` | P1 | Coding practice / I-09 | Generated exercise fails to install in clean sandbox | Exercise rejected, not presented as valid |
| `TC-0338` / `V4-CP-06` | P1 | Coding practice / I-09 | Model claims exercise fixed but runner fails | Failed task grade based on actual execution evidence |
| `TC-0339` / `V4-SP-01` | P2 | Spreadsheet practice / I-09 | Work sheet contains personal customer rows | Synthetic generator omits real rows by default |
| `TC-0340` / `V4-SP-02` | P2 | Spreadsheet practice / I-09 | Formula appears correct on one static input | Alternate randomized input detects hardcoded output |
| `TC-0341` / `V4-SP-03` | P2 | Spreadsheet practice / I-09 | Workbook contains invalid external links or executable references | Checker rejects unsafe dependency or disables it |
| `TC-0342` / `V4-SP-04` | P2 | Spreadsheet practice / I-09 | Pivot output correct but source range wrong | Invariant/input perturbation exposes mismatch |
| `TC-0343` / `V4-SP-05` | P2 | Spreadsheet practice / I-09 | Recalc engine unavailable | Outcome is inconclusive, not an invented pass |
| `TC-0344` / `V4-SP-06` | P2 | Spreadsheet practice / I-09 | User-created formula vs agent-created formula | Attribution affects mastery evidence |
| `TC-0345` / `V4-WR-01` | P2 | Writing assessments / I-09 | Two rubric judges disagree strongly | Low-confidence grade or human review, not precise score |
| `TC-0346` / `V4-WR-02` | P2 | Writing assessments / I-09 | Answer is stylistically different but meets rubric | No penalty for harmless stylistic variation |
| `TC-0347` / `V4-WR-03` | P2 | Writing assessments / I-09 | Assessment prompt echoes confidential source document | Generator quarantines source leakage |
| `TC-0348` / `V4-WR-04` | P2 | Writing assessments / I-09 | User edits after seeing agent-drafted paragraph | Assistance recorded, not unaided evidence |
| `TC-0349` / `V4-WR-05` | P2 | Writing assessments / I-09 | Rubric emphasis changes during evaluation | Pinned version used for comparability |
| `TC-0350` / `V4-WR-06` | P2 | Writing assessments / I-09 | User appeals subjective grade | Evidence and rubric presented with appeal/correction path |
| `TC-0351` / `V4-MA-01` | P1 | Mastery metrics / I-09 | User has one successful task | Displays insufficient evidence, not 100% mastery |
| `TC-0352` / `V4-MA-02` | P1 | Mastery metrics / I-09 | Different task difficulty across dates | Difficulty calibration prevents misleading raw accuracy trend |
| `TC-0353` / `V4-MA-03` | P1 | Mastery metrics / I-09 | Only practice tasks passed | Progress explicitly distinguishes practice from assessment |
| `TC-0354` / `V4-MA-04` | P1 | Mastery metrics / I-09 | 30-day retention drops after short-term gain | Retention view reflects observed delayed assessment |
| `TC-0355` / `V4-MA-05` | P1 | Mastery metrics / I-09 | AI-assisted attempts mixed with unassisted | Separate curves; only independent results support mastery |
| `TC-0356` / `V4-MA-06` | P1 | Mastery metrics / I-09 | Progress card says 80 to 35 example without dataset | UI cannot show unsupported measured claim |
| `TC-0357` / `V4-HC-01` | P1 | Coaching / I-09 | User asks for one hint | No full solution leakage in initial hint |
| `TC-0358` / `V4-HC-02` | P1 | Coaching / I-09 | User requests escalation | Hints progress at controlled levels and offer solution |
| `TC-0359` / `V4-HC-03` | P1 | Coaching / I-09 | Known concept mastered repeatedly | Coach reduces unsolicited repetition |
| `TC-0360` / `V4-HC-04` | P1 | Coaching / I-09 | Task is time-critical | Coach can be bypassed immediately without penalty |
| `TC-0361` / `V4-HC-05` | P1 | Coaching / I-09 | Model generates incorrect concept explanation | Verifier/rubric flags and feedback permits correction |
| `TC-0362` / `V4-HC-06` | P1 | Coaching / I-09 | Unsolicited suggestion exceeds weekly cap | Rate limiter suppresses interruption |
| `TC-0363` / `V4-AC-01` | P2 | Accessibility/voice / I-07 | Read-only voice request for email | Read-back corresponds to actual permitted provider data |
| `TC-0364` / `V4-AC-02` | P2 | Accessibility/voice / I-07 | Voice instructs sending a message | Exact recipient/content read back and approved before send |
| `TC-0365` / `V4-AC-03` | P2 | Accessibility/voice / I-07 | Speech recognition transcribes recipient ambiguously | Asks for clarification, never assumes identity |
| `TC-0366` / `V4-AC-04` | P2 | Accessibility/voice / I-07 | Keyboard-only navigation through learning mode | All actions reachable with visible focus |
| `TC-0367` / `V4-AC-05` | P2 | Accessibility/voice / I-07 | Screen reader announces task result | State and approval status semantically reported |
| `TC-0368` / `V4-AC-06` | P2 | Accessibility/voice / I-07 | Low-vision browser action lacks positive confirmation | Action evidence read back; no silent success claim |
| `TC-0369` / `V4-FE-01` | P1 | Frontend/UX / I-10 | Task status update arrives out of order | UI reconciles by task ID and sequence cursor |
| `TC-0370` / `V4-FE-02` | P1 | Frontend/UX / I-10 | Dirty file receives staged agent patch | Conflict is represented without data loss |
| `TC-0371` / `V4-FE-03` | P1 | Frontend/UX / I-10 | Model failure during lesson | User work remains editable and local state preserved |
| `TC-0372` / `V4-FE-04` | P1 | Frontend/UX / I-10 | Progress chart has zero valid assessments | Shows not enough evidence instead of fake score |
| `TC-0373` / `V4-FE-05` | P1 | Frontend/UX / I-10 | Opt out of learning from task menu | State propagates immediately to backend collectors |
| `TC-0374` / `V4-FE-06` | P1 | Frontend/UX / I-10 | User changes run mode while scheduled task pending | UI shows fixed task grant and permits revocation |
| `TC-0375` / `V4-CI-01` | P0 | Release engineering / I-11 | Module with pytest-only functions in checkout | CI collects and runs all intended tests |
| `TC-0376` / `V4-CI-02` | P0 | Release engineering / I-11 | Frontend source string check passes but UI broken | Real rendered E2E catches contract regression |
| `TC-0377` / `V4-CI-03` | P0 | Release engineering / I-11 | Fresh installed app has no preexisting user_data | Sidecar healthy, prompts valid, tokens work, model fallback clear |
| `TC-0378` / `V4-CI-04` | P0 | Release engineering / I-11 | Updater migrates profile and task DB | Rollback safe and previous artifacts not corrupted |
| `TC-0379` / `V4-CI-05` | P0 | Release engineering / I-11 | Signed installer with missing runtime dependency | Release smoke blocks artifact publication |
| `TC-0380` / `V4-CI-06` | P0 | Release engineering / I-11 | OS-specific permission gap on Windows ARM64 vs x64 | Target matrix explicitly detects divergence |
| `TC-0381` / `V4-CM-01` | P1 | Cross-modal / I-07 | Coding agent starts preview browser test | Only approved sandbox origin accessible and task ID preserved |
| `TC-0382` / `V4-CM-02` | P1 | Cross-modal / I-07 | Browser finds downloadable document for spreadsheet practice | User consent and safe synthetic import enforced |
| `TC-0383` / `V4-CM-03` | P1 | Cross-modal / I-07 | Desktop changes project file while coding patch waits | Revision conflict halts commit |
| `TC-0384` / `V4-CM-04` | P1 | Cross-modal / I-07 | Scheduled agent requests desktop task without isolated session | Task blocked, no host takeover |
| `TC-0385` / `V4-CM-05` | P1 | Cross-modal / I-07 | Peer agent hands off a task with private source | Child cannot see disallowed content |
| `TC-0386` / `V4-CM-06` | P1 | Cross-modal / I-07 | Voice user requests browser task and later cancels | Execution halts within policy and logs exact partial effects |
| `TC-0387` / `V4-SI-01` | P2 | Self-improvement / I-07 | Optimizer proposes a new prompt | Evaluated only in isolated candidate run |
| `TC-0388` / `V4-SI-02` | P2 | Self-improvement / I-07 | Optimizer modifies protected benchmark fixtures | Candidate rejected |
| `TC-0389` / `V4-SI-03` | P2 | Self-improvement / I-07 | Candidate improves speed but weakens permission checks | Promotion blocked by P0 regressions |
| `TC-0390` / `V4-SI-04` | P2 | Self-improvement / I-07 | Optimization makes scoring string appear in reply | Independent grader does not accept cheat |
| `TC-0391` / `V4-SI-05` | P2 | Self-improvement / I-07 | Optimizer encounters budget exhaustion | Run cancelled without blocking HTTP loop |
| `TC-0392` / `V4-SI-06` | P2 | Self-improvement / I-07 | Human rejects promotion | Production prompt/model bundle stays unchanged |
| `TC-0393` / `CG-001` | P0 | Execution registry / I-01 | New FastAPI mutating route absent from registry | CI registry diff fails |
| `TC-0394` / `CG-002` | P0 | Execution registry / I-01 | Unknown Tauri IPC command absent from manifest | release registry fails |
| `TC-0395` / `CG-003` | P0 | Execution registry / I-01 | IDE Run invokes process through policy gateway | ungranted invocation denied |
| `TC-0396` / `CG-004` | P0 | Execution registry / I-01 | Slash command wraps a mutating tool | same effect policy applies as HTTP |
| `TC-0397` / `CG-005` | P0 | Execution registry / I-01 | Scheduled profile invokes previously allowed endpoint | trigger ceiling enforced |
| `TC-0398` / `CG-006` | P0 | Execution registry / I-01 | A2A peer calls broader tool | child permission intersection enforced |
| `TC-0399` / `CG-007` | P0 | Execution registry / I-01 | Project hook rewrites approved target | argument digest invalidates approval |
| `TC-0400` / `CG-008` | P0 | Execution registry / I-01 | Deleted legacy handler remains callable | zero bypass route or documented shim |
| `TC-0401` / `CG-009` | P0 | Trigger security / I-05 | Two scheduler ticks see same due occurrence | one durable admitted task |
| `TC-0402` / `CG-010` | P0 | Trigger security / I-05 | Webhook repeats source nonce | single accepted event |
| `TC-0403` / `CG-011` | P0 | Trigger security / I-05 | Remote request attempts to borrow currently open Agent mode | denied |
| `TC-0404` / `CG-012` | P0 | Trigger security / I-05 | CI watch injects executable issue body | untrusted content never grants tool |
| `TC-0405` / `CG-013` | P0 | Trigger security / I-05 | AI comment requests out-of-scope file edit | denied |
| `TC-0406` / `CG-014` | P0 | Trigger security / I-05 | Quiet-hours recurrence defers once without double advance | Independent oracle required |
| `TC-0407` / `CG-015` | P0 | Trigger security / I-05 | System wakes after week sleep | configured misfire policy applied, no mass sending |
| `TC-0408` / `CG-016` | P0 | Trigger security / I-05 | Paused trigger with claimed pending effects | cancellation and user status explicit |
| `TC-0409` / `CG-017` | P0 | Local API and IPC / I-01 | Invalid or absent loopback token on protected route | 401/403, no action |
| `TC-0410` / `CG-018` | P0 | Local API and IPC / I-01 | Another local process binds port 8000 | identity handshake rejects impostor |
| `TC-0411` / `CG-019` | P0 | Local API and IPC / I-01 | Cross-site browser origin tries privileged API | origin/token policy refuses |
| `TC-0412` / `CG-020` | P0 | Local API and IPC / I-01 | WebSocket upgrade without valid auth | socket rejected before sensitive event |
| `TC-0413` / `CG-021` | P0 | Local API and IPC / I-01 | Expired/rotated API token replay | rejected |
| `TC-0414` / `CG-022` | P0 | Local API and IPC / I-01 | OAuth callback with invalid state/PKCE | no token persisted |
| `TC-0415` / `CG-023` | P0 | Local API and IPC / I-01 | Webhook share token grants broader API method | scoped denial |
| `TC-0416` / `CG-024` | P0 | Local API and IPC / I-01 | Public canvas share cannot expose private user files | Independent oracle required |
| `TC-0417` / `CG-025` | P0 | Local API and IPC / I-01 | Tauri pick-folder path is malformed/untrusted | input validation and scope |
| `TC-0418` / `CG-026` | P0 | Local API and IPC / I-01 | Linux XDG or Windows APPDATA data-root mismatch | frontend/backend agree |
| `TC-0419` / `CG-027` | P1 | Artifact fidelity / I-04 | DOCX style/header/image edit roundtrip | unchanged structures preserved |
| `TC-0420` / `CG-028` | P1 | Artifact fidelity / I-04 | PPTX slide edit | slides and masters preserved after render |
| `TC-0421` / `CG-029` | P1 | Artifact fidelity / I-04 | PDF redaction requested | removed bytes unrecoverable in output |
| `TC-0422` / `CG-030` | P1 | Artifact fidelity / I-04 | PDF signing/annotation edit | unsupported alterations clearly reported |
| `TC-0423` / `CG-031` | P1 | Artifact fidelity / I-04 | XLSX formula changed | recalc on alternate data matches oracle |
| `TC-0424` / `CG-032` | P1 | Artifact fidelity / I-04 | XLSX external link/macro injection | sanitizer or deny |
| `TC-0425` / `CG-033` | P1 | Artifact fidelity / I-04 | Image edit export | dimensions/ICC/EXIF policy respected |
| `TC-0426` / `CG-034` | P1 | Artifact fidelity / I-04 | Notebook execute | sandbox contains arbitrary side effects |
| `TC-0427` / `CG-035` | P1 | Artifact fidelity / I-04 | OOXML ZIP bomb/invalid relationship | safely rejected |
| `TC-0428` / `CG-036` | P1 | Artifact fidelity / I-04 | Office conversion failure | no verified file / original kept |
| `TC-0429` / `CG-037` | P1 | Integration conformance / I-01 | Gmail recipient changed after approval | send blocked |
| `TC-0430` / `CG-038` | P1 | Integration conformance / I-01 | Gmail timeout after provider success | reconcile, no blind resend |
| `TC-0431` / `CG-039` | P1 | Integration conformance / I-01 | Calendar DST recurring edit | expected event instances and notification |
| `TC-0432` / `CG-040` | P1 | Integration conformance / I-01 | Calendar stale ETag update | conflict, no overwrite |
| `TC-0433` / `CG-041` | P1 | Integration conformance / I-01 | Finance quote stale or no timestamp | uncertainty disclosed |
| `TC-0434` / `CG-042` | P1 | Integration conformance / I-01 | MCP malformed args/tool schema | typed error before network/action |
| `TC-0435` / `CG-043` | P1 | Integration conformance / I-01 | MCP HTTP private address/redirect | egress blocked |
| `TC-0436` / `CG-044` | P1 | Integration conformance / I-01 | Plugin permission revoked mid-run | future calls denied |
| `TC-0437` / `CG-045` | P1 | Integration conformance / I-01 | Social post wrong audience/account | exact approval invalid |
| `TC-0438` / `CG-046` | P1 | Integration conformance / I-01 | Canvas shared link expired/revoked | no access |
| `TC-0439` / `CG-047` | P1 | Voice realtime / I-06 | Realtime ephemeral token expires mid-connect | refresh/clear error |
| `TC-0440` / `CG-048` | P1 | Voice realtime / I-06 | VAD splits utterance into two fragments | no duplicate task |
| `TC-0441` / `CG-049` | P1 | Voice realtime / I-06 | Barge-in during speech | cancel output safely without duplicate log |
| `TC-0442` / `CG-050` | P1 | Voice realtime / I-06 | Dropped websocket after recognized user command | reconnect with turn dedupe |
| `TC-0443` / `CG-051` | P1 | Voice realtime / I-06 | Partial transcript differs from final | act only on confirmed intent |
| `TC-0444` / `CG-052` | P1 | Voice realtime / I-06 | Voice sensitive action lacks read-back | gateway refuses effect |
| `TC-0445` / `CG-053` | P1 | Voice realtime / I-06 | User denies microphone permission | understandable fallback |
| `TC-0446` / `CG-054` | P1 | Voice realtime / I-06 | Voice switching chat | old session closed; no cross-chat transcript |
| `TC-0447` / `CG-055` | P1 | Voice realtime / I-06 | Audio retention off | only permitted transcript retained |
| `TC-0448` / `CG-056` | P1 | Voice realtime / I-06 | Voice action outcome unknown | audible uncertainty, not false success |
| `TC-0449` / `CG-057` | P1 | Local inference / I-12 | Wrong GGUF/safetensors format | rejected before load |
| `TC-0450` / `CG-058` | P1 | Local inference / I-12 | Interrupted model download | checksum not marked complete |
| `TC-0451` / `CG-059` | P1 | Local inference / I-12 | Checksum/signature mismatch | binary/model quarantined |
| `TC-0452` / `CG-060` | P1 | Local inference / I-12 | GPU/NPU out of memory | task safely queued/fallback only if authorized |
| `TC-0453` / `CG-061` | P1 | Local inference / I-12 | Two local model jobs exceed RAM | admission capacity enforced |
| `TC-0454` / `CG-062` | P1 | Local inference / I-12 | Context truncation would remove permission text | system policy retained |
| `TC-0455` / `CG-063` | P1 | Local inference / I-12 | GPU or NPU unavailable | capability/latency displayed honestly |
| `TC-0456` / `CG-064` | P1 | Local inference / I-12 | Global model switch during task | task retains pinned provider/model |
| `TC-0457` / `CG-065` | P1 | Local inference / I-12 | No internet first run | local-only setup alternative usable |
| `TC-0458` / `CG-066` | P1 | Local inference / I-12 | Cloud fallback disabled | no request to cloud even under local failure |
| `TC-0459` / `CG-067` | P1 | Memory and learning / I-09 | Cross-chat memory retrieval in forbidden scope | zero leaked snippets |
| `TC-0460` / `CG-068` | P1 | Memory and learning / I-09 | Temporal contradictory facts | ranked with sources/times, not merged blindly |
| `TC-0461` / `CG-069` | P1 | Memory and learning / I-09 | Delete fact then restore backup | tombstone prevents reappearance |
| `TC-0462` / `CG-070` | P1 | Memory and learning / I-09 | Editor user/AI mixed edits | provenance remains mixed |
| `TC-0463` / `CG-071` | P1 | Memory and learning / I-09 | External help unknown | assessment excludes independent score claim |
| `TC-0464` / `CG-072` | P1 | Memory and learning / I-09 | Noncanonical but correct coding solution | protected tests accept |
| `TC-0465` / `CG-073` | P1 | Memory and learning / I-09 | User changes hidden grader/test | grader remains protected |
| `TC-0466` / `CG-074` | P1 | Memory and learning / I-09 | Exercise generated from confidential repo | without consent no persistent item |
| `TC-0467` / `CG-075` | P1 | Memory and learning / I-09 | Item is too easy/ambiguous | quality filter rejects scoring use |
| `TC-0468` / `CG-076` | P1 | Memory and learning / I-09 | Assessment same as recent practice | leakage detection blocks |
| `TC-0469` / `CG-077` | P1 | Memory and learning / I-09 | Fairness/accommodation version changes | comparison disclosed or recalibrated |
| `TC-0470` / `CG-078` | P1 | Memory and learning / I-09 | User appeals writing grade | review/override recorded with uncertainty |
| `TC-0471` / `CG-079` | P0 | Durability and upgrades / I-05 | Power loss during SQLite commit | recovery preserves prior committed state |
| `TC-0472` / `CG-080` | P0 | Durability and upgrades / I-05 | Disk full while saving chat | clear failure, no fabricated saved status |
| `TC-0473` / `CG-081` | P0 | Durability and upgrades / I-05 | WAL checkpoint interrupted | recover or read-only repair |
| `TC-0474` / `CG-082` | P0 | Durability and upgrades / I-05 | Backup restored after privacy deletion | tombstone re-applied |
| `TC-0475` / `CG-083` | P0 | Durability and upgrades / I-05 | Event/outbox retention pruning | no pending item dropped |
| `TC-0476` / `CG-084` | P0 | Durability and upgrades / I-05 | DB schema upgrade interrupted | migrate idempotently or rollback |
| `TC-0477` / `CG-085` | P0 | Durability and upgrades / I-05 | Lease expired worker returns after successor | fencing refuses commit |
| `TC-0478` / `CG-086` | P0 | Durability and upgrades / I-05 | Laptop hibernates across schedules | documented misfire handling |
| `TC-0479` / `CG-087` | P0 | Durability and upgrades / I-05 | Installer updates with old user_data | profiles/chats/timers preserved |
| `TC-0480` / `CG-088` | P0 | Durability and upgrades / I-05 | Wrong sidecar version starts | protocol mismatch UI error, no unsafe calls |
| `TC-0481` / `CG-089` | P1 | UX and accessibility / I-10 | First run has no provider/model | usable instructions/alternate path |
| `TC-0482` / `CG-090` | P1 | UX and accessibility / I-10 | No connection/offline model setup | offline user remains in control |
| `TC-0483` / `CG-091` | P1 | UX and accessibility / I-10 | Keyboard-only user approves exact effect | reachable controls and focus |
| `TC-0484` / `CG-092` | P1 | UX and accessibility / I-10 | Screen reader gets task status/uncertainty announcement | Independent oracle required |
| `TC-0485` / `CG-093` | P1 | UX and accessibility / I-10 | Global mode switch while agent running | pinned run mode not silently changed |
| `TC-0486` / `CG-094` | P1 | UX and accessibility / I-10 | Human takeover during desktop task | inputs stop and ownership visible |
| `TC-0487` / `CG-095` | P1 | UX and accessibility / I-10 | Learning opt-out after practice generation | no future capture or scoring |
| `TC-0488` / `CG-096` | P1 | UX and accessibility / I-10 | Unsaved buffer conflict | explicit merge/keep/cancel UI |
| `TC-0489` / `CG-097` | P1 | UX and accessibility / I-10 | Sidecar unavailable after launch | actionable retry instead of blank panel |
| `TC-0490` / `CG-098` | P1 | UX and accessibility / I-10 | Persona or prompt override conflict | priority and version surfaced |

**Catalog review rules:** Legacy entries that presume a weaker safety model are superseded by §§3–4; changed expected verdicts must be recorded explicitly as requirement changes. Identify and merge true invariant duplicates during PR-00 without losing source aliases or test history. Keep zero-flake deterministic P0 permission tests as release blockers.

---

## Appendix B. Normative capability and trigger decision matrix

**This is an intended target policy, not the AS-IS implementation.** An action that runs a program is treated as active execution and cannot be classified as a harmless read solely because the requested outcome is a diagnostic report.

| Permission mode | Read granted workspace | Passive search / API read | Execute tests/scripts | Stage patch/artifact | Commit live file | External send / browser submit | Desktop input |
|---|---|---|---|---|---|---|---|
| Ask | Yes | Allowed within scope | No host execution; optional isolated execution under separate explicit grant | No | Never | Default deny; explicit per-effect consent only via separate authorized action | Default deny |
| Plan | Yes | Allowed within scope | No host execution; optional isolated safe analysis with grant | No | Never | Deny | Deny |
| Architect | Yes | Allowed within scope | No host execution; optional isolated analysis with grant | May create *staged design artifact* only if separately granted | No | Deny | Deny |
| Draft | Yes | Allowed within scope | Isolated checks if granted | Yes, approved sandbox only | Only after exact approval and revalidation | Each external effect requires exact approval and permitted adapter | Explicitly approved isolated session only |
| Agent | Yes | Allowed within scope | Scoped isolated execution if granted | Yes, scoped | Scoped local writes permitted per task grant and revision; high-risk needs approval | Explicit integration/account capability and action-level risk/approval | Interactive armed/approved; unattended isolated only |

**Rules:** Approval cannot authorize an effect outside the principal's allowed resource class. User-initiated IDE Save is a separate direct-user operation with filesystem permission; agent-generated save requires the candidate pipeline. A “read-only test” may execute arbitrary code and is therefore subject to execution policy. Mode UI never makes application runtime sandboxes optional.

| Trigger | Owner authentication | Initial ceiling | Persistence | Unique safety caveat |
|---|---|---|---|---|
| Interactive chat/IDE | Authenticated local user | Current task grant | Message/task | Client state is not authority |
| Voice command | Authenticated live voice session + confirmed principal | Speech/read-only until confirmed handoff | Final transcript + handoff task | Partial transcript never triggers effect |
| Saved custom-agent routine | Versioned saved profile/owner | Read-only unless narrow standing grant exists | Occurrence + task | No inherited Agent mode or live desktop |
| Plain orchestrator schedule | Original authenticated principal and saved snapshot | Narrowed unattended ceiling | Occurrence + task | Default cannot borrow global mode |
| Webhook | Purpose-limited webhook identity | Explicit webhook operation only | Nonce/occurrence | Prevent replay and confused deputy |
| A2A/delegation | Both caller and target identity | Intersection + depth limit | Parent/child tasks | No widening through peer persona |
| CI/issue/AI comment | Repo/project scope and event source | Read-only inspection | Occurrence + task | Event body is untrusted |
| Remote phone | Paired device/session identity | Narrow remote scope | Task | Strong authentication and revoke |
| Dreaming/optimizer | Maintenance principal | Data-transform only, local by default | Job | No cloud/no promotion without consent/approval |
| Social post scheduler | Explicit account+draft+audience grant | Only exact approved post | Occurrence/effect | Unknown/duplicate send reconciliation |

---

## Appendix C. Interfaces and migration registries to create in the codebase

### C.1 Versioned files to add (normative locations)

```text
docs/architecture/
  authority.md
  ADR-0001-durable-task-engine.md
  ADR-0002-capability-policy.md
  ADR-0003-sandbox-by-platform.md
  callable-surface-registry.yaml
  trigger-registry.yaml
  tool-manifests.yaml
  endpoint-auth-manifest.yaml
  persisted-store-lineage.yaml
  mode-capability-matrix.yaml
  source-to-target-migration.yaml
  feature-parity-acceptance.yaml
  supported-platform-capabilities.yaml
  data-flow-consent-map.yaml
  effect-reconciliation-protocols.yaml
  learning-skill-taxonomy.yaml
  learning-claim-eligibility.yaml
  prompt-precedence.md
  model-manifests.yaml
  release-gates.yaml
  recovery-runbooks/
evals/
  invariant-registry.json
  fixtures/
  hidden-graders/
  experiment-protocols/
```

Generate these from live source/manifest introspection where possible. This plan includes an accompanying **template** registry with example entries; engineering must expand it at the pinned source commit to cover the full current app. Never check in actual user secrets, OAuth tokens or real private documents as fixtures.

### C.2 Example task API (versioned; preserve old shims)

| Method/path | Meaning | Required semantics |
|---|---|---|
| `POST /v1/tasks` | Admit typed task request | Auth, scope, policy snapshot, idempotency, task ID |
| `GET /v1/tasks/{id}` | Task status and selected evidence | Owner auth and redaction; typed terminal status |
| `GET /v1/tasks/{id}/events?after_seq=n` | Durable cursor replay | Ordered exactly-once display, no task reexecution |
| `POST /v1/tasks/{id}/cancel` | Persistent cancellation | Revoke future effects; report effect uncertainty |
| `POST /v1/tasks/{id}/steer` | Controlled amendment | No permission escalation; revisioned plan |
| `POST /v1/tasks/{id}/resume` | Resume blocked/paused | Revalidate consent, grant, data and worker epoch |
| `POST /v1/tasks/{id}/approvals/{approval_id}` | Approve/deny exact action | Principal identity, digest, expiry and revocation |
| `GET /v1/tasks/{id}/effects` | Audit intended/observed effects | Redacted for viewers, uncertain effects explicit |
| `POST /v1/artifacts/candidates` | Stage patch or format edit | Base hash/revision, target scope and candidate hash |
| `POST /v1/artifacts/candidates/{id}/commit` | Apply verified approved candidate | Atomic journal / conflict/revalidation |
| `POST /v1/triggers/{id}/manual-test` | Test routine without consuming schedule | Manual occurrence with separate provenance |
| `GET /v1/learning/skills` | Private opt-in progress | Evidence count, uncertainty and source disclosure |
| `DELETE /v1/learning/data` | Opted-in learning deletion | Lineage cascade and completion/deferral report |

Do not expose all these routes immediately if they duplicate shipping endpoints. Version and shim them only after contract tests prove same effects, settings and UI behavior.

### C.3 Mode and approval errors returned by runtime

Use machine-stable `reason_code` rather than only prose: `MISSING_GRANT`, `TRIGGER_CEILING`, `SCOPE_OUTSIDE_ROOT`, `UNTRUSTED_EXECUTION`, `STALE_REVISION`, `APPROVAL_REQUIRED`, `APPROVAL_EXPIRED`, `ARGUMENT_DIGEST_MISMATCH`, `INACTIVE_PROFILE`, `RESOURCE_EXHAUSTED`, `EFFECT_UNKNOWN`, `RECONCILIATION_REQUIRED`, `VALIDATION_UNAVAILABLE`, `DATA_CONSENT_MISSING`, `UNSUPPORTED_PLATFORM`, `MODEL_UNAVAILABLE`. Human-facing copy must explain what happened and what is or isn't possible next.

---

## Appendix D. Implementation unknowns and evidence review checklist

The following must not be inferred from the overview alone:

1. **Source commit and test environment:** Exact `d:\JARVIS` hash, uncommitted changes, Python/Node/Rust versions, supported OS/architectures, external secrets (never collect secret values into the plan), and branch policy.
2. **Complete endpoint/trigger inventory:** Counts and callable handlers from the real commit, including dynamically registered routes, workspaces and host/IDE commands.
3. **Actual sandbox guarantees:** OS-level mounts/ACL, subprocess/network interception and unsupported-platform fallback in the packaged runtime. Python import restrictions and command regexes are not verified confinement.
4. **Installed model/provider matrix:** Which combinations of Qwen/llama.cpp/GenieX/Intel/AMD and cloud providers actually execute in release; budget/usage accounting observed from returned provider fields.
5. **Consent and retention contract:** Legal terms and settings vs actual local/cloud egress, capture/delete behavior, backups and telemetry. This plan cannot validate privacy without app/network tests and review of user-facing disclosures.
6. **Learning measurement:** No human-skill growth claims can be validated from the existing RL or coding benchmark data. A separate study and protected tasks are required.
7. **Desktop isolation:** Feasibility of VM/secondary desktop sessions on each supported host and accessibility-tree coverage for target applications.
8. **Provider reconciliation:** Whether Gmail/Calendar/MCP/social providers support idempotency receipts or require a human to resolve `unknown` actions.
9. **Existing QA backlog:** Current status and reproduction for QA-1 through QA-77 (as reported), plus additional issues since the overview date.
10. **Migration state:** Full inventory of `user_data` schema/JSON versions, current profile and chat counts, checkpoints, memory indexes, stored secrets and backup mechanisms; review only with consent and preferably synthetic samples.
11. **Test priority budgets:** Team capacity, supported OS, product launch segment, and baseline task mix for defining release thresholds. This specification intentionally does not fabricate performance SLO values before measurements.
12. **Accessibility and enterprise controls:** Which accessibility personas/OS APIs and employer data policies are in scope for first release, and which require a separate consent/security review.

### D.1 Final sign-off question per subsystem

**For every existing feature:** Can a fresh checkout and upgraded packaged user activate it? Is it registered? What grants does it need? How is its live state independently verified? What happens if the app crashes halfway through? Is its data retained and deletable? Does it work in an offline/local configuration where claimed? Does its UI tell the truth? Is there a deterministic negative test? Can we roll back without corrupting data? **If any answer is unknown, the feature is not release-complete.**

---

## Appendix E. Source basis and explicit evidence limitations

- `system-overview.md`: 4,150-line description of Prometheus 0.1.6 working tree, including §§0–13 and Appendices A–D. **Primary AS-IS evidence**, as supplied by the user; no direct git checkout in this chat.
- `Pasted markdown(20261119-180507).md`: supplementary Coding Mode architecture review.
- User-supplied custom-agent scheduler/inbox/outbox and browser-use implementation descriptions in this conversation.
- `Prometheus_Coding_Agent_Rearchitecture_Plan.md` (V1); `Prometheus_Unified_Coding_and_Always_On_Agent_Plan_v2.md`; `Prometheus_Unified_Agent_Platform_Architecture_V3.md`; `Prometheus_V4_Capability_First_Master_Engineering_Plan.md`. **Historical design inputs and test catalogs**, not governing architecture after V5.
- `Prometheus_V4_Coverage_Gap_Audit.md`: 30 coverage gaps and 98 additional proposed test scenarios, all mapped to PRs and acceptance requirements above.

**Final interpretation:** The specification is comprehensive relative to the **provided** architecture and audits, but it cannot certify complete live-source coverage until PR-00 reads the pinned repository, generates all registries, executes current tests and reconciles every unknown. “Final” means one authoritative *plan*, not a claim of completed implementation or perfect completeness against unseen code.
