# Wave27 — F24 `file://` / FORBIDDEN_SCHEME harness

**Date:** 2026-11-19  
**Leap:** not committed (READY still awaits user yes — **#1 S0 blocker**)

## Closed (tree)

| Item | Tests / evidence | Status honesty |
| --- | --- | --- |
| `navigation_url` refuses `file:` | Aligns session.goto with apply_actions / NET-13 | Product fail-closed |
| Clicks / popups / tabs refuse `file:` | Same-folder file tabs no longer allowed | Spec NET-13 |
| Harness fixture origin | `open_fixture` → `https://prometheus-fixtures.test/…` fulfill from fixture dir (not `file:`) | E2E without weakening production SSRF |
| Forbidden-scheme harness | `tests.test_f24_forbidden_scheme_harness` **7 OK** (5 unit + 2 live) | Policy denial, not navigation success |
| Hardening regression | `test_browser_network_hardening` **32 OK** (+ navigation_url refuse assert) | |
| F13 pin smoke | `test_f13_pin_path_chromium_smoke` **2 OK** (goto file → refuse string) | |
| EdgeGate sample | form / back / popup under `PROMETHEUS_BROWSER_E2E=1` **3 OK** via `open_fixture` | Full EdgeGate suite not re-walled here |

## Commands

```text
cd backend
poetry run python -m unittest tests.test_f24_forbidden_scheme_harness tests.test_browser_network_hardening tests.test_f13_pin_path_chromium_smoke -v
# → 41 OK

$env:PROMETHEUS_BROWSER_E2E='1'
poetry run python -c "…"  # sample EdgeGate open_fixture paths — 3 OK
```

## Still open (honest Partial)

1. **Default HTTPS DNS TOCTOU** — **Closed in Wave28** (CONNECT pin proxy; see [`WAVE28-F24-HTTPS-TOCTOU.md`](WAVE28-F24-HTTPS-TOCTOU.md)).
2. **OS network sandbox / live NET-* matrix** against real public hosts — unit/oracle only.
3. **Installer Chromium ship** — F13 residual (unchanged).
4. **Leap / Actions** — unchanged #1 S0 blocker.

## Checklist wording

- F24: **Partial** — `file://` / FORBIDDEN_SCHEME harness **Done (tree)** (deny + `open_fixture`); Wave28 closed default HTTPS TOCTOU; residual = OS layer / live NET-* E2E.
- F13: **Partial** — unchanged installer Chromium residual; pin smoke still **2 OK**.
