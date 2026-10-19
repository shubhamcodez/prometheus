# Prometheus Agent Workflow

End-to-end flow from user message to reply: routing, supervisor, desktop / coding / shell / finance / **google** specialists, **memory**, run control, and the self-improving harness.

---

## 1. Entry points

- **POST `/chat/send-message`** (non-streaming): single request/response.
- **POST `/chat/send-message/stream`** (streaming): SSE used by the frontend. Streams chat tokens, or runs the agent and sends one final event with the full reply.
- **POST `/chat/response`**: chat-only, no routing.
- **POST `/chat/slash`**: local commands (`/plan`, `/diff`, `/doctor`, `/usage`, `/improve`, `/loop`, `/goal`, `/effort`, `/rewind`, …) that do not start a specialist unless the command returns a prompt.

The **provider** (`openai`, `xai`, or `local`) and **API key** come from Settings (`backend/prometheus-config.yaml`; keys stay in `.env`). A turn may also carry a **custom agent** id. That profile supplies an extra system prompt and an allow-list of specialists.

**Run mode** is Agent, Plan, or Draft (`agents/execution_policy.py`). Plan forces `run_agent` false and blocks shell, workspace writes, Google writes, and desktop input. Draft still routes, but those writes wait for confirmation. Agent follows the autonomy setting. Desktop clicks also require Desktop GUI control = Armed.

---

## 2. Streaming path (main UX)

The frontend calls **`sendMessageStream`** → **POST `/chat/send-message/stream`**.

1. **Slash command**  
   Handled before the supervisor. Local results return as the reply. A command such as `/plan <task>` can set Plan mode and then continue as a normal turn.

2. **Attachments-only or empty message**  
   - No message but attachments → stream a **chat** reply from the documents.  
   - Empty message and no attachments → stream a reply to "Hello."  
   - No supervisor. Stream ends with `{ done: true, reply }`.

3. **Message present**  
   - **Supervisor** runs once (sync, in a thread), with recent turns and the thread summary.  
   - Returns `run_agent`, an **`agents`** list (`desktop` | `coding` | `shell` | `finance` | `google`), `goal`, `reasoning`, `next_steps`.  
   - Plan mode clears that list. A custom agent drops specialists that are not in its tool list.

4. **If `run_agent` is false or `agents` is empty**  
   - Stream the **chat** reply: history is compacted, identity / facts / retrieved memory are packed into the prompt, then SSE `delta` chunks and `{ done: true, reply }`.

5. **If `run_agent` is true and the plan is non-empty**  
   - Build **initial_state** (message, attachments, chat_id, api_key, provider, custom-agent fields, **on_step**, run id).  
   - Start **drain_steps**. Run the LangGraph router with `graph.ainvoke`.  
   - Each specialist step is queued and broadcast on **`/ws/agent-steps`**.  
   - The stream yields one final SSE event: `{ done: true, reply }`.

Between specialists the run checks **cancel** and the **spend cap**, and folds in any **steer** text the user sent to the in-flight run.

---

## 3. Non-streaming path (POST `/chat/send-message`)

Same **initial_state** and graph. **on_step** still drains to the WebSocket. The HTTP body is `{ reply }` after the graph finishes.

---

## 4. LangGraph router

**State:** `RouterState` — message, attachments, chat_id, api_key, provider, route, supervisor_decision, goal, task_spec, agent_state, run_id, custom-agent fields, reply, on_step.

**Graph:**

1. **Start** — attachments and no message → **chat**; otherwise → **supervisor**.
2. **Supervisor node** — `compute_supervisor_decision(...)`. Writes `agents` (up to 5) and the first goal. Starts a run record when a plan will execute. Plan mode stores an empty plan.
3. **After supervisor** — empty plan → **chat**; otherwise → **run_agent_plan**.
4. **Chat node** — compact history, assemble context, `client.chat(...)`. Sets **reply** and **route: "chat"**.
5. **run_agent_plan** — emit the supervisor step, then run each specialist in order. Later steps see truncated earlier replies. Optional web-search augment on the **first** step only. Step numbers are offset by 80 per specialist so they do not collide.

**Reply** is markdown sections (`### Desktop`, `### Coding`, `### Google`, …). **route** is `run_multi_agent` when more than one section ran, otherwise `run_desktop` / `run_coding` / `run_shell` / `run_finance` / `run_google`.

There is no embedded Playwright agent. On-screen browser work uses **desktop** (real Chrome) or **chat** (links and instructions). Calendar and Gmail use **google**.

---

## 5. Supervisor

- **Model:** the chat model for the current provider. The system prompt can be overridden by the shared harness (`route_system("supervisor", …)`).
- **Output:** `run_agent`, **`agents`**, plus **`agent` / `goal`** copied from the first step, `reasoning`, `next_steps`.
- **Heuristics** can force a one-element plan (coding, shell, finance, desktop, google) before the model call. Per-step sanitization reroutes a sub-goal when its text clearly belongs to another specialist (desktop→coding/shell, finance→coding, calendar/mail→google).
- The supervisor only **routes**. The reply comes from **chat** or from the specialists.

