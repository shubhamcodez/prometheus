# S4 pack — packaged coding-sandbox soak (Wave79)

**Gate:** S4 still **Not Go** (attested pilot / claim-eligibility open).  
**Evidence:** [`WAVE79-S4-PACKAGED-SANDBOX-SOAK.md`](WAVE79-S4-PACKAGED-SANDBOX-SOAK.md) · [`wave79-s4-packaged-sandbox-soak.json`](wave79-s4-packaged-sandbox-soak.json)

## Scope (Master Spec §15.4 / TC-0337 adjacency)

Packaged coding-sandbox soak foundations (real runner, not injectable):

1. **Default runner only** — `PracticeSandboxSoak` refuses injectable runners
2. **Generate** — consented PatternSource → validated practice item
3. **Install validate** — reference must execute under `run_sandboxed_code`; else `sandbox_install_failed`
4. **Grade** — correct candidate passes; wrong fails; never mastery_eligible
5. **Redaction** — public `as_dict` strips gold tokens / expected oracles
6. **Mine→soak** — fixture grant path keeps `live_product_mining=false`
7. **Honesty** — claim catalog + pilot protocol stay unattested

## Tests

`tests.test_s4_packaged_sandbox_soak` — **8 OK**

## Honest residuals (S4 still Not Go)

1. Attested usability pilot / claim-eligibility still open
2. Live historical-repo mining product E2E not claimed
3. NSIS / clean-lab installer packaged soak not claimed
4. Catalog attestation rows remain unattested
5. Leap commit (#1) + Actions still open

Do **not** declare S4 Go from this evidence alone.
