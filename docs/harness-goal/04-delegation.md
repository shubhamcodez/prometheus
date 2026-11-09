# Delegation and subagent coordination

Coordinator note: `load_task_brief_text` now calls the live API `build_task_brief(snapshot, max_chars=...)` and, when `chat_id` is set, `render_task_brief(chat_id, max_chars=...)`. The earlier two-step `build(dict)` / `render(obj)` path remains only as a fallback. Plan and peer handoffs pass `original_request`, `chat_id`, and `provider`. A local or NPU provider uses a 2500-character brief budget; other providers use 8000 unless `max_chars` is set. Empty briefs are omitted.

Agent 4. Scope is the orchestrator, skill subagents, plan waves, and custom-agent handoff. The ten-step cap is unchanged (`MAX_AGENTS_PER_PLAN = 10` in `backend/agents/supervisor.py`).

## 1. Research and sources

Prometheus already has the shape the evidence supports: one orchestrator, a short plan, each step a subagent with a goal and a skill. The useful change is tighter delegation inside that design. A new agent framework would add coordination cost the measurements say coding does not pay back.

Sources, read for this pass:

- Anthropic, [How we built our multi-agent research system](https://www.anthropic.com/research/multi-agent-research-system) (13 Jun 2025). A lead agent plus parallel subagents beat a single Opus 4 by 90.2% on an internal research eval. Token use explained most of the BrowseComp variance. Multi-agent runs used about 15× the tokens of chat. The same note says most coding tasks have fewer truly parallel parts than research, and that agents are weak at live delegation. Their fix for duplicated search was a better subagent brief: objective, output format, tools, and boundaries. Vague goals made several subagents run the same search.
- Anthropic, [When to use multi-agent systems](https://claude.com/resources/articles/building-multi-agent-systems-when-and-how-to-use-them). Isolation helps when a subtask produces a lot of text the parent does not need. A feature and its tests should stay with one agent, because that agent already holds the context.
- Anthropic, [When to fold subagents into the main agent loop](https://claude.com/resources/articles/building-agents-when-to-fold-subagents-into-your-main-agent-loop). Keep a subagent when the parent would bloat, when the work can be thrown away after a summary, or when tool instructions conflict. Fold the work back when the next step needs the earlier context. A summary handoff is lossy.
- Anthropic, [Multi-agent coordination patterns](https://claude.com/resources/articles/multi-agent-coordination-patterns). An orchestrator becomes the bottleneck. Running subagents one after another pays the multi-agent token cost and does not buy speed.
- [When Sub-Agents Work in Parallel](https://arxiv.org/abs/2610.10263) (Codex, Claude Code, Kimi Code; 354 tasks, 2,124 runs). Dynamic concurrency helped some long-horizon work (complementary parts, another attempt, an independent check). Bounded tasks often gained nothing or got worse. Token use was 1.41–3.31× sequential. Tokens per solved task went up.
- [When Parallelism Pays Off: Cohesion-Aware Task Partitioning](https://arxiv.org/html/2606.00953). Extra agents add communication cost that can erase the split.
- [Verifying Coordination in Parallel Coding Agents (NP-Bench)](https://arxiv.org/html/2610.07261). Declaring scopes up front and ordering merges along dependencies took clean integration from 1/9 to 9/9 in the scripted arm and merge conflicts from 13 to 0. A detector that fires after the edit missed the concurrent cases. An unrelated-task control needed no coordination layer.
- [AI Agent Pull Requests on GitHub](https://arxiv.org/html/2607.04697v2). Replayed merges: cross-agent pairs conflicted 41.7% of the time, same-agent pairs 19.8%.
- [When Agents Coordinate](https://arxiv.org/html/2608.16801). Naming a coordinator did not create a reliable gain. A shared file can replace chatter, and it can also add overhead when the file was already the coordination point.
- Cursor, [Subagents](https://cursor.com/docs/subagents). A subagent starts with a clean context. The parent has to put the needed facts in the prompt. Foreground waits; background returns later.
- [Dive into Claude Code](https://arxiv.org/html/2604.14228v2), section 8. Subagents get their own context and tool list. Worktree isolation exists; the default is still a shared filesystem with a separate conversation. Explore is read-only.
- [OpenHands, SWE-agent, Aider, and Cline](https://www.llms.blog/posts/autonomous-coding-agent-harnesses-in-production-comparing-openhands-swe-agent-aider-and-cline). OpenHands is a planner over specialized workers. SWE-agent is one agent with a small command interface. A minimal agent-computer interface matched heavier orchestrators on the benchmarks those authors cite.

What that implies here:

- Delegate when file sets are disjoint, skills differ, or the user asked for parallel work.
- Keep one coding step for one bug, one file, or a change plus its tests.
- Put completion criteria and the task brief in the handoff. A short goal is how duplicate work starts.
- Schedule the collision out. Showing a conflict after two writers finish is the backup, because the warning is late.
- Cap local inference. Cloud steps may run together only when the scopes do not collide, and still only inside the ten-step plan.
- Do not add agents so the trace looks busy. The token multipliers above are the cost of that.

## 2. Baseline audit

Read before the edit, then re-checked after. Ask, Plan, finance, architect, clocks, blocked steps, and the custom-agent tool filter were already implemented. They were left in place.

| Behavior | Where | What the code did |
| --- | --- | --- |
| One orchestrator, at most ten steps | `supervisor.py` line 17, `_parse_agents_array` | The model may return many steps. The list is cut at 10. |
| A step is a goal plus a skill | `skill_subagent.py` `run_subagent` | The skill's `tools` line picks desktop, coding, shell, finance, google, browser, or mcp. A skill with no tool still runs as a text step. |
| Ask and Plan drop writers, keep finance | `router.py` `apply_supervisor_gates` lines 57–107, safe set line 21 | Finance stays. Ask with coding mode can keep a read-only coding pass. Architect does not clear the plan. |
| Custom-agent allow-list | `custom_agents/context.py` `filter_supervisor_plan` line 12, called from `apply_supervisor_gates` | A tool absent from the profile is dropped. |
| Scheduled custom agents | `custom_agents/scheduler.py` lines 164–167 | A routine's tool list drops desktop, browser, send, delete, and mcp. Unchanged. |
| User clock defers the turn | `orchestrator_schedule.py` `parse_user_schedule` line 440, `schedule_from_turn` line 953, router supervisor node | Only a regex on the user text creates a clock. The model is not asked to invent one. `orchestrator_fire` does not parse another clock. |
| Blocked approval | `agents/lifecycles/specialist.py` `classify_specialist_outcome`; `tasks.py` `remaining_plan` lines 364–370 | `ok: false` plus a pending approval stays `blocked`. The leftover plan still contains that step. |
| Explore isolation | `subagents.py` lines 10–16, 39–48, 93–94, 119 | Explore may not patch, write, or run tests. History keeps the goal and the last six tool results. The parent receives a summary and at most eight files. |
| Plan execution | was a single `for` loop in `_run_agent_plan_body` | One `asyncio.to_thread(run_subagent)` at a time. Later steps received up to three earlier replies, each clipped at 8000 characters. |
| Subagent prompt | was `brief_for_subagent` | Goal, skill catalog, playbook. No completion criteria, no task brief, no file list, no decisions. |
| Local slots | absent | No `inference_budget` consumer. Sequential execution hid the gap. |
| Result merge | was `"\n\n".join(sections)` | Both replies were kept, and a disagreement on the same file was not labeled. |
| Duplicate steps | absent | Two steps with the same goal and the same files both ran. |
| Peer handoff | `custom_agents/dialogue.py` `delegate_turn` | "Do the task. Report the result. Do not ask a third agent." The peer's boundary was not in that prompt. |
| Launch pin | `custom_agents/launch.py` | Points the next chat at a saved agent. No delegation logic. Left unchanged. |

`apply_supervisor_gates` still runs before any collapse (`router.py` lines 377–384). Resume skips the collapse so a blocked leftover step is not merged away.

## 3. Changes

### One scope stays one step

Limitation: the supervisor prompt told the model to launch several subagents for "parallel parts of one investigation," and nothing deleted a repeated goal.

Change: `shape_delegation_plan` (`supervisor.py` lines 184–228), called from `_decision_with_agents` (line 254) with the user text (`supervisor_decision` lines 1125–1127) and again from the plan runner unless `resume_task_id` is set. Exact duplicate `(normalized goal, file set)` pairs drop. If every remaining step is one family (two coding skills count as one family; plugin steps do not), and the named files are not disjoint, and the text does not ask for parallel work, the steps become one goal. The second goal is appended as "Also cover in this same step." Disjoint files stay split. The list is still cut at 10.

The prompt (`supervisor.py` lines 51 and 93–95) now says one bug or one file is one `code-task`, and a later step that needs an earlier result has to say so.

Why: Anthropic's own research note and the cohesion paper say a feature and its tests share context. NP-Bench's gain came from not scheduling the collision.

Measured: `test_runner_does_not_launch_a_second_worker_for_one_scope` feeds two coding steps, "Fix the bug in parser.py" and "Add tests for parser.py." The fake subagent is called once. The goal text contains both. `test_ten_step_cap_stays_ten` feeds 12 disjoint `fileN.py` steps with "in parallel" and gets 10 back.

### Waves, local slots, and shared machines

Limitation: the plan runner was strictly sequential, including two coding steps on different files. A 16 GB / 6 GB class machine also must not run two local models at once, and that rule did not exist.

Change: `execution_waves` (`router.py` lines 167–212). `local_inference_slots` (lines 123–144) reads `agents.hardware.inference_budget()["max_concurrent_local_slots"]` and clamps it to 1..10. Import failure, a raise, a non-dict, or a value below 1 yields 1. `provider` `local` or `npu` uses that cap. Any other provider may place up to ten independent steps in one wave. Desktop, browser, shell, google, and mcp each get a wave of their own (line 23 and line 198). Overlapping files, a coding step with no files beside another coding step, or a dependency phrase (`using the result`, `after the`, `depends on`, and the other phrases in `_DEPENDS_PHRASES`) start a new wave. `local_slot_available` is the predicate a second holder fails when `in_use` is already at the cap.

Why: the parallel-subagent paper says extra concurrency spends tokens. The slot cap spends them one local model at a time. Cloud disjoint files are the case NP-Bench's control and the Anthropic research system both treat as real parallel work.

Measured (fan-out, not latency): three disjoint coding steps.

- `provider="local"`, slots 1 → waves `[[0], [1], [2]]`. The runner's in-flight count stays 1. A two-worker barrier times out.
- slots 2 → `[[0, 1], [2]]`.
- `provider="openai"` → one wave `[[0, 1, 2]]`. The runner's in-flight count reaches 2 and the barrier releases, so both fake subagents are inside the step together.

Two shell steps on openai stay `[[0], [1]]`. "Edit b.py using the result" stays behind "Edit a.py". Two steps that both name `parser.py` stay two waves even on openai.

### Delegation context

Limitation: the subagent saw the goal and the skill markdown. It did not see completion criteria, constraints, files already touched, decisions, or the canonical brief.

Change: `format_delegation_context` and `brief_for_subagent` (`skill_subagent.py` lines 66–140). `run_subagent` threads those fields into the brief the coding, shell, finance, google, browser, and text runtimes receive. The mcp runtime still matches the plugin name on the raw goal, then appends the same block (`skill_subagent.py` lines 364–374) so the catalog cannot rename the tool. The plan runner builds the payload in `_delegation_payload` (`router.py` lines 265–291) from `task_spec.success_criteria`, `task_spec.constraints`, the supervisor reasoning and next steps, and `load_task_brief_text`. The UI goal strip still stops at the existing "You are a subagent." marker, so the criteria do not replace the user's sentence in the transcript (`display_goal`).

Peer handoff uses the same block (`dialogue.py` `_peer_prompt` lines 92–131): caller, boundary, cadence, outcome, completion criteria, and the brief when it loads.

Why: the Anthropic research writeup traces duplicate work to a one-line delegation. Cursor's subagents do not see the parent transcript, so the prompt has to carry the facts.

Measured: the coding-agent fake receives a brief that starts with the goal and contains "Tests pass", "Stay in the workspace", `src/parser.py`, "Use the overlay.", and `BRIEF-CANONICAL`. `display_goal` of that brief is `fix parser.py`. The plan runner passes the same fields on the `run_subagent` kwargs. The peer system prompt contains "Never send mail", "Completion criteria:", "Do not ask a third agent.", and `PEER-BRIEF`. The user-visible report is still `Inbox reports:`.

### Findings without dumping the other transcript

Limitation: step N+1 received up to 8000 characters of step N's reply, and a parallel sibling would have needed the same dump.

Change: a later wave gets at most three findings, each the title, the file names, and 500 characters (`router.py` lines 256–258 and 802–804 and 941). The line says the findings are untrusted context. Steps in the same wave are prepared before any of them return, so they do not see each other's goals or files. `files_touched` on a step is the open editor file plus files from earlier waves only.

Measured: two parallel goals, "Edit only parser.py" and "Edit only cli.py". Neither goal contains the other path, neither contains "untrusted context", and both `files_touched` lists are empty. Two serial edits of `parser.py` (the user said "in parallel", so they were not collapsed, and the shared file forces two waves): the second goal contains "untrusted context" and the first reply's head, and it does not contain a marker placed after character 500 of that reply.

### Conflicts stay visible

Limitation: concatenated sections kept both texts and never said they disagreed.

Change: `find_result_conflicts` and `format_conflict_section` (`control_loop.py` lines 120–166). Two writer steps (`coding`, `shell`, `swe`, `code`) that name the same file and return different text produce a `### Conflict` section. Both clips are printed. The plan node also returns `delegation_conflicts` on `RouterState` (`state.py` line 38, `router.py` line 985). Identical text is agreement. A `blocked` step is left out of the pairing. `verify_success_criteria` is unchanged: a labeled conflict does not by itself fail the run or flip the step to `error`.

Why: NP-Bench's reactive detector is late, so the wave splitter refuses the overlapping schedule first. When the user asked for parallel work on one file anyway, both results have to remain. Picking one would hide the disagreement.

Measured: replies `HEAD … TAIL-MARKER-XYZ` and `RAISE-ERROR` on `parser.py` both appear in the user reply, with `### Conflict` and `` `parser.py` ``. The conflict list on the state is non-empty. The same reply text twice yields no conflict. A blocked row paired with a different reply yields no conflict.

### Preserved gates

Ask and Plan still drop shell and coding and keep finance (`test_ask_and_plan_still_drop_write_tools`). Shaping the gated list does not put the shell step back. Architect still returns finance, shell, and coding. A message with no clock, "Fix parser.py and cli.py", still parses as no schedule. "remind me in 30 minutes to check the build" is still a one-shot clock. A blocked shell step still prevents the later coding step from starting (`len(calls) == 1`), and `remaining_plan` still returns a `blocked` step plus the pending one. A resume id skips the collapse, so both parser steps still run.

## 4. Tests and output

Baseline, before the edit, from `D:\JARVIS\backend`:

```text
python -m tests.test_skill_subagent
....
Ran 4 tests in 1.776s
OK

python -m tests.test_agent_dialogue
.....
Ran 5 tests in 1.996s
OK
```

After the edit:

```text
python -m tests.test_harness_goal_delegation
..................
----------------------------------------------------------------------
Ran 18 tests in 2.172s

OK
```

Re-run of the suites this change could disturb:

```text
python -m tests.test_skill_subagent
Ran 4 tests in 1.470s
OK

python -m tests.test_agent_dialogue
Ran 5 tests in 1.735s
OK

python -m unittest tests.test_agent_gates tests.test_ask_coding_qa49 tests.test_closeout.CloseoutTests.test_agent_plan_parks_before_the_next_specialist
Ran 28 tests in 1.951s
OK

python -m unittest tests.test_qa_regressions.SubagentGoalDisplayTests tests.test_perf_paths.ExploreCatalogTests.test_supervisor_keeps_decisions_after_the_skill_catalog
Ran 2 tests in 0.063s
OK
```

The 18 new tests use fake subagents and fake clients. No live model call. They cover the brief contents, the missing-module fallback, the peer prompt, duplicate goals, single-scope collapse, disjoint files left split, the ten-step cap, the plan runner launching one worker, slot fallback and `local_slot_available`, wave shapes, cloud overlap versus local serialization, conflict text, sibling isolation, the 500-character finding clip, a blocked step stopping the next wave, resume keeping both steps, Ask/Plan, the clock parser, and explore history trimming.

No latency number is claimed. The overlap check is a `threading.Barrier(2)`: it releases only when two fake subagents are inside the call at once. On `openai` it released. On `local` with one slot it timed out and the in-flight max stayed 1.

## 5. How the slot cap and the task brief are consumed

### Slots

```text
local_inference_slots()
  try: from agents.hardware import inference_budget
  except: return 1
  try: budget = inference_budget()
  except: return 1
  if budget is not a dict: return 1
  slots = int(budget["max_concurrent_local_slots"])   # missing key -> 1
  if slots < 1: return 1
  return min(slots, 10)
```

`execution_waves` calls this only when `provider` is `local` or `npu`. Cloud providers use 10 as the wave width, which is the same cap as the plan. `hardware.py` was not edited. If Agent 5's function is missing or raises, every local subagent is its own wave.

The runner serializes by wave. It does not drop the second step. `local_slot_available(1, slots=1)` is the explicit refuse check: a second holder is not admitted until the count drops.

This cap is on orchestrator subagents. It does not see the explore or critic calls inside one coding step (`swe_loop` is outside this ownership). One coding step still uses the local model one call at a time inside that step. Two coding steps do not run together when the slot count is 1.

### Task brief

```text
load_task_brief_text(source)   # skill_subagent.py lines 48–63
  try: build_task_brief, render_task_brief = import memory.task_brief
  except: return ""
  try: built = build_task_brief(source)
  except: return ""
  try: return str(render_task_brief(built) or "").strip()
  except: return ""
```

There is no second brief format. If `memory.task_brief` is absent, the string is empty and the step still receives completion criteria from `task_spec`.

`source` from the plan runner is a dict with `message`, `goal`, `constraints`, `success_criteria`, `task_spec`, and `risk`. The peer handoff adds `scope`. Agent 3's `build_task_brief` should accept that dict. A `TypeError` or any other exception yields `""` rather than a homemade layout.

The rendered string is passed through as `task_brief` and placed under the heading `Task brief:` after constraints, files already touched, decisions, and completion criteria.

## 6. Rejected ideas

- A new multi-agent framework, a graph of peers, or a standing coordinator agent. The papers that named a coordinator did not get a reliable gain, and SWE-agent's smaller loop matched heavier orchestrators on the benchmarks cited in the harness comparison. The supervisor plus skills is the design to keep.
- Raising the ten-step cap. Twelve disjoint files still become ten.
- Dropping the second local step. The work is queued in the next wave so a one-slot machine still finishes the plan.
- An LLM judge that picks a winner among conflicting edits. That spends another model call and hides one of the results. The reply prints both.
- Per-step git worktrees. Claude Code has them, and they would stop two coding steps from sharing a tree. They live in the overlay and `swe_loop`, which this stream does not own. Declared-file serialization is the control that fits here.
- Parallel shell, desktop, browser, google, or mcp. They share the screen, the account, or the plugin process.
- Merging two plugin goals into one mcp call. `run_plugin_task` selects one tool. Different plugin goals stay separate steps and run one at a time.
- Teaching the supervisor to invent a clock. `parse_user_schedule` remains the only parser.
- Routing around `execution_policy` or `hitl`. Gates still run first. A pending approval is still `blocked`.

## 7. Coordinator integration

- Call `shape_delegation_plan(agents, user_message)` if another path builds a plan that skips `supervisor_decision`. Resume plans must skip it. `apply_supervisor_gates` must stay in front of the shape so Ask and Plan cannot grow a writer back.
- `execution_waves(plan, provider=...)` is the schedule. Do not `asyncio.gather` subagents from `main.py` without it.
- `RouterState.delegation_conflicts` is set by the plan node. It is not written into `tasks.json`. The user-visible copy is the `### Conflict` section in `reply`.
- Task brief contract: `build_task_brief(dict) -> object`, `render_task_brief(object) -> str`. Failures become an empty string. Criteria still flow from `task_spec["success_criteria"]`.
- Slot contract: `inference_budget() -> {"max_concurrent_local_slots": int}`. Values above 10 are clamped. Anything unusable becomes 1.
- Do not raise `MAX_AGENTS_PER_PLAN`.
- Scheduled tool drops stay in `custom_agents/scheduler.py`. This stream did not change that file.
- `custom_agents/launch.py` is unchanged. It only pins which saved agent the next chat uses.

## 8. Remaining limitations

- Conflict detection is textual. It compares file tokens in the goal, plus file tokens in a reply that claims an edit (`edited`, `updated`, `wrote`, `patched`, `changed`, `modified`, `rewrote`). It does not run `git merge`. Two agents that edit the same file under different path spellings (`src/parser.py` versus `parser.py`) are not paired.
- A mixed plan (a finance step plus two coding steps on one file) is not collapsed. The coding steps run one after another, and a disagreement is labeled. Only an all-one-family plan collapses.
- The user can still say "in parallel" on one file. Those steps are kept, serialized, and both results are shown.
- Coding steps that do run together share the workspace. The wave splitter trusts the declared paths. A subagent that wanders into another step's file is the failure mode NP-Bench measured, and this stream cannot give each step a worktree.
- A blocked step stops later waves. A sibling already started in the same wave is allowed to finish. Same-file and exclusive tools are alone in a wave, so the usual approval case still matches the old break.
- Forwarded findings are 500 characters and the last three steps. They are not a patch.
- The local slot cap does not cover model calls inside a single coding step's explore or critic loop.
- Plugin steps still perform one approved tool call each.
- `launch.py`, `tasks.py`, `orchestrator_schedule.py`, and `subagents.py` were audited and left as they were, aside from tests that lock the clock parser, the blocked leftover plan, and explore's short history.
