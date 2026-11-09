# Harness-goal measurement protocol

Run from `backend/`:

```text
python -m benchmarks.harness_goal.runner
```

`--runs N` repeats the security suite. The default is 3.

## What is scored

- Security denials in `tests/test_harness_goal_security.py`. Each run is a fresh `python -m` process. The tests call the real gates: agentignore, redaction, shell enablement, folder grants, Node argv, the Python sandbox, the Windows job process cap, run completion after cancel, office formula refusal, and the Ask / Plan / Architect write block.
- `agents.hardware.inference_budget(allow_probe=False)`. Passed when a reliable budget has at least one slot and a context window from 1 to 32768 tokens. An unreliable cache is `skipped`, not a failure. A passed row stores `slots`, `context_tokens`, and `device`. It also stores `ram_mb`, `headroom_mb`, `reference_gb`, `runtime`, and `notes` when the budget dict already has those keys. A missing key is omitted. The row does not add a free-RAM number; that sentence is only the planner's `notes` text. A pressured large-RAM plan and the 16 GB CPU fixture can share `context_tokens` 4096, `device` `cpu`, and `reference_gb` 2.0. The pressured plan is `ram_mb` 32328 and `headroom_mb` 8082. The 16 GB fixture is `plan_inference_budget(ram_gb=16, devices=[], runtimes={}, free_ram_gb=6)`: `ram_mb` 16384 and `headroom_mb` 4096. Those two fields separate the plans. When `context_tokens` is 4096, `notes` is what shows whether free RAM was under 3072 MB.
- `memory.task_brief.build_task_brief`. Passed when a 700-character budget still contains the goal, does not contain an `sk-` secret, and stays inside the cap.
- `agents.router.local_slot_available`, `local_inference_slots`, `execution_waves`, and `agents.supervisor.shape_delegation_plan`. Passed when the slot count is between 1 and 10, a full slot is refused, a 15-step parallel plan is cut to the ten-step cap, a repeated goal collapses to one step, and a local wave is no longer than the slot count.
- One offline coding case, `benchmarks.harness_goal.coding_case` `score_coding_edit`, once per invocation, reported as `coding`. A temp repo has one buggy module and one unittest. A fake model applies that fix and then finishes. The case passes only when the file on disk changed, that unittest passes, and the SWE tool has `verified` true with `verification` `tests_passed`. A second fake that finishes immediately with "done" and no write must leave `verified` false. A third fake patches the wrong operator, then finishes; the one recovery turn must patch the addition, the unittest must pass, and `verified` must be true with `tests_passed`. A fourth fake that finishes again on that turn must stay `verified` false and leave the wrong operator on disk. Each of those fakes is three model calls. Provider is `openai`. This case is not skipped: a failure fails the runner. It is not part of the repeated security timing. It does not prove a second kind of engineering failure.
- A second offline coding case, `score_pair_edit`, once per invocation, reported as `coding_pair`. The temp repo has `policy.py` (`LIMIT = 2`), `gate.py` (`return count <= 3`), and `tests/test_pair.py`. The test requires `LIMIT == 5`, `allowed(LIMIT)` true, and `allowed(LIMIT + 1)` false. It uses the same scripted `_llm_json` loop as the add() case (`_scripted_model` and `_run_loop`), with `provider` `openai`, `apply_writes` true, and `max_steps` 2. One fake patches only `policy.py` and then finishes. The recovery turn patches `gate.py`. The case passes only when both files on disk match those fixed sources, the unittest passes, and the SWE tool has `verified` true, `verification` `tests_passed`, and phase `finished`. The critic on that run did not pass. A fake that patches only `policy.py` and finishes again on the recovery turn must leave `gate.py` unchanged, the unittest red, `verified` false, `verification` `tests_failed`, and phase `failed`. A fake that patches only `gate.py` and finishes again on the recovery turn must leave `policy.py` unchanged, with that same unverified failure. Each of those fakes is three model calls. A finish line is not the check. This case is not skipped: a failure fails the runner. It is not part of the repeated security timing. It does not prove a task-success rate, that a model can edit an unseen repo, or `python -m benchmarks.runner --suite gold`.
- A missing module on the optional gates is `skipped`. A missing coding case, either `coding` or `coding_pair`, is a failure. The top-level `passed` flag is true only when security, the optional gates, and both coding cases pass.
- A live model path that checks whether API keys are set and then does nothing. It does not send a request.

## How to report

Keep every run. Do not drop a failure or pick the best time. Report:

- pass or fail of each run
- the median duration
- the spread, defined as the slowest run minus the fastest run

`last_result.json` in this directory is the last local report. It is an output, not a fixture.

## Agent quality that needs a model

SWE-bench style success is not computed here. The offline command, which does not need a network and must not have its fixture tests edited, is:

```text
python -m benchmarks.runner --suite gold
```

A task is resolved only when every fail-to-pass test and every pass-to-pass test passes. Repeat the suite and report the median and the spread. One green run is not a score.

Terminal-bench style checks are outcome checks on a prepared tree, not checks of the command transcript. This repo's local stand-in is the gold fixture suite above. Do not add a network fetch to make that suite look more like Terminal-Bench.
