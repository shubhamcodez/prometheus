# Wave38 — F13 clean-lab-without-Edge synthetic

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed)  
**Verdict:** Clean-lab-without-Edge **synthetic Done (tree)** — PATH/env isolation + decoy Edge + `REQUIRE_PIN` install-relative Chromium launch. **F13 remains Partial** (true clean-machine VM / Authenticode / windows-x64 still open). Leap still **#1**. Do **not** claim S3 Go.

## Goal

Close the maximum honest **clean-lab-without-Edge** residual left after Wave36 installer Chromium ship:

1. Scrub PATH of Edge / msedge / chrome Program Files entries.
2. Point `PLAYWRIGHT_BROWSERS_PATH` at an empty jail (no cache salvage).
3. Place a decoy `msedge` early on PATH that must never be invoked.
4. Prove `REQUIRE_PIN=1` resolves + launches only `<install>/browsers/chromium`.
5. Prove missing pin under the same isolation fail-closes (empty attempts; no Edge channel).

## What landed (tree)

| Change | Purpose |
| --- | --- |
| `playwright_bundle.browser_edge_fallback_allowed` | Explicit gate: REQUIRE_PIN refuses Edge / PW cache |
| `tests.test_f13_clean_lab_without_edge` | Wire + live isolation synthetic |
| This evidence + JSON | Honest Partial residual documentation |

## Suite

```text
cd backend
poetry run python -m unittest tests.test_f13_clean_lab_without_edge tests.test_f13_installer_chromium_ship tests.test_f13_pin_path_chromium_smoke -v
```

Expect wire tests **OK**; live smoke **OK** when Playwright Chromium is present (or skip via `PROMETHEUS_BROWSER_PIN_SMOKE=0`).

**This host:** `tests.test_f13_clean_lab_without_edge` **8 OK**; combined with Wave26/36 F13 suites **20 OK**.

## Proof shape (synthetic — not a clean VM)

| Check | Result |
| --- | --- |
| Attempt list under REQUIRE_PIN + install pin | Single `executable_path`; **no** `channel=msedge` |
| Decoy `msedge` on PATH | **Not** invoked |
| Empty `PLAYWRIGHT_BROWSERS_PATH` jail | No chrome binary salvage |
| Missing pin + REQUIRE_PIN | Empty attempts + Edge-refused error text |
| Without REQUIRE_PIN (honesty) | `msedge` channel still listed — PATH scrub ≠ Edge refuse |

## Still open (honest residual — do not flip Go)

- True clean-machine / clean-lab VM where Edge is **uninstalled** (registry + App Paths gone)
- Authenticode / SmartScreen
- `windows-x64` Chromium ship E2E
- S3 live Playwright / desktop VM / live Google
- Leap commit (#1) + Actions

## Gate honesty

| Gate | After Wave38 |
| --- | --- |
| **F13** | **Partial** — Wave26 pin-path + Wave36 ship path + **Wave38 clean-lab-without-Edge synthetic Done (tree)**; residual = true clean-machine VM / Authenticode / x64 |
| **S3** | **Not Go** |
| **Leap** | Still **#1** (do not commit in this wave) |