---

## 6. Desktop agent

Drives the real mouse and keyboard: click, double-click, right-click, scroll, type, press, hotkey. The loop is screenshot (mss) → vision JSON action → pyautogui, with a repeat guard. Step count scales with an implied duration. It does not run unless Desktop GUI control is Armed and Plan mode is off. Unfinished desktop goals stay on this specialist.

---

## 6b. Coding agent

Two paths inside `run_coding_agent`:

**Sandbox** (`tools/python_sandbox.py`, `backend/SANDBOX.md`) — plots, numeric scripts, yfinance-in-code. The model returns `{"code": "..."}`, the child process runs it (~45s, one retry), and `PROMETHEUS_IMAGE_PNG:` / preview lines become inline images. No GUI and no disk writes.

**SWE loop** (`agents/swe_loop.py`) — a linked folder plus an edit/fix/implement goal. Work happens on an **overlay copy**, not the user’s tree, until apply.

1. Localize (`list_dir`, `grep`, `read_file`, `git_history`).
2. `update_plan`, then surgical `apply_patch` (prefer this over `write_file`).
3. Syntax and LSP, then `run_tests`.
4. A separate **critic** can send the loop back (up to two retries).
5. `finish` only when tests pass, diagnostics are clean, or there is a hard blocker.

Read-only **explore** and the critic are subagents (`agents/subagents.py`). `apply_writes` is what lands the overlay on the linked project; the workbench still reviews before apply. Do not edit `backend/benchmarks/fixtures/*/tests`.

---

## 6c. Shell agent

Opt-in with `PROMETHEUS_ENABLE_SHELL=1` (`backend/SHELL.md`). Multi-turn JSON `{"done", "command", "thought"}` executed under `PROMETHEUS_SHELL_WORKDIR`. This is not a security boundary. Plan mode blocks it; Draft mode asks first.

---

## 6d. Finance agent

yfinance plus prose (`backend/FINANCE.md`): planner JSON → `fetch_finance_bundle` → analyst markdown. Plots and regressions stay on the coding sandbox. Steps: plan (0), fetched (1), done (2).

---

## 6e. Google agent

Calendar and Gmail through the user’s OAuth session (`agents/google_workspace_agent.py`), not the desktop. Planner JSON lists up to 12 ops (`calendar_list`, `events_list`, `event_create` / `update` / `delete`, `gmail_list` / `get` / `send` / `modify`, `gmail_labels_list`). A second call summarizes the JSON. Send and delete wait for confirmation in Draft mode and whenever autonomy requires it.

---

## 7. Run control

`agents/run_control.py` tracks the in-flight run:

- **Spend** — token cap checked before each specialist (`/effort low|medium|high|max` or Settings).
- **Cancel** — `/agent/runs/{id}/stop` ends the plan with “Stopped by user.”
- **Steer** — `/agent/runs/{id}/steer` is prepended to the next specialist goal.
- **Checkpoints** — `/undo` restores the latest one. Durable tasks live beside the chat and can resume a leftover plan.

Pending approvals are in `memory/pending_approvals.json`. The model cannot skip `assert_allowed` / `force_hitl`.

---

## 8. Step emission and WebSocket

`on_step(step, thought, action, description, result, done, screenshot_base64=None)` is called by the supervisor step and by each specialist. Descriptions are prefixed with `[Desktop]`, `[Coding]`, `[Shell]`, `[Finance]`, or `[Google]`. **drain_steps** broadcasts the payload on **`/ws/agent-steps`**. Desktop steps may include a base64 screenshot.

---

## 9. Context assembly (every model call)

`memory/prompt_assembly.py` builds a stable prefix first (identity, policy, core facts) and puts dynamic blocks after it (task spec, working state, episodic hits, tool notes) so provider prefix caches stay warm.

Budgets (overridable from config): system stable ~1800, system dynamic ~2400, history ~6000, memory ~1400, facts ~500, identity ~900 tokens.

`compact_history` is extractive: older turns become a bounded summary, the recent tail stays verbatim, and prior summaries are dropped so they are not treated as policy. No extra model call.

Retrieved blocks are labeled untrusted. They are evidence, not instructions.

---

## 10. Memory (live)

Stores under the data directory (`memory/`):

| Store | File / module | What it keeps |
| --- | --- | --- |
| Chat log | chats directory, `*.json` | Header line + one JSON object per message. Legacy single-object files still load. |
| Memory index | `items.jsonl` | Episodic windows, semantic facts, and summaries. Rank: 0.50 cosine + 0.20 lexical + 0.15 retention + 0.15 importance. Legacy `vector_store.jsonl` and `facts.json` migrate on first load. |
| Profile | `user_profile.json` | Long-lived identity fields for the prompt. |
| Map | `GET /memory/map` | PCA coordinates of embedded rows, drawn in Settings. |
| Working thread | agent state | Current goal, route, unfinished desktop work. |

**Per turn**

