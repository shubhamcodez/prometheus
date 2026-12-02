# Pack — S5 claim-eligibility + advertise prep (Wave102)

**Gate:** S5 still **Not Go** (advertise closed; claims unattested; x64/clean-lab open).  
**Evidence:** [`WAVE102-PRODUCT-DEFAULTS-SPEC-VERDICT.md`](WAVE102-PRODUCT-DEFAULTS-SPEC-VERDICT.md) · [`wave102-product-defaults-spec-verdict.json`](wave102-product-defaults-spec-verdict.json)

## Scope

Close remaining **in-repo** S5 advertise/claim-eligibility **prep** that does not need an x64 lab:

1. **Catalog** — S5-foundations + Wave29–35 import/evidence checklist  
2. **Advertise fail-closed** — no platform advertised; arm64/x64 deny  
3. **Claims deny** — sample public claims ineligible; evidence catalog unattested  
4. **A11y honesty** — `s5_a11y_go=false` even with fixture keyboard_only ready  
5. **Not-Go report** — writer forces `s5_go_claimed` / `g6_go_claimed` false  
6. **Out-of-band list** — x64 / clean-lab / EV-OV / signed G6 / SRAT / Armed  

## Tests

`tests.test_s5_claim_advertise_prep` — **8 OK**

## Honest residuals

1. Advertise OS cells (`tested` + `advertised_supported`)  
2. Claim evidence attestation flips  
3. x64 lab / clean-lab / signed G6 / SRAT / Armed / packaged a11y  

**Wave105:** local arm64 `0.2.0` installer SHA256 + updater `.sig` attestation recorded (`wave105-arm64-installer-attestation.json`) — still **not** Authenticode/SmartScreen and **not** S5 Go.

Do **not** declare S5 Go from this prep alone.
