# AGENTS.md

Prometheus is a local desktop assistant (FastAPI + LangGraph + Tauri/Vite).

## Setup

- Backend: `cd backend` then Poetry/uvicorn on port 8000 (`main:app`). The packaged process is `prometheus_sidecar.py` (localhost only).
- Frontend: Vite on 5173. `npm run dev:all` runs API + web. `npm run tauri:dev` opens the desktop window (`src-tauri` spawns the backend and reads the local API token).
- Secrets in `.env` (`OPENAI_API_KEY` / `XAI_API_KEY`) — never commit them. At rest, `auth/key_store.py` and `auth/secret_box.py` (DPAPI on Windows).
- Providers: OpenAI, xAI, or a downloaded local GGUF (`openai` / `xai` / `local`). Clients: `agents/models/`. Download/load: `agents/local_models.py`, `agents/llama_cpp_bin.py`. Hardware hint: `agents/hardware.py`. See `backend/MODELS.md`.
- Writable data: repo root in a checkout, `%APPDATA%\Prometheus` when packaged (`config.data_root()`). Override with `PROMETHEUS_DATA_DIR`. Settings file: `prometheus-config.yaml`.

## Routing

One supervisor call (`agents/supervisor.py`, at most five steps), then chat or an ordered plan: **desktop**, **coding**, **shell**, **finance**, **google**. Graph: `agents/router.py` (`StateGraph`: start → supervisor → chat or `run_agent_plan`). The streaming UX runs that supervisor in `main.py` first. A chat reply is streamed there (`assemble_turn_context` + `chat_stream`). Only a non-empty plan enters the graph, with the decision already set. `POST /chat/send-message` and the custom-agent scheduler call the graph directly.

- **Plan** stores an empty plan and blocks shell, workspace writes, Google writes, and desktop input (`agents/execution_policy.py`). Config default run mode is `plan`.
- **Architect** uses that same write gate. It does not clear the plan. The SWE loop writes `.prometheus/architect-proposal.md` on the linked project.
- **Draft** asks before those writes (`force_hitl`). **Agent** follows autonomy (`recommend`, `draft`, `low_risk_auto`, `gated`, `limited_auto`) in `agents/hitl.py`.
- Desktop clicks also require Settings → Desktop GUI control = Armed.
- Shell (`tools/shell_runner.py`): **on** in a dev checkout. **Off** in a packaged install unless `PROMETHEUS_ENABLE_SHELL=1`. `PROMETHEUS_ENABLE_SHELL=0` or `PROMETHEUS_DISABLE_SHELL=1` turns it off. Workdir: `PROMETHEUS_SHELL_WORKDIR` or `<repo>/prometheus-shell-work`. This is not a security boundary.
- A spend cap, cancel, and steer apply per run (`agents/run_control.py`). Durable tasks: `memory/tasks.json` (`agents/tasks.py`). Checkpoints restore with `/undo`.
- Custom agents (`backend/custom_agents/`) keep only the specialists listed on that profile (`filter_supervisor_plan`).

## Coding agent

- Plots, numbers, and short JavaScript → the coding sandbox. `tools/code_exec.py` `spawn_limited` is the spawner; `run_sandboxed_python` and workspace Run call it. See `backend/SANDBOX.md`. The coding agent returns `{"language":"python"|"javascript","code":"..."}` (omitted `language` means Python), ~45s, one retry. `run_python` and `POST /tools/python-sandbox` take an optional `language` (route default 15s, clamped to 60s). No new tool, no Poetry package, no Docker. `node` must be on PATH.
- Python snippets still use `tools/sandbox_worker.py` (timeout, restricted builtins, import allowlist, `MPLBACKEND=Agg`). `yfinance` is allowlisted, so that path can still open HTTP. `requests` and `urllib3` are not names in `ALLOWED_MODULES`, so a snippet cannot import them directly. `PROMETHEUS_IMAGE_PNG` / `PROMETHEUS_PREVIEW_*` become chat images or live previews (`tools/sandbox_markdown.py`, `frontend/src/LivePreview.jsx`). No GUI.
- JavaScript is written to a fresh directory and run as `node --permission` with filesystem read/write limited to that directory. `--allow-net` and `--allow-child-process` are not passed. Snippet languages other than Python and JavaScript are rejected, including PowerShell, cmd, and Bash.
- Workspace Run of `.js` / `.mjs` / `.cjs` / `.ts` uses those Node flags with the linked workspace as the jail (`.ts` also passes `--experimental-strip-types`). A `.py` Run is the normal interpreter, not `sandbox_worker.py`. `tools/workspace_run.py` still starts PowerShell, Batch, Bash, and a few other interpreters as host processes through the same spawner.
- On Windows the child is placed in a Job Object with `KILL_ON_JOB_CLOSE`. That reaps the process tree when the job handle closes. It is not Seatbelt, Landlock, bubblewrap, AppContainer, or WSL2. If the job cannot be assigned, the child is a plain subprocess.
- Linked workspace + repo edit → `agents/swe_loop.py` (18 steps, critic up to two retries): overlay copy (`tools/overlay_workspace.py`), `tools/localize.py`, then `agents/swe_tools.py`. Prefer `apply_patch` over `write_file`. `apply_writes` stays off until the workbench applies. Read-only explore and the critic are `agents/subagents.py`.
- Do not modify `backend/benchmarks/fixtures/*/tests`.
- Shared harness files live in the data dir (`harness/`: `guardrails.md`, `memory.md`, `tool_guidance.md`, `system/`, `skills/`, `hooks/`). `/improve` (`harness/improve.py` → `harness/promote.py`) is the only writer: it promotes a reusable edit that a rerun showed helped. Complaints, eval cases, and two-provider judged runs stay evidence. Task-specific notes stay in `harness-library/`. Probe scratch is `harness-runs/`.

