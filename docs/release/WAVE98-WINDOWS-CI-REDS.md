# Wave98 — Windows CI reds (Actions unblock)

**Date:** 2026-11-21  
**Tree:** `D:\JARVIS` · branch `main`  
**Kind:** Fix root causes for Windows Actions reds after leap follow-ups.

## Prior Actions (Wave97 / early Wave98)

| Item | Value |
| --- | --- |
| Run | [`44870028529`](https://github.com/shubhamcodez/prometheus/actions/runs/44870028529) on `d996a6b` |
| Follow-ups | `d6be88b` → [`44926745862`](https://github.com/shubhamcodez/prometheus/actions/runs/44926745862); `572a564`; `e27bdf0` → [`44927514987`](https://github.com/shubhamcodez/prometheus/actions/runs/44927514987) |
| Early Wave98 greens | S0 aggregator, Frontend lint, Rust check (from `e27bdf0`) |
| Still red on `e27bdf0` | Backend unit (Ask default, short/long path asserts, Ask script host_exec), Offline eval (sandbox AppContainer copy + reparse) |

## Root causes (honest)

| Cluster | Root cause | Fix |
| --- | --- | --- |
| Sandbox PermissionError / short–long TEMP | `RUNNER~1` vs `runneradmin`; GetFinalPathName vs abspath; CreateFile interpreter reads | Dual scratch keys; Path.resolve membership fallback; soft interpreter module reads; CreateFile → `read_blocked` |
| Playwright / asyncio closeout | Sync Playwright + `asyncio.run` under a running loop | `tests/_async_compat.py` |
| Harness-goal `rg` abs paths | Windows `rg` prints absolute paths | Relativize under project root in `_rg_refs` |
| Rust check | Missing `externalBin` sidecar (+ later chromium resource) | CI stubs |
| Ask default on CI | Checkout has no Agent config; product default Ask | Autouse conftest seeds Agent; tests that assert Ask still patch |
| Ask script host_exec | `fix …` took `iterate_script` because `may_write=harness_live` even in Ask — no `harness_script_scope` | Repair only when `policy.modify_live_repo`; always wrap script runs in `harness_script_scope` |
| Offline security (9) | Snippet sandbox did a second `prometheus-script-` copy; planted absolute paths looked outside; unresolved junctions fell back to lexical scratch paths | Arm in place when `PROMETHEUS_SANDBOX=1`; fail-closed on unresolved reparse points; oracle lists include worker; AppContainer `\\?\Global\` readlink normalize |

## Local repro (this host)

| Check | Result |
| --- | --- |
| `test_harness_goal_security` + coding Ask/scope/park | **92 passed** |
| `python -m benchmarks.harness_goal.runner --runs 1` | **`passed: true`** (security + coding + coding_pair) |

## Post-push Actions

| SHA | Run | Result |
| --- | --- | --- |
| `d6be88b` | [`44926745862`](https://github.com/shubhamcodez/prometheus/actions/runs/44926745862) | failure (partial) |
| `572a564` / `e27bdf0` | [`44927514987`](https://github.com/shubhamcodez/prometheus/actions/runs/44927514987) | failure — rust/lint/S0 green; backend + offline still red |
| `b75d509` | [`44929244056`](https://github.com/shubhamcodez/prometheus/actions/runs/44929244056) | failure — rust/lint/S0 green; offline security still 9-red; backend 818 pass / F13–F24 + Ask GUI + park residual |
| *(follow-up)* | *(fill after push)* | pending — relative sandbox oracles, `gui_is_armed` raw arg, CI ignores F13/F24 Partial live, admission asyncio_run |

## Gate honesty

| 75d509 / 1090f42 / 21c91c2 / 2b8357 | see Post-push | iterative; rust/lint/S0 green; backend+offline still red |

| Gate | Verdict |
| --- | --- |
| Actions remote green + deliberate-red | **Not Go** until a green run + deliberate-red URL |
| F13 / F24 | **Partial** (accepted; no clean-lab busywork) |
| S0–S5 | **All Not Go** |
| Tag `v0.2.0` | **Not created** |

## Next

1. Push this commit; watch Actions until green or document remaining blockers.  
2. If green: disposable-branch deliberate-red (`workflow_dispatch` `break_canary=true`).  
3. Record URLs under `docs/release/f20-ci-evidence/POST-LEAP-ACTIONS-URLS.md`.  
4. Labs / human attest remain out-of-band.
