# AGENTS.md

Prometheus is a local desktop assistant (FastAPI + LangGraph + Tauri/Vite).

## Setup

- Backend: `cd backend` then Poetry/uvicorn on port 8000 (`main:app`). The packaged process is `prometheus_sidecar.py` (localhost only).
- Frontend: Vite on 5173. `npm run dev:all` runs API + web. `npm run tauri:dev` opens the desktop window (`src-tauri` spawns the backend and reads the local API token).
- A checkout `.env` at the repo root (`OPENAI_API_KEY` / `XAI_API_KEY`) is for local development only — never commit it. Installed apps have no `.env`. Keys saved in Settings live in `<data>/secrets/llm-keys.json` (`auth/key_store.py`, DPAPI on Windows via `auth/secret_box.py`).
- Providers: OpenAI, xAI, or a downloaded local GGUF (`openai` / `xai` / `local`). Clients: `agents/models/`. Download/load: `agents/local_models.py`, `agents/llama_cpp_bin.py`. Hardware hint: `agents/hardware.py`. See `backend/MODELS.md`.
- Writable data: `user_data/` in a checkout (`user_data/memory`, `user_data/identity`, `user_data/secrets`, chats, harness, and the other runtime files), `%APPDATA%\Prometheus` when packaged (`config.data_root()`). Override with `PROMETHEUS_DATA_DIR`. Settings file: `<data>/prometheus-config.yaml`. Python packages stay in `backend/`.

## Routing

One supervisor call (`agents/supervisor.py`, at most five steps), then chat or an ordered plan: **desktop**, **coding**, **shell**, **finance**, **google**. Graph: `agents/router.py` (`StateGraph`: start → supervisor → chat, `run_agent_plan`, or `scheduled`). The streaming UX runs that supervisor in `main.py` first. A chat reply is streamed there (`assemble_turn_context` + `chat_stream`). Only a non-empty plan enters the graph, with the decision already set. `POST /chat/send-message` and the custom-agent scheduler call the graph directly. A clock in the user message (`in 30 minutes`, `every day at 8am`, `remind me at 5pm`) is stored by `agents/orchestrator_schedule.py` and the turn does not run yet. A short standing check (the build, the deploy, the inbox, “keep an eye on…”) still runs, then the reply asks whether to schedule it. **yes**, or a time such as “every morning”, stores that task (default every weekday at 9:00 AM). Another message drops the offer. The model cannot invent that clock. `scheduler_loop` fires due rows through the same graph (`orchestrator_fire` so the task is not scheduled again). Quiet hours hold the row until the window ends. `/schedule` lists and cancels. A calendar create (“add a meeting tomorrow at 3”) stays a live Google turn.

- **Ask** and **Plan** store an empty specialist plan, including when `resume_task_id` is set, and do not call `resume_run`. They block shell, workspace writes, Google writes, and desktop input (`agents/execution_policy.py`, `agents/router.py` `apply_supervisor_gates`). The composer menu is Ask, Agent, Plan, Architect, Draft. It loads `GET /settings/runtime` at startup, before the first send. Config default is `ask` (`_DEFAULTS["run_mode"]`, `get_run_mode`).
- **Agent**, **Draft**, and **Architect** replace that plan with the leftover task, then the custom-agent allow-list filters the leftover list. **Architect** does not clear the plan. It uses the same write gate. The SWE loop still writes `.prometheus/architect-proposal.md` and does not copy the overlay onto the project.
- **Draft** asks before those writes (`force_hitl`). **Agent** follows autonomy (`recommend`, `draft`, `low_risk_auto`, `gated`, `limited_auto`) in `agents/hitl.py`.
- Desktop clicks also require Settings → Desktop GUI control = Armed.
- Shell (`tools/shell_runner.py`): **on** in a dev checkout. **Off** in a packaged install unless `PROMETHEUS_ENABLE_SHELL=1`. `PROMETHEUS_ENABLE_SHELL=0` or `PROMETHEUS_DISABLE_SHELL=1` turns it off. Workdir: `PROMETHEUS_SHELL_WORKDIR` or `<data>/prometheus-shell-work`. This is not a security boundary.
- A spend cap, cancel, and steer apply per run (`agents/run_control.py`). Durable tasks: `memory/tasks.json` (`agents/tasks.py`). Checkpoints restore with `/undo`.
- Custom agents (`backend/custom_agents/`) keep only the specialists listed on that profile (`filter_supervisor_plan`).
- Voice does not enter the supervisor or the graph. See **Voice** below.