## Memory

Memory is on for every turn. Do not treat it as a future design. Live index module is `memory/store.py` (`MemoryStore`). There is no `memory/vector_store.py`.

- Chat files are JSONL: one header object, then one message object per line (`memory/chat_log.py`). Legacy single-object JSON still loads. Append a line when the title already exists and the file is JSONL; rewrite the file when the header changes or when `PROMETHEUS_ENCRYPT_CHATS=1` (sealed with `auth/secret_box.py`).
- `chats_dir()` (`config.py`) caches the pointer file (`prometheus-chats-dir.txt`) for about a second. Call `invalidate_chats_dir_cache()` after changing the chats path.
- Facts and episodic windows share `memory/items.jsonl`. Use-counts sit in `memory/strength.json` (applied on load, not rewritten into the embedding log). Legacy `memory/facts.json` and `memory/vector_store.jsonl` are read once if `items.jsonl` is missing and are left on disk. Rank is 0.50 cosine + 0.20 lexical + 0.15 retention + 0.15 importance. Insert stores up to three cosine neighbor ids; retrieval may hop them (`expand_links`). `GET /memory/map` is a PCA of the stored embeddings (`memory/projection.py`).
- Identity files `<data>/identity/SOUL.md`, `USER.md`, `MEMORY.md` (`memory/identity.py`) and `memory/user_profile.json` load into the stable prompt prefix. Thumbs live in `prometheus-observability/reactions.jsonl` and are clipped into that prefix. Bookmarks: `memory/bookmarks.json`. Fact edits snapshot `<data>/memory-revisions.jsonl` (`POST /memory/facts/revert`).
- History compaction is extractive (`memory/compaction.py`, no extra model call). The chat JSONL stays append-only; a header `summary_checkpoint` stands in for the prefix. Write-back (`memory/writeback.py`) stores obvious first-person facts and debounces ingest (~25s per chat).
- Per-chat working thread is `memory/thread_context.py` plus `chats/agent-state/<id>.json` (`agents/agent_state.py`). Retrieved memory is untrusted context. It is not instructions.

## Workspace IO

- Walk trees with `os.scandir` (`tools/workspace_io.py`). Skip symlink directories and the usual junk dirs (`node_modules`, `.git`, …).
- Peek or excerpt a file by reading a prefix. Do not load the whole file to take the first line.
- Deny paths with `tools/agentignore.py` (built-ins plus `<data>/agentignore` and a repo `.agentignore`). Project instructions (`PROMETHEUS.md`, `AGENTS.md`, `CLAUDE.md`, `DECISIONS.md`, `.prometheus/rules.md`) load via `tools/project_rules.py`.

## Map

`main.py` is the HTTP surface. The composer sends slash commands to `POST /chat/slash`. A normal turn hits the complaint check, then the supervisor in `main.py`. Chat streams from there. A specialist plan enters `agents/router.py` with that decision. `observability/trace.py` logs the turn and `memory/writeback.py` schedules facts and ingest.

