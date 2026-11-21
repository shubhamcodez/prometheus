# F20 local CI triage — 2026-11-19 (post-fix pass)

Machine: Windows `D:\JARVIS`, dirty `main`, Poetry Python **3.14** (CI pins **3.12**).  
Baseline evidence pack (pre-fix wall): 431 passed / **40 failed** / 104 skipped (`--maxfail=40`).  
**Status vs S0:** local honesty improved; **do not** declare S0 Go — Actions still unproven.

## Original 40-failure clusters

| Cluster | Count | Symptom | Root cause | Class |
| --- | --- | --- | --- | --- |
| `test_code_sandbox` | 12 | `Stopped by user.` then (after isolation) `pyvenv.cfg: Access is denied` / Node AppContainer arm fail | (1) Cancel/Ask pin bleed across tests; (2) AppContainer ACL granted `Scripts/` + base `home=` but **not** venv root holding `pyvenv.cfg`; (3) Node under Program Files cannot take AppContainer ACLs | Wave + env; **fixed** |
| `test_coding_harness` DemoEdit | 13 | Overlay not applied / Ask host_exec / `swe_loop` instead of `coding_harness` / dirty-buffer conflict | Suite bleed + Ask `host_exec` gate blocking coding-desktop scripts + `may_write` tied only to Agent `modify_live_repo` + coding_v2 commit required dirty buffer == staged bytes but harness passed **pre-edit** text | Wave; **fixed** (3 skips remain: missing `D:\rl-envs`) |
| `test_code_search_qa48` | 8 | Empty index / `IndexError` | Cancel/Ask bleed aborted workspace walks | Bleed; **fixed** by isolation |
| `test_closeout` | 5 | Ask gateway deny / missing FAN.md / handoff not applied | Leftover Ask execution pin + default `run_mode: ask` | Wave pin bleed; **fixed** by isolation |
| `test_browser_use` file:// | 2 | Playwright `net::ERR_FAILED` on `file://` | **Wave27 closed:** `file:` refused at `navigation_url`; EdgeGate uses `open_fixture` (not `file:`); harness `test_f24_forbidden_scheme_harness` **7 OK** | Closed (tree); Wave28 closed HTTPS TOCTOU; OS residual remains |

## Fixes landed (not committed)

| Area | Change |
| --- | --- |
| Suite isolation | `tests/_isolation.py`, `tests/conftest.py`, `tests/__init__.py`, `run_control.reset_for_tests`, `execution_policy.reset_for_tests` |
| AppContainer Python | `_runtime_roots` also grants the **venv root** that owns `pyvenv.cfg` |
| AppContainer Node | Job Object only for non-Python (`require_job` no longer forces AppContainer on `node`) |
| Sandbox yfinance | Allow system ctypes DLL open/dlsym during real imports; site-packages ctypes calls ≠ WinExec |
| Coding Ask scripts | `harness_script_scope` allows contained `host_exec` for coding-desktop script runs |
| Coding Ask edits | Coding-desktop `may_write` restored for harness path; SWE apply still Agent-gated |
| Dirty buffer commit | `direct_edit` pins **post-edit** text as the dirty buffer for coding_v2 |
| Frontend lint | Removed unused imports; `termText.js` eslint-disable for intentional control regexes → **0 errors** / 7 warnings |

## Re-run counts (focused)

| Gate | Result |
| --- | --- |
| Gold (`benchmarks.runner --suite gold`) | **5/5 pass**, `ok: true`, `pass_rate: 1.0` |
| Focused triage aggregate | **70 passed / 3 skipped** |
| `test_code_sandbox` | **20 passed** |
| `test_coding_harness` | **23 passed**, 3 skipped (`D:\rl-envs`) |
| `test_code_search_qa48` + isolation + closeout sample | green with sandbox/harness above |
| Frontend `npm run lint` | **exit 0** (0 errors, 7 hook warnings) |
| Canary / rust | unchanged green (prior pack) |
| Suite isolation | Ask-pin bleed **fixed**; isolation batch 157 passed |

## Still env / Actions-only

1. Full `pytest tests` without maxfail on **3.12** Actions runner (local is 3.14).
2. Playwright `file://` fixture E2E — **Wave27:** harness moved to `open_fixture` / FORBIDDEN_SCHEME denial tests (do not re-enable production `file:`).
3. `gh` / real Actions run URL still unavailable on this machine.
4. Harness-goal live model coding cases (gold path fixed; full harness-goal not re-proven end-to-end here).
5. Frontend hook **warnings** only (do not fail `eslint .` with current config).

## Staging note

Stage only intentional product/test/isolation/evidence files. Do **not** bulk-unstage the Wave index.