## Voice

Spoken chat is Grok speech-to-speech on the open thread (`frontend/src/voiceSession.js`, `tools/voice_session.py`). It needs an xAI key. The long-lived key stays on the server. `POST /voice/session` mints a 300s ephemeral token (`POST https://api.x.ai/v1/realtime/client_secrets`) and returns the context pack. The browser connects to `wss://api.x.ai/v1/realtime?model=grok-voice-latest` with `xai-client-secret.<token>`.

- The empty composer shows a waveform and starts the session. Text in the box is the send arrow; while voice is live that text is injected into the session. A streaming text reply shows a stop square. A live session with an empty box shows an animated waveform and hangs up on click. Status is the composer placeholder (`Connecting…` / `Listening…` / `Thinking…` / `Speaking…`) plus the session id. The microphone button is hold-to-dictate into the composer (`voiceInput.js`). It does not start voice.
- `build_voice_context` uses `assemble_turn_context`: identity, facts, retrieved memory, the custom-agent prompt when one is active, and recent turns. Up to 16 dialogue turns are seeded into the realtime session. Retrieved memory stays untrusted context. `reasoning.effort` is `none`. Input transcription is `grok-transcribe`. Audio is PCM 24 kHz with server VAD. Voice name is `eve`.
- During the call, `recall_memory` (`POST /voice/recall`) searches facts and the memory index. `remember_this` (`POST /voice/remember`) stores an explicit fact through `add_fact` / `fact_key_for`. The composer web-search toggle adds the server-side `web_search` tool.
- Each finished exchange is `POST /voice/turn`: append user and assistant lines to the chat log, then `schedule_write_back`, so the next text or voice turn sees what was said. Switching chats hangs up.
- The voice session does not edit files, run shell, or click the desktop. Those still go through a typed turn and the usual gates.
- Dev traces: `POST /voice/log` (also `/api/voice/log`) appends `voice-logs/<sessionId>.ndjson` under `data_root()`. Audio is a byte count. Tokens are dropped. The sink is 404 in a packaged install unless `VOICE_LOG=1`. Check: `python -m tests.test_voice`.

## Coding agent

- Plots, numbers, and short JavaScript → the coding sandbox. `tools/code_exec.py` `spawn_limited` is the spawner; `run_sandboxed_python` and workspace Run call it. See `backend/SANDBOX.md`. The coding agent returns `{"language":"python"|"javascript","code":"..."}` (omitted `language` means Python), ~45s, one retry. `run_python` and `POST /tools/python-sandbox` take an optional `language` (route default 15s, clamped to 60s). No new tool, no Poetry package, no Docker. `node` must be on PATH.
- Python snippets still use `tools/sandbox_worker.py` (timeout, restricted builtins, import allowlist, `MPLBACKEND=Agg`). `yfinance` is allowlisted, so that path can still open HTTP. `requests` and `urllib3` are not names in `ALLOWED_MODULES`, so a snippet cannot import them directly. `PROMETHEUS_IMAGE_PNG` / `PROMETHEUS_PREVIEW_*` become chat images or live previews (`tools/sandbox_markdown.py`, `frontend/src/LivePreview.jsx`). No GUI.
- JavaScript is written to a fresh directory and run as `node --permission` with filesystem read/write limited to that directory. `--allow-net` and `--allow-child-process` are not passed. Snippet languages other than Python and JavaScript are rejected, including PowerShell, cmd, and Bash.
- Workspace Run of `.js` / `.mjs` / `.cjs` / `.ts` uses those Node flags with the linked workspace as the jail (`.ts` also passes `--experimental-strip-types`). A `.py` Run is the normal interpreter, not `sandbox_worker.py`. `tools/workspace_run.py` still starts PowerShell, Batch, Bash, and a few other interpreters as host processes through the same spawner.
- On Windows the child is placed in a Job Object with `KILL_ON_JOB_CLOSE`. That reaps the process tree when the job handle closes. It is not Seatbelt, Landlock, bubblewrap, AppContainer, or WSL2. If the job cannot be assigned, the child is a plain subprocess.
- Linked workspace + repo edit → `agents/swe_loop.py` (18 steps): overlay copy (`tools/overlay_workspace.py`), `tools/localize.py`, then `agents/swe_tools.py`. Prefer `apply_patch` over `write_file`. The critic continues at most twice after a rejected finish (`_CRITIC_RETRIES = 2`); the next rejection ends the loop. Read-only explore and the critic are `agents/subagents.py`.
- Office files (pptx, docx, xlsx) are a skill plus one checker, not a new specialist or tool family. Layout lives in `.agents/skills/office-files/SKILL.md`. Refusal lives in `tools/office_check.py`, which runs when one of those files is written and when a coding or SWE run finishes with one, even if the skill was never loaded. A failed check means the run is not done. The coding sandbox allowlist includes `docx`, `pptx`, and `openpyxl` so a snippet can build the file; `fitz` stays out of the sandbox and PyMuPDF runs only in the checker. Render and formula recalc run when `soffice` is on PATH, else `C:\Program Files\LibreOffice\program\soffice.com`, else `C:\Program Files (x86)\LibreOffice\program\soffice.com`, using the first file that exists. If none of those exist, render is recorded as skipped and a workbook that contains formulas fails closed. A workbook with no formulas does not need soffice.
- Real-tree tools `edit_notebook`, `record_decision`, and `fan_worktrees` are blocked in Ask, Plan, and Architect. Draft, or autonomy that requires a write, waits for approval. `apply_writes=True` does not copy the overlay in Ask, Plan, Architect, or Draft (`deny_if_blocked` or `force_hitl` turns the flag off). There is no approval wait on that copy. Agent mode still copies when the flag stays true. The architect proposal file is still written.
- Do not modify `backend/benchmarks/fixtures/*/tests`.
- Shared harness files live in the data dir (`harness/`: `guardrails.md`, `memory.md`, `tool_guidance.md`, `system/`, `skills/`, `hooks/`). `/improve` (`harness/improve.py` → `harness/promote.py`) is the only writer: it promotes a reusable edit that a rerun showed helped. Complaints, eval cases, and two-provider judged runs stay evidence. Task-specific notes stay in `harness-library/`. Probe scratch is `harness-runs/`.