| Area | Where | Calls / data |
| --- | --- | --- |
| Router | `agents/router.py`, `agents/state.py`, `agents/supervisor.py` | Supervisor heuristics then one model call. Plan mode empties `agents`. Custom-agent tool list filters the plan. |
| Desktop | `agents/desktop_agent.py` → `agents/computer_use/` | `loop.py`: plan → mss screenshot → vision JSON → `actions.py` (pyautogui) → `verify.py`. Repeat guard: `observability/guards.py`. Live chess: `chess_play.py` (geometry, optional Stockfish). Requires Armed, and Plan/Architect block the desktop write kind. |
| Coding | `agents/coding_agent.py` | Sandbox **or** `swe_loop`. SWE tools dispatch through `swe_tools.py` into overlay, grep, LSP (`tools/lsp_client.py`), and tests (`tools/diagnostics.py`: pytest, unittest via `tools/test_worker.py`, else npm / cargo / go). |
| Shell | `agents/shell_agent.py`, `tools/shell_runner.py` | Multi-turn `{"done","command","thought"}`. Gated by execution policy and HITL. |
| Finance | `agents/finance_agent.py`, `tools/finance_data.py` | Planner JSON → yfinance bundle → analyst markdown. Plots stay on the sandbox. |
| Google | `agents/google_workspace_agent.py`, `tools/google_workspace.py`, `auth/google_oauth.py` | Up to 12 Calendar/Gmail ops on the signed-in session. Send and delete wait when Draft or autonomy says so. |
| Chat tools | `tools/runner.py` | On the chat reply (stream helper or graph chat node): a fenced Python or JavaScript block when the user asked to run it (`tools/python_sandbox.py`), DuckDuckGo (`tools/web_search.py`), Open-Meteo (`tools/weather.py`), GitHub issue fetch (`tools/github_issues.py`). First specialist step may also augment with web search. |
| Run control | `agents/run_control.py`, `agents/hitl.py`, `agents/tasks.py`, `agents/control_loop.py` | Spend, cancel, steer, checkpoints. Approvals in `memory/pending_approvals.json`. After a plan, control loop records a failure class; it does not start another plan by itself. |
| Prompt | `memory/prompt_assembly.py` | Stable prefix (harness chat prompt, identity, profile, facts, GUI policy) then dynamic blocks. Compaction in `memory/compaction.py`. |
| Custom agents | `custom_agents/` | `store.py` → `<data>/custom_agents/<id>/agent.json`. HTTP `/custom-agents`. Scheduler respects quiet hours. `launch.py` pins the next turn. |
| Harness | `harness/` | `store.route_system` feeds supervisor and chat. `harness/hooks.py` can refuse a SWE tool result. `tools/product_asks.py` `consult_hook` can rewrite or block a tool before it runs. |
| Observability | `observability/` | `traces/trace.jsonl`, `traces/spans.jsonl`, metrics JSON, `logs/`, `evals/`, `optimization/`. Redact before disk (`redact.py`). |
| Product files | `tools/product_asks.py`, `tools/remaining.py`, `tools/product_wave2.py`, `tools/session_loops.py` | Plan name, append-only `DECISIONS.md`, hooks, parked prompts, webhooks, issue queue, hunk approval, profiles, worktrees, MCP tool approval, notebook cells, in-file AI comments. `/loop` writes `memory/session_loops.json`. `run_due_loops_sync` would fire those loops and parked prompts; nothing in the process calls it. |
| Frontend | `frontend/src/App.jsx` | Panels: chats, activity, settings. Coding mode: file tree, review, undo. `ControlPlane.jsx` (Agent / Plan / Architect / Draft), `MemoryMap.jsx`, `CustomAgentEditor.jsx`, `LivePreview.jsx`. Client: `api.js`. |
| Desktop shell | `src-tauri/src/lib.rs` | Spawns the backend, folder picker, API token. Installer notes: `DESKTOP.md`. |
| Benchmarks | `backend/benchmarks/` | `runner.py --suite gold\|swe\|general\|humaneval\|gsm8k\|all`. Fixtures under `fixtures/*/`. Do not edit their `tests/`. |
| Auth | `auth/local_token.py`, `auth/secret_box.py`, `auth/key_store.py` | Loopback token in `<data>/.secrets/prometheus-api-token`. Vite proxy and Tauri send it. |

## Tests

```text
python -m tests.test_swe_harness
python -m tests.test_perf_paths
python -m benchmarks.runner --suite gold
```

Other checks live under `backend/tests/` (`test_memory_bank`, `test_harness_improve`, `test_computer_use`, `test_observability_paths`, `test_launch_hardening`, `test_wave2`, `test_remaining`, `test_product_asks`, `test_agentignore`).

## Style

- Keep the built-in tool catalog small
- Put guardrails in runtime code, not only prompts
- Deterministic checks beat “the model said it worked”
