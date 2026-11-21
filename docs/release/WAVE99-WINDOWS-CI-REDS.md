# Wave99 — Windows CI reds (Actions unblock)

**Date:** 2026-11-21  
**Tree:** `D:\JARVIS` · branch `main`  
**Kind:** Drive offline security 4→0 and backend maxfail residuals after Wave98.

## Baseline (pre-fix)

| Item | Value |
| --- | --- |
| Latest red SHA | `cd976d9` |
| Run | [44934250058](https://github.com/shubhamcodez/prometheus/actions/runs/44934250058) |
| Backend | 1230 passed / 20 failed (maxfail) |
| Offline | coding green; security **failures=4** |

## Mid-wave Actions (first Wave99 push)

| Item | Value |
| --- | --- |
| SHA | `5f66508` |
| Run | [44939104653](https://github.com/shubhamcodez/prometheus/actions/runs/44939104653) |
| Conclusion | **failure** |
| Backend | 14 prior residuals fixed; maxfail exposed new cluster (security still 4 + job-close oracles + launch/office/perf) |
| Offline | security still **failures=4** — mixed TEMP leaf (`RUNNER~1` + long sandbox name) not granted |

## Root causes closed this wave

| Cluster | Root cause | Fix |
| --- | --- | --- |
| Offline security / JS positive controls (pass 1) | Node `--allow-fs-*` used long TEMP; cwd stayed 8.3 | Grant long + `GetShortPathNameW` forms |
| Offline security (pass 2) | Short TEMP keeps long leaf (`…\RUNNER~1\…\prometheus-sandbox-…`); full short is `PROMET~1`; Node resource uses `\\?\` | Remount jail leaf under env TEMP/TMP spellings; add `\\?\` forms; **never** grant TEMP itself |
| F28 / G0 / G6 / SWE / diag / stop / peer / shell fit / critic / cancel | See mid-wave commit `c1c1d65` | Prior Wave99 commit |
| Job-close remain / spawn cancel oracles | Job-close-first order + re-raise | Update expected order; expect re-raise on failed close |
| BrandEnvAlias / settings size | Tests patched `CONFIG_YAML` but live path uses `_config_yaml_path`; F25 recovers | Patch `_config_yaml_path`; assert quarantine + defaults |
| Llama path compare | `resolve()` expands 8.3 TEMP on Actions | Compare / prefix with resolved paths |
| Office huge sandbox mock | `run_sandboxed_code` gained `run_id` | `fake_run(..., **_kwargs)` |
| Office docx/pptx templates | `zipfile` / lazyproperty frames failed package-data allow | Skip zipfile/io frames; allowlist site-packages/`<ALLOWED>` data |
| Persist one-embedding | Mirror pre-built all embedding lists | Convert one row at a time during write |
| Shell bound tests | Git bash selected; PowerShell commands | Force `PROMETHEUS_SHELL=powershell` |
| Grep path assert | Short vs long TEMP in hit paths | Resolve both sides |

## Gate honesty

| Gate | Verdict |
| --- | --- |
| Actions remote green + deliberate-red | **Not Go** until post-fix SHA verified green + canary |
| F13 / F24 | **Partial** (live ignored OK) |
| S0–S5 | **All Not Go** until Actions green + deliberate-red |
| Tag `v0.2.0` | **Not created** |

## Next residual

1. Confirm Actions green on the follow-up Wave99 SHA.  
2. Disposable-branch deliberate-red canary; record URL.  
3. Pipe/interactive stop grandchild oracles if still red after security clears maxfail.
