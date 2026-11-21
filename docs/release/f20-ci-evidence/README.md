# F20 / PR-01 offline CI evidence pack — Prometheus 0.2.0

**Date:** 2026-11-19 (post CI triage + suite isolation; **Wave25 Actions probe**)  
**Machine:** local Windows (`D:\JARVIS`), dirty `main` (HEAD still `e0ef7f3` / 0.1.6 pin)  
**Purpose:** local CI honesty pack + Actions evidence when auth is available.  
**Verdict for Actions:** **Not Go / residual** — this pack is not a green `ci.yml` Actions run.

**Triage follow-up:** see [`TRIAGE.md`](./TRIAGE.md). Suite isolation (Ask-pin bleed) **fixed**. Post-fix local gold is **5/5 green**; focused triage suites **70 passed / 3 skipped**; frontend lint **0 errors**; canary green+deliberate-red proven; rust check green. Residual: F20 `ci.yml` green+red on leap SHA, Playwright `file://` env, local Poetry **3.14** vs CI **3.12**, full Actions-identical pytest wall.

**Wave25 Actions attempt:** portable `gh` + GCM credential unlocked authenticated listing on canonical repo `shubhamcodez/prometheus`. Remote has **only** `desktop-release.yml`; **zero** success runs; two **failure** desktop-release URLs recorded; staged `ci.yml` **absent** on remote. `ConnectScm` timed out; `act` skipped (no Docker). See [`WAVE25-ACTIONS-PROBE.md`](./WAVE25-ACTIONS-PROBE.md) + [`gh-residual.txt`](./gh-residual.txt). Still **Not Go** (desktop red ≠ F20 CI canary; no green).

## Workflows inspected

| File | Role |
| --- | --- |
| `.github/workflows/ci.yml` | PR/push gate: `backend-unit` (pytest), `offline-eval` (gold + harness-goal), `frontend-lint`, `rust-check` (`cargo check --locked`) |
| `.github/workflows/desktop-release.yml` | Installers only (`workflow_dispatch` + `v*` tags) — not the S0 PR gate |

Red-before-green canary module: `backend/tests/test_ci_canary.py`  
Break signal: `PROMETHEUS_CI_CANARY_BREAK=1` (or `_FORCE_RED = True` in that file for a disposable proof PR).

## Local gate results (this pack)

| Gate (CI job) | Local command | Exit | Notes | Artifact |
| --- | --- | --- | --- | --- |
| Canary green | `poetry run pytest tests/test_ci_canary.py tests/test_benchmark_fail_closed.py -q` | **0** | 10 passed (1 canary + 9 F21) | `canary-local.txt`, `canary-green-junit.xml` |
| Canary red | same canary with `PROMETHEUS_CI_CANARY_BREAK=1` | **1** | Deliberate fail; proves nonzero exit | `canary-local.txt` |
| Suite isolation | ordered bleed + CI-shaped isolation batch | **0** | Ask-pin bleed **fixed**; 157 passed isolation batch | `suite-isolation-local.txt`, [`../suite-isolation-evidence.md`](../suite-isolation-evidence.md) |
| Backend unit (pre-triage wall) | `poetry run pytest tests -q --junitxml=… --maxfail=40` | **1** | Historical: 431 passed, 40 failed, 104 skipped — clusters cleared in triage; keep as baseline artifact | `pytest-local.txt`, `pytest-junit.xml`, `pytest-junit-summary.txt`, `pytest-local-tail.txt` |
| Focused triage re-runs | sandbox + coding_harness + related | **0** | **70 passed / 3 skipped** (`D:\rl-envs` missing) | [`TRIAGE.md`](./TRIAGE.md) |
| Offline gold | `poetry run python -m benchmarks.runner --suite gold --out …` | **0** | **5/5**, `ok: true`, `pass_rate: 1.0` (venv-root AppContainer ACL fix) | `gold-local.txt`, `gold-last.json`, `gold-local-log.txt` |
| Harness-goal | `poetry run python -m benchmarks.harness_goal.runner --runs 1` | *(prior)* | Pre-fix hit `pyvenv.cfg` deny; gold path fixed — full harness-goal live model not re-proven end-to-end here | `harness-goal-local.txt`, `harness-goal-last.json`, `harness-goal-local-log.txt` |
| Frontend lint | `npm run lint` in `frontend/` | **0** | **0 errors** / 7 hook warnings | `frontend-lint.txt`, `frontend-lint-status.txt` |
| Rust check | `cargo check --locked` in `src-tauri/` | **0** | rustc/cargo 1.98.1 | `rust-check-local.txt` |
| Actions via `gh` | portable `gh` + GCM | n/a | **auth ok**; success_count=0; desktop-release reds only; `ci.yml` not on remote | `gh-residual.txt`, `WAVE25-ACTIONS-PROBE.md` |
| Workflow YAML dry-parse | `yaml.safe_load(ci.yml)` | **0** | jobs present; not an Actions run | `WAVE24-ACTIONS-PROBE.md` |

