---
name: code-task
description: Write or run code, fix a repo, plot data, or edit project files. Use for Python, tests, refactors, and sandbox computation.
tools: coding
domain_concepts: python, javascript, plotting, analysis, refactor, sandbox
inputs: UserPrompt, MarketBundle, CalendarEvents, EmailList, WorkspaceFiles
produces: ComputedResult, PlotArtifact, RepoPatch
actions_used: workspace_read, sandbox_exec, workspace_write
verifiers: sandbox_exit_zero, swe_tests_and_lsp
---

Prefer a linked workspace and a patch. Use the sandbox for a plot or a short computation. Follow any other skill the goal names, including swe-fix and office-files.

A sandbox run is verified only when the process exits 0. A repo edit is verified by tests and diagnostics in the SWE loop, not by the model's finish line.

When a folder is open, keep every file change inside that folder. Write somewhere else only when the user names that location.
