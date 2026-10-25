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
```

**Latest focused batch (2026-10-25):** 40 tests OK in ~1.0s (hardening subset including full `tests.test_plugins`).

## New / extended regression themes

- Corrupt / oversized durable JSON refuse-write
- DNS pin for HTTP fetch and browser routes
- Handoff path + remote helper refusal
- Remote cookie auth without token-in-HTML
- Voice turn save generation
- Concurrent same-text `add_fact`

## Full discover attempts (2026-10-25)

- `python -m unittest discover -s tests -p "test_*.py" -q` via PowerShell `Tee-Object` exited `4294967295` after ~7.5 minutes with no Ran/OK summary (hung/killed; only deprecation warnings captured).
- A second discover redirected to `unittest-discover.txt` was still running past ~7 minutes with no footer and was stopped.
- Per-module sequential run also stalled (no module completion line after 10+ minutes). Suspected hang inside a long or blocking test rather than a clean FAIL.
- Focused hardening subset after dependency bumps: 4 OK (plugins corrupt approval, hooks refuse, remote token HTML, DNS pin). `from main import app` succeeded on FastAPI 0.162 / Starlette 1.10.

## Gaps

- Full discover / CI matrix still not a green gate.
- `python -m benchmarks.runner --suite gold` not re-executed here.
- Frontend unit tests are sparse; voice race covered by Node one-off + production module helpers.
