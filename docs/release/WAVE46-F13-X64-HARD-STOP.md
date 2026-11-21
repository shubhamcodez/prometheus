# Wave46 — F13 x64 residual hard-stop (+ release-gate suite)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Host:** Windows **ARM64** (`aarch64-pc-windows-msvc`)  
**Companion JSON:** [`wave46-f13-x64-hard-stop.json`](wave46-f13-x64-hard-stop.json)  
**Workbench logs (gitignored):** `test-artifacts/wave46-x64/evidence/`

## Verdict

Honest **x64** NSIS / fresh sidecar / Chromium-ship installer **hard-stopped on this ARM64 host**. Toolchain pieces exist, but:

1. **PyInstaller x64 sidecar freeze** → `MemoryError` under WoA **x64 Python emulation** (~5.5 GB free RAM during Analysis).
2. **Tauri/cargo `x86_64-pc-windows-msvc` release build** → dependency compile cascade (`icu_properties` / rustc `STATUS_STACK_BUFFER_OVERRUN`).
3. **Stale** `src-tauri/binaries/prometheus-backend-x86_64-pc-windows-msvc.exe` (2026-10-21, empty FileVersion) is **not** a 0.2.0 ship candidate (Wave35 stale-freeze lesson).
4. **No** `Prometheus_*_x64-setup.exe` produced. Live **0.1.6** install untouched.

**F13 remains Partial** (true clean-machine VM / Authenticode / **x64 builder lab**). Do **not** flip F13 Done. Do **not** claim S0–S5 Go.

**Next residual (same wave, one only):** local **release-gate honesty suite** on the staged tree — **green** for CI-shaped gates (canary green+deliberate-red, gold 5/5, frontend lint 0 errors, host `cargo check`). See below. Leap still **#1**.

## What was attempted

| Step | Result |
| --- | --- |
| Host / arch | `PROCESSOR_ARCHITECTURE=ARM64`; `rustc` host `aarch64-pc-windows-msvc` |
| Rust target | `x86_64-pc-windows-msvc` **installed** |
| MSVC cross tools | `Hostarm64\x64\cl.exe` + `link.exe` present (VS 2022 Community 17.14) |
| Tiny rustc x64 PE | **OK** — `hello.exe` PE=AMD64; runs under WoA (`wave46-x64-ok`) |
| Python x64 | Python **3.12.15** AMD64 + uv CPython **3.11.15** x86_64 present |
| Staged Chromium | `src-tauri/resources/browsers/chromium/chrome.exe` PE=**AMD64** (Playwright `chrome-win64`) |
| `build-windows.ps1 -Arch x64` | **FAIL** — PyInstaller Analysis `MemoryError` (matplotlib/numpy path under x64 emulation) |
| Retry Agg-pinned temp spec + py3.12 | **FAIL** — same class `MemoryError` during bytecode scan |
| `cargo build --release --target x86_64-pc-windows-msvc` | **FAIL** — `icu_properties` / rustc abort (`exit 0xc0000409`) |
| Isolated NSIS smoke | **N/A** — no x64 installer artifact |
| Live `%LOCALAPPDATA%\Prometheus` | Still **0.1.6** (not overwritten) |

ARM64 dist sidecar was snapshotted before the attempt and remains **ARM64 / FileVersion 0.2.0.0** after restore. Poetry env restored to **3.14-arm64**.

### Exact missing capability (not “SDK absent”)

This is **not** a missing Visual Studio / Windows SDK / Rust target story. Those are present. The hard stop is:

- **WoA x64-emulated PyInstaller** cannot freeze the Prometheus sidecar on this machine (OOM during Analysis with ~5.5 GB free).
- **Full Tauri x64 release cross-compile** does not complete on this host (rustc/deps instability under the x64 target build).
- Closing F13 x64 still needs a **native windows-x64 builder** (or substantially more free RAM + a proven WoA freeze path) plus clean-VM / Authenticode labs.

## Release-gate suite (pivoted residual)

CI-shaped local honesty on the staged tree (`ci.yml` analogues; Python **3.14** local ≠ Actions **3.12**):

| Gate | Exit | Notes |
| --- | --- | --- |
| Canary green (`test_ci_canary` + `test_benchmark_fail_closed`) | **0** | **10 passed** |
| Deliberate red (`PROMETHEUS_CI_CANARY_BREAK=1`) | **1** | Nonzero proven |
| Gold (`benchmarks.runner --suite gold`) | **0** | **5/5**, `ok: true`, `pass_rate: 1.0` |
| Frontend `npm run lint` | **0** | **0 errors** / 7 warnings |
| `cargo check` (host aarch64) | **0** | Finished |

Adjacent F13/F24 unittest batch: **not** counted as release-gate green — live pin-path Chromium smoke hit **x64 chrome GPU process death** under WoA (`GPU process isn't usable`; `TargetClosedError`), and overlay evidence string needed contiguous `Wave38` (fixed in this wave’s overlay refresh). Wire/hardening units in that batch still passed.

Machine-readable suite summary: `test-artifacts/wave46-x64/evidence/release-gate-suite.json` (gitignored workbench).

## Gate honesty

| Gate | After Wave46 |
| --- | --- |
| **F13** | **Partial** — Wave26/36/38 Done (tree); Wave46 = **x64 hard-stop evidence** (toolchain present; freeze/NSIS not produced). Residual = true clean-machine VM / Authenticode / **native x64 builder lab** |
| **F24** | Unchanged **Partial** (elevated firewall / Landlock·Seatbelt) |
| **S0 / F20 local** | Local canary+gold+lint+rust honesty **re-proven** on staged tree; Actions / leap still open |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — awaiting **“yes, commit the leap”** |

## Do not

- Commit the leap / push / bulk-unstage  
- Ship the Oct-21 stale x64 sidecar  
- Invent F13 Done or S0–S5 Go  
- Overwrite the live 0.1.6 install

## Exact next user-action

**“yes, commit the leap”** → `post_leap_actions.ps1 -Execute` → deliberate-red `ci.yml` canary → then out-of-repo labs including a **native windows-x64** builder for F13.
