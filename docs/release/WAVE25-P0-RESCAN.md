# Wave25 — missed closable P0 rescan

**Date:** 2026-11-19  
**Sources:** Master Spec launch-slice (§20.2 / §23), `Prometheus_V5_Canonical_Test_Registry.json`, `Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`, sibling `docs/release/s*-evidence.md`, F13/F24 residual notes.

## Exclusion list (do not fake closable)

leap commit · Actions green+red on leap SHA · true installer / Tauri E2E · live Google · live Playwright · attested pilot · desktop VM · flipping flag defaults product-on

## Partial / residual inventory

| Item | Status | Closable in-repo without exclusions? |
| --- | --- | --- |
| F13 | Partial — pin/`REQUIRE_PIN` Done (tree); installer Chromium + default HTTPS TOCTOU open | **No** |
| F24 | Partial — classifier/MCP Done (tree); default TOCTOU + OS network / live NET-* open | **No** |
| F16 | Done (tree)* — non-Windows vault / encrypted-traces retention residual | **No** (this host is Windows; non-Windows residual out of scope) |
| F28 / PR-04 / G0 | Done (tree) Python + synthetic upgrade `/ready`; true installer residual | **No** |
| S1–S2 flags | Foundations Done (tree); defaults **off** | **No** (soak excluded) |
| S3–S5 live / attest / advertise | Foundations Done (tree) | **No** |
| Wave8–22 automated launch-slice packs | Exhausted (prior waves) | **n/a** |
| G0 synthetic deepen | Closed Wave24 | **n/a** |

## Verdict

**No F01–F30 / G0–G6 Partial item is closable in-repo on Wave25** under the exclusion list.  
No code/tests landed for residual closure this wave. Actions auth progress is evidence-only (see `f20-ci-evidence/WAVE25-ACTIONS-PROBE.md`) and does **not** flip F20 or S0 to Go.

**Leap commit remains #1 S0 blocker.**
