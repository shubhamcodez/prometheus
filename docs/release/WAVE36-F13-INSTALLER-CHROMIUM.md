# Wave36 — F13 installer Chromium ship path (ARM64)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed)  
**Host:** Windows ARM64  
**Verdict:** Installer Chromium **ship path Done (tree)** — stage script + Tauri NSIS resource map + install-relative pin resolution + REQUIRE_PIN smoke without Playwright-cache fallback. **F13 remains Partial** (clean-lab / clean-machine-without-Edge / Authenticode still open). Leap still **#1**. Do **not** claim S3 Go.

## Goal

Close the honest **installer Chromium ship** residual left after Wave26 local pin-path smoke:

1. Stage Playwright Chromium into `src-tauri/resources/browsers/chromium` (gitignored).
2. Map that tree into NSIS as `<install>/browsers/chromium` via `tauri.windows.conf.json` `bundle.resources`.
3. Resolve pin from `<data>/browsers/chromium` **or** `<install>/browsers/chromium` (`PROMETHEUS_INSTALL_DIR` / `sys.executable` parent).
4. Prove `REQUIRE_PIN=1` launches from the install-relative tree without Edge / Playwright cache.

## What landed (tree)

| Change | Purpose |
| --- | --- |
| `scripts/stage-packaged-chromium.ps1` | Junction/copy Playwright `chrome-win64` → `src-tauri/resources/browsers/chromium` |
| `scripts/build-windows.ps1` | Stages Chromium before Tauri/NSIS (opt out: `PROMETHEUS_SKIP_CHROMIUM_BUNDLE=1`) |
| `src-tauri/tauri.windows.conf.json` | `resources/browsers/chromium` → `browsers/chromium` |
| `agents/browser_use/playwright_bundle.py` | Install-relative search roots + `chrome-win64` nested layout |
| `playwright_pin.json` / `DESKTOP.md` / `.gitignore` | Document ship path; do not commit Chromium blobs |
| `tests.test_f13_installer_chromium_ship` | Wire + install-relative REQUIRE_PIN live smoke |

## Suite

```text
cd backend
poetry run python -m unittest tests.test_f13_installer_chromium_ship tests.test_f13_pin_path_chromium_smoke tests.test_browser_network_hardening -v
```

Expect wire tests **OK**; live smokes **OK** when Chromium is present (or skip).

## Rebuild / artifact proof (this host)

`-Fast` refused (sidecar stamp drifted after `playwright_bundle.py` changes). Full:

```text
$env:CARGO_TARGET_DIR = "D:\JARVIS\src-tauri\target"
powershell -ExecutionPolicy Bypass -File scripts/build-windows.ps1 -Arch arm64
```

| Check | Result |
| --- | --- |
| NSIS user / admin | `releases/Prometheus_0.2.0_arm64-setup.exe` **~301.1 MB** (+admin **~300.9 MB**) — was ~150 MB pre-Chromium |
| Isolated `/S /NS /D=` | Exit **0**; `<prefix>\browsers\chromium\chrome.exe` present |
| REQUIRE_PIN launch | **OK** — resolve install-relative chrome → `set_content` body `wave36` (no Edge / no PW cache) |
| Registry salvage | Restored live **0.1.6** HKCU keys after uninstall |

Workbench proof: `test-artifacts/wave36-nsis/evidence/isolated-chrome-proof.json` (gitignored binaries).  
Machine-readable: [`wave36-f13-installer-chromium.json`](wave36-f13-installer-chromium.json).

## Still open (honest residual — do not flip Go)

- True clean-machine VM with Edge uninstalled (Wave38 closed **synthetic** PATH/env isolation — `WAVE38-F13-CLEAN-LAB-WITHOUT-EDGE.md`)
- Authenticode / SmartScreen
- `windows-x64` Chromium ship E2E
- S3 live Playwright / desktop VM / live Google
- Leap commit (#1) + Actions

## Gate honesty

| Gate | After Wave36 |
| --- | --- |
| **F13** | **Partial** — ship path + local isolated NSIS Chromium **Done (tree)**; Wave38 synthetic clean-lab-without-Edge Done (tree); true VM / Authenticode residual |
| **S3** | **Not Go** |
| **Leap** | Still **#1** (do not commit in this wave) |
