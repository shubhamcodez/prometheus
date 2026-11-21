# Wave104 — release build (ARM64 NSIS → `releases/`)

**Date:** 2026-11-21  
**HEAD:** `48d1e0509db1a6c7b4153328b6ab061e3dd42f25` (`48d1e05`, `main`, synced with `origin/main`)  
**Host:** Windows ARM64 (`aarch64-pc-windows-msvc`), ~31.6 GB RAM  
**Arch built:** **arm64** (native)  
**x64:** **Skipped** — free RAM ~6.8–8 GB at build time; Wave46/103 hard-stop (PyInstaller Analysis `MemoryError` under x64 WoA) still applies  
**Verdict:** Shipable **0.2.0 arm64** NSIS installers **produced** under `releases/`. Building a release artifact ≠ launch Go. Do **not** claim S0–S5 Go or F13/F24 clean-lab Go.

## Commands

```powershell
git pull --ff-only origin main
$env:CARGO_TARGET_DIR = "D:\JARVIS\src-tauri\target"
$env:PLAYWRIGHT_BROWSERS_PATH = "D:\JARVIS\.tools\ms-playwright"
powershell -ExecutionPolicy Bypass -File scripts/build-windows.ps1 -Arch arm64
```

First attempt failed at Chromium stage: Playwright pointed at a Cursor sandbox browsers path with no `chrome.exe`, and `$ErrorActionPreference = Stop` turned poetry stderr into a terminating error. Fix: install Chromium to `.tools/ms-playwright`, harden `scripts/stage-packaged-chromium.ps1` (Continue around poetry + prefer repo-local browsers path). Retry exited **0**.

Logs (local): `test-artifacts/wave104-release/build-arm64.log`, `build-arm64-retry.log`.

## Artifacts

| Path | Bytes | SHA256 |
| --- | ---: | --- |
| `releases/Prometheus_0.2.0_arm64-setup.exe` | 315748683 | `A0248F95DC3EFB35418390611531DF397F3C975231040CED50916F5FCAB412EC` |
| `releases/Prometheus_0.2.0_arm64-setup-admin.exe` | 315812132 | `94709CBADB8594962FC2995E5F82648A00A6CB0619613817EB1D3CB59F8DAD1B` |
| `releases/Prometheus_0.2.0_arm64-setup.exe.sig` | 424 | updater minisign |
| `releases/Prometheus_0.2.0_arm64-setup-admin.exe.sig` | 424 | updater minisign |
| `releases/Prometheus_0.2.0_arm64-setup-48d1e05-20261121.exe` | 315748683 | same as user setup |
| `releases/Prometheus_0.2.0_arm64-setup-admin-48d1e05-20261121.exe` | 315812132 | same as admin setup |

Also mirrored under `dist/`. `*.exe` is gitignored; binaries stay on disk only.

| Check | Result |
| --- | --- |
| Sidecar PE | `FileVersion=0.2.0.0` / `ProductVersion=0.2.0.0` (PyInstaller freeze this wave) |
| Shell PE | `src-tauri/target/release/Prometheus.exe` `0.2.0` |
| Chromium staged | revision **1255** → `src-tauri/resources/browsers/chromium` |
| User vs admin hashes | **differ** (per-machine bundle replaced NSIS output) |

Machine-readable: [`wave104-release-build.json`](wave104-release-build.json).

## Gate honesty

| Claim | After Wave104 |
| --- | --- |
| Local arm64 NSIS in `releases/` | **Done** |
| x64 installer on this host | **Not built** (RAM / Wave46 OOM) |
| S0–S5 / F13 / F24 clean-lab Go | **Not claimed** |
| Clean-machine install / upgrade E2E | **Not run** |
| Authenticode / SmartScreen | **Not attested** (updater `.sig` ≠ OS code signing) |

## Related

- `DESKTOP.md` — `scripts/build-windows.ps1 -Arch arm64`
- Wave33 NSIS local: [`WAVE33-NSIS-LOCAL-BUILD.md`](WAVE33-NSIS-LOCAL-BUILD.md)
- Wave46 x64 OOM: [`WAVE46-F13-X64-HARD-STOP.md`](WAVE46-F13-X64-HARD-STOP.md)
- Wave103 lab matrix: [`WAVE103-LAB-BLOCKER-MATRIX.md`](WAVE103-LAB-BLOCKER-MATRIX.md)
