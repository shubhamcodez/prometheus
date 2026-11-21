# Wave102 — Product-defaults Spec verdict + S5 claim/advertise prep

**Date:** 2026-11-21  
**Tree:** `D:\JARVIS` · branch `main` · HEAD at wave start `488bf78` (Wave101)  
**Kind:** Spec verdict on shipping dual-write/json-off defaults + in-repo S5 prep  
**Companion JSON:** [`wave102-product-defaults-spec-verdict.json`](wave102-product-defaults-spec-verdict.json) · aggregator [`wave102-s0-local-readiness.json`](wave102-s0-local-readiness.json)  
**Packs:** [`product-defaults-spec-verdict.md`](product-defaults-spec-verdict.md) · [`s5-claim-advertise-prep.md`](s5-claim-advertise-prep.md)

## Spec verdict (normative)

| Question | Answer |
| --- | --- |
| Does Master Spec §20.2 S1/S2 Go require shipping dual-write / JSON-off flags **default on**? | **No** |
| What does Spec require for staged storage cutover? | Land behind **feature flags** (§20, §18.3); deployment flag + **canary decision** (§21 item 13) |
| 0.2.0 launch-slice path | **Opt-in** (defaults **off**) + Wave88 soak foundations + Wave91 operator soak runner |
| Shipping product-defaults-on | **Optional operator canary** — not Spec-required for S1/S2 Go |

Citations:

- Master Spec **§20**: “land safe vertical slices behind feature flags”
- Master Spec **§18.3**: feature flags for `new_task_store` / migrations; rollback-safe
- Master Spec **§21(13)**: “deployment feature flag and canary decision”
- Master Spec **§20.2 S1 Go**: crash/reconnect/conflict/denial correct
- Master Spec **§20.2 S2 Go**: zero duplicate external sends in **supported simulated fixtures**

Wave88/91 already treated shipping yaml defaults-on as an operator decision and kept defaults **off**. Wave102 closes that Spec reading explicitly and does **not** flip product yaml cutover keys.

## What this wave did

| Piece | Status |
| --- | --- |
| Spec verdict module `runtime/product_defaults_spec_verdict.py` | **Done** — `opt_in_only`; never flips defaults |
| S5 claim/advertise prep `release_gates/s5_claim_advertise_prep.py` | **Done** — foundations + fail-closed advertise/claims + Not-Go report |
| Aggregator / checklist / overlay honesty | **Done** — remove Spec-required shipping-defaults-on blocker; keep S0–S5 **Not Go** |
| Shipping yaml defaults-on flip | **Not done** (Spec says opt-in for this slice) |
| S0–S5 Go / goal complete | **Not done** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_product_defaults_spec_verdict tests.test_s5_claim_advertise_prep tests.test_s0_local_readiness tests.test_s1_s2_product_flag_soak tests.test_operator_product_on_soak -q
# Ran 40 tests … OK
```

## Rollback (if a later wave flips shipping defaults-on)

1. Restore product yaml / config defaults for all cutover pairs to **false** (sqlite + off siblings).  
2. Keep env-arm path (`PROMETHEUS_*_SQLITE` / `*_JSON_OFF`) for operator soak.  
3. Re-run `tests.test_product_defaults_spec_verdict` + `tests.test_s1_s2_product_flag_soak` + operator soak.  
4. Do **not** claim S1/S2 Go from a defaults flip alone.

## Gate honesty

| Gate | After Wave102 |
| --- | --- |
| **S1** | Spec automated Go criteria **pass_tree** (opt-in accepted); gate still **Not Go** (no auto-promote) |
| **S2** | Spec simulated Go **pass_tree**; live Google residual; gate **Not Go** |
| **S5** | Claim/advertise **prep** Done (tree); advertise/attestation closed; x64/clean-lab/signed still out-of-band; gate **Not Go** |
| **S0 / S3 / S4** | Unchanged **Not Go** (labs / human attest) |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** |
| **Goal complete?** | **No** |

## Remaining blockers (ranked)

1. True clean-lab VM installer E2E (+ production EV/OV)  
2. F13 native x64 builder / clean-machine residual  
3. F24 live elevated arm+prove / Landlock / Seatbelt  
4. S3 live Playwright / desktop VM / live Google  
5. S4 human-attested pilot / claim-eligibility  
6. S5 advertise OS + x64 + claim eligibility (prep Done; labs open)  
7. Optional canary: shipping product-defaults-on (not Spec-required)

## Explicit non-claims

- No product yaml dual-write/json-off defaults flipped to on  
- No S0–S5 / G0 / G6 Go  
- No advertise OS / claim attestation flip  
- No clean-lab / x64 / elevated / Landlock / Seatbelt Done invented  
- Goal **not** complete  
