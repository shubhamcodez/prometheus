# Change report — Prometheus 0.1.5 (release + post-release hardening)

## Release commit

- `36737fc` — Release 0.1.5 with a local Usage page and the audit hardening notes.

Version bumped in root/`frontend` `package.json`, `backend/pyproject.toml`, `src-tauri` Cargo/tauri config, README, DESKTOP.md.

## Selected post-release hardening on `main` (after `36737fc`)

| Commit | Change |
| --- | --- |
| `77793b7` | Corrupt MCP approvals / batch queue not replaced |
| `aa8c46d` / `79e334d` | Corrupt hooks / issue-queue not replaced |
| `2f7cb0a` | Google sign-in without app token in address bar |
| `028c24c` | Concurrent same-text facts under one lock |
| `9158802` / `bcdc0dd` | Plugin secret corrupt/empty handling |
| `cad849c` | Corrupt settings left on disk |
| `a8da91a` / `8b41c3a` | Remote page token → cookie |
| `c234940` / `1866cf2` | Voice turn save ordering |
| `1b52c68` | Refuse `ext::` handoff remotes |
| `d0f6c0c` / `4273e7c` | Handoff path/symlink escape |
| `d71eef0` | Browser route DNS pin |
| `b8a9450` | Corrupt custom-agent profile |
| `97f1d77` / `db8d649` | Corrupt user profile / usage-day |
| `90b60ea` | Opt-in Playwright Edge gates (`PROMETHEUS_BROWSER_E2E=1`); quarantine corrupt usage-day JSON so the next turn still logs |
| `0bbafcc` | Raise floors for LangChain/LangGraph/anyio/certifi/idna/filelock; pip-audit 34 → 9 (pip/setuptools only) |
| `611818e` | Do not read a pasted document path unless it is in the project or a granted folder |
| `8c9cd81` | Share one Chromium across Edge browser gates so the suite finishes in minutes |
| `dc232b2` | Corrupt chat or plugin.json left on disk instead of replaced |
| `e69fc02` | Corrupt memory strength overlay left on disk instead of replaced |
| `5e08ff5` | Explorer `tree_stamp` mixes file size so same-tick rewrites refresh the UI |
| `96f41af` | Keep SVG data URLs out of chat markdown |
| `eb5fcae` | Refuse workbook formulas that can shell out or fetch the network (`WEBSERVICE`, `CMD`, …) |
| `1ac0c1a` | Timed-out shell commands run under a Job Object; clear SVG lint |
| `c1f8c1c` | Skip `git log` in localize when the folder is not a git repo; add `benchmarks.hot_paths` |

Earlier audit commits already in 0.1.5 notes include oversized schedule/loop/key/strength guards, web fetch pin, CGNAT block, handoff dash remotes, memory persist race, critic/overlay copy gates, and related UI/runtime fixes.

## Intentionally not committed

- `audit-baseline-tests.txt`, `audit-repro-c8f8fb.py`
- Secrets, `user_data/`, `__pycache__`