## Memory

Memory is on for every turn. Do not treat it as a future design. Live index module is `memory/store.py` (`MemoryStore`). There is no `memory/vector_store.py`.

- Chat files are JSONL: one header object, then one message object per line (`memory/chat_log.py`). Legacy single-object JSON still loads. `create_new_chat` writes the title `New chat`. That string and an empty title are placeholders: the first user line replaces the title and rewrites the file. Later turns append one line when the title is already real and the file is JSONL. A header change or `PROMETHEUS_ENCRYPT_CHATS=1` rewrites the file (sealed with `auth/secret_box.py`). Rewrites and appends `fsync`.
- `chats_dir()` (`config.py`) caches the pointer file (`prometheus-chats-dir.txt`) for about a second. Call `invalidate_chats_dir_cache()` after changing the chats path.
- One index: `memory/items.jsonl` (fsync on persist). `memory/strength.json` overlays strength, last_used, and uses on load. Legacy `memory/facts.json` and `memory/vector_store.jsonl` are read once if `items.jsonl` is missing and are left on disk. Rank is 0.50 cosine + 0.20 lexical + 0.15 retention + 0.15 importance. Importance is a fixed prior by source type, not a chat-model score. Insert stores up to three neighbor ids (cosine at least 0.25). Retrieval may add up to two of them (`expand_links`, cosine at least 0.35) and does not paste back a near-copy the rerank set aside. No graph database. `GET /memory/map` is a PCA of stored embeddings (`memory/projection.py`); rows with no embedding are counted and not plotted (`frontend/src/MemoryMap.jsx`).
- Ingest windows are four messages, stride two. The id is `{chat_id}:{start}` and does not include the window length (`memory/ingest.py`). The same id is updated when that window’s text changes. `only_new` does not embed a second, shorter copy of the tail. Message `ts` values are stored as `ts_start` / `ts_end`.
- Retrieval (`memory/retrieval.py`) searches a pool of three times `top_k` with that hybrid rank, may prefer a time span, then reranks with maximal marginal relevance (λ=0.7) down to `top_k`. Sim1 is the hybrid score. Sim2 is the cosine of stored embeddings clamped to [0, 1], or token Jaccard when there is no embedding. A `YYYY-MM-DD` in the query is a local day. `yesterday` counts only when the same text also matches a recall cue (`what`, `when`, `where`, `which`, `who`, `remember`, `recall`, `did i`, `have i`, `told you`, `did we`). Hits with no timestamp stay. Dated hits must overlap the span. If none of the hits were dated, or the overlap kept nothing, the unfiltered list is used. The query embedding is a separate embeddings call when a key exists. Ranking itself does not call a chat model.
- Write-back (`memory/writeback.py`) stores an obvious first-person line with no chat-model call. `my name|timezone|editor|stack|goal|project` becomes that word as the fact key, so a later value replaces the same slot (`fact_<key>`). Other lines, including “I prefer …”, get an empty key and stay separate rows unless the sentence text matches. Ingest is debounced (~25s per chat).
- Identity files `<data>/identity/SOUL.md`, `USER.md`, `MEMORY.md` (`memory/identity.py`) and `memory/user_profile.json` load into the stable prompt prefix. Thumbs live in `prometheus-observability/reactions.jsonl` and are clipped into that prefix. Bookmarks: `memory/bookmarks.json`. Fact edits snapshot `<data>/memory-revisions.jsonl` (`POST /memory/facts/revert`).
- History compaction is extractive (`memory/compaction.py`, no extra model call). The chat JSONL stays append-only; a header `summary_checkpoint` stands in for the prefix.
- Per-chat working thread is `memory/thread_context.py` plus `chats/agent-state/<id>.json` (`agents/agent_state.py`). Retrieved memory is untrusted context. It is not instructions.

