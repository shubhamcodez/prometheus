# Coding harness architecture

Coordinator note: the SWE user turn now prepends `render_task_brief(current_chat_id(), max_chars=...)` when the goal does not already contain that brief. Local and NPU runs size that budget from `inference_budget(allow_probe=False)["context_tokens"]`, capped at 2500 characters, and do not start a hardware probe. The step cap stays 36. `verified` is still independent of the brief.

HEAD at audit: `64730bbc0e9d9a19c108cd180cda0413e6ce0324`. Owned paths were clean (`git status --short` printed nothing for them). No commit was made.

## 1. Research comparison

This loop already matches the useful core of the systems below: a small tool catalog, exact unique `apply_patch`, an overlay, and a capped critic. The gaps were in the result object, the stall key, localization ranking, and the unittest worker. I did not replace that design.

| Source | What I took | What I did not copy, and why |
| --- | --- | --- |
| [Cursor production loop](https://blog.bytebytego.com/p/how-cursor-shipped-its-coding-agent) | A wrong edit is worse than a refused edit. Search/replace has to fail closed. | A second model route for "easy steps" is Agent 2's budget, and this loop is one model call per turn. |
| [Cursor verification write-up](https://arize.com/blog/inside-cursors-agent-factory-how-it-verifies-ai-written-code/) | Completion has to be a check against evidence, not a polished summary. | Bugbot-style learned review rules need a corpus this repo does not have in the SWE loop. |
| [OpenCodex apply_patch note](https://github.com/lidge-jun/opencodex/issues/1388) and [Codex apply_patch handler](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/handlers/apply_patch.rs) | Return the mismatch to the model. Do not fuzzy-apply. [Codex issue 16102](https://github.com/openai/codex/issues/16102) separates a bad patch body from a later process failure. | Codex's re-exec of `codex --codex-run-as-apply-patch` is a host-integration detail. Prometheus already applies the unique replace in-process on the overlay. |
| [Claude Code agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop) and [Edit tool](https://code.claude.com/docs/en/tools) | Exact, unique `old_string`. A Stop hook can reject a finish the model wants. The harness already refuses finish on failing diagnostics. | Read-before-edit as a hard gate would fight the existing final-turn patch-only path (`_PATCH_ONLY_LEFT`). The loop already forces a reread after a failed patch. |
| [Aider edit formats](https://aider.chat/docs/more/edit-formats.html), [lint/test](https://aider.chat/docs/usage/lint-test.html), [edit errors](https://aider.chat/docs/troubleshooting/edit-errors.html) | Keep surgical search/replace. Run a deterministic check after the edit. | Aider's whole-file format is `write_file`, which this repo already refuses without `reason` when the file exists. No measurement showed `write_file` succeeding where a prefix-stripped `apply_patch` fails. |
| [OpenHands paper](https://arxiv.org/pdf/2407.16741v2) and [SWE-agent ACI note](https://dpsm.github.io/agent-harness-anatomy/swe-agent/) | A small, designed action space beats a raw shell. This repo already did that (`TOOL_CATALOG` in `swe_tools.py`). | OpenHands' Docker sandbox is a new dependency and the wrong containment for this Windows desktop process. The coding path already uses a job object in `code_exec.py`. I reused that for test commands. |
| [OpenHands critic](https://huggingface.co/OpenHands/openhands-critic-4b-v1.0) | A critic that is not the actor. | A second model. `critic_evaluate` already returns without a model call when tests, syntax, or LSP fail. Another vote would not be deterministic. |
| [Grok Build /goal](https://x.ai/news/introducing-goal), [docs](https://docs.x.ai/build/overview), [skeptic source](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-shell/src/session/goal_classifier.rs) | The harness, not the actor, decides complete, and it decides from evidence. | The skeptic panel is N extra model calls and a majority vote. That spends the budget Agent 2 owns, and a panel can still agree with a wrong claim. Tests and citations are cheaper and checkable. |
| [Cline loop detection](https://github.com/cline/cline/blob/65e9727c/src/core/task/loop-detection.ts) | A repeat is the same tool name and the same arguments. Warn, then stop. | I did not import their thresholds (3/5). This loop already nudged at 2 and stopped at 4. I kept those numbers and fixed the key. |
| [Continue Edit](https://github.com/continuedev/continue/blob/d0a3c0b6/extensions/cli/src/tools/edit.ts) and [whitespace fallbacks](https://github.com/continuedev/continue/pull/7875) | On a miss, tell the model the real text. | Case-insensitive and whitespace-ignoring replace can hit the wrong occurrence. `tools/patch_apply.py` fails closed on purpose. The only recovery added is stripping the `12|` prefixes that `read_file` itself prints. |
| [Cursor stuck-loop note](https://www.learncursor.dev/fix/cursor-agent-stuck-in-loop) | A loop is usually a missing or noisy success check. | Not a product change. It matches the stall bug below: five successful edits looked like "no progress" because the fingerprint ignored `old`/`new`. |

## 2. Baseline audit

Recorded before behavior changes. Line numbers are from that checkout.

### Verified completion was the office flag

`run_swe_loop` returned `ok: not bool(office_hold)` inside the JSON `result` string (`swe_loop.py` around the final `tool_used`, then line 1550). A finish summary, a critic pass, or green tests were not separate fields. Report-only mode set `finished = True` as soon as the model called `finish` (`swe_loop.py` 1016–1019), before a suite had run. After `_CRITIC_RETRIES` rejections with no hard failure, the loop set `finished = True` anyway (`swe_loop.py` 1095–1102). `_CRITIC_RETRIES = 2` at line 33. The critic short-circuit for failed tests was already deterministic (`critic_evaluate`, tests-not-passed returns `passed: False` without a model call). The result object did not expose that.

### Stall key ignored the edit

```978:983:backend/agents/swe_loop.py
```

At audit the fingerprint was `tool|path|pattern-or-offset|error[:80]`. Two successful `apply_patch` calls on the same file shared that key because `old`/`new` were not in it and a success has no error. Measured on a temp repo, six intended edits `value = 1` through `value = 7`:

- Model calls: 5
- Disk after stop: `value = 6`
- Reply contained `Stopped: no progress`

The sixth edit never ran. Different failed patches that ignored the reread instruction did stop (6 calls, disk stayed `value = 1`), which is the behavior worth keeping.

### Localize ranked the wrong file and could emit an absolute path

`localize.py` 72–83 built the relative path with `str.startswith` on `str(workspace.root)`. A grep hit whose case or slash did not match that string was stored as an absolute path. Operator precedence on the doc skip kept `.txt` hits and only sometimes skipped `.md`. Every matching line incremented the score, so a test file that repeated the symbol outranked the file named in the goal.

Same temp tree, 15 calls, goal `fix apply_invoice in billing.py`:

| | Top file | Docs in the list | mean ms | min ms | max ms |
| --- | --- | --- | --- | --- | --- |
| Before | `tests/test_billing.py` | `readme.txt` | 183.88 | 114.68 | 353.72 |

A forced hit `c:/Users/.../billing.py` (does not `startswith` `C:\Users\...`) was returned as that absolute path.

`apply_patch` of `1|def apply_invoice(amount):` returned `ok: False`, hint `""`. `patch_apply._nearest_hint` searches the first 24 characters of the first line, which still includes `1|`.

### Unittest worker could not import its walker

`python -m tests.test_swe_harness` from `backend`: **61 tests, 3 failed, 8.236s**.

Failures: `test_buggy_fails_gold_passes`, `test_reuses_worker_without_stale_imports`, `test_zero_collected_tests_do_not_pass`. All three were `ModuleNotFoundError: No module named 'tools'` inside `test_worker.py` `_suite_from_files`, which imported `tools.workspace_io` after the worker had been started as a script (`sys.path[0]` is `backend/tools`).

### Test commands did not join a job, and LSP/goto trusted disk or a crash

`diagnostics._run_command` waited on `proc.wait` and, on timeout, called `proc.kill()` only. No cancel poll. On Windows that kill does not take the child tree. `lsp_client.run_lsp_diagnostics` returned `ok: True` on any exception (around line 265), so a dead server looked like a clean file. `goto_definition` always read the on-disk file (around line 297), so an overlay edit was invisible. Sandbox failure in `coding_agent.py` used step kind `"done"` unless the office check failed.

Security gates were already in the dispatch path (`deny_if_blocked`, `begin_patch_approval`, `harness_writes_enabled`). They were not bypassed.

`memory.task_brief.render_task_brief` and `agents.hardware.inference_budget` are not in this tree (repo search found no definitions).

## 3. Changes

### 3.1 Completion fields on the existing result object

**Limitation.** The caller could not tell a model claim from a run that executed and a run a tool checked. `ok` meant "the office check did not hold the copy."

**Change.** `agents.swe_loop.completion_record` fills the dict `run_swe_loop` already returns, and the same keys are the first fields of the JSON `result` string (so the 8000-character cap keeps them). `agents.coding_agent._coding_completion` puts the same keys on the sandbox, direct-edit, and proposal dicts.

| Field | Meaning |
| --- | --- |
| `attempted` | The model was called, or a summary/cancel/pause exists. |
| `executed` | A non-trivial write landed, or a report/lookup actually observed tool output. A comment-only patch does not count (`writes` already skips `_trivial_patch`). |
| `verified` | An independent check passed. Never set from `finish` or from `critic.passed` alone. |
| `completion` | `verified`, `executed`, `attempted`, or `not_run`. |
| `verification` | Why. See the list below. |
| `critic_passed` | The critic's boolean, or null. Informational. |

`verification` values from the SWE loop: `tests_passed`, `tests_failed`, `no_suite_clean`, `syntax_failed`, `lsp_failed`, `office_failed`, `unverified_edit`, `unverified_claim`, `report_observed`, `summary_contradicts`, `no_summary`, `lookup_grounded`, `ungrounded_claim`, `architect_proposal`, `paused`, `cancelled`, `not_run`.

Coding-agent values: `sandbox_exit_0`, `sandbox_failed`, `office_failed`, `no_code`, `direct_edit`, `script_ok`, `script_failed`, `edit_failed`, `proposal`, `no_edits`.

Rules that set `verified`:

- Edit: at least one non-trivial write, syntax not failed, LSP not failed, office check not holding, and `last_tests.passed` is true and `skipped` is not set.
- Report: a suite or `run_file` actually returned, the summary is non-empty, and the summary does not claim pass vs fail opposite the process (`summary_contradicts_tests`).
- Lookup: every `path:line` in the summary occurs in the index or tool text (`lookup_is_grounded`). A "not found" summary is grounded only when the evidence has no hit.
- Sandbox: process `ok` and no failed office check.

`ok` is unchanged on the edit result: false when the office check holds the copy. Do not read `ok` as verified.

If the critic did not pass and the record is not verified, `finished` is cleared before the phase is set, so the phase is `failed`. The loop still stops. `_CRITIC_RETRIES` is still 2. A critic pass on a repo with no suite can still finish the phase (`no_suite_clean`) while `verified` stays false. That matches the existing rule that "no suite" is not a failed test run, without calling it verified.

**Why this and not a new API.** Agent 5 imports the object `run_swe_loop` already returns. A second status channel would split the contract.

**Impact.** A finish with no write and a critic forced to `passed: true` is `verification=unverified_claim`, `verified=false`. A write plus `FAILED test_a` is `executed=true`, `verified=false`, phase `failed`. Six real edits plus a passing suite are `verified=true`. A report that says "all tests passed" against a skipped suite is `summary_contradicts`.

### 3.2 Stall key is the operation, not the path

**Limitation.** Consecutive successful patches on one file tripped `Stopped: no progress` (section 2).

**Change.** `_op_fingerprint` hashes the arguments that change the operation (`old`, `new`, `pattern`, `offset`, and the other catalog args). A blocked re-patch whose error starts with `That patch failed` (the reread gate) stays one fingerprint per path, so ignoring the reread still stops.

**Why.** Cline's identical-argument rule. A path-only key both false-positives (real edits) and was what this file already used for the error string. Keeping the blocked-reread key preserves the stop that the audit measured at 6 calls.

**Impact.** Before: 5 calls, disk `value = 6`, stopped. After: the same script writes `value = 7`, reply has no "no progress", `verified=true` when the suite is passed. Eight different `old` strings with no `read_file` still stop in under 8 calls and leave `value = 1`. Covered by `test_consecutive_real_edits_are_not_a_stall` and `test_blocked_retries_without_a_read_still_stop`.

### 3.3 Localize ranks the named file and stays relative

**Limitation.** Section 2. Absolute paths and doc files entered the prompt. Repeated test lines outranked the implementation file.

**Change.** `_to_rel` uses `Path.relative_to` and a case-folded slash-normalized fallback; a hit outside the root is dropped. Docs (`.md`, `.rst`, `.txt`) are skipped unless `test` is in the path. Each needle counts once per file. A path needle that names an existing file scores +8. Recent git files only fill empty slots. The result adds `scores`.

**Why.** Agentless-style counting was already the module's approach (no extra model call). The bug was the counter and the path join, not the absence of an LLM localizer.

**Impact.** Same 15-call tree:

| | Top file | Docs | mean ms | min ms | max ms |
| --- | --- | --- | --- | --- | --- |
| After | `billing.py` (score 10, test file 2) | none | 193.49 | 121.15 | 515.01 |

Not faster. The means overlap the before range (183.88, max 353.72). One machine, n=15, cold-start included in the max. The case-mismatched absolute hit now resolves to `billing.py`.

### 3.4 `apply_patch` strips read_file prefixes only

**Limitation.** `1|def apply_invoice(amount):` did not apply, and the hint was empty.

**Change.** In `OverlayWorkspace.apply_patch`, if the raw replace misses and every non-empty line of `old` has a `digits|` prefix, retry once with those prefixes removed (and the same for `new` when it has them). The retry still goes through `apply_unique_replace`, so a non-unique stripped string does not apply. On a real miss, `context` is a few unnumbered lines around the first stripped line that occurs in the file.

**Why.** Those prefixes are produced by this harness (`_line_window` / `read_file`), not by the user's source. A general fuzzy match would violate `patch_apply.py`.

**Impact.** The prefixed signature above applies with `recovered: "line_prefixes"`. A prefixed signature whose body is not in the file does not apply and returns `context` containing `def apply_invoice(amount):`.

### 3.5 Unittest worker, test-process tree, LSP, goto

**Worker.** `test_worker.py` inserts the backend root and binds `walk_tree` before `_run` replaces `sys.path`. The in-function import is gone.

**Impact.** The same `python -m tests.test_swe_harness` command: **61 passed, 8.321s** (was 3 failed, 8.236s). Suite time is the same order of magnitude. The three gold/worker failures are gone.

**Test commands.** `diagnostics._run_command` assigns the existing kill-on-close job (`code_exec._open_kill_job`) and polls `_TEST_RUN_ID`, which `run_python_tests` sets from its `run_id`. Cancel and timeout close the job before `proc.kill()`. Signature of `_run_command` is unchanged, so the existing fake in `test_coding_harness.py` still matches. Result adds `containment` (`job` or `subprocess`). The warm worker's read loop also checks `_TEST_RUN_ID` and kills the worker.

**Impact.** One sample, stop already set, `python -c "import time; time.sleep(30)"`, timeout argument 20: **0.073s**, `skipped=true`, `containment=job`, error `Stopped by user.` The previous code blocked in `proc.wait` until the timeout (clamped to at least 5s and at most 20s here). A parent that spawns `sleep 60` and is given timeout 1 (clamped to the existing 5s floor): **5.032s**, `containment=job`, `error=timeout`. The child pid was not alive afterward (assertion in `test_a_timeout_closes_the_child_process_tree`, and a follow-up `OpenProcess` on pid 67580 returned closed). n=1 for both timings.

**LSP.** Constructor failures are inside the `try`. The result is `ok: true`, `unavailable: true`, plus `error`. `ok` stays true so a missing server does not block finish. Callers can tell "no server" from "no errors."

**Goto.** `goto_definition(..., source=None)` uses `source` when `swe_tools` passes `workspace.files` text. Disk is used only when the overlay has no edit. A file whose disk text is `x = 1` and whose overlay text defines `fresh` resolves `fresh` to line 1.

**Sandbox step kind.** A failed sandbox step is kind `error`. Verified only when the process is `ok` and the office check did not fail.

### 3.6 Skills

`swe-fix` step 6 and `code-task` state that a finish line is not verification. The gates are in the Python above, not only in those files.

## 4. Tests and commands

From `D:\JARVIS\backend`. Python 3.14.3.

Baseline, before edits:

```text
python -m tests.test_swe_harness
Ran 61 tests in 8.236s
FAILED (failures=3)
```

The three failures are the `test_worker` import error in section 2.

After edits:

```text
python -m tests.test_swe_harness
Ran 61 tests in 8.321s
OK

python -m tests.test_harness_goal_architecture
Ran 18 tests in 6.147s
OK

python -m tests.test_coding_harness
Ran 26 tests in 21.544s
OK (skipped=3)

python -m tests.test_harness_qa60
Ran 16 tests in 2.465s
OK
```

The 3 skips in `test_coding_harness` were already skips (they were not introduced here). New tests cover localize ranking and case-fold paths, prefix recovery and copy context, `completion_record` / grounding / contradiction, the stall fix, blocked-reread stop, unverified finish, red tests, a contradictory report, overlay goto, LSP `unavailable`, cancel latency under 5s, and job-tree timeout.

Localize timings are in section 3.3. Cancel and job timings are in section 3.5. No linter diagnostics on the edited Python files.

## 5. Rejected ideas

- **Whitespace or case-insensitive replace** (Continue). `apply_unique_replace` fails when `old` is missing or repeated. A fuzzy hit can change the wrong copy. Prefix stripping is limited to a prefix this harness prints.
- **Aider whole-file edits as the default.** `write_file` already exists and requires `reason` to replace a file. No run showed unique `apply_patch` failing once `N|` was removed.
- **Grok skeptic panel or an OpenHands critic model.** Extra model calls. The existing critic already refuses on failed tests without a model call, and it is capped at 2. A panel can still ratify a claim.
- **OpenHands Docker as the test jail.** New dependency. This repo's containment for a Windows child is the job object already in `code_exec.py`.
- **Stall on tool name + path only.** That is the bug in section 2.
- **Redefining `ok` to mean verified.** `test_a_failed_office_check_does_not_finish_or_copy` asserts `ok` is false for an office failure. UI readers of `ok` would change meaning. `verified` is a new field.
- **Treating an LSP crash as `ok: false`.** That would refuse finish on machines with no language server. `unavailable` records the crash; `ok` stays true.
- **Importing `render_task_brief` / `inference_budget` now.** Neither function exists. A try/except import would start changing prompts the moment another workstream lands a different signature, with no test in this process.

## 6. Coordinator integration

Unapplied. `tools/code_exec.py` is outside this workstream.

`spawn_limited` returns on cancel and timeout before the reader threads are joined, and it returns empty stdout/stderr (`code_exec.py` 433–456). The model then sees a timeout with no output. `diagnostics._run_command` already keeps the tail; the sandbox path does not.

Set a `timed_out` / `cancelled` flag, call `_kill_proc`, `break`, then use the existing `out_thread.join` / `err_thread.join` and put the joined text on the returned dict instead of `""`. Do not return from inside the poll loop. Suggested shape:

```python
timed_out = False
cancelled = False
while proc.poll() is None:
    if _cancelled(run_id):
        cancelled = True
        _kill_proc(proc)
        break
    if time.monotonic() >= deadline:
        timed_out = True
        _kill_proc(proc)
        break
    time.sleep(0.05)
out_thread.join(timeout=2)
err_thread.join(timeout=2)
# then build stdout/stderr with the existing _bounded helper
if cancelled or timed_out:
    return {
        "ok": False,
        "error": "Stopped by user." if cancelled else f"timeout after {timeout_sec}s",
        "stdout": stdout,
        "stderr": stderr,
        "returncode": -1,
        "timed_out": timed_out,
        "cancelled": cancelled,
        "containment": containment,
    }
```

When `memory.task_brief.render_task_brief(chat_id, max_chars=...)` exists, prepend its text to the SWE user message. `run_swe_loop` has no `chat_id` argument; `agents.run_control.current_chat_id()` is the existing accessor. Do not add a second brief store.

When `agents.hardware.inference_budget()` exists, map it onto `max_steps` only if the return value is an explicit step cap. This loop's cap is still `_MAX_STEPS = 36`. Do not invent a token budget here.

## 7. Remaining limitations

- `verified` for an edit is "the suite passed," not "the goal is fully satisfied." A suite that does not cover the change still verifies. `no_suite_clean` stays unverified on purpose.
- Phase can be `finished` when the critic passed and there is no suite, with `verified` false. Phase `failed` is used when the critic did not pass and nothing deterministic passed. The loop does not continue past `_CRITIC_RETRIES`.
- A skipped suite is still stored as `passed: true` by `run_python_tests`. The report line can say `**Tests:** passed` while `verification` is `summary_contradicts` if the model claimed a pass. The flag is the one to trust.
- Lookup grounding is a string check that every cited `path:line` appears in tool text. It does not prove the sentence about that line is right.
- Job assignment happens just after `Popen`. A child created before `AssignProcessToJobObject` returns is not in the job. The measured parent waited long enough that its child was in the job; a faster spawn can escape.
- The unittest worker imports `tools.workspace_io` at startup, which imports `config`. That is heavier than a private walker. It is bound before `sys.path` is swapped, so a project package named `tools` does not replace `walk_tree`.
- `apply_patch` still fails closed on any other mismatch (whitespace, wrong occurrence). The model gets `context` when a stripped line hits.
- Localize is still literal grep plus a path boost. It does not rank callers. Timing did not improve (section 3.3).
- Cancel and job timings are one sample each.
- `spawn_limited` still drops output on timeout (section 6).

## 8. Cross-workstream dependencies

- **Agent 5.** Import `completion_record`, `lookup_is_grounded`, and `summary_contradicts_tests` from `agents.swe_loop`. On the dict from `run_swe_loop` and from `run_coding_agent`, read `verified`, `executed`, `attempted`, `completion`, `verification`, and `critic_passed`. The same booleans are inside the JSON `result` string. `ok` is the office-hold bit, not verified.
- **Agent 3.** `render_task_brief` is not in the tree. Section 6 is the hook. Do not add another memory module under `agents/` or `tools/`.
- **Agent 2.** `inference_budget` is not in the tree. Step caps are unchanged (`_MAX_STEPS = 36`, lookup 10, report 10).
- **Ask / Plan / Draft / packaged shell.** Untouched. `apply_patch` still goes through `harness_writes_enabled` and `begin_patch_approval`. Ask/Plan still drop writes via `execution_policy`. The office hold and `PROMETHEUS_CRITIC_HOLD` paths were not changed; `test_swe_harness.TestRejectedFinish` passed.
