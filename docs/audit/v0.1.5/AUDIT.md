# Audit report — Prometheus 0.1.5

**Date:** 2026-10-25  
**Scope:** Full-repo hardening audit (backend FastAPI/LangGraph, frontend Vite/Tauri shell, tests, runtime data stores).  
**Release:** Version strings and Windows ARM installer are at 0.1.5 (`releases/Prometheus_0.1.5_arm64-setup.exe`). Post-release hardening continues on `main`.

## Method

- Prefer runtime reproduction over static review.
- Fix critical/high issues with regression tests; commit and push each fix to `main` (no force-push).
- Do not commit secrets, `user_data/`, or scratch files (`audit-baseline-tests.txt`, `audit-repro-c8f8fb.py`).

## Findings summary

| Severity | Theme | Status |
| --- | --- | --- |
| Critical / High | Store overwrite of corrupt/oversized JSON | Fixed (keys, bookmarks, offers, plugins, agents, settings, usage, hooks, queues, approvals, batches, …) |
| Critical / High | DNS rebinding on web fetch and Playwright routes | Fixed (IP pin + Host/SNI) |
| Critical / High | Handoff path escape (`..`, symlink) and `ext::` remotes | Fixed |
| High | Phone `/remote` API token in HTML / query | Fixed (httponly cookie, no token in page) |
| High | Concurrent `add_fact` same-text dual rows | Fixed (`RLock` + one critical section) |
| High | Voice turn save race (stale clear) | Fixed (generation guard) |
| Medium | Playwright HTTPS uses `ignore_https_errors` when pinning IPs | Accepted tradeoff for SSRF pin; documented in security report |
| Closed | Full default discover + gold suite + dep floors | Pass (Edge E2E opt-in; pip/setuptools tooling residual) |
| Open | Formal perf baselines / CI matrix beyond local discover | Not a release blocker for 0.1.5 |

## Architecture trust boundaries reviewed

- Loopback API token (`auth/local_token.py`); query token only for Google login and `/remote*`.
- Web fetch SSRF (`tools/web_research.py`); browser route pin (`agents/browser_use/playwright_session.py`).
- Workspace / handoff paths (`tools/remaining.py`, `tools/agentignore.py`).
- Durable JSON under `data_root()` (memory, plugins, custom agents, schedules, HITL, usage).
- Execution gates (Ask/Plan/Architect, HITL, desktop armed).

## Verdict

0.1.5 is shipped and tagged (`v0.1.5` → `36737fc`) with documented hardening. Default unittest discover, gold fixtures, and dependency floors are green. Remaining work is optional Edge E2E, tooling-only pip/setuptools advisories, and broader CI/perf baselines—not undeclared critical release blockers from the issues already fixed and tested.