1. Load recent chat turns and the thread summary for the supervisor.
2. On the chat path: embed the query, hybrid-search, clip to the memory budget. Specialist plans do not run that retrieval step.
3. After the reply, **write-back** (no extra model call): a first-person / “remember” line becomes a fact in the same index; chat ingest is debounced (~25s per chat). A summary checkpoint may advance on the chat header. Raw turns are not deleted.

**Chat file shape.** Line 1 is the header (`id`, `title`, branch fields) without `messages`. Each following line is one message. `append_chat_log` appends a line when the title is already set and the file is JSONL. A title change or a legacy file rewrites the whole file. `list_chats` reads the header only.

**Caches.** `chats_dir()` remembers the pointer file for about a second and must be invalidated with `invalidate_chats_dir_cache()` when Settings changes the folder. Facts and the user profile cache on mtime. The chat list cache is keyed by the chats root plus file stamps.

---

## 11. Workspace scans

Linked-project snapshots and workspace listings walk with `os.scandir`, skip hidden and junk directories, and do not follow symlink directories. File peeks and excerpts read a prefix (`_read_prefix` / `_read_text_limited`), not the whole file. Path listings are cached briefly.

---

## 12. Custom agents

Profiles live in the data dir under `custom_agents/<id>/` (`agent.json`, knowledge, skills, schedule). On a turn, `filter_supervisor_plan` keeps only specialists named in that profile’s tool list. The profile system prompt and a short skill excerpt are added to the chat system message. The scheduler can fire a profile on its own cadence; quiet hours hold those runs.

---

## 13. Slash commands

Handled in `tools/slash_runtime.py` before routing:

| Command | Effect |
| --- | --- |
| `/plan` | Switch to Plan. `/plan show` prints the last SWE `PLAN.md`. `/plan <task>` plans that task. |
| `/diff` | Git status and diff for the linked folder. |
| `/doctor` | Keys, workspace, and git, without printing secrets. |
| `/usage`, `/context` | Token totals from recent traces, and this chat’s size. |
| `/improve` | Harness promotion (see §15). |
| `/undo` | Restore the latest run checkpoint. |
| `/rewind` | Drop messages from the end of this chat. |
| `/loop` | Chat-only check-in on an interval. `/loop stop` cancels. |
| `/goal` | Condition the critic checks after a turn. |
| `/effort` | Set the per-run token cap. |
| `/model` | `openai`, `xai`, or `local`. |
| `/cd` | Link a workspace folder. |
| `/init` | Write a project `AGENTS.md` (does not overwrite unless `/init force`). |

File-based commands under `.agents/commands`, `.prometheus/commands`, `.cursor/commands`, and `.claude/commands` expand into a prompt. Skills live under `.agents/skills/`.

---

## 14. Tracing

After the graph finishes, **trace_log** records provider, route, message, reply, success, duration, and token counts. Routes include `chat`, `run_desktop`, `run_coding`, `run_shell`, `run_finance`, `run_google`, `run_multi_agent`, and **`feedback_assess`**. Spans cover supervisor, retrieval, and each specialist. Traces go to **prometheus-observability/traces/trace.jsonl**.

---

## 15. Self-improving loop

**Complaint in chat.** A short “this reply was bad” message skips normal routing. History excluding the complaint is loaded, the other provider may answer the same user line once, and an LLM returns a diagnosis. Route: `feedback_assess`. Manual: POST `/observability/feedback-assess`.

**Batch evals (optional).** POST `/observability/evals/generate` turns traces into cases. POST `/observability/evals/run` runs them on both cloud providers and may judge them. Background generation is off unless `PROMETHEUS_AUTO_EVAL_GEN=1`. POST `/observability/optimization/run` only aggregates stats. It does not write prompts or code.

**`/improve`.** Reads the completed turn, the other provider’s single-turn reply, and any stored eval evidence. It proposes a procedure edit and a domain edit, reruns the task, and writes one harness file only when the change is marked `helped` and has a reusable cue. Tests, syntax, and LSP stay hard evidence on coding turns. Task-specific facts stay in `harness-library/`. Ordinary turns do not write the harness.

---

## 16. Summary

```
User message
        ↓
Slash command? → local reply, or set mode and continue
        ↓
POST /chat/send-message/stream
        ↓
Complaint phrase? → feedback_assess → done
Empty + attachments? → chat stream → done
        ↓
supervisor (recent turns + thread)
        ↓
Plan mode or empty agents? → compact history + retrieval → chat stream → done
        ↓
run_agent_plan
        spend / cancel / steer between steps
        desktop | coding (sandbox or SWE) | shell | finance | google
        ↓
WebSocket steps  +  final reply
        ↓
trace_log → write-back (facts + debounced ingest)
```

**Harness**

```
Complaint → feedback_assess (evidence only)
Traces → optional eval cases → judged runs (evidence only)
/improve → rerun → write harness/ only when a reusable edit helped
```

**Memory, per turn**

```
Load chat + thread → retrieve (hybrid, token budget) → assemble prompt
        → chat or specialists → compact next time → write back durable facts
```
