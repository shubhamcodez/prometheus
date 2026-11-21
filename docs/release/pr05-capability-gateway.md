# PR-05 — Capability gateway (0.2.0 product-on)

## Secure default

| Context | Default | Override |
| --- | --- | --- |
| Packaged / release | **ON** (`capability_gateway: true` in `_DEFAULTS`, seeded into `%APPDATA%\Prometheus`) | Settings toggle or `PROMETHEUS_CAPABILITY_GATEWAY=0` |
| Dev checkout | **ON** (same settings default) | Settings `capability_gateway: false` or env `=0` |
| Env set | Wins | `1`/`true`/`on` or `0`/`false`/`off` |

The gateway is an **authorization chokepoint**, not a privilege grant. Turning it **off** restores the legacy `deny_if_blocked_legacy` / `mcp_call_block_legacy` payload path for emergency parity. It does **not** widen Ask / Plan / Architect or unattended ceilings — those still run through `evaluate_kind`.

## API

- `GET /settings/runtime` → `capability_gateway` (effective flag)
- `POST /settings/capability-gateway` `{ "enabled": bool }` → settings pref (env still wins when set)

## Tests

```text
cd backend && python -m unittest tests.test_pr05_capability_gateway
```

Negative coverage includes Ask blocks, unattended host_exec/shell/writes/mcp, and product-on vs legacy deny parity (`NoSilentUnattendedWidenTests`).

## Residual (not closed by this slice)

- Not every mutating adapter may be enrolled yet under a single registry audit (G1 full surface matrix).
- Dirty-main may already carry a newer `config_schema.py` / F25 path — merge must register `capability_gateway` there.
- UI Settings row for the toggle is API-ready; composer Settings chrome may still need a control.
