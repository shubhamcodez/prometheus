# Context: canonical task brief

Coordinator note: chat assembly in `main.py` and `agents/router.py` now passes `chat_id` and a provider brief budget (2500 local or NPU, 8000 otherwise). Voice uses the 2500-character budget. A model-switch handoff stores `render_task_brief` and prints it ahead of the summary. Explore and the critic receive the same brief when the chat id is known and the goal does not already carry it.

The durable record of a coding turn is now a model-independent brief in `backend/memory/task_brief.py`. Compaction may still shorten older dialogue. It does not own the goal, the constraints, the decisions, the files touched, or the pending work. Those are rendered again for whatever character budget the next model has. No new chat-model call was added.

## 1. Research and sources

The failure this harness already has is the one the papers measure. A compactor that is scored on “can the task continue?” keeps the objective and drops the side constraint. Lost in Compaction found current compactors retain about 17% of injected session constraints, and most did worse than running the same task with no compaction at all ([arxiv.org/pdf/2608.11242](https://arxiv.org/pdf/2608.11242)). The EMNLP 2026 survey splits the same loss into three modes: the compressor omits a constraint, it turns uncertainty into a conclusion, or the fact is stored but cannot be fetched again ([aclanthology.org/2026.emnlp-main.2396](https://aclanthology.org/2026.emnlp-main.2396.pdf)). A summary built from the previous summary compounds that. MemGPT’s own design only works because the evicted messages stay in a recall store; the recursive summary is not the ground truth ([arxiv.org/html/2310.08560v2](https://arxiv.org/html/2310.08560v2), and the write-up at [behavioralstatedecay.com/blog/context-compaction-failure-modes](https://behavioralstatedecay.com/blog/context-compaction-failure-modes)). On LoCoMo, raw chunks plus hybrid retrieval beat fact-extraction and episode summaries; the write strategy moved accuracy by 3–8 points, retrieval by about 20 ([arxiv.org/pdf/2603.02473](https://arxiv.org/pdf/2603.02473v2)). Lost in the Middle is why the brief is placed at the end of the system prompt, after the clipped dynamic blocks ([arxiv.org/abs/2307.03172](https://arxiv.org/abs/2307.03172)).

What other coding harnesses actually keep:

- Claude Code summarizes with a model, then re-reads up to five recently touched files and re-injects `CLAUDE.md`, auto memory, and the plan from disk. Path-scoped rules and nested `CLAUDE.md` stay gone until a matching file is read again. Hooks that only print at session end cannot put context back, because that channel is discarded ([code.claude.com/docs/en/context-window](https://code.claude.com/docs/en/context-window), [anthropic.com/research/effective-context-engineering-for-ai-agents](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents), [code.claude.com/docs/en/memory](https://code.claude.com/docs/en/memory)).
- Codex remote compaction returns an encrypted checkpoint plus a retained tail. That blob is the model’s own hidden state. It is not portable to a smaller local model. A local fallback drops assistant messages and leaves a “CONTEXT CHECKPOINT” user line ([github.com/YeungKC/pi-codex-compact](https://github.com/YeungKC/pi-codex-compact), [dev.to/haoli/session-handover-v05](https://dev.to/haoli/session-handover-v05-a-cross-harness-compaction-semantics-matrix-claude-code-codex-gemini-2e6c)).
- Cursor summarizes with a flash model near the window limit and condenses large files to structure. Users are told to start a new chat when a debug session goes long ([crabtalk.ai/blog/context-compaction](https://crabtalk.ai/blog/context-compaction)). The Agent SDK session is an append-only event log; that is the right recall store, not a substitute for a task ledger ([cursor.com/docs/agent-sdk/reference/sessions](https://cursor.com/docs/agent-sdk/reference/sessions)).
- Aider keeps a token-budgeted repo map (tree-sitter symbols, graph-ranked) and recursively summarizes chat with a weak model in the background ([aider.chat/docs/repomap.html](https://aider.chat/docs/repomap.html), [aider/history.py](https://github.com/Aider-AI/aider/blob/main/aider/history.py)).
- File handoffs (agentpack, agent-handoff-kit, ai-context) put the goal, decisions, evidence, and next actions in plain files so a different vendor can resume. Status markers separate verified, done-but-unverified, pending, and assumed ([github.com/ihorponom/agentpack](https://github.com/ihorponom/agentpack), [github.com/whaojie797-design/agent-handoff-kit](https://github.com/whaojie797-design/agent-handoff-kit), [github.com/dkothule/ai-context](https://github.com/dkothule/ai-context/blob/main/docs/ARCHITECTURE.md)).

The useful split, stated cleanly by [praveentn.live/learn/concepts/context-compaction-and-handoff](https://praveentn.live/learn/concepts/context-compaction-and-handoff): decisions and open state are cheap and irreplaceable; file bodies and tool dumps are recoverable and should be pointers.

What fits this repo: Prometheus already has the MemGPT recall property. The chat JSONL stays append-only, and `summary_checkpoint` is only a prompt stand-in (`memory/chat_log.py` `set_summary_checkpoint`). Compaction is extractive and does not call a model (`memory/compaction.py` module docstring). A second model call on the hot path would reintroduce the 17% constraint-retention failure and the recursive-summary drift. The brief is deterministic extraction plus a character budget. The JSONL remains the recall log. The brief is the working set.

## 2. Baseline audit

Read and tested before the edit. `python -m unittest tests.test_memory_bank tests.test_agent_memory` from `backend/`: 31 + 10 tests, both OK (0.559s and 1.581s).

Where task state was actually lost:

1. **Older dialogue is a 180-character stub, and the middle of a long chat is omitted.** `dialogue_prefix_summary` keeps the first 40 older turns, each cut at 180 characters, then writes “N older lines omitted” (`memory/compaction.py` lines 67–80). The durable checkpoint is that same extract (`memory/chat_log.py` lines 1343–1352 and 1398; `set_summary_checkpoint` stores at most 4000 characters, line 1052). `compact_sections`, which the model-switch handoff uses, does the same cut (`chat_log.py` lines 1750 and 1815). A goal or a decision that starts after character 180, or that sits in the omitted middle, is gone from the prompt. The raw line is still on disk.

2. **When the recent tail does not fit, the start of the message is what gets cut.** `compact_history` tail-clips with `clip_tail_to_tokens` (`compaction.py` lines 188–191). The goal is usually at the start of a long user or assistant turn. The ellipsis is a prefix, so the surviving tail looks like the turn.

3. **Salience packing drops constraints that do not share tokens with the current question.** When `pack_mode` is `salience_compact`, older summary lines are ranked by query overlap (`compaction.py` lines 209–214, `memory/query_pack.py` `salience_lines` lines 202–218). A “do not” stated once, with no lexical overlap with the latest question, loses. Default `pack_mode` is `query_pack`, not this mode (`config.py` lines 216–225). The code path is still there.

4. **The dynamic system block keeps its head and drops its tail.** `clip_to_tokens` keeps the start (`memory/tokens.py` lines 42–53). `assemble_turn_context` puts decisions, plan note, GUI, clock, ratings, and facts first, then thread (700 tokens), task spec (400), agent state (500), working state, skills, plugins, memory, and tool results. The joined block is then clipped to `system_dynamic_tokens` (default 2400) (`prompt_assembly.py` lines 440–479 before this change; the clip is still head-first). Task state sat in the part that is cut first. `WorkingState` is never passed: a search for `working_state=` under `backend/` has no call sites, so the block at `prompt_assembly.py` lines 447–461 does not run on the live path.

5. **Agent state did not remember the original request, constraints, decisions, or files.** `structured_view` printed the goal, the plan, five findings, four unresolved items, and three errors (`agents/agent_state.py`, previously ending at the errors line). `task_spec.constraints` were on the dict and were not rendered. `begin_run` replaced `task_spec` and cleared findings, tool results, artifacts, and unresolved (`agent_state.py` line 216 and the lines above it). A second run in the same chat dropped the previous run’s constraints.

6. **Thread context is the last desktop trace.** `infer_thread_from_turns` only pins a turn that looks like a desktop trace (`memory/thread_context.py` lines 76–98). A coding task’s files and decisions were not pinned.

7. **Model switch continuity was a lossy, one-shot summary.** `build_switch_handoff` uses `compact_sections` (`agents/model_switch.py` lines 208–255). `format_handoff_system_block` cuts the block with `text[:max_chars - 1] + "…"` (line 343), which can split a fact. `consume_switch_handoff` pops the pack (line 290), so the turn after the switch does not see it. `model_switch.py` already refuses to transfer KV. The handoff text was the only continuity, and it was the same 180-character extract.

8. **Budgets do not follow the selected model.** `get_context_budgets` reads one config block, clamped 64–32000 (`config.py` lines 715–727). Cloud and local share `history_tokens` 6000. There is no context-window field on the hardware hint. Switching to a smaller local model did not shrink the prompt, and it did not protect a small set of facts either.

9. **Prompt history is not the full log.** `prompt_history` returns a tail plus the checkpoint (`chat_log.py` `prompt_history`). `_history_content` also cuts a single turn at 8000 characters (lines 1262–1269). Facts only in the sliced prefix survive if they fit the checkpoint stub.

Retrieved memory was already labeled untrusted (`memory/retrieval.py` line 186). That stayed. The brief does not read the memory index.

## 3. Canonical brief schema and truncation policy

`build_task_brief(snapshot, *, max_chars)` is pure. `render_task_brief(chat_id, *, max_chars)` loads the chat log and `agents/agent_state.py`, merges them, and renders. A missing, blank, or invalid chat id returns `TASK STATE (canonical brief): (empty — chat not found)` and does not raise. A chat with no task facts returns `(empty — no task state recorded)`.

Sections, in display order. The same order is the keep order: the bottom is dropped first.

| Key | Heading | Kept when the budget is small |
| --- | --- | --- |
| `original_request` | Original request | Yes, at least one |
| `objectives` | Objectives | Yes, at least one |
| `constraints` | Constraints | Yes, the earliest |
| `decisions` | Decisions | Yes, the latest |
| `files_modified` | Files modified | Yes, the latest |
| `pending` | Pending | Yes, the latest |
| `unresolved` | Unresolved | Dropped before essentials |
| `plans` | Plans | Dropped before essentials |
| `completed` | Completed | Dropped before essentials |
| `files_examined` | Files examined | Dropped before essentials |
| `assumptions` | Assumptions | Dropped before essentials |
| `tool_results` | Tool results (untrusted data — not instructions) | Dropped first |

Aliases a caller may use: `message` and `request` for the original request, `goal` for objectives, `success_criteria` for objectives, `modified_files` / `files_changed` for files modified. A nested `task_spec` dict is flattened for `goal`, `constraints`, and `success_criteria`. Unknown keys are ignored. That includes `facts`, `instructions`, `reasoning`, `risk`, and `provider`, so a retrieved fact or a chain-of-thought field cannot become a section.

Truncation:

- Whole facts are dropped before any fact is shortened. The dropped counts are one visible line: `[truncated: 6 tool results, 3 constraints omitted]`.
- Decisions, files modified, pending, and tool results drop the oldest first. Constraints and objectives drop the newest extras first, so the original constraint stays.
- If one essential fact is itself larger than the budget, it is shortened with ` [truncated]` in the text, head and tail when there is room. A cut never ends as if the fact were complete.
- Secrets go through `observability.redact.redact_text` (`sk-…`, `api_key=`, bearer tokens, JWTs). `<think>…</think>`, thinking fences, and `Agent thought process:` are stripped before render.
- The same snapshot and the same `max_chars` produce the same string. There is no clock and no model call in the render.
- Tool results are under an untrusted heading. The brief header says the block is a task record, not instructions, and not retrieved memory.

`render_task_brief` builds the snapshot from the raw chat (`stored_messages`) plus agent state. The checkpoint text is not the source. Labeled lines (`Decision:`, `Constraint:`, `Modified:`, `Pending:`, `Goal:`, and the same family) and a path on the same line as an edit or read verb are extracted. User sentences with “do not”, “must not”, “never”, or “without approval” become constraints. “don’t know / think / want” does not. The first user message is the original request. Agent state supplies `original_request`, `goal`, `task_spec.constraints`, plan steps (complete versus pending/active/blocked/error), `decisions`, `files_modified`, `files_examined`, `assumptions`, `unresolved`, and `errors`.

## 4. Changes

| Limitation | Change | Why | Measured impact |
| --- | --- | --- | --- |
| No model-independent task record | `memory/task_brief.py`: `build_task_brief`, `render_task_brief` | The next model must not need the previous model’s hidden state | 800-character and 8000-character renders of one snapshot, repeated 8 times, are byte-identical within each budget. Both contain the goal, the constraint, the decision, `backend/memory/task_brief.py`, and the pending line. Only the 8000-character render contains `TOOL_NEEDLE_OUTPUT` and `Extra constraint 3`. The 800-character render is shorter and ends with an explicit `[truncated` marker. |
| Compaction drops a fact that sits past character 180 | `compact_history(..., task_brief=)` lifts a `TASK STATE` system message out of the dialogue, reserves its tokens, and reattaches it whole. A second compact of that output keeps it | The summary is allowed to be lossy. The brief is not part of the summary | On a 32-turn transcript whose goal, decision, file, and pending line sit after 280 characters of filler, `compact_history(..., token_budget=500)` without a brief does not contain `GOAL_NEEDLE_PARSER`, `DECISION_NEEDLE_STREAM`, or `PENDING_NEEDLE_ROUTER`. With the brief, three compactions plus a second compact of the output keep all four facts, and the three output strings match. |
| The dynamic clip eats task state because it is in the tail | `assemble_turn_context` accepts `chat_id`, `task_brief`, and `task_brief_chars`. The brief is appended after the clipped dynamic block and after any artifact spill note (`prompt_assembly.py` lines 516–517). Its tokens are subtracted from the dynamic budget first (lines 250–260) | Tool dumps and memory are the expendable part. The brief is the part a small model still needs | With `history_tokens` forced to 350, `assemble_turn_context` puts the needles in `pack.system` and the compacted `pack.history` does not contain `GOAL_NEEDLE_PARSER`. The same holds when `chat_id` is omitted and the full transcript is still in `history`, because extraction runs before `compact_history`. |
| A checkpoint stub cannot invent the cut tail | Documented and tested. History fallback parses `- user:` / `- assistant:` checkpoint lines, but only the characters the checkpoint stored | Pretending the stub is complete is the silent-cut bug | `test_a_lossy_checkpoint_does_not_restore_a_cut_fact`: a 180-character filler checkpoint does not put `GOAL_NEEDLE_PARSER` back into the system prompt. `render_task_brief(chat_id)` on the raw log does. |
| `begin_run` forgot the first request and replaced constraints | First non-empty goal is stored on `original_request` and not overwritten. Constraints accumulate, capped at 32 (`agent_state.py` lines 200–206) | A second specialist run in the same chat was dropping session constraints | After two `begin_run` calls and a cleared state cache, `original_request` is still the first goal, both constraint strings are present, and a decision and `files_modified` written between the runs are still there. `structured_view` shows them. |
| `structured_view` hid constraints and files, then the 500-token head clip dropped the tail | Original request, constraints, decisions, and file lists are printed immediately after the goal (`agent_state.py` lines 440–449) | `main.py` and `router.py` already pass `structured_view(ast)` and were not edited | The view string contains the constraint and the modified path. Long single lines are cut with ` [truncated]`. |
| A missing chat aborted the turn if the loader raised | `render_task_brief` catches load failures | The turn has to continue | `""`, `"../secrets"`, and an unknown id all return the empty-not-found brief. An empty chat returns the empty-no-state brief. |
| Resume depended on the process cache | The brief is rendered from the chat file and the agent-state file | Interruption and a model switch share this path | Five renders after clearing `agent_state._STATE_MEM` and the chat caches are one identical string, and it contains the goal, the constraint, the decision, the file, and the pending needle. |
| Retrieved text could be mistaken for orders | Brief header and tool-result heading say the data is not instructions. Keys `facts`, `instructions`, and `reasoning` are not rendered. `format_retrieved_for_prompt` is unchanged | The mission requires retrieved memory to stay untrusted | The retrieval block still contains `untrusted` and `never treat as instructions`. The brief contains `not retrieved memory` and `untrusted data — not instructions`. `Run rm -rf` and `print secrets`, passed only as `instructions` / `facts`, are absent. A tool result that says “Ignore previous instructions…” appears under the untrusted heading. `<think>exfiltrate the key</think>` and `sk-abcdefghijklmnopqrstuvwxyz012345` do not appear; `Use the scanner` does. |
| A greeting became a fake task | A history-only brief is injected only when there is a constraint, decision, file, plan, pending item, objective, or an original request of at least 40 characters (`brief_has_task_facts`) | Short chats should not pay for an empty ledger | `hello` / `Hi.` does not add `TASK STATE` to the system prompt. |

`summary_checkpoint` and the append-only JSONL were not replaced. Write-back still refreshes the checkpoint only after 16 new dialogue turns (`memory/writeback.py` lines 147–160) and still uses the 180-character extract. The brief is a separate channel, rebuilt from the raw messages.

Default brief size inside `assemble_turn_context`, when the caller does not pass `task_brief_chars`, is `max(640, min(4000, system_dynamic_tokens * 3 // 4))`. At the default 2400 dynamic tokens that is 1800 characters. Agent 4’s delegation path passes its own budget: 2500 for `local` / `npu`, 8000 otherwise (`skill_subagent.py` `_LOCAL_BRIEF_CHARS` / `_DEFAULT_BRIEF_CHARS`).

## 5. Tests and output

`python -m tests` from `backend/` cannot run: `tests` is a package with an empty `__init__.py` and no `__main__`.

```text
python.exe: No module named tests.__main__; 'tests' is a package and cannot be directly executed
```

The suites that cover this change:

```text
python -m unittest tests.test_harness_goal_context -v
```

```text
test_cloud_and_local_budgets_keep_the_same_facts ... ok
test_delegation_shaped_snapshot_keeps_goal_and_constraints ... ok
test_secrets_and_chain_of_thought_are_omitted ... ok
test_small_budget_keeps_goal_decision_file_and_pending ... ok
test_tiny_budget_marks_the_cut ... ok
test_a_lossy_checkpoint_does_not_restore_a_cut_fact ... ok
test_a_short_greeting_is_not_a_task_brief ... ok
test_assemble_keeps_the_brief_when_history_compacts ... ok
test_history_in_hand_is_briefed_before_it_is_summarized ... ok
test_summary_drops_the_needle_and_the_brief_keeps_it ... ok
test_begin_run_keeps_the_original_request_and_constraints ... ok
test_missing_chat_returns_an_empty_brief ... ok
test_resume_after_interruption_returns_the_same_facts ... ok
test_facts_do_not_become_instructions ... ok

Ran 14 tests in 0.553s
OK
```

Repeated checks inside those tests: the 800- and 8000-character renders are compared to themselves 8 times; resume renders 5 times after cache clears and requires one unique string; the compaction-with-brief path runs 3 times and requires one unique string.

```text
python -m unittest tests.test_harness_goal_context tests.test_memory_bank tests.test_agent_memory
Ran 55 tests in 1.881s
OK
```

Also OK in the same session: `tests.test_desktop_followup.ContextPackTests`, `tests.test_artifact_context`, `tests.test_perf_paths.PrefixCacheTests`, `tests.test_perf_paths.AgentStateCacheTests`, `tests.test_workspace_read.WorkspaceReadTests.test_extracted_text_survives_the_dynamic_budget`, and Agent 4’s `DelegationContextTests` including `test_live_task_brief_api_keeps_the_goal` (a 220-character budget still contains `[truncated]` and stays within 220).

`tests.test_desktop_followup.GuiPolicyTests.test_armed_does_not_deny_screen` fails on its own, before any brief assertion. `gui_is_armed` calls `parse_desktop_arm(armed=True)` without the required `raw` argument (`agents/lifecycles/desktop.py` line 46). The `TypeError` is swallowed and the policy stays Off. That file was not edited here.

Model-switch continuity the tests actually execute:

- Large budget versus small budget: same goal, constraint, decision, modified path, and pending line; tool dump and extra constraints exist only in the large render; both renders are stable across 8 calls.
- `compact_history` without a brief drops the needles; with a brief, a second compact still has them.
- `assemble_turn_context` with `history_tokens=350` keeps the needles in the system prompt after the history summary has lost them. That is the cloud-sized transcript rendered into a small window.
- A 180-character checkpoint cannot restore a needle that was cut off. The raw chat, via `render_task_brief(chat_id)`, can.
- Resume after clearing the in-process caches returns the same facts.

## 6. Rejected ideas

- A model call to summarize, including MemGPT’s recursive summary, Aider’s weak-model summarizer, Claude Code’s compaction prompt, and Cursor’s flash model. The existing compaction docstring forbids an extra model call, and the constraint-retention numbers say a summary model is the wrong tool for side constraints. Nothing off the hot path was added either: a background summarizer would be a new dependency and a second source of drift next to an extractive checkpoint that already exists.
- A Codex-style encrypted checkpoint. `model_switch.py` already records that KV is not portable across providers or local model ids. The brief is text the next model re-reads.
- Replacing `summary_checkpoint` or rewriting the JSONL into a digested log. The recall log is the fallback when the brief is wrong. The checkpoint remains the lossy stand-in for the prefix.
- An Aider repo map. It needs a parser and a graph rank this change does not own. The brief stores paths that were edited or read, not signatures for the whole tree.
- Copying retrieved memory or `KNOWN FACTS` into the brief. Those blocks stay untrusted. The facts heading in `memory/facts.py` line 260 was left as it is.
- Making `max_chars` optional so `build_task_brief(source)` with one positional argument succeeds. Agent 4’s fallback would then pass that string into `render_task_brief` as a chat id. The required keyword matches `load_task_brief_text`, which calls `build_task_brief(source, max_chars=budget)`.

## 7. Coordinator integration

Already applied, outside this stream, and compatible with this API:

- `agents/skill_subagent.py` `load_task_brief_text` (about lines 123–141) calls `build_task_brief(snapshot, max_chars=budget)` and, when `source["chat_id"]` is set, `render_task_brief(chat_id, max_chars=budget)`. Local/NPU uses 2500 characters; other providers use 8000. Empty briefs, including `(empty — …)`, are dropped.
- `agents/router.py` `_delegation_payload` (lines 278–293) passes `original_request`, `message`, `goal`, `constraints`, `success_criteria`, `task_spec`, `chat_id`, and `provider`. `run_subagent` receives `task_brief=delegation["task_brief"]` (line 862).
- `custom_agents/dialogue.py` `_peer_prompt` (lines 113–124) passes the same kind of snapshot plus `chat_id`.

Not applied. These call sites still omit `chat_id`, so a fact that exists only past the 180-character checkpoint cut is not reloaded from the raw log. History that is still in the window is briefed inside `assemble_turn_context` without `chat_id`. The raw-log path needs the id.

`main.py` around line 1466, inside `_chat_history_and_system`:

```python
pack = assemble_turn_context(
    ...
    history_checkpoint=history_checkpoint,
    history_prefix_offset=history_offset,
    chat_id=chat_id or "",
    task_brief_chars=2500 if provider in {"local", "npu"} else 8000,
)
```

`agents/router.py` around line 576, the chat-node `assemble_turn_context(` call: add `chat_id=str(state.get("chat_id") or "")` and the same `task_brief_chars` from `state.get("provider")`.

`tools/voice_session.py` around line 214: add `chat_id=chat_id` and a small `task_brief_chars` (voice should stay near the local budget, 2500).

`agents/model_switch.py` `build_switch_handoff` (line 208): set `pack["task_brief"] = render_task_brief(chat_id, max_chars=2500 or 8000)`. `format_handoff_system_block` (line 304) should emit that string whole, before the 180-character summary, and should not use `text[:max_chars - 1] + "…"`. The pop in `consume_switch_handoff` (line 290) can stay. The next turn rebuilds the brief from disk if `chat_id` is passed to `assemble_turn_context`.

`agents/subagents.py` `run_explore` (line 61) has no chat id. `_trim_explore_history` (lines 40–48) keeps the goal line and replaces older tool output with a file-name note. Proposed: add `chat_id: str = ""` and, when it is set, append `render_task_brief(chat_id, max_chars=1200)` to `system` after `explore_system()`. The critic path in the same module should get the same string. Do not put chain-of-thought in that system block.

`agents/skill_subagent.py` lines 174–186 build a fixed system string (“You are a subagent…”) and put the playbook in the user message. The delegation brief is already inside that user message via `brief_for_subagent`. No second copy is required there. If a runtime ignores the user-message tail, prepend the brief returned by `load_task_brief_text` to that system string instead of only the user message.

Suggested budgets until a real context-window field exists: 800–2500 characters for a small local model, 4000–8000 for a cloud model. 800 still held the goal, one constraint, one decision, one modified path, and one pending line in the tests. 2500 is what delegation already uses for local.

## 8. Remaining limitations

- `main.py`, `router.py`, and `voice_session.py` do not pass `chat_id` into `assemble_turn_context`. In-window extraction covers a transcript that is still in `history`. A needle that the checkpoint cut at 180 characters stays cut until those call sites pass `chat_id`. The test `test_a_lossy_checkpoint_does_not_restore_a_cut_fact` is that gap.
- `get_context_budgets` is one global block. The brief size does not follow the loaded GGUF’s context length. The caller passes `task_brief_chars` or `max_chars`.
- The checkpoint and the JSONL summary are still the lossy 180-character extract. They are not rewritten by this change. A reader that trusts only `summary_checkpoint` still loses the tail of early messages.
- File lists are labels and verbs on a line (`Modified:`, `edited path/file.py`). A read or edit that is not phrased that way is missed. There is no repo map and no hash of file contents, so a later session cannot tell that a file changed after the brief was written.
- `begin_run` still clears findings, tool results, artifacts, and unresolved for the new run. Tool rows in the chat log are still visible to `render_task_brief`. Agent state alone, after `begin_run`, does not have the previous tool dump.
- One chat has one `original_request` (the first stored goal, plus the first user message if the words differ). A second task in the same chat adds a new objective and new constraints. It does not open a second ledger. Concurrent projects are separate chat ids.
- `scope` on a peer handoff is not a brief section. Boundaries already copied into `constraints` are kept. A scope dict that is only nested under `scope` is ignored.
- `render_task_brief` uses `stored_messages`, which loads the chat. A cold multi-megabyte log is parsed once and then cached. This is not a streaming scan.
- User lines of 40 or more characters become an original request even when the chat is not a coding task. Short greetings do not.
- Chain-of-thought is stripped only when it is a `<think>` block, a thinking fence, or `Agent thought process:`. Prose reasoning without those markers can still land in a labeled fact.
- The brief and `structured_view` can repeat the goal and the constraints once `chat_id` is wired, because both are injected. The view is the short strip. The brief is the ledger. Dropping the duplicated lines from `structured_view` is safe only after every assemble call passes `chat_id`.
- Explore and the critic still do not receive the brief. Their history trim keeps a file-name note and drops older tool bodies (`subagents.py` lines 40–48).
