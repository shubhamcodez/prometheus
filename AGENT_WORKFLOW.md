# Prometheus Agent Workflow

End-to-end flow from user message to reply: one orchestrator, temporary subagents that read skills, custom agents a person creates, **voice** on the open chat, **memory**, run control, and the self-improving harness.

Data root (`config.data_root()`): `user_data/` in a checkout, `%APPDATA%\Prometheus` when packaged, or `PROMETHEUS_DATA_DIR`. Memory, identity, secrets, chats, harness, and the other runtime files live there. Python packages stay in `backend/`.

---

## 1. Entry points

- **POST `/chat/send-message`** (non-streaming): single request/response.
- **POST `/chat/send-message/stream`** (streaming): SSE used by the frontend. Chat streams `delta` chunks. A specialist plan also streams step events, then one final `{ done: true, reply }`. Status events (`type: status`) mark supervisor, context, and stream phases. The first event is `{ type: "run", run_id }`.
- **POST `/chat/response`**: chat-only, no routing.
- **POST `/chat/slash`**: local commands (`tools/slash_runtime.py`) that do not start a specialist unless the command returns a prompt.
- **Voice** (`POST /voice/session`, `/voice/turn`, `/voice/recall`, `/voice/remember`): speech-to-speech on the open chat. It does not call the supervisor or the graph. See §17.

The **provider** (`openai`, `xai`, or `local`) and **API key** come from Settings (`<data>/prometheus-config.yaml`; saved keys stay in `<data>/secrets/llm-keys.json` via `auth/key_store.py`). Defaults are in `backend/MODELS.md`: OpenAI chat `gpt-5.4`, routing `gpt-5.4-mini`, xAI chat and routing `grok-4.7`. A checkout `.env` at the repo root is dev-only and is not loaded in a packaged install. A turn may also carry a **custom agent** id. That profile is a user-created agent. Until `scope_ready`, the turn asks the next scope question and does not start a plan (`custom_agents/dialogue.py`). A ready profile can be told `ask <name> to …`. Subagents the orchestrator launches are temporary and are not these profiles. `python -m custom_agents.launch --agent <name>` pins that id for the next turn.

**Run mode** in the composer menu is Ask, Agent, Plan, Architect, or Draft (`frontend/src/ControlPlane.jsx`). The menu loads `GET /settings/runtime` at startup, before the first send. Config default is `ask` (`_DEFAULTS["run_mode"]`, `get_run_mode`). Ask and Plan empty the specialist plan, including a `resume_task_id`, and do not mark that task active. They block shell, workspace writes, Google writes, desktop input, and browser actions. Agent, Draft, and Architect replace the plan with the leftover task, then the custom-agent allow-list filters it. Architect uses the write gate and does **not** clear the plan; the SWE loop still writes `.prometheus/architect-proposal.md` and does not copy the overlay onto the project. Draft still routes, but those writes wait for confirmation. Agent follows the autonomy setting. Desktop GUI control must be Armed, and that is not enough to start a click: Ask, Plan, and Architect refuse first; Draft and gated autonomy wait for approval.

Loopback routes expect the per-install token from `auth/local_token.py` (`<data>/secrets/prometheus-api-token`). Vite and Tauri attach it. The token is not served over HTTP. Empty or weak tokens are rejected and reminted (64 hex chars). To regenerate: call `auth.local_token.rotate_token()`, or delete that file and restart the backend, then restart the Vite proxy / Tauri window so they re-read the file.

---

## 2. Streaming path (main UX)

The frontend calls **`sendMessageStream`** → **POST `/chat/send-message/stream`**. Slash commands are a different route (`POST /chat/slash`) and do not enter this function.

1. **Complaint**  
   `observability/feedback_assess.py` (`is_feedback_complaint`) skips routing. Route: `feedback_assess`.

2. **No user text**  
   - A web-search query becomes “Summarize and answer based on a web search about: …”.  
   - Coding mode plus a project snapshot becomes a short project-overview prompt.  
   - Attachments and still no text → stream a **chat** reply (“Please summarize or answer based on the attached documents.”). No supervisor.  
   - Otherwise the stream ends with `{ done: true, ok: false, error: "empty message" }`.

3. **Message present**  
   - **Prometheus** (orchestrator) runs once in `main.py` (sync, in a thread), with the last eight turns and the thread summary.  
   - Returns `run_agent` and an **`agents`** list of subagent steps (`goal`, `skill`, and a tool only when the skill or a safety gate declares one). Cap: `MAX_AGENTS_PER_PLAN = 10`.  
   - `apply_supervisor_gates` runs here. Ask and Plan clear the list, including a leftover task. Agent, Draft, and Architect replace the list with that leftover task, then a custom agent drops a tool runtime that is not in its tool list. A step with no tool name stays.

4. **If `run_agent` is false or `agents` is empty**  
   - Does **not** enter the graph, so `resume_task_id` is not passed into `graph.ainvoke` on this path. The gates above already ran in `main.py`. `_chat_history_and_system` compacts history, retrieves memory, runs chat tools, and calls `assemble_turn_context`. A linked-project snapshot also appends the `prometheus-file:` fence instruction.  
   - SSE `delta` chunks from `client.chat_stream`, then `{ done: true, reply }`.

5. **If `run_agent` is true and the plan is non-empty**  
   - Build **initial_state** with the decision already filled in, plus attachments, chat_id, api_key, provider, custom-agent fields, **on_step**, run id, and `resume_task_id`.  
   - `graph.ainvoke`. The supervisor node keeps that decision (it does not call the model again).  
   - Each specialist step is yielded on this SSE stream and broadcast on **`/ws/agent-steps`**.  
   - The stream ends with `{ done: true, reply }`.

