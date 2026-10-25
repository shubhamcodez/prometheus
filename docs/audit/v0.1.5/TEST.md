# Test report — Prometheus 0.1.5

## Commands used

From `backend/` (Poetry env / system Python 3.14 as available):

```text
python -m unittest tests.test_plugins
python -m unittest tests.test_product_asks.ProductAskTests.test_a_corrupt_hooks_file_is_not_replaced
python -m unittest tests.test_product_asks.ProductAskTests.test_a_corrupt_issue_queue_is_not_replaced
python -m unittest tests.test_memory_bank.FactReplaceTests
python -m unittest tests.test_memory_bank.PersistRaceTests
python -m unittest tests.test_closeout.CloseoutTests.test_a_handoff_remote_helper_is_refused
python -m unittest tests.test_closeout.CloseoutTests.test_handoff_export_does_not_read_outside_the_workspace
python -m unittest tests.test_closeout.CloseoutTests.test_a_corrupt_batch_queue_is_not_replaced
python -m unittest tests.test_browser_use.ResolvedUrlTests.test_a_browser_route_pins_the_checked_address
python -m unittest tests.test_web_research.WebResearchComparisonTests.test_a_second_lookup_cannot_move_the_fetch_to_loopback
python -m unittest tests.test_launch_hardening.BrandEnvAliasTests.test_remote_page_keeps_the_token_out_of_the_html
python -m unittest tests.test_usage_daily
python -m unittest discover -s tests -p "test_*.py" -q
```

**Latest focused batch (2026-10-25):** hardening subset + `tests.test_usage_daily` OK.

## New / extended regression themes

- Corrupt / oversized durable JSON refuse-write (secrets, schedules, hooks, approvals)
- Usage day corrupt JSON quarantined to `*.json.corrupt` so the next turn still logs
- DNS pin for HTTP fetch and browser routes
- Handoff path + remote helper refusal
- Remote cookie auth without token-in-HTML
- Voice turn save generation
- Concurrent same-text `add_fact`
- Playwright Edge gates opt-in via `PROMETHEUS_BROWSER_E2E=1` (default discover skips 101 Edge tests)

## Full discover (2026-10-25, post-fix)

- Root cause of earlier “hang”: `EdgeGateTests` / `EdgeUploadTests` (~101 Playwright launches, ~3–34s each). Module was still progressing; observers with ~7–10 min walls looked hung (exit `4294967295`).
- Fix: skip those classes unless `PROMETHEUS_BROWSER_E2E=1`. Sandbox + unit browser tests stay on.
- Earlier: `python -m unittest discover -s tests -p "test_*.py"` → **1014 ran, 101 skipped, 0 fail, 0 error, ~46s**.
- One real failure found once discover completed: corrupt usage day refused the next turn. Fixed by quarantining the bad file and opening a fresh day bucket.
- Re-run after chat/plugin/strength/tree-stamp hardening: **1019 ran, 101 skipped, 0 fail, ~66s**. First pass surfaced a flaky `TreeStampTests` (Windows same-size rewrite kept `mtime_ns`); fixed in `5e08ff5` by mixing file size into the stamp.

## Gold suite (2026-10-25)

- `python -m benchmarks.runner --suite gold` → pass_rate **1.0** (5/5; mean_bias, off_by_one, json_last_key, slugify, multi_file_tax). Re-confirmed after `5e08ff5`.

## Edge E2E with shared browser (2026-10-25)

- `PROMETHEUS_BROWSER_E2E=1` + `open_shared_browser(prefer_chromium=True)`: **EdgeGateTests 96 OK in ~88s** (was ~20+ min with one Edge process per test).
- Five-sample avg ~2.2s/test after warm share (was often ~16s/test on cold Edge launch).
- Driver remains Playwright; accuracy comes from the same Chromium/Edge page + snapshot JS. A raw-CDP agent driver is optional later, not required for the gate.

## Lint (2026-10-25)

- `frontend`: `npm run lint` → **0 errors**, 2 pre-existing `react-hooks/exhaustive-deps` warnings (`App.jsx`, `workspaceReviewData.js`). Fixed `markdownUrl.test.js` `Buffer`/`no-undef` from the SVG URL gate.

## Gaps

- Default discover still skips Edge unless `PROMETHEUS_BROWSER_E2E=1`.
- Frontend unit tests are sparse; voice race covered by Node one-off + production module helpers.
- Formal chat-turn / SWE-loop latency before/after baselines remain optional (see `PERFORMANCE.md`).
