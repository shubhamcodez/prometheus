# F13/F24 remainder — merge notes

**Worktree (residual closeout):** `C:\Users\007sh\.cursor\worktrees\f13-f24-residual-closeout`  
**Branch:** `harden/f13-f24-residual-closeout`  
**Prior remainder worktree:** `C:\Users\007sh\.cursor\worktrees\f13-f24-hardening-c961d32e` (`harden/f13-f24-browser-network`)  
**Do not leap-commit on main.** Merge/cherry-pick when ready; dirty main already has Wave3 TLS-on + MCP allowlist.

## What this remainder closes (beyond Wave3)

| Gap | Change |
| --- | --- |
| F13 packaged Playwright pin | `playwright_pin.json` + `playwright_bundle.py`; launch order env → `<data>/browsers/chromium` → Edge → Playwright cache |
| F13 pin fail-closed (no binary) | `PROMETHEUS_BROWSER_REQUIRE_PIN=1` skips Edge/cache; empty attempt list → error. Env path set but missing never falls through |
| F24 egress classifier | `classify_browser_egress` with `DNS_UNRESOLVED` ≠ `PRIVATE_ADDRESS`; ws/file/javascript abort |
| F24 route layer | Context `service_workers="block"`; `**/*` handler aborts websocket resource type + classifier fails |
| F24 MCP redirect SSRF | `mcp_urlopen` / `_McpNoRedirect` used by `mcp_client._post` and `remaining._post_mcp` |
| Optional HTTPS IP-pin policy | `PROMETHEUS_BROWSER_HTTPS_IP_PIN=1` + ignore → URL IP-pin (dangerous); alone without pin table → abort. Wave28 default: CONNECT pin proxy + hostname continue (TLS on) |

## Tests

```text
cd backend && PYTHONPATH=. python -m unittest tests.test_browser_network_hardening -v
```

Expect **~30+ OK** (was 23 after pin/classifier remainder; was 12 on Wave3). No installer Chromium E2E claimed.

## Residual (still Partial — honest)

- **Installer Chromium ship:** Wave36 Done (tree). **Clean-lab-without-Edge synthetic:** Wave38 Done (tree) (`tests.test_f13_clean_lab_without_edge` — PATH/env isolation + decoy Edge + REQUIRE_PIN install-relative). True clean-machine VM (Edge uninstalled) / Authenticode / x64 still open.
- **`file://` / FORBIDDEN_SCHEME harness (Wave27):** closed — `navigation_url`/clicks/tabs refuse `file:`; E2E uses `open_fixture` (HTTPS harness origin); `test_f24_forbidden_scheme_harness` **7 OK**. Production SSRF still forbids `file:`.
- **HTTPS DNS TOCTOU (default path):** **Wave28 Done (tree)** — CONNECT pin proxy dials the checked public IP while Chromium keeps the hostname (TLS on). Without a pin table, HTTPS aborts (fail closed). Dangerous ignore still URL-rewrites to IP.
- **OS process/network sandbox foundations (Wave39):** Job Object + firewall loopback-only adjacency + require-flag fail-closed + Playwright wiring Done (tree) (`WAVE39-F24-OS-PROCESS-SANDBOX.md`). Residual: always-on firewall without elevation / Chromium-in-AppContainer / Landlock·Seatbelt.
- **Live Playwright NET-* E2E** against a real public host / hostile DNS: Wave37 closed in-repo loopback dial-oracle matrix (`WAVE37-F24-LIVE-NET-MATRIX.md`); Wave42 closed **public hostile DNS deny synthetic** (`WAVE42-F24-HOSTILE-DNS-DENY.md`); real internet / Chromium system-DNS hijack still open.

## Suggested checklist status after merge

- F13: still **Partial** — pin/resolution + REQUIRE_PIN fail-closed + local pin-path + Wave36 ship path + Wave38 clean-lab-without-Edge **synthetic** Done (tree); true clean-machine VM / Authenticode / x64 open.
- F24: still **Partial** — classifier + redirect-safe MCP + route/SW blocks + file:// harness + **default HTTPS TOCTOU Done (tree)** + **live NET-* matrix Done (tree)** + **Wave39 OS process/network sandbox foundations Done (tree)** + Wave40–41 AppContainer / Chromium-in-AC hard stop + **Wave42 public hostile DNS deny synthetic Done (tree)**; residual = always-on elevated / Landlock·Seatbelt.

## Files touched (worktree)

- `backend/agents/browser_use/playwright_pin.json` (new)
- `backend/agents/browser_use/playwright_bundle.py` (new)
- `backend/agents/browser_use/playwright_session.py`
- `backend/tools/web_research.py`
- `backend/plugins/mcp_client.py`
- `backend/tools/remaining.py`
- `backend/tests/test_browser_network_hardening.py`
- `DESKTOP.md`
- `docs/audit/v0.1.5/SECURITY.md`
- `docs/release/f13-f24-remainder-MERGE_NOTES.md`