Between specialists the run checks **cancel** and the **spend cap**, and folds in any **steer** text the user sent to the in-flight run. A client disconnect cancels the run.

---

## 3. Non-streaming path (POST `/chat/send-message`)

Complaints short-circuit the same way. Otherwise the graph runs the supervisor itself (no precomputed decision unless the caller set one). The chat node does retrieval, tools, and `assemble_turn_context`, then a non-streaming `client.chat`. **on_step** still drains to the WebSocket. The HTTP body is `{ reply }` after the graph finishes. The custom-agent scheduler (`custom_agents/scheduler.py`) uses this graph path.

---

## 4. LangGraph router

**State:** `RouterState` (`agents/state.py`) — message, attachments, chat_id, api_key, provider, route, supervisor_decision, goal, task_spec, agent_state, run_id, task_id, resume_task_id, custom-agent fields, reply, on_step.

**Graph** (`agents/router.py`):

1. **Start** — attachments and no message → **chat**; otherwise → **supervisor**.
2. **Prometheus node** — `compute_supervisor_decision(...)`, then `apply_supervisor_gates`. Writes subagent steps (up to 10) and the first goal. Starts a run record when a plan will execute. Ask and Plan drop write specialists (finance may remain). `agents/task_spec.py` builds the task spec.
3. **After supervisor** — empty plan → **chat**; otherwise → **run_agent_plan**.
4. **Chat node** — used by the non-streaming route and by any graph call that was not given a decision. Compact history, assemble context, run `tools/runner.py`, `client.chat(...)`. Sets **reply** and **route: "chat"**. Retrieval and tools run together. The streaming chat reply calls those same functions from `main.py` and does not enter this node.
5. **run_agent_plan** — emit the supervisor step, then run each subagent in order through `agents/skill_subagent.py`. The subagent reads `SKILL.md`. If that skill declares `tools: desktop|coding|shell|finance|google`, that runtime runs with the skill text in the goal. Otherwise the subagent follows the markdown. Later steps see truncated earlier replies (last three). Optional web-search augment on the **first** step only. Step numbers are offset by 80 per step so they do not collide. A `resume_task_id` replaces the plan with the leftover durable task only in Agent, Draft, and Architect, then the custom-agent allow-list filters tool runtimes (`agents/tasks.py`, `apply_supervisor_gates`). Ask and Plan keep the empty plan. After the plan, `agents/control_loop.py` classifies a miss. It does not launch a second plan.

**Reply** sections are titled `### Subagent · /skill-name`. **route** is `run_multi_agent` when more than one section ran, otherwise the tool runtime's route when one was used.

Website work uses **browser** (`agents/browser_use/`): a text snapshot and element refs, not the desktop mouse. Playwright loads only when a real `http` or `https` page is opened and Playwright is installed. `sandbox://` needs neither. On-screen work still uses **desktop**. Calendar and Gmail use **google**. An enabled connector uses **mcp** (`plugins/runtime.py`). A single browser step is route `run_browser`.

---

## 5. Prometheus (orchestrator)

- **Model:** the chat model for the current provider. The system prompt can be overridden by the shared harness (`harness/store.py` `route_system("prometheus", …)`).
- **Internet:** JSON may include `"web_search": true` when the answer needs live open-web facts (current events, fast-changing news). That is not a subagent; chat tools then run web search. The UI globe toggle and `search the web for …` still work. Prefer this over browser-task for news lookups.
- **Output:** `run_agent`, **`agents`** (each step is `goal` plus `skill`), plus **`agent` / `goal`** copied from the first step, `reasoning`, `next_steps`. Cap: `MAX_AGENTS_PER_PLAN = 10`.
- **Heuristics** can still force a tool before the model call (coding, shell, finance, desktop, google, browser, mcp). That tool is stored on the step and mapped to a skill (`desktop-control`, `code-task`, `shell-task`, `market-data`, `google-workspace`, `browser-task`, `plugin-task`). A step that only names a skill is valid. A website, form, or booking is rewritten to the browser skill (`_browser_goal`). Calendar or mail text is rewritten to the Google skill (`_google_reroute_for`). `sandbox://` is not treated as a coding task.
- The orchestrator only **plans**. The reply comes from **chat** or from the subagents. Desktop, coding, shell, finance, and Google remain the tool runtimes a skill can declare.

---

## 6. Desktop agent

`agents/desktop_agent.py` calls `agents/computer_use/loop.py` only after `require_desktop_armed` and, when a write needs approval, after that approval runs inside `grant_desktop_input`. Ask, Plan, and Architect fail the armed check because the desktop write kind is blocked, so Armed does not start the loop. Draft and gated autonomy enqueue approval and return before the loop. `computer_use/actions.py` refuses a click, type, or other pointer action in Ask, Plan, and Architect. When a write needs approval, it also refuses that action unless `grant_desktop_input` is active.

Loop: `agents/planning.py` plan → screenshot (`computer_use/perception.py`, mss, DPI map) → vision JSON (`computer_use/vision.py`) → pyautogui (`computer_use/actions.py`: click, double-click, right-click, scroll, type, paste, press, hotkey, modifier click) → `computer_use/verify.py` (pixel hash, no extra model call). If a click does not change the screen, the next shot is a zoom around that point. `observability/guards.py` stops a repeated action. Step count scales with an implied duration (`computer_use/budget.py`). Working notes: `computer_use/memory.py`. The activity timeline keeps a few screenshots (`frontend/src/timelineMemory.js`).

