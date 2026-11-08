# Prometheus lifecycle machines

Named enums + transition helpers live under `backend/agents/lifecycles/`
(and `custom_agents/*_lifecycle.py`, `frontend/src/*Lifecycle.js`).
Call sites should change status only through those APIs.

| Machine | Location | States | Status |
| --- | --- | --- | --- |
| LangGraph turn router | `agents/router.py` StateGraph | start→supervisor\|chat→run_agent_plan\|chat\|scheduled→END | already explicit |
| Supervisor route | `lifecycles/supervisor.py` | chat \| plan \| scheduled | solved |
| Run mode | `lifecycles/mode.py` + `execution_policy.py` / `config.py` | ask \| plan \| draft \| agent \| architect | solved |
| Autonomy × risk | `lifecycles/mode.py` + `approval.py` + `hitl.py` | autonomy levels × read/write/high_impact | solved |
| Approval record | `lifecycles/approval.py` + `hitl.py` | pending → approved \| denied \| expired | solved |
| Desktop arm | `lifecycles/desktop.py` + `hitl.arm_desktop` | off ↔ armed | solved |
| Durable task | `lifecycles/task.py` + `tasks.py` + `frontend/taskLifecycle.js` | pending/active/blocked/waiting_approval/paused/complete/… | solved |
| Plan step | `lifecycles/task.py` + `agent_state.py` | pending→active→complete\|error\|blocked\|skipped | solved |
| Agent thread | `lifecycles/task.py` + `agent_state.py` | idle/active/blocked/complete/error/unfinished | solved |
| In-flight run | `lifecycles/run.py` + `run_control.py` | running→complete\|cancelled\|error\|blocked | solved |
| Child run | `lifecycles/run.py` + `run_control.py` | running→complete\|error\|blocked\|cancelled | solved |
| Specialist outcome | `lifecycles/specialist.py` + `router.py` | complete \| error \| blocked | solved |
| Control stop/replan/failure | `lifecycles/control.py` + `control_loop.py` | StopReason / ReplanReason / FailureClass | solved |
| Schedule fire | `lifecycles/schedule.py` + `orchestrator_schedule.py` / `routine_lifecycle.py` | ok \| error \| quiet_hours \| skipped \| cancelled | solved |
| Schedule offer | `lifecycles/schedule.py` + `orchestrator_schedule.py` | none→offered→accepted\|declined\|expired | solved |
| Desktop CU phase | `lifecycles/desktop.py` + `computer_use/memory.py` | observe/plan/act/verify/done/error | solved |
| Chess scene | `lifecycles/chess.py` + `chess_play.py` | ingame \| over \| other \| menu \| lobby | solved |
| Chess two-click move | `lifecycles/chess_move.py` + `chess_play.py` | idle ↔ pending_dest | solved |
| Browser loop | `lifecycles/browser.py` + `browser_use/loop.py` | observe/act/done/error/blocked | solved |
| Sandbox pages | `lifecycles/sandbox_page.py` + `sandbox.py` | directory/search/results/passenger/done/help/docs | solved |
| SWE loop | `lifecycles/swe.py` + `swe_loop.py` | running/paused/finished/cancelled/failed + write mode | solved |
| SWE todo strip | `lifecycles/swe.py` `SweTodoStatus` + `swe_tools.py` | pending \| active \| done | solved |
| Model switch gate | `lifecycles/model_switch.py` + `model_switch.py` | allowed \| blocked_live_run \| blocked_live_child | solved |
| Local model job | `lifecycles/model_job.py` + `local_models.py` + `frontend/localModelJobLifecycle.js` | idle/downloading/loading/removing/ready/error/cancelled | solved |
| Hardware probe | `lifecycles/hardware.py` + `hardware.py` | pending/ready/error | solved |
| Google auth | `lifecycles/google_auth.py` + `google_oauth.py` | not_configured/disconnected/pending/connected/error | solved |
| Voice session | `lifecycles/voice.py` + `frontend/voiceLifecycle.js` | idle/connecting/listening/thinking/speaking | solved |
| Voice socket readiness | `frontend/voiceReadiness.js` + `voiceSession.js` | closed→opening→socket_open→ready | solved |
| Custom-agent scope | `custom_agents/scope_lifecycle.py` + `dialogue.py` | need_outcome→boundary→cadence→ready | solved |
| Custom-agent launch pin | `custom_agents/launch_lifecycle.py` + `launch.py` | unset ↔ pinned | solved |
| Custom-agent memory section | `custom_agents/memory_lifecycle.py` + `memory_log.py` | open ↔ done | solved |
| Custom-agent routine enable | `custom_agents/routine_lifecycle.py` + `scheduler.py` | enabled ↔ disabled (+ kind daily/interval/once) | solved |
| Skill runtime pick | `skill_subagent.SkillRuntime` | desktop/coding/shell/finance/google/browser/mcp | solved (named catalog) |
| Introduce wizard | `frontend/introduceLifecycle.js` + `userProfileIntroduce.js` | off \| asking \| complete over `INTRODUCE_STEPS` | solved |
| SSE stream phase | `lifecycles/stream.py` + `main._sse_status(track=…)` + `streamLifecycle.js` | context/supervisor/…/done | solved |
| Composer primary | `frontend/composerLifecycle.js` | idle_waveform \| send_text \| voice_hangup \| stream_stop | solved (UI projection) |
| Workspace review | `frontend/workspaceReviewLifecycle.js` | none \| pending \| partial \| cleared | solved |
| App update | `frontend/appUpdateLifecycle.js` + `useAppUpdate.js` / `appUpdate.js` | idle/checking/current/available/downloading/installing | solved |
| Shell panel | `frontend/shellPanelLifecycle.js` + `App.jsx` | chats \| activity \| usage \| plugins \| settings | solved |
| Coding mode arm | `frontend/codingModeLifecycle.js` + `App.jsx` | off ↔ on | solved |
| Issue queue | `lifecycles/product.py` + `product_asks.py` | queued → started → done | solved |
| A2A task | `lifecycles/product.py` + `product_asks.py` | submitted → completed | solved |
| Parked wake | `tools/park_lifecycle.py` + `product_asks.park_prompt` / `session_loops._fire` | token budget \| phone \| a2a \| webhook \| ai \| fan \| issue \| ci | solved |
| Office check outcome | `lifecycles/office.py` + `tools/office_check.py` | skipped \| passed \| failed (render + recalc) | solved |
| Local runtime health | `lifecycles/model_job.py` `RuntimeHealth` + `llama_cpp_bin` / `geniex_bin` / `local_models` | idle \| loading \| ready | solved |
| Coding route | `lifecycles/coding.py` + `coding_agent.py` | snippet \| swe \| workspace_propose \| sandbox | solved |
| Custom-agent editor tab | `frontend/customAgentEditorLifecycle.js` + `CustomAgentEditor.jsx` | profile/memory/skills/tools/knowledge/schedule | solved |
| Memory map view | `frontend/memoryMapLifecycle.js` + `MemoryMap.jsx` | loading \| error \| empty \| ready | solved |
| Preview tab | `frontend/previewTabLifecycle.js` + `LivePreview.jsx` / `ShareableCanvas.jsx` | preview ↔ source | solved |
| Dreaming job | `lifecycles/dream.py` + `memory/dreaming.py` | idle ↔ running | solved |
| Dream run mode | `lifecycles/dream.py` + `memory/dreaming.py` | noop \| llm \| heuristic | solved |
| Plugin form mode | `frontend/pluginsLifecycle.js` + `Plugins.jsx` | none \| create \| mcp | solved |
| SWE todo strip (UI) | `frontend/sweTodoLifecycle.js` + `planProgress.js` / `App.jsx` | pending \| active \| done | solved (mirrors backend) |
| Coding file preview | `frontend/codingPreviewLifecycle.js` + `CodingEditor.jsx` / `App.jsx` / `codingEditorState.js` | none \| loading \| error \| image \| editor | solved |
| Custom-agent editor load | `frontend/customAgentEditorLifecycle.js` + `CustomAgentEditor.jsx` | loading \| error \| ready | solved |
| Run allowance | `lifecycles/spend.py` + `run_control.public_run` + `frontend/spendLifecycle.js` | ok \| warn \| critical \| capped | solved |
| Editor save/run | `frontend/editorActionLifecycle.js` + `CodingEditor.jsx` / `App.jsx` | idle \| saving \| running | solved |
| Hold-to-dictate | `frontend/dictationLifecycle.js` + `App.jsx` | idle \| listening (voice live forces idle) | solved |
| Setup surface | `frontend/setupLifecycle.js` + `App.jsx` | unknown \| ready \| first_run \| blocked | solved |
| Google account row | `lifecycles/google_auth.py` + `frontend/googleAuthLifecycle.js` | not_configured \| disconnected \| pending \| connected \| error | solved (UI reads `status`) |
| Gmail probe | `frontend/googleAuthLifecycle.js` | hidden \| ok \| unavailable | solved |
| Host shell session | `lifecycles/shell_session.py` + `shell_runner.py` | missing \| open \| closed | solved |
| Host shell strip | `frontend/shellSessionLifecycle.js` | closed \| open \| busy | solved (busy is the client latch on open) |
| Chat title | `lifecycles/chat_title.py` + `memory/chat_log.py` | placeholder \| named | solved |

