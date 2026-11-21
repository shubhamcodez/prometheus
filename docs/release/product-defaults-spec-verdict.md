# Pack — product-defaults Spec verdict (Wave102)

**Gate:** S1/S2 still **Not Go** (vertical Go not auto-promoted; labs/attest open).  
**Evidence:** [`WAVE102-PRODUCT-DEFAULTS-SPEC-VERDICT.md`](WAVE102-PRODUCT-DEFAULTS-SPEC-VERDICT.md) · [`wave102-product-defaults-spec-verdict.json`](wave102-product-defaults-spec-verdict.json)

## Scope

Record the Master Spec reading for 0.2.0 launch-slice storage cutover flags:

1. **Opt-in only** — dual-write / JSON(L)/md-off defaults stay **off**  
2. **Not Spec-required** for S1/S2 Go — §20.2 Go criteria are behavioral / simulated  
3. **Canary optional** — shipping defaults-on remains an operator canary beyond this slice  
4. **No yaml flip** — Wave88/91 soak path stays authoritative  
5. **Honesty** — never claim `product_defaults_flipped` / `gates_go` / S0–S5 Go  

## Tests

`tests.test_product_defaults_spec_verdict` — **8 OK**

## Rollback

Keep or restore cutover yaml/env defaults to **off**; re-run Spec-verdict + soak suites.

Do **not** declare S0–S5 Go from this evidence alone.