A live-chess goal can take `chess_play.py` (board geometry, optional Stockfish in `engine.py`) instead of a free-form click. It does not run unless the desktop loop itself was allowed to start. Unfinished desktop goals stay on this specialist (`memory/thread_context.py`).

---

## 6b. Coding agent

Two paths inside `run_coding_agent` (`agents/coding_agent.py`):

**Sandbox** (`tools/code_exec.py`, `backend/SANDBOX.md`) — plots, numeric scripts, yfinance-in-code, or a short JavaScript snippet. `spawn_limited` is the spawner. `run_sandboxed_python` and workspace Run call it. The model returns `{"language":"python"|"javascript","code":"..."}`. Omitting `language` means Python. One retry, ~45s (the route default is 15s; the clamp max is 60s). `PROMETHEUS_IMAGE_PNG:` / `PROMETHEUS_PREVIEW_HTML|SVG|MERMAID:` lines become inline images or live previews. Tool-card stdout is redacted. No GUI. No new tool, no Poetry package, no Docker. `node` must be on PATH for JavaScript.

Python still runs in `tools/sandbox_worker.py`: timeout, restricted builtins, import allowlist, `MPLBACKEND=Agg`. `yfinance` is allowlisted, so that import can still use HTTP. `requests` and `urllib3` are not in `ALLOWED_MODULES` (`sandbox_worker.py`), so a snippet cannot import them by name. JavaScript is written to a fresh directory and run as `node --permission`, with filesystem read/write limited to that directory. `--allow-net` and `--allow-child-process` are not passed. Any other snippet language is rejected, including PowerShell, cmd, and Bash.

Workspace Run of `.js` / `.mjs` / `.cjs` / `.ts` uses the same Node flags with the linked workspace as the jail (`.ts` adds `--experimental-strip-types`). A `.py` file Run is the normal interpreter, not the worker. `tools/workspace_run.py` still launches PowerShell, Batch, Bash, Ruby, Go, PHP, Perl, Lua, and R as host processes through `spawn_limited`. `run_python` and `POST /tools/python-sandbox` take an optional `language` (`run_python` uses 20s).

On Windows the child is placed in a Job Object with `KILL_ON_JOB_CLOSE`. That reaps the process tree when the job handle closes. It is not Seatbelt, Landlock, bubblewrap, AppContainer, or WSL2. If the job cannot be assigned, the child is a plain subprocess.

**SWE loop** (`agents/swe_loop.py`) — a linked folder plus an edit/fix/implement goal. Work happens on an **overlay copy** (`tools/overlay_workspace.py`), not the user’s tree, until apply. Cap 18 steps. A rejected finish is continued at most twice (`_CRITIC_RETRIES = 2`); the next rejection ends the loop. The old `2 - (step // 6)` cutoff is gone.

1. Localize (`tools/localize.py`, then `list_dir`, `grep`, `read_file`, `goto_definition`, `git_history`).
2. `update_plan`, then surgical `apply_patch` (prefer this over `write_file`).
3. Syntax and LSP (`tools/diagnostics.py`, `tools/lsp_client.py`), then `run_tests` (pytest or the warm unittest worker `tools/test_worker.py`; npm, cargo, or `go test` when that is the project).
4. A separate **critic** (`critic_evaluate`; explore/evaluate also in `agents/subagents.py`) can send the loop back.
5. `finish` only when tests pass, diagnostics are clean, or there is a hard blocker.

Other SWE tools: `run_python` (optional `language`, default `python`; `javascript` uses the same runner), `run_script` (harness `scripts/*.py` only), `write_note`, `record_decision` (append-only `DECISIONS.md`), `edit_notebook`, `fan_worktrees`, `set_status`, `mcp_call` (only after `POST /mcp/approve`). `tools/product_asks.py` `consult_hook` can rewrite args or refuse a tool. `edit_notebook`, `record_decision`, and `fan_worktrees` go through `_real_workspace_write`: Ask, Plan, and Architect are blocked; Draft, or autonomy that requires a write, waits for approval and does not touch the tree until then. `apply_writes=True` does not copy the overlay in Ask, Plan, Architect, or Draft — those modes turn the flag off, with no approval step on the copy. Agent mode still copies when the flag stays true. The workbench still reviews before apply. Do not edit `backend/benchmarks/fixtures/*/tests`.

Architect mode still writes `.prometheus/architect-proposal.md` from this loop, including when the overlay copy was blocked. `tools/project_rules.py` will load that file on a later turn.

Office files (`.pptx`, `.docx`, `.xlsx`) are not a specialist and not a new tool catalog. Layout lives in `.agents/skills/office-files/SKILL.md` (margins, type size, fonts, pptxgenjs when Node can load it, python-docx, openpyxl formulas left as formulas). Refusal lives in `tools/office_check.py`, hooked from `write_file` / `apply_patch` and from the SWE finish path, including when the skill was never loaded. A failed check keeps the run open. PDF render and formula recalc run when `soffice` is on PATH, else `C:\Program Files\LibreOffice\program\soffice.com`, else `C:\Program Files (x86)\LibreOffice\program\soffice.com`, using the first file that exists. If none of those exist, render is recorded as skipped and a workbook that contains formulas fails closed; a workbook with no formulas still passes.

---

## 6c. Shell agent

