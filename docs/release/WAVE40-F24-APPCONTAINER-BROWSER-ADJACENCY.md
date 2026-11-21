# Wave40 — F24 Chromium-in-AppContainer / process-jail deepen (synthetic)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed)  
**Verdict:** Browser AppContainer **adjacency + process-jail deepen Done (tree)** — dedicated `Prometheus.BrowserOsProbe` synthetic child (TokenIsAppContainer + outbound TCP denied) + Job Object kill-on-close of that child + descendant PID expand on Job assign. **F24 remains Partial** (product Chromium-in-AppContainer / always-on elevated firewall / Landlock·Seatbelt / public hostile DNS still open). **F13 unchanged Partial** (this host is ARM64 — no honest x64 NSIS/Chromium ship evidence without leap/cross-build). Leap still **#1**. Do **not** claim S0/S3 Go.

## Goal

Close the maximum honest in-repo Partial residual among:

1. **Prefer:** F24 Chromium-in-AppContainer / process jail deepen (synthetic, no elevation) — **closed here**.
2. F13 x64 NSIS/Chromium ship adjacency — **not closable on this ARM64 host** without leap/cross-build.
3. Otherwise honest stop-line — residual out-of-repo items documented below; S0–S5 stay Not Go; leap READY only.

## What landed (tree)

| Change | Purpose |
| --- | --- |
| `agents/browser_use/os_process_sandbox.py` | `Prometheus.BrowserOsProbe` SID + CreateProcess AppContainer probe; TCP deny oracle; Job kill of AC child; `expand_pids_with_descendants` on Job assign |
| `platform_guarantees()` | `appcontainer_browser_adjacency=synthetic_probe`; `appcontainer_for_chromium` stays **False** |
| `playwright_session` docstring | Honest Wave40 bounds (product Chromium still not in AC) |
| `tests.test_f24_appcontainer_browser_adjacency` | Unit + live AC TCP deny + Job kill |
| This evidence + JSON | Honest Partial residual documentation |

## Suite

```text
cd backend
PYTHONPATH=. python -m unittest tests.test_f24_appcontainer_browser_adjacency tests.test_f24_os_process_sandbox -v
```

**This host:** **11 OK** (`test_f24_appcontainer_browser_adjacency` **3 OK** + Wave39 foundations **8 OK**).

## Proof shape (synthetic adjacency — not product Chromium-in-AC Go)

| Check | Result |
| --- | --- |
| `platform_guarantees()` | `appcontainer_for_chromium=False`; adjacency=`synthetic_probe` |
| Synthetic AC child | `TokenIsAppContainer` true |
| Outbound TCP to loopback listener | Denied (`blocked`); no `hi` accepted |
| Job Object on AC child | Dies when job handle closes |
| Descendant expand | Root PID retained; Job assign path deepens tree |

## Still open (honest residual — do not flip Go)

### In-repo / product (F24 still Partial)

- **Product Chromium-in-AppContainer** — Playwright/Chromium launch path intentionally stays outside AC (nested Chromium sandbox / GPU). Synthetic probe ≠ product confinement.
- **Always-on Windows Firewall network jail without elevation** — product default remains best-effort; require-flag fail-closed only.
- **Landlock / Seatbelt / Linux·macOS OS jail** — unsupported fallback only.
- **Public hostile DNS / real internet rebind** — not claimed.

### Out-of-repo / machine (stop-line)

- **F13 x64 NSIS/Chromium ship** — this checkout host is **ARM64**; Wave33–36 ship evidence is arm64 only. Needs x64 builder / Actions matrix cell.
- **True clean-machine VM** (Edge uninstalled) / **Authenticode** signed installer E2E.
- **Leap commit (#1)** + **Actions** green/`ci.yml` canary.
- Elevated always-on firewall policy on a managed image (group policy / installer custom action).

## Gate honesty

| Gate | After Wave40 |
| --- | --- |
| **F24** | **Partial** — Wave27–28–37–39 + **Wave40 AppContainer browser adjacency / process-jail deepen Done (tree)**; residual = product Chromium-in-AC / always-on elevated / other-OS / public DNS |
| **F13** | **Partial** — unchanged (true VM / Authenticode / x64); x64 not producible on this ARM64 host |
| **S0–S5** | **Not Go** (do not fake Go) |
| **Leap** | Still **#1** (do not commit in this wave; READY doc only) |
