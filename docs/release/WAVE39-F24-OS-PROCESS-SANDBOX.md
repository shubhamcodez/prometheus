# Wave39 — F24 OS process/network sandbox foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed)  
**Verdict:** OS process/network sandbox **foundations Done (tree)** — Job Object process jail + Windows Firewall loopback-only adjacency + require-flag fail-closed + Playwright launch wiring. **F24 remains Partial** (always-on firewall without elevation / Chromium-in-AppContainer / Landlock·Seatbelt / public hostile DNS still open). Leap still **#1**. Do **not** claim S0/S3 Go.

## Goal

Close the maximum honest **OS process/network sandbox foundations** residual left after Wave37 live NET-* (route + dial oracle):

1. Explicit per-platform guarantees / unsupported fallback (Spec §4.3).
2. Job Object `KILL_ON_JOB_CLOSE` jail assignable by PID (synthetic child dies on handle close).
3. Firewall loopback-only rule argv + arm/disarm cycle (honest elevation residual).
4. `PROMETHEUS_BROWSER_REQUIRE_OS_JOB=1` / `PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK=1` fail-closed.
5. Playwright `_launch` records / releases `BrowserOsSandbox` state.

## What landed (tree)

| Change | Purpose |
| --- | --- |
| `agents/browser_use/os_process_sandbox.py` | Job Object + firewall adjacency + require flags |
| `playwright_session._launch` / close wiring | Attach foundations after Chromium start; release on close |
| `tests.test_f24_os_process_sandbox` | Unit + live Job Object + firewall honesty + wire |
| This evidence + JSON | Honest Partial residual documentation |

## Suite

```text
cd backend
PYTHONPATH=. python -m unittest tests.test_f24_os_process_sandbox -v
```

**This host:** **7 OK** (4 unit + 2 live Job/firewall + 1 Playwright wire).

Related F24 suites remain green when Chromium is available:

```text
PYTHONPATH=. python -m unittest tests.test_f24_live_net_matrix tests.test_https_pin_proxy tests.test_f24_forbidden_scheme_harness -v
```

## Proof shape (foundations — not full OS confinement Go)

| Check | Result |
| --- | --- |
| `platform_guarantees()` on win32 | Job Object + firewall adjacency; AppContainer-for-Chromium **false** |
| Synthetic child in Job Object | Dies when job handle closes |
| Firewall arm | Armed **or** honest `needs_elevation` / denied detail |
| Require OS job with forced unarmed | `RuntimeError` fail-closed |
| Require OS network without exe | `RuntimeError` fail-closed |
| Playwright `_launch` | Stores `BrowserOsSandbox` state (job may be unarmed if nested) |

## Still open (honest residual — do not flip Go)

- Always-on Windows Firewall network jail **without** elevation (product default stays best-effort)
- Chromium-inside-AppContainer (nested Chromium sandbox / GPU — not claimed). **Wave40** closed **synthetic** AppContainer browser adjacency (`WAVE40-F24-APPCONTAINER-BROWSER-ADJACENCY.md`); product Chromium-in-AC still open.
- Landlock / Seatbelt / Linux·macOS OS jail
- Public hostile DNS / real internet rebind
- Leap commit (#1) + Actions

## Gate honesty

| Gate | After Wave39 |
| --- | --- |
| **F24** | **Partial** — Wave27–28–37 gateway/NET-* Done (tree) + **Wave39 OS process/network sandbox foundations Done (tree)**; residual = always-on elevated network jail / AppContainer-for-Chromium / other-OS / public DNS |
| **S3** | **Not Go** |
| **Leap** | Still **#1** (do not commit in this wave) |
