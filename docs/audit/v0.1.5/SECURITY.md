# Security report — Prometheus 0.1.5

## Fixed (with runtime evidence + tests)

### SSRF / DNS rebinding

- **Web fetch:** Resolve once via `_address_for_host`, rewrite URL to that IP, set `Host` and HTTPS `sni_hostname` (`_pinned_fetch`). A second lookup cannot move the connection to loopback.
- **Browser routes:** `classify_browser_egress` + `pinned_browser_continue` + context `route("**/*")`. Private/CGNAT/link-local/metadata, unresolved DNS (`DNS_UNRESOLVED` ≠ `PRIVATE_ADDRESS`), mixed public+private DNS answers, `javascript:`/`file:`/`ws:`/`wss:`, and websocket resource types abort. `navigation_url`, clicks, popups, and tabs also refuse `file:` up front (F24 / NET-13). E2E local HTML uses harness-only `open_fixture` (`https://prometheus-fixtures.test/…` fulfill); production never arms those routes. Service workers are blocked on the context. TLS verification is **on** by default (`ignore_https_errors` false). Product sessions register the checked public IP and dial via a loopback CONNECT pin proxy while HTTPS keeps the hostname (default-path DNS TOCTOU **closed in-repo**). Without a pin table, HTTPS aborts (fail closed). `PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS=1` rewrites HTTPS to the checked IP and disables cert checks (dangerous). Packaged pin: `PROMETHEUS_BROWSER_REQUIRE_PIN=1` refuses Edge/Playwright-cache fallbacks when no pin/env binary exists; a set-but-missing `PROMETHEUS_BROWSER_EXECUTABLE` never falls through.
- **MCP HTTP:** URL allowlist (public + loopback; refuse LAN/metadata/userinfo) on store create and call paths; `mcp_urlopen` refuses redirects so a public MCP host cannot bounce to metadata.
- **CGNAT:** `100.64.0.0/10` blocked even when `ipaddress` reports global on older Python.

### Path / git injection

- Handoff export resolves paths and refuses anything outside the workspace (including `../` and symlinks out).
- Handoff remotes refuse leading `-` and any `::` helper (e.g. `ext::`) before `_git` runs. Allowed: `http(s)|git|ssh|file` URLs, `user@host:path`, local paths.

### Secret / token exposure

- Phone remote page no longer embeds the API token in HTML, refresh URLs, or form actions. Auth uses httponly cookie `prometheus-remote` (path `/remote`) plus one-time query on first open.
- Google sign-in start avoids putting the app token in the browser address (`2f7cb0a`).
- Plugin secrets: refuse replace when sealed JSON is unreadable/corrupt/oversized.

### Durable store integrity

Unreadable or oversized JSON is left on disk instead of being replaced by an empty/default save (keys, bookmarks, offers, schedules/loops, approvals, agent state, Google tokens, user profile, usage-day, settings, custom-agent profiles, hooks, issue queue, MCP approvals, batch outbox, chat logs, plugin.json, memory strength, …).

### Content / XSS / Office

- Chat markdown allows only raster `data:image/(png|jpeg|gif|webp)` URLs; SVG data URLs are dropped (`markdownUrlTransform`, `96f41af`).
- Office checker refuses workbook formulas that can shell out or fetch the network (`WEBSERVICE`, `CMD`, `DDE`, `FILTERXML`, …) before recalc (`eb5fcae`).

## Dependency scan (`poetry run pip-audit`)

- **Before bump (2026-10-25):** 135 known vulns in 16 packages, including direct hits on `pillow` 12.1.1, `python-multipart` 0.0.22, `starlette` 0.52.1, `urllib3` 2.6.3, `requests` 2.32.5.
- **After first floors:** 34 known vulns in 11 packages (cleared pillow / multipart / starlette / urllib3 / requests).
- **After LangChain/anyio/certifi floors (2026-10-25):** **9** known vulns in **2** packages — only tooling `pip` 26.0.1 and `setuptools` 84.0.0. Runtime app deps cleared of the prior advisory set.
- Artifacts: `docs/audit/v0.1.5/pip-audit.txt` (before), `pip-audit-after.txt` (latest). Floors in `backend/pyproject.toml`.

## Residual risks

- Default TLS-on HTTPS registers a checked public IP and dials it through a loopback CONNECT pin proxy (hostname kept for cert validation). Without a pin table, HTTPS aborts. OS network sandbox / live NET-* rebind E2E remain open. Dangerous ignore still URL-rewrites to IP.
- Packaged installers should place Chromium at `<data>/browsers/chromium` (see `playwright_pin.json`); until installers do, Edge / prior `playwright install chromium` remains required unless `PROMETHEUS_BROWSER_REQUIRE_PIN=1` (fail closed, still no binary). Clean packaged smoke that proves a real Chromium at the pin path on a machine with neither Edge nor a prior Playwright cache is still open.
- Shell remains a non-boundary in packaged installs unless explicitly enabled. Timed-out shell commands now use the same Windows Job Object path as the coding sandbox (`spawn_limited`), so the process tree is reaped on timeout when the job can be assigned.
- Tooling-only `pip` / `setuptools` advisories remain on the Poetry host environment.
- `export_handoff` is test/local oriented; keep treating cloud handoff payloads as untrusted.

## Regression coverage (sample)

- `tests.test_web_research` DNS pin / loopback
- `tests.test_browser_use.ResolvedUrlTests.test_a_browser_route_pins_the_checked_address`
- `tests.test_closeout` handoff escape, `ext::`, corrupt batch queue
- `tests.test_launch_hardening` remote page token not in HTML
- `tests.test_plugins` / `tests.test_product_asks` corrupt secret/hooks/queue/approvals
- `tests.test_office_files.OfficeCheckTests.test_a_dangerous_formula_is_refused`
- `frontend/src/markdownUrl.test.js` SVG data URL refusal
