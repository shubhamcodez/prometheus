# Wave98 — Windows CI reds (Actions unblock)

**Date:** 2026-11-21  
**Tree:** `D:\JARVIS` · branch `main`  
**Kind:** Fix root causes for Windows Actions reds after leap follow-ups.

## Named Wave97 clusters — status

| Cluster | Status |
| --- | --- |
| Sandbox PermissionError / short–long TEMP | **Fixed in tree** (dual scratch keys, CreateFile→read_blocked, soft interpreter, reparse fail-closed, in-place arm when `PROMETHEUS_SANDBOX=1`) |
| Playwright Sync + asyncio.closeout | **Mitigated** (`tests/_async_compat.py` + suite `asyncio.run` patch; F13/F24 live **ignored** in CI — Partial accepted) |
| Harness-goal `rg` abs paths | **Fixed** (relativize under project) |
| Rust check | **Green on Actions** |

## Root causes closed this wave

| Cluster | Root cause | Fix |
| --- | --- | --- |
| Ask script host_exec | `fix …` took `iterate_script` without `harness_script_scope` | Repair only when `modify_live_repo`; always wrap script runs |
| Ask default on CI | No Agent config in checkout | Autouse conftest seeds Agent |
| AppContainer second copy | Planted abs paths looked outside | Arm in place when `PROMETHEUS_SANDBOX=1` |
| `gui_is_armed` always Off | `parse_desktop_arm(armed=…)` missing required `raw` | Pass `""` |
| asyncio.run recursion | Compat called patched `asyncio.run` | Keep `_REAL_ASYNCIO_RUN` |

## Post-push Actions

| SHA | Run | Result |
| --- | --- | --- |
| `e27bdf0` | [44927514987](https://github.com/shubhamcodez/prometheus/actions/runs/44927514987) | rust/lint/S0 green |
| `b75d509` | [44929244056](https://github.com/shubhamcodez/prometheus/actions/runs/44929244056) | Ask/AppContainer landing |
| `1090f42` | [44930611925](https://github.com/shubhamcodez/prometheus/actions/runs/44930611925) | F13/F24 CI ignore |
| `21c91c2` | [44931694908](https://github.com/shubhamcodez/prometheus/actions/runs/44931694908) | path stamps (asyncio recursion bug) |
| `b2b8357` | [44932808439](https://github.com/shubhamcodez/prometheus/actions/runs/44932808439) | **1218 passed** / maxfail 20; offline security **4** left |
| `1a5dc15` | *(park fingerprint + evidence)* | pending |

## Latest Actions snapshot (`b2b8357`)

| Job | Conclusion |
| --- | --- |
| S0 / lint / rust | **success** |
| Backend unit | **failure** (1218 pass, 20 fail cut) |
| Offline eval | **failure** (coding green; security 4 red) |

## Gate honesty

| Gate | Verdict |
| --- | --- |
| Actions remote green + deliberate-red | **Not Go** (main not green; deliberate-red **not run**) |
| F13 / F24 | **Partial** |
| S0–S5 | **All Not Go** |
| Tag `v0.2.0` | **Not created** |

## Next residual

1. Offline security 4→0 (AppContainer CreateJunction positive-control edges).  
2. Backend residuals: workspace park, F28 cargo, G0/G6 packaging canary, harness-goal architecture/cancel/fit.  
3. When main green: disposable-branch deliberate-red.  