`agents/shell_agent.py` + `tools/shell_runner.py`. On in a dev checkout. Off when packaged unless `PROMETHEUS_ENABLE_SHELL=1`. Also off when `PROMETHEUS_ENABLE_SHELL=0` or `PROMETHEUS_DISABLE_SHELL=1`. Multi-turn JSON `{"done", "command", "thought"}` under `PROMETHEUS_SHELL_WORKDIR` (default `<data>/prometheus-shell-work`). Windows uses Git Bash when `bash` is on PATH, else PowerShell (`PROMETHEUS_SHELL=bash|powershell|sh`). This is not a security boundary. Ask, Plan, and Architect block it; Draft asks first. `agents/hitl.py` `classify_shell_command` escalates write-like commands.

---

## 6d. Finance agent

`agents/finance_agent.py` + `tools/finance_data.py` (yfinance): planner JSON → `fetch_finance_bundle` → analyst markdown. Plots and regressions stay on the coding sandbox. Steps: plan (0), fetched (1), done (2).

---

## 6e. Google agent

Calendar and Gmail through the user’s OAuth session (`agents/google_workspace_agent.py`, `tools/google_workspace.py`, `auth/google_oauth.py`, `integrations/gmail_client.py`), not the desktop. Planner JSON lists up to 12 ops (`calendar_list`, `events_list`, `event_create` / `update` / `delete`, `gmail_list` / `get` / `send` / `modify`, `gmail_labels_list`). A second call summarizes the JSON. Send and delete wait for confirmation in Draft mode and whenever autonomy requires it. Login: `GET /auth/google/login` → `GET /auth/google/callback`. Tokens are sealed with `auth/secret_box.py`. Results sent back to the model are size-capped. Finance bundles use the same stable JSON (`canonical_json.py`).

---

## 6f. Browser agent

`agents/browser_use/` runs when the skill declares `tools: browser` (`.agents/skills/browser-task/SKILL.md`). The observation is a text snapshot: url, title, a version, and lines like `[4] textbox "From"`. The model names a ref. The runtime clicks that node. A ref from an older version fails closed. Actions that do not change the page can run as a batch; the batch stops when the version changes. Pay, buy, and delete are refused by the control's name, not by a sentence in the prompt. Page text is untrusted.

`sandbox://` is an offline practice site (flights, help desk, docs) and does not use a model or the network. A real page uses `playwright_session.py`, which imports Playwright only if it is installed. Ask, Plan, and Architect block the runtime because `browser` is a write kind. Draft and gated autonomy wait. A scheduled custom agent drops `browser` from its tool list.

Uploads and saved pages stay inside a folder grant (`tools/folder_grants.py`). The desktop loop still owns the physical screen, including chess.

---

## 6g. Plugin agent

`plugins/runtime.py` runs when the skill declares `tools: mcp` (`.agents/skills/plugin-task/SKILL.md`). The goal names an enabled plugin and one of its tools. The call goes through the existing MCP approval path (`tools/remaining.py` `call_mcp_tool`). Architect mode does not call plugins. A scheduled routine drops `mcp`. Public plugin rows are cached on the file stamp (`plugins/store.py`). The catalog a person can enable is `plugins/catalog.json`.

---

## 7. Run control

`agents/run_control.py` tracks the in-flight run:

- **Spend** — token cap checked before each specialist and inside the desktop loop (`/effort low|medium|high|max` → 20k / 80k / 200k / 400k, or Settings).
- **Cancel** — `/agent/runs/{id}/stop` ends the plan with “Stopped by user.”
- **Steer** — `/agent/runs/{id}/steer` is prepended to the next specialist goal.
- **Checkpoints** — `/undo` restores the latest one (`/agent/checkpoints/restore`). Durable tasks live in `memory/tasks.json`. A `resume_task_id` replaces the plan only in Agent, Draft, and Architect. Ask and Plan leave the task inactive.
- **On screen** — the same strip is above the composer and again on Activity and Settings. Each live run has Stop and Steer (child specialist panes do not). Resume appears when the task is resumable and paused, blocked, waiting for approval, or in error. Cancel is on every open task. That list scrolls. Pending approvals are Confirm and Deny on the same strip.

Pending approvals are in `memory/pending_approvals.json`. The model cannot skip `assert_allowed` / `force_hitl`. Autonomy levels: `recommend`, `draft`, `low_risk_auto`, `gated` (default: confirm writes), `limited_auto`. `classify_specialist_outcome` stores an approval pause as `blocked` before it looks at `ok: false`, so resume still sees that step (`remaining_plan` keeps `blocked`). It is not stored as `error`.

`agents/control_loop.py` checks success criteria after the plan and may append a stalled note. It does not re-enter the graph.

---

## 8. Step emission and WebSocket

`on_step(step, thought, action, description, result, done, screenshot_base64=None)` is called by the supervisor step and by each specialist. Descriptions are prefixed with `[Desktop]`, `[Coding]`, `[Shell]`, `[Finance]`, or `[Google]`. The streaming handler yields each step as SSE and **drain_steps** (non-streaming) broadcasts the same payload on **`/ws/agent-steps`**. Desktop steps may include a base64 screenshot. `observability/actions.py` also persists specialist steps.

---

## 9. Context assembly (every model call)

`memory/prompt_assembly.py` builds a stable prefix first (harness chat prompt, custom-agent text, project rules, identity, GUI policy, user profile, core facts, recent thumbs) and puts dynamic blocks after it (thread, task spec, working state, episodic hits, skills, tool notes) so provider prefix caches stay warm.

Budgets (overridable from config; defaults in `prompt_assembly._budgets`): system stable ~1800, system dynamic ~2400, history ~6000, memory ~1400, facts ~500, identity ~900 tokens.

