# Wave35 — stale sidecar freeze fix (ARM64 NSIS `/ready`)

**Date:** 2026-11-19  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed)  
**Host:** Windows ARM64 (`aarch64-pc-windows-msvc`)  
**Verdict:** Rebuilt and re-bundled a **current** `prometheus-backend` freeze (PE **0.2.0.0**) into local ARM64 NSIS; isolated silent install proves authenticated **`GET /ready` → 200** with handshake `build_version=0.2.0`. **F28/G0 installer residual narrowed** (bundled `/ready` closed locally). **G6 / S5 / clean-lab / Authenticode / Actions remain Not Go.** Leap still **#1**.

## Root cause

Wave33 ran `scripts/build-windows.ps1 -Arch arm64 -Fast`, which **skipped PyInstaller** and copied the existing `backend/dist/prometheus-backend.exe` (last frozen **2026-11-11**, PE resource **FileVersion 0.1.3.0**, no `GET /ready`) into `src-tauri/binaries/prometheus-backend-aarch64-pc-windows-msvc.exe`. Tauri/NSIS then shipped that stale sidecar beside a **0.2.0** shell. Wave34 isolated smoke: `/health` **200**, auth `/ready` **404**.

Contributing factors:

1. `backend/prometheus-backend.version.txt` still stamped **0.1.3.0** (never bumped with the 0.2.0 product).
2. `-Fast` did not refuse a drifted `sidecar.stamp` / mismatched PE version.
3. Handshake default `DEFAULT_BUILD_VERSION` in `auth/sidecar_handshake.py` was still **0.1.6**.

## Fix (tree)

| Change | Purpose |
| --- | --- |
| `backend/prometheus-backend.version.txt` → **0.2.0.0** | Honest PE FileVersion/ProductVersion |
| `auth/sidecar_handshake.py` `DEFAULT_BUILD_VERSION` → **0.2.0** | Packaged `/ready` build_version without env override |
| `scripts/build-windows.ps1` | `-Fast` refuses when `sidecar.stamp` ≠ current inputs; always assert sidecar PE matches `tauri.conf.json` version |
| `DESKTOP.md` | Document the `-Fast` stamp + PE guard |
| Rebuild | `build-windows.ps1 -Arch arm64 -Rebuild` with `CARGO_TARGET_DIR=D:\JARVIS\src-tauri\target` |

## What ran

| Step | Result |
| --- | --- |
| PyInstaller sidecar rebuild | OK — PE **FileVersion=0.2.0.0** / **ProductVersion=0.2.0.0** |
| Copy → `src-tauri/binaries/prometheus-backend-aarch64-pc-windows-msvc.exe` | OK (SHA256 matches `backend/dist`) |
| NSIS user + admin + updater `.sig` | OK → `releases/Prometheus_0.2.0_arm64-setup.exe` (+ admin) |
| Direct packaged sidecar `/ready` (token) | **200** `ok:true` `build_version:0.2.0` |
| Isolated `/S /NS /D=` install (registry salvage around live **0.1.6**) | Exit **0**; shell PE **0.2.0**; bundled backend PE **0.2.0.0** |
| Bundled `/health` | **200** `packaged:true` |
| Bundled `/ready` unauth / auth | **401** / **200** |
| Second boot token survival | Same SHA256; `/ready` **200** |
| Second silent reinstall | Exit **0**; token survived; live 0.1.6 PE untouched |
| Silent uninstall + `reg import` salvage | Live DisplayVersion **0.1.6** restored |

Machine-readable: [`wave35-sidecar-freeze.json`](wave35-sidecar-freeze.json).  
Workbench logs: `test-artifacts/wave35-nsis/evidence/` (gitignored binaries; summary JSON is evidence).

## Suite

```text
cd backend
set PYTHONPATH=.
python -m unittest tests.test_wave35_sidecar_freeze_smoke -v
```

Adjacency:

- `tests.test_wave34_nsis_isolated_install_smoke` (historical 404 gap retained)
- `tests.test_wave33_nsis_local_build_smoke`
- `tests.test_sidecar_handshake` / `test_sidecar_handshake_e2e`

## Still open (honest residual — do not flip Go)

- Clean-machine / clean-lab install without registry salvage against a live same-product install
- Default-path upgrade of a real prior user install via NSIS or Tauri updater
- Authenticode / SmartScreen (updater minisign ≠ OS code signing)
- Desktop-release Actions green on leap SHA
- `windows-x64` installer E2E
- G6 claim `g6_install_upgrade_uninstall` stays **`attested: false`**

## Gate honesty

| Gate | After Wave35 |
| --- | --- |
| **F28** handshake | Done (tree); local NSIS + **bundled `/ready` 200 Done (tree)** on this host; **clean-lab / signed E2E still Not Go** |
| **G0** | **Partial / Not Go** — stale freeze closed locally; clean-lab / Authenticode / Actions remain |
| **G6** | **Not Go** — isolated `/ready` smoke ≠ signed/clean install E2E Go |
| **S5** | **Not Go** — G6 adjacency still blocks advertise/claim |
| **Leap** | still **#1** (awaiting user yes) |

## Related

- Wave34 gap: [`WAVE34-NSIS-ISOLATED-INSTALL.md`](WAVE34-NSIS-ISOLATED-INSTALL.md)
- Wave33 build: [`WAVE33-NSIS-LOCAL-BUILD.md`](WAVE33-NSIS-LOCAL-BUILD.md)
- Freeze path: `scripts/build-windows.ps1`, `backend/prometheus-backend.spec`, `src-tauri/tauri.conf.json` `externalBin`
