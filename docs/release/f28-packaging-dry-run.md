# F28 / G0 — packaging dry-run (Wave26)

**Date:** 2026-11-19 (**Wave26** dry-run + **Wave33** local NSIS publish)  
**Tree:** `D:\JARVIS` dirty main (leap not committed)  
**Do not claim installer / Tauri upgrade E2E Go.**

## Goal

Land an automated **packaging dry-run** that Master Spec allows without a signed-installer install+upgrade on a clean machine:

1. Tauri `0.2.0` conf + `externalBin` sidecar declaration  
2. Windows NSIS target + installer assets (`installer.nsi`, hooks, license, admin bundle)  
3. PyInstaller sidecar spec present  
4. Local sidecar binary inventory when already built  
5. Optional `cargo check` on `src-tauri` when `cargo` is on PATH  

## What ran (this machine)

| Check | Result |
| --- | --- |
| `python -m unittest tests.test_f28_packaging_dry_run -v` | **OK** (see Wave26 evidence below) |
| `cargo check --manifest-path src-tauri/Cargo.toml` | **OK** (also covered by the suite when cargo is available) |
| Signing key at `%USERPROFILE%\.tauri\prometheus.key` | **present** (inventory only; dry-run does not publish NSIS) |
| Local sidecars under `src-tauri/binaries/` / `backend/dist/` | **present** on this workstation |
| **Wave33** `scripts/build-windows.ps1 -Arch arm64 -Fast` | **OK** after clearing sandbox `CARGO_TARGET_DIR` — see [`WAVE33-NSIS-LOCAL-BUILD.md`](WAVE33-NSIS-LOCAL-BUILD.md) |

## Residual (narrowed after Wave33 — still Not Go)

**Still open / Not Go for F28 packaged installer + G0 upgrade E2E:**

- Fresh-machine install of `Prometheus_0.2.0_arm64-setup.exe` (and admin) on a clean `%APPDATA%\Prometheus`  
- Upgrade over prior real `%APPDATA%\Prometheus` via reinstall / Tauri updater  
- Authenticode / SmartScreen (updater `.sig` ≠ OS code signing)  
- Packaged GUI shell calling `spawn_packaged_backend` + `wait_for_sidecar_ready` against a hostile `:8000`  
- Desktop-release Actions green on leap SHA  
- `windows-x64` NSIS on this ARM64 host (not built Wave33)

**Closed on this workstation (Wave33, Done (tree) only):** local publish of `releases/Prometheus_0.2.0_arm64-setup.exe` + `-admin` + updater `.sig`, PE `0.2.0` on `Prometheus.exe`.

Python handshake E2E + synthetic G0 upgrade→`/ready` remain Done (tree) — see `f28-pr04-handshake-e2e.md` and `g0-evidence.md`.

## Suite

```text
cd backend && poetry run python -m unittest tests.test_f28_packaging_dry_run -v
```

Opt out of cargo: `PROMETHEUS_SKIP_CARGO_CHECK=1`.