`compact_history` (`memory/compaction.py`) is extractive: older turns become a bounded summary, the recent tail stays verbatim, and prior summaries are dropped so they are not treated as policy. A header checkpoint covers turns that are no longer in the prompt tail. No extra model call.

The episodic block is whatever `memory/retrieval.py` returned. Hybrid rank (0.50 cosine + 0.20 lexical + 0.15 retention + 0.15 importance) fills a pool of three times `top_k`. A `YYYY-MM-DD` in the query prefers that local day, and `yesterday` does so only on a recall question. Undated hits stay. If that preference matches nothing, the unfiltered pool is reranked instead. Maximal marginal relevance then keeps `top_k` (λ=0.7): Sim1 is the hybrid score, and Sim2 is the cosine of stored embeddings clamped to [0, 1], or token Jaccard when there is no embedding. A neighbor hop does not paste back a near-copy the rerank set aside. Retrieved blocks are labeled untrusted. They are evidence, not instructions. `inject_memory_into_user_message` leaves the user turn unchanged.

---

## 10. Memory (live)

Stores under the data directory. The index object is `memory.store.MemoryStore` (`memory/__init__.py` `get_memory_store`). There is no `memory/vector_store.py` module.

| Store | File / module | What it keeps |
| --- | --- | --- |
| Chat log | chats directory, `*.json` (`memory/chat_log.py`) | Header line + one JSON object per message. Legacy single-object files still load. Saves `fsync` on rewrite and on append. `PROMETHEUS_ENCRYPT_CHATS=1` seals the file and disables line append. `create_new_chat` titles the file `New chat`; the first user line replaces that placeholder. |
| Memory index | `memory/items.jsonl` + `memory/strength.json` | One index for episodic windows, semantic facts, and summaries. Persist `fsync`s `items.jsonl`. Strength (S, last_used, uses) is overlaid on load. Rank: 0.50 cosine + 0.20 lexical + 0.15 retention + 0.15 importance (fixed prior by source type), then maximal marginal relevance on a pool of three times `top_k` (λ=0.7; Sim1 is the hybrid score; Sim2 is cosine of stored embeddings clamped to [0, 1], or token Jaccard when there is no embedding). Up to three insert-time neighbor ids; retrieval adds at most two and does not paste back a near-copy the rerank set aside. No graph database. Legacy `vector_store.jsonl` and `facts.json` migrate once when `items.jsonl` is missing and stay on disk. |
| Facts API | `memory/facts.py` | Same index. A non-empty key replaces the previous fact with that key. Revisions: `<data>/memory-revisions.jsonl`. |
| Profile | `memory/user_profile.json` | Long-lived identity fields. A copy beside the package is only a legacy seed. |
| Identity | `identity/SOUL.md`, `USER.md`, `MEMORY.md` | Always-loaded prompt files (`memory/identity.py`). |
| Reactions | `prometheus-observability/reactions.jsonl` | Thumbs. A short block enters the stable prefix. |
| Bookmarks | `memory/bookmarks.json` | Pinned replies. |
| Tasks | `memory/tasks.json` | Durable plan status (`agents/tasks.py`). |
| Map | `GET /memory/map` | PCA of stored embeddings (`store.embedding_map` → `memory/projection.py`). `MemoryMap.jsx` plots those points. Rows with no embedding are not drawn. |
| Working thread | `chats/agent-state/<id>.json` | Current goal, route, unfinished desktop work. |

**Per turn**

1. Load recent chat turns and the thread summary for the supervisor (`read_chat_log` last 8, `memory/thread_context.py`).
2. On the chat path: embed the query (`memory/embeddings.py` — needs an embeddings key), hybrid-search a pool of three times `top_k` (`memory/retrieval.py`), then the date preference above, then maximal marginal relevance (λ=0.7) down to `top_k`, then clip to the memory budget. Specialist plans do not run that retrieval step. Rows with no embedding still match lexically. Ranking does not call a chat model.
3. After the reply, **write-back** (no chat-model call): a first-person / “remember” line becomes a fact. `my name`, `timezone`, `editor`, `stack`, `goal`, or `project` is the fact key and replaces that slot. Other preferences stay separate rows. Chat ingest is debounced (~25s per chat). Windows are four messages, stride two, id `{chat_id}:{start}` (`memory/ingest.py`); a growing tail updates that row instead of indexing a new partial copy. A summary checkpoint may advance on the chat header when 16 more dialogue turns have accumulated. Raw turns are not deleted.

**Chat file shape.** Line 1 is the header (`id`, `title`, branch fields, optional `summary_checkpoint`, `goal_condition`) without `messages`. Each following line is one message. `append_chat_log` appends a line when the title is already a real title and the file is JSONL. The first user line on a `New chat` placeholder rewrites the header with a title taken from that line. A later title change, a legacy file, or encrypted chats rewrite the whole file. Both paths `fsync`. `list_chats` reads headers in parallel (`parallel_work.py`). Search: `memory/chat_search.py` (`GET /chat/search`). Fork, merge, rewind, recap, and handoff are on the chat routes.

**Caches.** `chats_dir()` remembers the pointer file for about a second and must be invalidated with `invalidate_chats_dir_cache()` when Settings changes the folder. Facts and the user profile cache on mtime. The chat list cache is keyed by the chats root plus file stamps.

---

## 11. Workspace scans

Linked-project snapshots (`tools/project_repository.py`) and workspace listings walk with `os.scandir`, skip hidden and junk directories, and do not follow symlink directories. File peeks and excerpts read a prefix, not the whole file. Path listings are cached briefly. `tools/agentignore.py` denies secret filenames and `.agentignore` rules. `POST /workspace/run` (`tools/workspace_run.py`) runs one script under the linked root (Python, Node, Go, PowerShell, and a few other interpreters). It is not the host shell.

