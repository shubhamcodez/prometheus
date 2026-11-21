# Post-leap Actions playbook (F20 / S0)

**Date:** 2026-11-20 (Wave91 honesty refresh; Wave45/Wave32 origins)  
**Repo:** `shubhamcodez/prometheus`  
**Script:** [`post_leap_actions.ps1`](post_leap_actions.ps1)  
**Dry-run pack:** [`WAVE45-LEAP-DRY-RUN.md`](WAVE45-LEAP-DRY-RUN.md)  
**Wave91:** [`WAVE91-OPERATOR-PRODUCT-ON-SOAK.md`](WAVE91-OPERATOR-PRODUCT-ON-SOAK.md) — `ci.yml` verified **complete + staged** locally; remote green still leap-gated.  
**Wave95:** [`WAVE95-S0-CI-WIRE.md`](WAVE95-S0-CI-WIRE.md) — `ci.yml` job **`s0-local-readiness`** must be green on the leap SHA (aggregator + honesty tests); remote success_count still **0** until push.  
**Do not run the leap commit from this pack.** Default script mode is **safe / no-op** until a leap SHA exists **and** the operator passes `-Execute`.

## One clear sequence (after leap)

```text
1. User says: yes, commit the leap   →  leap SHA exists (package.json@HEAD = 0.2.0)
2. post_leap_actions.ps1 -Execute    →  git push + wait workflow CI green + write URLs
3. Disposable-branch deliberate red  →  PROMETHEUS_CI_CANARY_BREAK=1 (or _FORCE_RED)
4. Revert canary; main green again   →  paste green + red URLs into evidence
```

That is the F20 / S0 Actions path. Desktop-release reds are **not** this canary.

## Preconditions

1. User has explicitly authorized and created the **0.2.0 leap commit** (still **#1** S0 blocker until then).  
2. Portable `gh` works (Wave25: `D:\JARVIS\.tools\gh\` + GCM / `GH_TOKEN`).  
3. Working tree is on the leap SHA (`package.json` at `HEAD` is `0.2.0`, and `HEAD` ≠ `e0ef7f3`).

## What the script does (only with `-Execute`)

| Step | Action |
| --- | --- |
| 0 | Detect leap SHA; **exit 0 with status-only** if missing or `-Execute` omitted |
| 1 | `git push` HEAD to `origin` (canonical GitHub: `shubhamcodez/prometheus`) |
| 2 | Wait for workflow **CI** (`.github/workflows/ci.yml`) success on that SHA — include job **S0 local readiness aggregator** (`s0-local-readiness`) |
| 3 | Print / append **green** Actions run URL |
| 4 | Document how to run a **deliberate red canary** (`PROMETHEUS_CI_CANARY_BREAK=1`) and record the red URL |
| 5 | Write URLs into `docs/release/f20-ci-evidence/POST-LEAP-ACTIONS-URLS.md` (created on success) |

## Safe invocation (no push)

```powershell
# From repo root — status only (always safe)
powershell -NoProfile -File docs/release/post_leap_actions.ps1

# Explicit dry-run
powershell -NoProfile -File docs/release/post_leap_actions.ps1 -DryRun
```

Wave45 dry-run confirmed: on pre-leap pin `e0ef7f3` / `0.1.6`, script reports `leap SHA detected: False` and exits 0.

## After leap exists (operator-run)

```powershell
# Push + wait for ci.yml green (requires network + gh auth)
powershell -NoProfile -File docs/release/post_leap_actions.ps1 -Execute

# Optional: skip push if already pushed
powershell -NoProfile -File docs/release/post_leap_actions.ps1 -Execute -SkipPush

# Optional: also print deliberate-red canary guidance after green
powershell -NoProfile -File docs/release/post_leap_actions.ps1 -Execute -CanaryGuide
```

Manual equivalents:

```text
git push origin HEAD
gh run list --repo shubhamcodez/prometheus --workflow CI --limit 10
# wait until conclusion=success on the leap SHA; copy run URL
```

## Manual canary (deliberate red) — after green

Do **not** leave main red. Prefer a disposable branch, or the Wave49 **`workflow_dispatch` input** (no file edit):

1. **Preferred (Wave49):** on a throwaway branch that already has leap `ci.yml`, run Actions → **CI** → **Run workflow** with `break_canary=true`. That sets `PROMETHEUS_CI_CANARY_BREAK=1` on `backend-unit` only for that dispatch. Capture the **failure** URL, then re-run with `break_canary=false` (or push a normal green).  
2. **Fallback:** on a throwaway branch, temporarily set `_FORCE_RED = True` in `backend/tests/test_ci_canary.py` (or hard-code the env on the Pytest step), push, capture red, revert.  
3. Paste both green + red URLs into `f20-ci-evidence/POST-LEAP-ACTIONS-URLS.md` and `s0-evidence.md`.

Local red already proven (Wave49 pack also re-runs this):

```text
cd backend
# PowerShell:
$env:PROMETHEUS_CI_CANARY_BREAK=1; poetry run pytest tests/test_ci_canary.py -q
# expect nonzero exit
```

## Honesty

- Desktop-release failure URLs are **not** F20 CI canary.  
- Do **not** invent green URLs while `ci.yml` is absent on remote (pre-leap).  
- Script never creates the leap commit.  
- Wave45 dry-run ready ≠ S0 Go.
