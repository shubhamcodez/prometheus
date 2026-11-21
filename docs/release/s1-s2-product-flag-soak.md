# Pack — product dual-write→off flag soak (Wave88)

**Gate:** S1/S2/S4 still **Not Go** (leap + Actions + operator product-on + attested pilot open).  
**Evidence:** [`WAVE88-S1-S2-PRODUCT-FLAG-SOAK.md`](WAVE88-S1-S2-PRODUCT-FLAG-SOAK.md) · [`wave88-s1-s2-product-flag-soak.json`](wave88-s1-s2-product-flag-soak.json)

## Scope

After Wave87 exhausted the inventoried MigrationStore dual-write→JSON(L)/md-off launch-slice chain, close **product flag soak foundations** (not operator product-default-on):

1. **Catalog** — 16 cutover pairs (S1/S2/S4) in `runtime/product_flag_soak.py`
2. **Defaults-off** — clean env + empty settings → all sqlite/off False
3. **Fail-closed** — off env alone never arms off without sqlite
4. **Both-on** — sqlite+off env arms both for every pair (opt-in)
5. **Multi-store smoke** — bookmarks + approvals + schedule_offers under json_off together; JSON skipped; SQLite holds
6. **Honesty** — report never claims `product_defaults_flipped` / `operator_product_on` / `gates_go`

## Tests

`tests.test_s1_s2_product_flag_soak` — **8 OK**

## Honest residuals (gates still Not Go)

1. Leap commit (#1) + Actions remote
2. Shipping / product-yaml defaults-on decision (Wave91 soak **runner** Done (tree) under isolated DATA_DIR — still ≠ shipping product-on)
3. S4 attested usability pilot / claim-eligibility
4. F13/F24 clean-lab / elevated / Landlock / Seatbelt

See also [`operator-product-on-soak.md`](operator-product-on-soak.md) / [`WAVE91-OPERATOR-PRODUCT-ON-SOAK.md`](WAVE91-OPERATOR-PRODUCT-ON-SOAK.md).

Do **not** declare S0–S5 Go from this evidence alone.