Extra folders are `GET /folders/grants`, `POST /folders/grants`, and `POST /folders/grants/remove` (`tools/folder_grants.py`, stored by `config.get_folder_grants`). Mode is `read` or `read_write`. A drive root, the home folder, and a short system path are refused. A path outside the linked project is readable only when that folder was granted. Settings shows the list (`frontend/src/FolderGrants.jsx`).

---

## 12. Custom agents

Profiles live in the data dir under `custom_agents/<id>/` (`agent.json`, `knowledge/`, skills inside the profile). HTTP: `/custom-agents` (`custom_agents/api.py`). These are the agents a person creates. Subagents from the orchestrator are temporary and are not stored here.

A new profile with a short brief has `scope_ready` false. The next turns ask, in order, what it should produce, what it must never do without asking, and whether any of it is on a schedule (`custom_agents/dialogue.py`). “That's enough” marks it ready. A brief that already names the job and a boundary starts ready.

`ask <name> to <task>` runs that other ready agent on its own chat and returns `<name> reports:` to the caller. The peer does not hand the task to a third agent. A peer that is still clarifying its scope is not given the task.

On each of that agent's turns, `custom_agents/memory_log.py` updates standing memory. Open items are what it still remembers to do. Done items are closed when a later message says so. The profile prompt includes that list.

`filter_supervisor_plan` drops a tool runtime that is not in the profile’s tool list (`coding`, `finance`, `desktop`, `shell`, `google`, `browser`, `mcp`). A skill step with no tool name stays. `send` and `delete` are flags, not router specialists: `maybe_gate_google` refuses those ops unless the profile lists the matching flag. A normal chat passes no tool list, so that check does not apply. The profile system prompt and a short skill excerpt are added to the chat system message (`custom_agents/context.py`). `custom_agents/draft.py` turns a brief into a profile. The scheduler (`custom_agents/scheduler.py`) fires a routine on its cadence and drops `desktop`, `browser`, `mcp`, `send`, and `delete` from that run’s tool list. `run_mode: continue` writes the open chat, or the agent’s own chat if none is open. Quiet hours set `next_run_at` to the end of that window (`quiet_hours_end`), not the next daily or interval slot. If that clock time has already passed, the stamp is the next occurrence of the window end. Explicit “remember” lines also go through standing memory (`custom_agents/runtime.py`, `memory_log.py`). The process lifespan starts `scheduler_loop`; each `tick` also calls `run_due_loops_sync` and `agents.orchestrator_schedule.run_due`. A user clock on a normal turn (“in 30 minutes, check the build”, “every weekday at 9 run the tests”) is stored in `memory/orchestrator_schedules.json` and replayed through the router. The supervisor model cannot invent that clock. A standing check still runs, then the reply asks whether to schedule it; yes, or a time such as “every morning”, stores the task (default every weekday at 9:00 AM). Another message drops that offer. `orchestrator_fire` keeps the replay from scheduling itself again. Quiet hours hold that row until the window ends. Creating a calendar event stays a live Google turn. `/schedule` lists and cancels.

---

## 13. Slash commands

The composer calls `POST /chat/slash` (`tools/slash_runtime.py`) before `send-message/stream`. A `kind: prompt` result is sent as the next turn. File-based commands (`tools/slash_commands.py`) under `.agents/commands`, `.prometheus/commands`, `.cursor/commands`, and `.claude/commands` expand into a prompt. Skills: `tools/skills.py` and `.agents/skills/`. A request for a pptx, docx, or xlsx selects `office-files`.

The client (`frontend/src/App.jsx`) handles these itself and does not call `slash_runtime`: `/help` (manual in `chatHelpManual.js`), `/stop` (cancel), `/compact` (`POST /chat/compact`), `/handoff` and `/recap` (chat search helpers), `/btw` and `/side` (one chat reply, no plan), `/search-memory` (`GET /chat/search`), `/introduce` (profile wizard). If the UI already has a restorable checkpoint, `/undo` restores that id instead of asking the server for the latest one.

| Command | Effect |
| --- | --- |
| `/plan` | Switch to Plan. `/plan show` prints the saved plan artifact (name from `.prometheus/plan-name`, else `PLAN.md`). `/plan <task>` plans that task. |
| `/diff` | Git status and diff for the linked folder (`tools/git_history.py`, read-only). |
| `/review` | Review markdown for the linked folder. |
| `/doctor` | Keys, workspace, and git, without printing secrets (`tools/doctor.py`). |
| `/usage`, `/context` | Token totals from recent traces, and this chat’s size. |
| `/improve` | Harness promotion (see §15). |
| `/undo` | Restore the latest run checkpoint. |
| `/rewind` | Drop messages from the end of this chat. |
| `/loop` | Stores a chat-only check-in in `memory/session_loops.json` (`tools/session_loops.py`). `/loop stop` deletes it. The lifespan scheduler calls `run_due_loops_sync`, which fires due loops and drains parked prompts. Quiet hours skip a loop tick. |
| `/schedule` | Lists or cancels orchestrator schedules, or stores one (`/schedule in 30m check the build`). The same clock phrases work as a normal message. Due rows run through the router. |
| `/goal` | Condition stored on the chat; the critic checks it after a turn. |
| `/effort` | Set the per-run token cap. |
| `/model` | `openai`, `xai`, or `local`. |
| `/cd` | Link a workspace folder. |
| `/init` | Write a project `AGENTS.md` (`tools/agents_init.py`; `/init force` overwrites). |
| `/tasks` | Durable tasks and active runs. |
| `/rename`, `/export`, `/copy` | Title, markdown export, last assistant text. |
| `/commands`, `/skills`, `/skill` | Catalog, or expand one skill into a prompt. |
| `/notify` | Desktop notification when a background run finishes. |

