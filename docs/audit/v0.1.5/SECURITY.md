# Security report — Prometheus 0.1.5

## Fixed (with runtime evidence + tests)

### SSRF / DNS rebinding

- **Web fetch:** Resolve once via `_address_for_host`, rewrite URL to that IP, set `Host` and HTTPS `sni_hostname` (`_pinned_fetch`). A second lookup cannot move the connection to loopback.
- **Browser routes:** `pinned_browser_continue` + `route.continue_(url=pinned, headers=…)`. Private/CGNAT answers abort. Context uses `ignore_https_errors=True` so IP-pinned HTTPS can complete; Host keeps the name.
- **CGNAT:** `100.64.0.0/10` blocked even when `ipaddress` reports global on older Python.

### Path / git injection

- Handoff export resolves paths and refuses anything outside the workspace (including `../` and symlinks out).
- Handoff remotes refuse leading `-` and any `::` helper (e.g. `ext::`) before `_git` runs. Allowed: `http(s)|git|ssh|file` URLs, `user@host:path`, local paths.

### Secret / token exposure

- Phone remote page no longer embeds the API token in HTML, refresh URLs, or form actions. Auth uses httponly cookie `prometheus-remote` (path `/remote`) plus one-time query on first open.
- Google sign-in start avoids putting the app token in the browser address (`2f7cb0a`).
- Plugin secrets: refuse replace when sealed JSON is unreadable/corrupt/oversized.

### Durable store integrity

Unreadable or oversized JSON is left on disk instead of being replaced by an empty/default save (keys, bookmarks, offers, schedules/loops, approvals, agent state, Google tokens, user profile, usage-day, settings, custom-agent profiles, hooks, issue queue, MCP approvals, batch outbox, …).

## Residual risks

- HTTPS pin + `ignore_https_errors` weakens cert validation for browser-driven public IPs (SSRF mitigation prioritized).
- Shell remains a non-boundary in packaged installs unless explicitly enabled.
- Full dependency CVE inventory and supply-chain pin audit not completed in this pass.
- `export_handoff` is test/local oriented; keep treating cloud handoff payloads as untrusted.

## Regression coverage (sample)

- `tests.test_web_research` DNS pin / loopback
- `tests.test_browser_use.ResolvedUrlTests.test_a_browser_route_pins_the_checked_address`
- `tests.test_closeout` handoff escape, `ext::`, corrupt batch queue
- `tests.test_launch_hardening` remote page token not in HTML
- `tests.test_plugins` / `tests.test_product_asks` corrupt secret/hooks/queue/approvals
