# Wave28 — F24 default HTTPS DNS TOCTOU (CONNECT pin proxy)

**Date:** 2026-11-19  
**Leap:** not committed (READY still awaits user yes — **#1 S0 blocker**)

## Closed (tree)

| Item | Evidence | Honesty |
| --- | --- | --- |
| Default HTTPS fail-closed without pin table | `pinned_browser_continue` returns `None` (no hostname-only TOCTOU window) | Product refuses unsafe continue |
| Product HTTPS pin + TLS on | `HttpsPinTable` + loopback CONNECT `HttpsPinProxy`; Chromium keeps hostname; proxy dials checked public IP | NET-07 class closeout in-repo |
| Playwright session wiring | `new_context(proxy=…)` + route handler passes `pin_table` | Context unit asserts `http://127.0.0.1:…` |
| Forbidden / blocked pin dial | CONNECT without pin → 403; poisoned private pin → 403 | Fail closed |
| Tests | `tests.test_https_pin_proxy` **6 OK**; hardening + F24 honesty updates | |

## Commands

```text
cd backend
PYTHONPATH=. python -m unittest tests.test_https_pin_proxy tests.test_browser_network_hardening tests.test_f24_forbidden_scheme_harness -v
# → OK (live Chromium F24 tests may skip if Chromium missing)
```

## Still open (honest Partial)

1. **OS process/network sandbox** (Landlock/AppContainer/etc.) — Spec “process/network layer”; not claimed.
2. **Live Playwright NET-* matrix** — **Wave37 Done (tree)** for in-repo dial-oracle paths (`WAVE37-F24-LIVE-NET-MATRIX.md`); public hostile DNS / real internet rebind still open.
3. **Installer Chromium ship** — F13 Wave36 ship path Done (tree); clean-lab residual remains.
4. **Leap / Actions** — unchanged #1 S0 blocker.

## Checklist wording

- F24: **Partial** — default HTTPS TOCTOU **Done (tree)** (CONNECT pin proxy); Wave37 live NET-* matrix **Done (tree)**; residual = OS process/network sandbox.
- F13: **Partial** — ship path Done (tree); clean-lab residual.
