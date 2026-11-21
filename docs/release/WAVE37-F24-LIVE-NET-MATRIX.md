# Wave37 — F24 live NET-* matrix (in-repo dial oracle)

**Date:** 2026-11-20  
**Leap:** not committed (READY still awaits user yes — **#1 S0 blocker**)

## Closed (tree)

| Item | Evidence | Honesty |
| --- | --- | --- |
| Live Playwright NET-01/03 | Metadata + LAN literals abort; `requestfailed` oracle | Route layer, not OS sandbox |
| Live NET-06 redirect hop | Fixture-origin 302 → loopback; **zero TCP accepts** on dial oracle | |
| Live NET-08/09/10 | iframe / fetch / img / WebSocket to loopback; **zero accepts** | |
| Live NET-11 | Service worker registration fails on fixture origin | Context `service_workers=block` |
| Unit NET-04/05 | IPv6-mapped + alternate numeric forms refuse | Always-on (no Chromium) |
| Suite | `tests.test_f24_live_net_matrix` **6 OK** (2 unit + 4 live) | Related F24 suites still green |

## Commands

```text
cd backend
poetry run python -m unittest tests.test_f24_live_net_matrix tests.test_https_pin_proxy tests.test_f24_forbidden_scheme_harness tests.test_browser_network_hardening -v
# → Ran 53 tests — OK (live Chromium may skip if PROMETHEUS_BROWSER_PIN_SMOKE=0)
```

## Still open (honest Partial)

1. **OS process/network sandbox residual** — Wave39 closed **foundations** (Job Object + firewall adjacency; `WAVE39-F24-OS-PROCESS-SANDBOX.md`). Still open: always-on firewall without elevation / Chromium-in-AppContainer / Landlock·Seatbelt.
2. **Hostile public DNS / real internet rebind** — in-repo loopback dial oracle only; Wave28 CONNECT mock remains the rebind unit proof.
3. **F13 clean-lab-without-Edge / Authenticode** — Wave38 closed synthetic PATH/env isolation; true VM / Authenticode still open.
4. **Leap / Actions** — unchanged #1 S0 blocker.

## Checklist wording

- F24: **Partial** — classifier/MCP/route + file:// harness + HTTPS TOCTOU + **live NET-* matrix Done (tree)** + **Wave39 OS foundations Done (tree)**; residual = always-on elevated / AppContainer-Chromium / other-OS / public DNS.
- F13: **Partial** — Wave38 synthetic Done (tree); true VM / Authenticode residual.