## Left implicit on purpose

These were reviewed and kept as they are. Folding them into an exclusive phase would hide a legal combination or mirror something this app does not own.

- Composer send (`sending`, live reply, queue length) stays three independent flags. `SendPipeline` is only a label.
- SWE localize → patch → test → critic is a step sequence inside `SwePhase.RUNNING`. Critic retries are a counter. The phase machine already owns pause, finish, cancel, and fail.
- Quiet hours are a clock check. The schedule fire machine already has `quiet_hours`.
- Folder grant `read` / `read_write`, theme, web-search, plugin enable, usage range filters, and the Plugins surface filter are property modes.
- Hunk keep/undo is a set of accepted indexes on top of the workspace-review phase.
- Request latches (`googleAuthBusy`, `localEndpointBusy`, `dreamBusy`, `setupPromptBusy`, save flash) are in-flight bits, not lifecycles.
- MCP HTTP falls back from a streamable session to one call. That attempt is not stored.
- Compaction and ingest debounce reshape prompts. They are not user-visible phases.
- CI watch and Anthropic batch `processing_status` copy external APIs.
- Plugin `enabled` and an MCP tool allow-list are a boolean and a set, not a phase.
- Tauri `RunningBackend` is a process-handle sum type (Dev vs Sidecar).
- OAuth redirect failures stay on the app notice. The status endpoint does not retain that error string.
- Architect proposal vs `editor-armed` is one pair of files. `arm_editor_pass` and `take_editor_pass` are the only mutators.
- Canvas share is whether a share token is set. Routine `run_mode` is `isolated` or `continue`. Plugin `transport` and `origin` are tags.
- Workspace Run picks an interpreter in `command_for_path` only. A test result can be both `passed` and `skipped`.
- Thumbs are `up` or `down` through `_norm_vote`. In-session `/loop` returns the quiet-hours clock result and does not store a fire status.
- `custom_agents/schedule.py` still names `weekly`, and nothing calls that helper. Live routine kinds stay daily / interval / once.
- A workspace-change park omits its reason, so it stores the token-budget default. That label was not given its own wake.

Operational counters (not exclusive FSMs): desktop `stuck`/`zoom_at`, SWE `critic_retries` / write streak counters.