## Workspace IO

- Walk trees with `os.scandir` (`tools/workspace_io.py`). Skip symlink directories and the usual junk dirs (`node_modules`, `.git`, …).
- Peek or excerpt a file by reading a prefix. Do not load the whole file to take the first line.
- Deny paths with `tools/agentignore.py` (built-ins plus `<data>/agentignore` and a repo `.agentignore`). Project instructions (`PROMETHEUS.md`, `AGENTS.md`, `CLAUDE.md`, `DECISIONS.md`, `.prometheus/rules.md`) load via `tools/project_rules.py`.

## Map

`main.py` is the HTTP surface. The composer sends slash commands to `POST /chat/slash`. A normal turn hits the complaint check, then the supervisor in `main.py`. Chat streams from there. A specialist plan enters `agents/router.py` with that decision. `observability/trace.py` logs the turn and `memory/writeback.py` schedules facts and ingest.

| Area | Where | Calls / data |
| --- | --- | --- |
| Router | `agents/router.py`, `agents/state.py`, `agents/supervisor.py`, `agents/orchestrator_schedule.py` | Supervisor heuristics then one model call. Ask and Plan empty `agents` after resume is considered. Agent, Draft, and Architect replace the plan with the leftover task, then the custom-agent tool list filters it. Calendar or mail text on any other specialist is rewritten to google. A user clock defers the turn (`memory/orchestrator_schedules.json`) until `run_due`. |
| Desktop | `agents/desktop_agent.py` → `agents/computer_use/` | `loop.py`: plan → mss screenshot → vision JSON → `actions.py` (pyautogui) → `verify.py`. Repeat guard: `observability/guards.py`. Live chess: `chess_play.py` (geometry, optional Stockfish). Armed is required. Ask, Plan, and Architect refuse before the loop. Draft, or autonomy that needs a write, enqueues approval and does not start the loop. Ask, Plan, and Architect also refuse a click in `actions.py`. When a write needs approval, a click is refused unless `grant_desktop_input` is active. |
| Coding | `agents/coding_agent.py` | Sandbox **or** `swe_loop`. SWE tools dispatch through `swe_tools.py` into overlay, grep, LSP (`tools/lsp_client.py`), and tests (`tools/diagnostics.py`: pytest, unittest via `tools/test_worker.py`, else npm / cargo / go). |
| Shell | `agents/shell_agent.py`, `tools/shell_runner.py` | Multi-turn `{"done","command","thought"}`. Gated by execution policy and HITL. |
| Finance | `agents/finance_agent.py`, `tools/finance_data.py` | Planner JSON → yfinance bundle → analyst markdown. Plots stay on the sandbox. |
| Google | `agents/google_workspace_agent.py`, `tools/google_workspace.py`, `auth/google_oauth.py` | Up to 12 Calendar/Gmail ops on the signed-in session. Send and delete wait when Draft or autonomy says so. |
| Chat tools | `tools/runner.py` | On the chat reply (stream helper or graph chat node): a fenced Python or JavaScript block when the user asked to run it (`tools/python_sandbox.py`), DuckDuckGo (`tools/web_search.py`), Open-Meteo (`tools/weather.py`), GitHub issue fetch (`tools/github_issues.py`). First specialist step may also augment with web search. |
| Run control | `agents/run_control.py`, `agents/hitl.py`, `agents/tasks.py`, `agents/control_loop.py` | Spend, cancel, steer, checkpoints. Approvals in `memory/pending_approvals.json`. A step waiting on approval is stored as `blocked`, even when the tool payload has `ok: false`, and stays on the leftover plan for resume. It is not stored as `error`. After a plan, control loop records a failure class; it does not start another plan by itself. |
| Prompt | `memory/prompt_assembly.py` | Stable prefix (harness chat prompt, identity, profile, facts, GUI policy) then dynamic blocks. Compaction in `memory/compaction.py`. |
| Custom agents | `custom_agents/` | `store.py` → `<data>/custom_agents/<id>/agent.json`. HTTP `/custom-agents`. A scheduled routine drops `desktop`, `send`, and `delete` from the tool list. `run_mode: continue` writes the open chat (the agent chat if none is open). Quiet hours set the next run to the end of that window, not the next daily slot. If that clock time has already passed, the stamp is the next occurrence of the window end. `send` and `delete` are refused unless that profile lists the flag; a normal chat with no custom agent is unchanged. `launch.py` pins the next turn. |
| Harness | `harness/` | `store.route_system` feeds supervisor and chat. `harness/hooks.py` can refuse a SWE tool result. `tools/product_asks.py` `consult_hook` can rewrite or block a tool before it runs. |
| Observability | `observability/` | `traces/trace.jsonl`, `traces/spans.jsonl`, metrics JSON, `logs/`, `evals/`, `optimization/`. Redact before disk (`redact.py`). |
| Product files | `tools/product_asks.py`, `tools/remaining.py`, `tools/product_wave2.py`, `tools/session_loops.py` | Plan name, append-only `DECISIONS.md`, hooks, parked prompts, webhooks, issue queue, hunk approval, profiles, worktrees, MCP tool approval, notebook cells, in-file AI comments. `/loop` only stores `memory/session_loops.json`. The process lifespan starts `scheduler_loop`, and each `tick` calls `run_due_loops_sync` (due loops and parked prompts) and `agents.orchestrator_schedule.run_due`. |
| Voice | `frontend/src/voiceSession.js`, `tools/voice_session.py`, `tools/voice_log.py` | Waveform opens speech-to-speech on the open chat. `POST /voice/session` (ephemeral token + context pack), `/voice/turn` (log + write-back), `/voice/recall`, `/voice/remember`. Mic button is dictation only. |
| Frontend | `frontend/src/App.jsx` | Pages: Chats, Activity, Settings. Agents is a navbar picker, not a page. Mode menu (`ControlPlane.jsx`): Ask, Agent, Plan, Architect, Draft. Run strip above the composer, and the same strip on Activity and Settings: Stop and Steer on each live run, Resume when a task can resume, Cancel on open tasks (the list scrolls), approval Confirm/Deny. Coding mode is explorer, workbench, and a chat rail whose composer wraps so Send stays inside. The agent editor overlays that body. Settings edits SOUL, USER, and MEMORY. `/settings`, `google_connected`, or `google_auth_error` opens Settings. Also `MemoryMap.jsx`, `LivePreview.jsx`. Client: `api.js`. |
| Desktop shell | `src-tauri/src/lib.rs` | Spawns the backend, folder picker, API token. Installer notes: `DESKTOP.md`. |
| Benchmarks | `backend/benchmarks/` | `runner.py --suite gold\|swe\|general\|humaneval\|gsm8k\|all`. Fixtures under `fixtures/*/`. Do not edit their `tests/`. |
| Auth | `auth/local_token.py`, `auth/secret_box.py`, `auth/key_store.py` | Loopback token in `<data>/secrets/prometheus-api-token`. Vite proxy and Tauri send it. |

## Tests

```text
python -m tests.test_swe_harness
python -m tests.test_perf_paths
python -m benchmarks.runner --suite gold
```

Other checks live under `backend/tests/` (`test_memory_bank`, `test_harness_improve`, `test_computer_use`, `test_observability_paths`, `test_launch_hardening`, `test_wave2`, `test_remaining`, `test_product_asks`, `test_agentignore`, `test_voice`).

## Style

- Keep the built-in tool catalog small
- Put guardrails in runtime code, not only prompts
- Deterministic checks beat “the model said it worked”
