# Wave98 — Windows CI reds (Actions unblock)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` · branch `main`  
**Kind:** Fix root causes for Windows Actions reds on leap follow-up SHA `d996a6b` / run `44870028529`.

## Prior Actions (Wave97)

| Item | Value |
| --- | --- |
| Run | [`44870028529`](https://github.com/shubhamcodez/prometheus/actions/runs/44870028529) on `d996a6b` |
| Overall | **failure** |
| Green | S0 aggregator, Frontend lint |
| Red | Backend unit, Rust check, Offline eval (security) |

## Root causes (honest)

| Job | Root cause | Fix |
| --- | --- | --- |
| Backend unit — sandbox PermissionError cluster | Windows short (`RUNNER~1`) vs long path keys: sealed audit / `_plain_path_key` did not expand 8.3 names the same way `_getfinalpathname` does for open targets; `_winapi.CreateFile` also refused interpreter reads | Expand roots via `_getfinalpathname`; CreateFile allows interpreter reads via `read_blocked` |
| Backend unit — Playwright Sync + `asyncio.run` | A running asyncio loop on the main thread (pytest plugins) makes Playwright Sync API and `asyncio.run` fail | `tests/_async_compat.py` runs coroutines / Sync Playwright off-loop |
| Backend unit — closeout Ask bleed | CI settings default `run_mode: ask`; `start_run` froze Ask into the execution pin before tests patched `get_run_mode` | Pin Agent at `start_run` / patch `config.get_run_mode` before gates; MCP mode-block sets `ask: True` |
| Backend unit — workspace park empty | Process-global `_STAMPS` baseline could swallow the first change across suites | Clear `_STAMPS` / `_EVENTS` in suite isolation; resolve watch keys |
| Offline eval — harness-goal security (17) | Windows `rg` emitted absolute paths; oracle expected `inside.txt` | Relativize abs paths under project root in `_rg_refs` |
| Rust check | `tauri-build` requires `externalBin` file `binaries/prometheus-backend-x86_64-pc-windows-msvc.exe` | CI stubs a placeholder MZ file before `cargo check` |

## Local repro (this host)

| Check | Result |
| --- | --- |
| Closeout cluster (mcp/fan/shell/workspace/asyncio) | **OK** |
| `test_code_sandbox` full | **21 OK** |
| Hard-link code-search + abs-path normalize sim | **OK** |
| `_async_compat` under a running loop | **OK** |

## Post-push Actions

| SHA | Run | Result |
| --- | --- | --- |
| `d6be88b` | [`44926745862`](https://github.com/shubhamcodez/prometheus/actions/runs/44926745862) | **failure** — asyncio/Playwright/fan/shell fixed; remaining: sandbox soft-path, rg Python fallback abs paths (`rg_path_set:false`), chromium resource stub, Ask DemoEdit, mcp patch target, workspace park |
| `572a564` | (follow-up harden) | pending |

## Gate honesty

| Gate | Verdict |
| --- | --- |
| Actions remote green + deliberate-red | **Not Go** until a green run + deliberate-red URL |
| F13 / F24 | **Partial** (unchanged; no clean-lab claim) |
| S0–S5 | **All Not Go** |
| Tag `v0.2.0` | **Not created** |

## Next

1. Wait for Actions on `572a564`.  
2. If green: disposable-branch deliberate-red (`workflow_dispatch` `break_canary=true`).  
3. Record URLs under `docs/release/f20-ci-evidence/POST-LEAP-ACTIONS-URLS.md`.  
4. Labs / human attest remain out-of-band.
