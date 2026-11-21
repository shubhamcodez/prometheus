# Wave95 — Wire S0 local readiness into CI

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Kind:** Preference #1 F01–F30 audit → **no closable P0 residual** (only F13/F24 lab Partials) → Preference #2 **wire Wave94 `s0_local_readiness` into `.github/workflows/ci.yml`** + Wave49 canary expectations.  
**Companion JSON:** [`wave95-s0-ci-wire.json`](wave95-s0-ci-wire.json) · remote probe [`wave95-remote-actions-probe.json`](wave95-remote-actions-probe.json)  
**Focused tests:** `test_g6_actions_local_canary` **8 OK** + `test_s0_local_readiness` **7 OK** → **15 OK**

## Preference order

| # | Preference | Result |
| ---: | --- | --- |
| **1** | Close one closable P0 residual (F01–F30) that is **not** F13/F24 lab/Hyper-V/elevated/x64-OOM | **None closable** — board remains **28 Done / 2 Partial (F13, F24)**; security/admission/transport/secrets/HITL launch-slice already Done (tree) (Wave50–51/92) |
| **2** | Wire S0 local readiness into CI | **Done (tree)** — new `s0-local-readiness` job + canary lock |
| **3** | Honest stop-line | N/A — CI wiring was the residual |

**Fake Go?** **No.** **Leap still #1.** **S0–S5 Not Go.**  
**Remote success_count honesty:** still **0** until leap+push (`ci.yml` remote-absent; this host `gh`/GCM probe unavailable — prior Wave49/91 success_count=0 stands).

---

## What closed (tree)

| Piece | Status |
| --- | --- |
| `.github/workflows/ci.yml` job `s0-local-readiness` | **Done** — runs `s0_local_readiness.py --skip-unittest` + uploads JSON artifact; runs `tests.test_s0_local_readiness` |
| Wave49 canary `REQUIRED_JOBS` | **Updated** — requires `s0-local-readiness` |
| New canary oracle `test_ci_yml_runs_s0_local_readiness_aggregator` | **Done** — locks script path, `--skip-unittest`, unittest module, artifact name |
| Aggregator structural G6 proof | **Updated** — `--skip-unittest` path requires `s0-local-readiness:` + `s0_local_readiness.py` in `ci.yml` |
| Remote Actions green / success_count | **Still Not Go** — honesty remains **0** |

### Why `--skip-unittest` in the CI aggregator step

Nested admission/gateway + G6 canary modules already run under `backend-unit` / local packs. Structural aggregator mode still proves version pins, registry pin, release-gate subset, product-flag defaults-off, and (Wave95) the `ci.yml` job wiring — without duplicating the full suite or binding the Actions job to pre-leap-only packaging inventory assertions. Honesty unit tests still force **Not Go**.

---

## F0 status delta

| Finding | Before | After Wave95 |
| --- | --- | --- |
| F01–F12, F14–F23, F25–F30 | Done (tree) | **Unchanged** |
| F13 | Partial (clean-lab / x64) | **Unchanged Partial** (accepted) |
| F24 | Partial (elevated / Landlock / Seatbelt) | **Unchanged Partial** (accepted) |
| F20 | Done (tree); Actions remote Not Go | **Deepened** — CI now exercises S0 aggregator post-leap; remote still Not Go |

**No F0 flipped Partial→Done.** No Spec ticks.

---

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_g6_actions_local_canary tests.test_s0_local_readiness -v
# Ran 15 tests in ~6s
# OK
```

| Suite | Count |
| --- | ---: |
| `test_g6_actions_local_canary` (Wave49 + Wave95 job lock) | **8** |
| `test_s0_local_readiness` (Wave94 honesty) | **7** |
| **Focused Wave95 batch** | **15 OK** |

Structural aggregator re-run: `local_ok: true`, `overall_s0_s5: all Not Go`, `any_gate_go: false`, `fake_go: false`.

---

## Gate honesty

| Gate | After Wave95 |
| --- | --- |
| **F13 / F24** | Unchanged **Partial** |
| **F20 / G6** | Local CI + aggregator job **Done (tree)**; remote Actions still **Not Go** |
| **G0** | Still **Partial / Not Go** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No invented Actions green/red URLs / success_count  
- No F13/F24 flipped to Done  
- No Spec registry ticks  
- `local_ok` ≠ S0–S5 Go  

## Next human action

1. Review Wave95 evidence + staged Wave95 paths.  
2. When ready: exact phrase **`yes, commit the leap`**.  
3. After leap: push + `post_leap_actions.ps1 -Execute` (green must include **S0 local readiness aggregator** job + deliberate-red).  
4. Do **not** declare S0–S5 Go from this CI wiring alone.
