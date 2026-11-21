# Wave33 — local Tauri/NSIS packaging build (ARM64)

**Date:** 2026-11-19  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed)  
**Host:** Windows ARM64 (`aarch64-pc-windows-msvc`)  
**Verdict:** Local **0.2.0** NSIS artifacts **produced** on this host. **F28/G0/G6 installer E2E remains Not Go.** Do **not** claim clean-machine install/upgrade Go. Leap still **#1**.

## Goal

Close as much of the F28 / G0 / G6 **true-installer residual** as a local packaging build can prove without:

- committing the leap
- running a clean-machine install/upgrade E2E
- flipping G6 / S5 / F28 installer Go

## What ran

| Step | Result |
| --- | --- |
| Read `DESKTOP.md`, `src-tauri` NSIS conf, Wave26 dry-run, Wave32 G6 synthetic | OK |
| First attempt: `scripts/build-windows.ps1 -Arch arm64 -Fast` under Cursor sandbox `CARGO_TARGET_DIR` | **FAIL** at makensis — `os error 3` (path not found) while writing under `...\cursor-sandbox-cache\...\cargo-target\release\bundle\nsis\` |
| Retry: same script with `CARGO_TARGET_DIR=D:\JARVIS\src-tauri\target` + Tauri NSIS on `PATH` | **OK** (exit 0) |
| Current-user NSIS + updater `.sig` | `releases/Prometheus_0.2.0_arm64-setup.exe` (+ `.sig`) |
| Per-machine admin NSIS + updater `.sig` | `releases/Prometheus_0.2.0_arm64-setup-admin.exe` (+ `.sig`) |
| Main binary PE version | `ProductVersion=0.2.0` / `FileVersion=0.2.0` on `src-tauri/target/release/Prometheus.exe` |

Machine-readable inventory: [`wave33-nsis-local-build.json`](wave33-nsis-local-build.json).  
Build attempt summary: [`wave33-tauri-build-summary.txt`](wave33-tauri-build-summary.txt).

### Artifact smoke (this workstation)

| Artifact | Bytes | SHA256 |
| --- | --- | --- |
| `releases/Prometheus_0.2.0_arm64-setup.exe` | 118324798 | `251AA405E74F7C1EAB0317FFB04BB9F37AE0115C7DA57F847001FFF7FACC9B47` |
| `releases/Prometheus_0.2.0_arm64-setup-admin.exe` | 118324194 | `A8BA539E12123959B0508766E7F84EDBBFF82A7B2F06EB02B2C8017B0D8CA0F9` |
| `releases/*.sig` (updater minisign) | 424 each | present |
| `src-tauri/target/release/Prometheus.exe` | 6746112 | PE stamps **0.2.0** |

User vs admin hashes **differ** (admin bundle replaced NSIS output as designed). Installer `.exe` files are **gitignored** (`*.exe` / `dist/`); evidence is hashes + docs only.

## Suite

```text
cd backend
set PYTHONPATH=.
python -m unittest tests.test_wave33_nsis_local_build_smoke -v
```

Prior suites still green adjacency:

- `tests.test_f28_packaging_dry_run` (Wave26 inventory)
- `tests.test_g6_synthetic_install_drills` (Wave32 synthetic **9 OK**)

## Still open (honest residual — do not flip Go)

- Clean-machine run of `Prometheus_0.2.0_arm64-setup.exe` (fresh `%APPDATA%\Prometheus`)
- Upgrade over a prior real user data dir via reinstall / Tauri updater
- Authenticode / SmartScreen attestation (updater minisign ≠ OS code signing)
- `windows-x64` installer on this ARM64 host (not built this wave; x64 Python/MSVC path unused)
- Desktop-release Actions green on leap SHA
- Packaged Chromium ship (F13 residual)
- G6 claim `g6_install_upgrade_uninstall` stays **`attested: false`**

## Gate honesty

| Gate | After Wave33 |
| --- | --- |
| **F28** handshake Python | Done (tree); **local NSIS publish Done (tree)**; **installer install/upgrade E2E still Not Go** |
| **G0** | **Partial / Not Go** — packaging residual narrowed to clean-machine / upgrade E2E (artifacts exist locally) |
| **G6** | **Not Go** — synthetic + local NSIS build ≠ signed/clean install E2E Go |
| **S5** | **Not Go** — G6 adjacency still blocks advertise/claim |
| **Leap** | still **#1** (awaiting user yes) |

## Related

- `DESKTOP.md` — `scripts/build-windows.ps1 -Arch arm64`
- Wave26 dry-run: [`f28-packaging-dry-run.md`](f28-packaging-dry-run.md)
- Wave32 synthetic G6: [`WAVE32-G6-SYNTHETIC-INSTALL.md`](WAVE32-G6-SYNTHETIC-INSTALL.md)
