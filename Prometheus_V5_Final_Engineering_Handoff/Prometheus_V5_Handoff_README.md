# Prometheus V5 — Engineering handoff

This bundle has **one authoritative target specification** and engineering starter files. The earlier V1–V4 plans are historical inputs, not alternative governing specifications.

## Where are the ticks?

| Open this | For |
| --- | --- |
| **`Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`** | **Authoritative** F01–F30 / PR-04/05 / G0 / S0–S5 progress with `[x]` / `[~]` / `[ ]` |
| **`Prometheus_V5_0.2.0_Canonical_Registry_Progress_Overlay.md`** | Same ticks, short form (next to the Canonical Registry) |
| `Prometheus_V5_Canonical_Test_Registry.json` | Spec **requirements only** — **no ticks**. `executable: false` on every row by design. |

**Scoreboard (Wave94):** Findings **28** Done (tree) · **2** Partial (F13, F24) · **0** open · PR-04/05 **both** Done (tree) · version pins **0.2.0** on tree (HEAD **0.1.6**) · admission/gateway foundations **Done (tree)** · registry pin+verify **Done (tree)** (live YAML **331**; starters non-exhaustive) · S0 local readiness aggregator **Done (tree)** (`local_ok` ≠ Go) · **S0–S5 all Not Go** · leap still **#1** (awaits **“yes, commit the leap”**) · Actions remote / clean-lab / operator product-on / S4 attest open.

## Files

- `Prometheus_V5_Final_Master_Engineering_Spec.md` — 25 normative chapters, coverage closure matrix, 43 proposed PR work packages (PR-00…PR-42), release gates, ADRs, and a 490-row proposed test catalog.
- `Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md` — **authoritative 0.2.0 launch progress tracker** for F01–F30 and PR-04/PR-05 (as of 2026-11-20 Wave94). Distinguishes code landed in the dirty tree from gate Go. **S0–S5 all Not Go.** Launch evidence: [`docs/release/s0-evidence.md`](../docs/release/s0-evidence.md) (+ s1–s5 siblings). Wave94 S0 local readiness aggregator: [`docs/release/WAVE94-S0-LOCAL-READINESS.md`](../docs/release/WAVE94-S0-LOCAL-READINESS.md). Wave93 registry pin+verify: [`docs/release/WAVE93-REGISTRY-PIN-VERIFY.md`](../docs/release/WAVE93-REGISTRY-PIN-VERIFY.md). Wave92 admission/gateway + docs/versioning gap matrix: [`docs/release/WAVE92-ADMISSION-GATEWAY-DOCS-GAP.md`](../docs/release/WAVE92-ADMISSION-GATEWAY-DOCS-GAP.md).
- `Prometheus_V5_0.2.0_Canonical_Registry_Progress_Overlay.md` (+ `.json`) — progress overlay so finished launch-slice items are visibly ticked **without** mutating the Canonical Registry Spec JSON.
- `Prometheus_V5_Canonical_Test_Registry.json` — machine-readable test **requirements**, with legacy IDs and scenario/oracle descriptions. No fixture is automatically implemented or marked passing. Semantic duplicate review remains required. **No per-finding implementation-status fields** — do not treat this JSON as a progress checklist.
- `Prometheus_V5_Surface_Registry_STARTER.yaml` — **illustrative, incomplete** mapping of known operations. Authoritative inventory + attestation: `docs/release/callable-surface-registry.yaml` (+ `backend/surfaces/`, `docs/release/g0-evidence.md`).
- `Prometheus_V5_Trigger_Registry_STARTER.yaml` — **illustrative, incomplete** trigger-family register. Authoritative: `docs/release/trigger-registry.yaml` / `backend/triggers/registry.py` (F26).

## Implementation kickoff

1. Pin the actual source commit and capture baseline unit/test/install output.
2. Generate the complete route/IPC/tool/slash/trigger/store manifests from that commit; do not treat starter examples as exhaustive.
3. Land P0 containment and CI fixes before adding powerful new agent functionality.
4. Implement shared admission, gateway, storage and event contracts behind feature flags.
5. Convert test requirements into executable fixtures with independent oracles, supported-platform declarations, owners and last-green commits.
6. Work through vertical release gates S0–S5 in the master document.
7. Keep `Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md` (and the progress overlay) honest: prefer newer **Done (tree)** over older in-progress when merges land; **S0–S5 stay Not Go** until the corresponding `docs/release/s*-evidence.md` gates flip on measurable Master Spec criteria (not Done-tree alone).

**Evidence status:** The user-provided `system-overview.md` describes source code; this review did not execute the source. All tests in the JSON are proposed requirements, not verified passes. External actions may be irreversibly uncertain, so no general exactly-once provider guarantee is claimed. **0.2.0 progress** is tracked only in the implementation checklist + progress overlay + `docs/release/s0-evidence.md` (and s1–s5 siblings), not by editing the normative finding table or inventing JSON pass flags on the Canonical Registry.
