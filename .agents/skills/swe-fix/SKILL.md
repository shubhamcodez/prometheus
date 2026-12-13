---
name: swe-fix
description: Fix a repo bug with localize, unique patch, tests, then critic. Use for failing tests, GitHub issues, regressions.
tools: coding
domain_concepts: bugfix, regression, pytest, localization, patch
inputs: UserPrompt, WorkspaceFiles, FailingTest
produces: RepoPatch, VerifiedTestRun
actions_used: workspace_read, workspace_write, sandbox_exec
requires_state: WorkspaceLinked
verifiers: swe_tests_and_lsp, critic_pass
---

1. Read AGENTS.md and the failing test.
2. grep / read until you know the exact file and lines.
3. apply_patch with a unique old string. Do not rewrite the whole file.
4. run_tests. If they fail, patch again from the failure output.
5. Do not finish until tests pass or you have a hard blocker.
6. A finish summary is not verification. The harness sets verified from tests, syntax, and LSP.