---

## 14. Tracing

After the turn, **trace_log** (`observability/trace.py`) records provider, route, message, reply, success, duration, and token counts. A streamed chat reply is traced in `main.py` without entering the graph. Routes include `chat`, `run_desktop`, `run_coding`, `run_shell`, `run_finance`, `run_google`, `run_multi_agent`, and **`feedback_assess`**. Spans (`observability/spans.py`) cover supervisor, retrieval, tools, llm, and each specialist. Files: `prometheus-observability/traces/trace.jsonl` and `spans.jsonl`. Metrics: `observability/metrics.py`. Structured logs: `observability/struct_log.py`. Secrets are stripped by `observability/redact.py`. Read APIs: `/observability/traces|spans|metrics|logs|actions|usage`.

---

## 15. Self-improving loop

**Complaint in chat.** A short “this reply was bad” message skips normal routing. History excluding the complaint is loaded, the other provider may answer the same user line once, and an LLM returns a diagnosis. Route: `feedback_assess`. Manual: POST `/observability/feedback-assess`.

**Batch evals (optional).** POST `/observability/evals/generate` turns traces into cases (`eval_gen.py`, `evals.py`). POST `/observability/evals/run` runs them on both cloud providers and may judge them (`eval_runner.py`). Background generation is off unless `PROMETHEUS_AUTO_EVAL_GEN=1` (`observability/auto_loop.py`). POST `/observability/optimization/run` only aggregates stats (`optimize.py`). It does not write prompts or code. POST `/observability/human-eval` generates completions and does not exec them in-process.

**`/improve`.** `harness/improve.py` reads the completed turn, the other provider’s single-turn reply, and any stored eval evidence. It proposes a procedure edit and a domain edit, reruns the task under a harness overlay, archives under `harness-library/<id>/`, and `harness/promote.py` copies into `harness/` only when a row is `helped`, reusable, and not confounded. `harness/validate.py` rejects a tree that would fail closed. Tests, syntax, and LSP stay hard evidence on coding turns. Ordinary turns do not write the harness. `route_system` is what supervisor and chat actually load.

---

## 16. Other subsystems

These are in the process. They are not extra router specialists.

| Piece | Lives | Connects |
| --- | --- | --- |
| Local model | `agents/local_models.py`, `agents/llama_cpp_bin.py`, `agents/hardware.py` | Settings download/load routes. `agents/models/local_client.py` speaks the same chat surface as OpenAI/xAI. |
| Chat-only tools | `tools/runner.py` | Weather, web search, fenced sandbox, GitHub issue text. Web search reads a few result pages (`tools/web_research.py`: extract article text, skip what robots.txt disallows, rank passages) and falls back to DuckDuckGo snippets. Weather, issues, and search hits use `tools/tool_cache.py`. Custom-agent allow-list can hide them. |
| Artifact store | `tools/artifact_store.py` | `<data>/prometheus-artifacts/`. SWE `write_note` and plan files. The model sees a handle. |
| LSP | `tools/lsp_detect.py`, `tools/lsp_client.py`, `tools/prometheus_pylsp.py` | SWE diagnostics. Install only if `PROMETHEUS_LSP_INSTALL=1`. |
| Workspace review | `tools/workspace_file_edits.py`, `frontend/src/WorkspaceFileReview.jsx` | `prometheus-file:` fences become proposed edits. Apply/discard stays in the UI. |
| Hunks / profiles / handoff | `tools/remaining.py` | `POST /workspace/hunks`, `/profiles`, `/handoff/apply`. |
| Notebooks / reviews | `tools/product_wave2.py` | Cell text, `# AI:` comments, review-host post, batch submit. |
| Automation | `main.py` + `tools/product_asks.py` | `POST /automation/webhooks`, `/automation/queue` (issue queue). `park_prompt` writes a delayed prompt. |
| Remote / A2A | `main.py` | `GET /remote` is a tiny HTML form. `POST /remote/send` and `POST /a2a/tasks` call `park_prompt` (1s delay). `scheduler.tick` drains due parked prompts through `run_due_loops_sync`. |
| Rate limit | `observability/rate_limit.py` | Token bucket on expensive localhost routes. |
| Sidecar | `prometheus_sidecar.py`, `src-tauri/src/lib.rs` | Packaged app starts the API, waits on `/health`, passes `pick_workspace_folder` and `api_token`. A Windows dev checkout launches a branded copy of the Poetry interpreter (`src-tauri/src/win_brand.rs`) so Task Manager shows Prometheus. If that copy fails, it falls back to `poetry run`. |
| Benchmarks | `benchmarks/runner.py`, `benchmarks/catalog.py` | Suites: `gold` (copy fixture gold, no model), `swe`, `general` (sandbox), `humaneval`, `gsm8k`, `all`. Downloads: `benchmarks/download.py`. |
| Voice | `frontend/src/voiceSession.js`, `tools/voice_session.py`, `tools/voice_log.py` | §17. Waveform on the open chat. Ephemeral token, same context pack, transcripts written back. |
| Frontend panels | `frontend/src/App.jsx` | Pages: Chats, Activity, Settings. Agents is a dropdown picker, not a selected page. Coding chats: explorer, workbench, chat rail; the rail composer wraps so Send stays in the rail. The waveform / send / stop button stays in that rail. The custom-agent editor overlays that body. Settings edits SOUL, USER, and MEMORY, plus keys, autonomy, spend, quiet hours, desktop arm, local model, and the memory map. A Google return to `/settings`, or `google_connected` / `google_auth_error`, opens Settings. |

