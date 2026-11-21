# Wave41 — F24 product Chromium-in-AppContainer hard stop

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed)  
**Verdict:** Product Chromium-in-AppContainer **hard stop Done (tree)** — real `chrome.exe` CreateProcess inside `Prometheus.BrowserOsProbe` + Job Object succeeds (`TokenIsAppContainer` true), but Chromium fatals on crashpad `CreateNamedPipe` (ACCESS_DENIED); CDP never listens. Product Playwright launch therefore stays outside AppContainer. **F24 remains Partial** (always-on elevated firewall / Landlock·Seatbelt / public hostile DNS still open). **F13 unchanged Partial** (true clean-machine VM / Authenticode / x64 — host is ARM64). Leap still **#1**. Do **not** claim S0/S3 Go.

## Goal

Close the maximum honest in-repo residual among:

1. **Prefer:** Product Chromium-in-AppContainer wiring — launch real Chromium inside AC + Job without elevation, **or** document hard stop with evidence — **closed here as hard stop**.
2. Public hostile DNS deny synthetic — **not** closed this wave (still residual).
3. Honest stop-line refresh — not needed; (1) closed with evidence.

## What landed (tree)

| Change | Purpose |
| --- | --- |
| `agents/browser_use/os_process_sandbox.py` | `prove_product_chromium_appcontainer_hard_stop` + chromium path resolve; `platform_guarantees()["appcontainer_chromium_product"]=hard_stop_crashpad_named_pipe` |
| `playwright_session` docstring | Honest Wave41 bound (product launch stays outside AC) |
| `tests.test_f24_chromium_appcontainer_hard_stop` | Unit + live hard-stop proof |
| This evidence + JSON | Residual refresh (product Chromium-in-AC residual closed as hard stop) |

## Suite

```text
cd backend
PYTHONPATH=. python -m unittest tests.test_f24_chromium_appcontainer_hard_stop tests.test_f24_appcontainer_browser_adjacency tests.test_f24_os_process_sandbox -v
```

**This host:** **13 OK** (`test_f24_chromium_appcontainer_hard_stop` **2 OK** + Wave40 adjacency **3 OK** + Wave39 foundations **8 OK**).

## Proof shape (hard stop — not Chromium-in-AC Go)

| Check | Result |
| --- | --- |
| `platform_guarantees()` | `appcontainer_for_chromium=False`; `appcontainer_chromium_product=hard_stop_crashpad_named_pipe` |
| CreateProcess of real Chromium in AC | Succeeds |
| `TokenIsAppContainer` | True |
| Job Object assign (+ descendants) | Armed |
| CDP `remote-debugging-port` | Never accepts |
| stderr | crashpad `CreateNamedPipe: Access is denied. (0x5)` |
| Caps retry (internetClient / privateNetworkClientServer) | Still crashpad FATAL; no elevation path claimed |
| Product `_launch` | Still outside AppContainer |

## Still open (honest residual — do not flip Go)

### In-repo / product (F24 still Partial)

- **Always-on Windows Firewall network jail without elevation** — product default remains best-effort; require-flag fail-closed only.
- **Landlock / Seatbelt / Linux·macOS OS jail** — unsupported fallback only.
- **Public hostile DNS / real internet rebind** — Wave28 CONNECT mock + Wave37 loopback dial oracle only; public hostile DNS synthetic still open.

### Out-of-repo / machine (stop-line)

- **F13** true clean-machine VM / Authenticode / **x64** (this host is ARM64).
- **Leap commit (#1)** + **Actions** green/`ci.yml` canary.
- Elevated always-on firewall policy on a managed image.

## Gate honesty

| Gate | After Wave41 |
| --- | --- |
| **F24** | **Partial** — Wave27–28–37–39–40 + **Wave41 product Chromium-in-AC hard stop Done (tree)**; residual = always-on elevated / other-OS / public DNS |
| **F13** | **Partial** — unchanged (true VM / Authenticode / x64); x64 not producible on this ARM64 host |
| **S0–S5** | **Not Go** (do not fake Go) |
| **Leap** | Still **#1** (do not commit in this wave; READY doc only) |
