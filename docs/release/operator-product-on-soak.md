# Pack — operator product-on soak runner (Wave91)

**Gate:** S1/S2 still **Not Go** (leap + Actions remote + shipping product-defaults-on + labs open).  
**Evidence:** [`WAVE91-OPERATOR-PRODUCT-ON-SOAK.md`](WAVE91-OPERATOR-PRODUCT-ON-SOAK.md) · [`wave91-operator-product-on-soak.json`](wave91-operator-product-on-soak.json)

## Scope

After Wave90 confirmed Actions remote is leap-gated and Wave88 closed soak *foundations*, close the **operator-facing soak runner**:

1. **Isolation** — `PROMETHEUS_DATA_DIR` temp/lab only; refuse `user_data` / AppData Prometheus  
2. **Env-arm** — all 16 cutover pairs via env (sqlite + off)  
3. **No shipping defaults-on** — never writes product yaml cutover keys to true  
4. **Honesty** — `operator_product_on_decision=open`; `gates_go=false`  
5. **Actions** — verify `ci.yml` complete locally; do **not** re-touch; remote green still Not Go  

## How to run

```powershell
# Status only (safe)
powershell -NoProfile -File docs/release/operator_product_on_soak.ps1

# Isolated soak
powershell -NoProfile -File docs/release/operator_product_on_soak.ps1 -Execute
```

## Tests

`tests.test_operator_product_on_soak` — **8 OK**

## Honest residuals

1. Leap (#1) + Actions remote green/red (#2)  
2. Shipping / product-yaml defaults-on decision (runner ≠ that decision)  
3. S4 human attest; F13/F24 labs  

Do **not** declare S0–S5 Go from this evidence alone.