Python note: local Poetry env is **3.14**; CI pins **3.12**. That delta remains residual (do not treat local pytest as Actions-identical).

## What passed vs what is still residual

**Green locally (gate-shaped):**

- Red canary mechanism (green default + deliberate red exit 1)
- F21 fail-closed grader unit suite
- Suite isolation / Ask-pin bleed fixed (+ canary)
- Gold suite **5/5**
- Focused triage suites **70 passed / 3 skipped**
- Frontend ESLint **0 errors** (warnings only)
- Rust `cargo check --locked`

**Still residual / Actions-only:**

- GitHub Actions **green** URL for `ci.yml`: **absent** (success_count=0; `ci.yml` not on remote)
- Desktop-release **red** URLs exist but are **not** F20 CI canary proof — see `WAVE25-ACTIONS-PROBE.md`
- Deliberate red canary **on Actions** for `ci.yml` not demonstrated
- Full `pytest tests` on Actions **3.12** (local is 3.14)
- Playwright `file://` / browser E2E when browsers absent
- Full harness-goal live-model path not re-proven end-to-end post-fix
- Leap commit still required; staged workflows ≠ shipped CI evidence

## How to prove red-before-green on Actions (when `gh` returns)

1. Push a disposable branch with either:
   - `PROMETHEUS_CI_CANARY_BREAK=1` set on the `Pytest (fail closed)` step in `ci.yml`, or
   - temporary `_FORCE_RED = True` in `tests/test_ci_canary.py`
2. Confirm the `backend-unit` job is **red** and uploads `pytest-junit`.
3. Revert the break; confirm a follow-up run is green (or record honest residuals).
4. Attach both run URLs to this pack / `s0-evidence.md`.

Local proof already recorded: canary green exit 0, canary red exit 1 (same machine, same pytest).

## Residual for Actions (S0 / F20 blocker)

1. **Leap commit first** (still #1 S0 hygiene blocker) — staged workflows ≠ shipped CI evidence.
2. Install/authenticate `gh` (or Actions UI / scoped `GH_TOKEN`) and record a real `ci.yml` run on that leap SHA — see [`WAVE24-ACTIONS-PROBE.md`](./WAVE24-ACTIONS-PROBE.md).
3. Confirm full pytest + gold + lint on `windows-2022` / Poetry **3.12** (local 3.14 ≠ Actions).
4. Prove deliberate `PROMETHEUS_CI_CANARY_BREAK=1` red on Actions, then green follow-up; paste both URLs here.
5. Playwright browser install path for any remaining `file://` / E2E jobs (`PROMETHEUS_BROWSER_E2E=1`).

## Pointers

- Checklist F20 row: `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`
- S0 audit: `docs/release/s0-evidence.md`
- Suite isolation: `docs/release/suite-isolation-evidence.md`
- CI workflow: `.github/workflows/ci.yml`
