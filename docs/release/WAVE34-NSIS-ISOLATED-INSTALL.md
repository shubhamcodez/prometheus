# Wave34 — local NSIS isolated install / upgrade smoke (ARM64)

**Date:** 2026-11-19  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed)  
**Host:** Windows ARM64 (`aarch64-pc-windows-msvc`)  
**Artifacts:** Wave33 `releases/Prometheus_0.2.0_arm64-setup.exe` (current-user NSIS)  
**Verdict:** Silent **isolated-prefix** install + reinstall + sidecar `/health` + second-boot token survival **Done (tree)** on this workstation, with registry salvage so the pre-existing **0.1.6** user install was not wiped. **Authenticated `/ready` from the bundled sidecar is Not Go** (stale freeze). **F28 / G0 / G6 installer E2E remain Not Go.** Do **not** claim Authenticode, Actions, or clean-lab Go. Leap still **#1**.

## Goal

Close the strongest honest **local** NSIS install/upgrade smoke that Wave33 artifacts allow, without:

- committing the leap
- bulk-unstaging the leap index
- forcing a destructive install into the live `%LOCALAPPDATA%\Prometheus` (0.1.6)
- flipping G6 / S5 / F28 installer Go

## Silent / isolated install support

| Flag / behavior | Support |
| --- | --- |
| `/S` silent | Yes (Tauri NSIS template) |
| `/NS` skip new shortcuts | Yes |
| `/R` auto-launch after silent | Opt-in only (we did **not** pass `/R`) |
| `/D=<path>` last-arg INSTDIR override | Yes — when `$INSTDIR` ≠ placeholder, `.onInit` does **not** force `$LOCALAPPDATA\Prometheus` and does **not** call `RestorePreviousInstallLocation` |
| Safely isolated while a real current-user install exists | **Partial** — file layout can land under `/D=`, but HKCU `Uninstall\Prometheus` + `Software\Prometheus\Prometheus` are **fixed product keys**, so a silent `/D=` install **hijacks** Add/Remove metadata until salvaged |

**Protocol used here:** snapshot HKCU uninstall + manufacturer keys → `/S /NS /D=<isolated>` → smoke → silent uninstall of isolated `uninstall.exe` → `reg import` snapshot → verify live **0.1.6** PE + shortcuts + `%APPDATA%\Prometheus` intact.

Without that salvage protocol, silent `/D=` is **not** a safe isolated path on a machine that already has Prometheus installed. This wave did **not** run a destructive default-path upgrade of the live 0.1.6 install.

## What ran

| Step | Result |
| --- | --- |
| Snapshot HKCU uninstall / manufacturer + shortcut targets | OK (`0.1.6` @ `%LOCALAPPDATA%\Prometheus`) |
| First silent install `/S /NS /D=…\test-artifacts\wave34-nsis\prefix\Prometheus` | Exit **0** (~12s); tree = `Prometheus.exe` + `prometheus-backend.exe` + `uninstall.exe` |
| Isolated `Prometheus.exe` PE | **0.2.0** |
| Live `%LOCALAPPDATA%\Prometheus\Prometheus.exe` PE | Still **0.1.6** |
| Shortcuts during isolated install (`/NS`) | Still pointed at live 0.1.6 |
| Sidecar first boot (`PROMETHEUS_PACKAGED=1`, isolated `PROMETHEUS_DATA_DIR`) | `/health` **200** `packaged:true`; token minted (64 hex) |
| `/ready` unauthenticated | **401** (token middleware present) |
| `/ready` authenticated | **404** — bundled `prometheus-backend.exe` lacks `GET /ready` (FileVersion resource **0.1.3.0**; freeze matches `src-tauri/binaries/prometheus-backend-aarch64-pc-windows-msvc.exe`, **not** a current checkout freeze with handshake) |
| Second boot same data dir | `/health` **200**; token SHA256 **unchanged** (upgrade/stamp adjacency: durable loopback identity survived) |
| Second silent NSIS install same `/D=` | Exit **0**; PE still **0.2.0**; isolated data-dir token **unchanged**; live 0.1.6 PE untouched |
| Silent uninstall of isolated prefix + registry restore | Exit **0**; prefix removed; HKCU DisplayVersion restored **0.1.6**; shortcuts + AppData intact |

Machine-readable summary: [`wave34-nsis-isolated-install.json`](wave34-nsis-isolated-install.json).

## Suite

```text
cd backend
set PYTHONPATH=.
python -m unittest tests.test_wave34_nsis_isolated_install_smoke -v
```

Adjacency (prior waves, still green when run):

- `tests.test_wave33_nsis_local_build_smoke`
- `tests.test_f28_packaging_dry_run`
- `tests.test_g6_synthetic_install_drills`

## Still open (honest residual — do not flip Go)

- Rebuild / ship a **current** `prometheus-backend` freeze that includes authenticated `GET /ready` + handshake payload, then re-smoke isolated `/ready` **200**
- Clean-machine / clean-lab install without registry salvage against a live same-product install
- Default-path upgrade of a real prior user install (`%LOCALAPPDATA%\Prometheus` / `%APPDATA%\Prometheus`) via NSIS or Tauri updater
- Authenticode / SmartScreen (updater minisign ≠ OS code signing)
- Desktop-release Actions green on leap SHA
- `windows-x64` installer E2E
- G6 claim `g6_install_upgrade_uninstall` stays **`attested: false`**

## Gate honesty

| Gate | After Wave34 |
| --- | --- |
| **F28** handshake Python | Done (tree); local NSIS publish (Wave33) + **isolated silent install/reinstall smoke Done (tree)**; **bundled sidecar `/ready` still Not Go**; clean-lab / signed E2E still Not Go |
| **G0** | **Partial / Not Go** — residual narrowed: silent `/D=` works with salvage; **stale sidecar `/ready`** + clean-lab / Authenticode / Actions remain |
| **G6** | **Not Go** — local isolated NSIS smoke ≠ signed/clean install E2E Go |
| **S5** | **Not Go** — G6 adjacency still blocks advertise/claim |
| **Leap** | still **#1** (awaiting user yes) |

## Related

- Wave33 local NSIS build: [`WAVE33-NSIS-LOCAL-BUILD.md`](WAVE33-NSIS-LOCAL-BUILD.md)
- Wave32 synthetic G6: [`WAVE32-G6-SYNTHETIC-INSTALL.md`](WAVE32-G6-SYNTHETIC-INSTALL.md)
- Wave26 packaging dry-run: [`f28-packaging-dry-run.md`](f28-packaging-dry-run.md)
- NSIS template: `src-tauri/windows/installer.nsi` (currentUser → `$LOCALAPPDATA\Prometheus` unless `/D=`)