---

## 17. Voice

Voice is a spoken path on the current chat. It is not a router specialist and it does not call `compute_supervisor_decision` or `graph.ainvoke`.

**Composer** (`frontend/src/App.jsx`, `frontend/src/voiceSession.js`). One primary button on the right of the composer:

- Empty box → waveform. Click starts voice. The `AudioContext` is created in that click.
- Text in the box → send arrow. A normal click calls `handleSend`. While voice is live, the same click sends `conversation.item.create` (`input_text`) and `response.create` into the open socket.
- A streaming text reply → stop square (`stopEverything`, which also hangs up voice).
- Voice live and the box empty → animated waveform. Click hangs up. Placeholder text is `Connecting…` / `Listening…` / `Thinking…` / `Speaking…` plus `session <8 hex chars>`. An `sr-only` `role="status"` repeats that line.

The microphone button (`frontend/src/voiceInput.js`) is hold-to-dictate into the textarea (Web Speech API). It is disabled while voice is live. It never opens the realtime socket.

**Start.** `POST /voice/session` (`tools/voice_session.py` `build_voice_context`, `mint_ephemeral_token`):

1. Resolve `chat_id` (body, else current chat, else `create_new_chat`).
2. Load `prompt_history`, retrieve memory for the last user line, and call `assemble_turn_context` (identity, facts, retrieved memory, custom-agent prompt, thread). `compose_instructions` appends the last eight dialogue lines and a spoken coda. Retrieved memory is labeled untrusted context.
3. Return `instructions`, up to 16 clipped user/assistant turns, tools, `voice: eve`, `model: grok-voice-latest`, `url`, `chat_id`, and a 300s ephemeral token from `POST https://api.x.ai/v1/realtime/client_secrets`. The xAI API key is not in the JSON. A missing key is HTTP 503.

The browser opens `wss://api.x.ai/v1/realtime?model=grok-voice-latest` with protocol `xai-client-secret.<token>`. Mic capture starts in parallel and buffers until `session.updated`. `session.update` sets `turn_detection: server_vad`, `reasoning.effort: none`, PCM 24 kHz in and out, and `audio.input.transcription.model: grok-transcribe`. Prior turns are `conversation.item.create` (`input_text` / `output_text`). The client plays `response.output_audio.delta` with about 150 ms of lead and stops playback on `input_audio_buffer.speech_started`.

**Memory while talking.**

- `recall_memory` → `POST /voice/recall` → `recall_for_voice` (facts + `run_retrieval_pipeline`). The client returns `function_call_output` after playback finishes, then `response.create`.
- `remember_this` → `POST /voice/remember` → `add_fact` with `fact_key_for` (`source: voice`).
- The composer web-search toggle adds the server-side `web_search` tool on `session.update`. No other specialist tools are offered. File edits, shell, and desktop clicks stay on a typed turn.

**Write-back.** On `response.done`, after the user transcript is in (or about two seconds), `POST /voice/turn` calls `record_voice_turn`: `append_chat_log` for the user line and the assistant line, then `schedule_write_back` (same fact heuristic and debounced ingest as a text turn). Switching chats calls `stop`, which flushes the open exchange first. The next text send or voice start reads those lines through `prompt_history`.

**Logs.** `POST /voice/log` and `POST /api/voice/log` (`tools/voice_log.py`) append `voice-logs/<sessionId>.ndjson` under `data_root()`. `sessionId` must match `^[a-z0-9]{4,64}$`. Audio deltas are byte counts. Token-like fields are dropped. Dev checkouts accept the post. A packaged install returns 404 unless `VOICE_LOG=1`. `python -m tools.voice_log <sessionId>` prints a short summary. `python -m tests.test_voice` covers the context pack, the token parse, and the sink.

Use headphones. On speakers the mic hears the reply and the model answers itself.

---

## 18. Summary

```
Voice?  POST /voice/session → ephemeral token + context pack → realtime socket
        spoken turn → POST /voice/turn → chat log + write-back (no supervisor)
        ↓
Slash command?  POST /chat/slash → local reply, or a prompt that continues as a turn
        ↓
POST /chat/send-message/stream
        ↓
Complaint phrase? → feedback_assess → done
No text? → attachments / web query / coding snapshot, or { error: "empty message" }
        ↓
supervisor in main.py (recent turns + thread)
        ↓
Ask, Plan, or empty agents? → compact + retrieval + chat tools → chat_stream → done
        ↓
graph.ainvoke with that decision
        spend / cancel / steer between steps
        desktop (computer use) | browser (element refs) | coding (sandbox or SWE) | shell | finance | google | mcp (one approved plugin tool)
        ↓
SSE steps + WebSocket  +  final reply
        ↓
trace_log → write-back (facts + debounced ingest)
```

**Harness**

```
Complaint → feedback_assess (evidence only)
Traces → optional eval cases → judged runs (evidence only)
/improve → rerun under overlay → write harness/ only when a reusable edit helped
```

**Memory, per turn**

```
Load chat + thread → retrieve (hybrid rank on 3× top_k, then YYYY-MM-DD / recall-yesterday, then MMR λ=0.7) on the chat path
        → assemble prompt → chat or specialists
        → compact next time → write back facts (keyed slots replace; windows upsert {chat_id}:{start})
```
