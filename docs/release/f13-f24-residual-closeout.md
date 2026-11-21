# F13/F24 residual closeout (in-repo, no installer binary)

**Worktree:** `C:\Users\007sh\.cursor\worktrees\f13-f24-residual-closeout`  
**Branch:** `harden/f13-f24-residual-closeout`  
**Not committed on main.**

## Evidence

```text
cd backend && PYTHONPATH=. python -m unittest tests.test_browser_network_hardening -v
Ran 32 tests in ~0.6s — OK
```

(2026-11-19, this worktree.)

## Closed in-repo (still Partial overall)

| Item | Result |
| --- | --- |
| Stronger negative tests | empty/missing pin dir; env override miss; REQUIRE_PIN; HTTPS_IP_PIN abort; DNS→private; mixed A records |
| Pin path fail-closed without binary | `PROMETHEUS_BROWSER_REQUIRE_PIN=1`; set-but-missing `PROMETHEUS_BROWSER_EXECUTABLE` never falls through |
| Optional HTTPS IP-pin policy | `PROMETHEUS_BROWSER_HTTPS_IP_PIN` + ignore → pin; pin alone → abort HTTPS |
| Docs | `DESKTOP.md`, `docs/audit/v0.1.5/SECURITY.md`, merge notes |

## Wave26 addendum (local pin-path Chromium)

| Item | Result |
| --- | --- |
| Poetry dev `playwright` + `playwright install chromium` | Driver + Chromium present on this machine |
| `tests.test_f13_pin_path_chromium_smoke` | **2 OK** — stage full Chromium tree under temp `<data>/browsers/chromium`, `REQUIRE_PIN=1` launch + `set_content`; `file://` still aborts (F24) |
| Hardening suite | still **32 OK** |

See [`f13-pin-path-chromium-smoke.md`](f13-pin-path-chromium-smoke.md).

## Wave27 addendum (`file://` / FORBIDDEN_SCHEME harness)

| Item | Result |
| --- | --- |
| `navigation_url` / clicks / popups / tabs refuse `file:` | Product fail-closed (NET-13); same-folder file tabs refused |
| `PlaywrightSession.open_fixture` | HTTPS harness origin `prometheus-fixtures.test` fulfills fixture dir — not `file:` |
| `tests.test_f24_forbidden_scheme_harness` | **7 OK** (deny unit + live refuse + open_fixture smoke) |
| EdgeGate | Migrated off `as_uri()` → `open_fixture` / `browser_fixture_url` |

See [`WAVE27-F24-FORBIDDEN-SCHEME.md`](WAVE27-F24-FORBIDDEN-SCHEME.md).

## Wave28 addendum (default HTTPS DNS TOCTOU)

| Item | Result |
| --- | --- |
| CONNECT pin proxy | `HttpsPinTable` + `HttpsPinProxy` dials only registered public IPs |
| Product session | Playwright context `proxy` → loopback proxy; HTTPS keeps hostname (TLS on) |
| Fail-closed without table | `pinned_browser_continue` aborts HTTPS when no pin table (no TOCTOU honesty gap) |
| Tests | `tests.test_https_pin_proxy` **6 OK** + hardening/F24 honesty updates |

See [`WAVE28-F24-HTTPS-TOCTOU.md`](WAVE28-F24-HTTPS-TOCTOU.md).

## Wave37 addendum (live NET-* matrix)

| Item | Result |
| --- | --- |
| Loopback dial oracle | Independent TCP listener; zero accepts on iframe/fetch/img/ws/redirect |
| Live metadata / LAN | `requestfailed` + fetch not ok |
| NET-04/05 unit | IPv6-mapped + alternate numeric forms refuse |
| Tests | `tests.test_f24_live_net_matrix` **6 OK** |

See [`WAVE37-F24-LIVE-NET-MATRIX.md`](WAVE37-F24-LIVE-NET-MATRIX.md).

## Wave39 addendum (OS process/network sandbox foundations)

| Item | Result |
| --- | --- |
| Job Object process jail | `os_process_sandbox.py`; synthetic child dies on handle close |
| Firewall loopback-only adjacency | netsh rule argv + arm/disarm; elevation residual honest |
| Require-flag fail-closed | `PROMETHEUS_BROWSER_REQUIRE_OS_JOB` / `_OS_NETWORK` |
| Playwright wiring | `_launch` records `BrowserOsSandbox`; close releases |
| Tests | `tests.test_f24_os_process_sandbox` **7 OK** |

See [`WAVE39-F24-OS-PROCESS-SANDBOX.md`](WAVE39-F24-OS-PROCESS-SANDBOX.md).

## Still open (honest Partial)

1. **Clean-lab Chromium** — Wave36 ships `<install>/browsers/chromium`; Wave38 closed clean-lab-without-Edge **synthetic** (`WAVE38-F13-CLEAN-LAB-WITHOUT-EDGE.md`); true clean-machine VM / Authenticode / **native x64 builder** remains open. **Wave46:** ARM64-host x64 cross-build **hard-stopped** (PyInstaller `MemoryError` + cargo x64 rustc abort; tooling present; no x64 NSIS) — [`WAVE46-F13-X64-HARD-STOP.md`](WAVE46-F13-X64-HARD-STOP.md).
2. **OS process/network sandbox residual** — Wave39–42 closed foundations + AppContainer + Chromium-in-AC hard stop + public hostile DNS deny synthetic. Still open: **always-on elevated firewall**, **Landlock/Seatbelt** (do not invent Done).
3. **Leap / Actions** — unchanged (#1 leap).

## Wave43 stop-line

In-repo non-elevated F13/F24 launch-slice Partials are **exhausted on this machine**. See [`WAVE43-F13-F24-STOP-LINE.md`](WAVE43-F13-F24-STOP-LINE.md).

## Checklist wording (suggested)

- F13: **Partial** — pin + REQUIRE_PIN fail-closed + local pin-path + Wave36 ship path + Wave38 clean-lab-without-Edge **synthetic Done (tree)**; Wave46 x64 hard-stop evidence on ARM64; true VM / Authenticode / native x64 builder still open.
- F24: **Partial** — classifier/MCP/route + file:// harness + **default HTTPS TOCTOU Done (tree)** + **live NET-* matrix Done (tree)** + **Wave39 OS process/network sandbox foundations Done (tree)** + Wave40–41 AppContainer adjacency / Chromium-in-AC hard stop + **Wave42 public hostile DNS deny synthetic Done (tree)**; residual = always-on elevated network jail / Landlock·Seatbelt.
