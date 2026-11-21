# Wave92 — Admission/gateway + docs/versioning audit (objective gap matrix)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Kind:** Objective-scoped audit — **no** new admission/gateway product modules; **one** docs/evidence integrity slice closed (stale handoff Wave36 + READY staged-count drift after Wave91).  
**Companion JSON:** [`wave92-admission-gateway-docs-gap.json`](wave92-admission-gateway-docs-gap.json)  
**Focused tests:** `test_pr05_capability_gateway` + `test_s1_transport_enrollment` + `test_s1_admission_outbox` + two S0 packaging version methods → **43 OK**

## Audit verdict

| Area | Spec / Checklist claim | Tree audit | Closable in-repo now? |
| --- | --- | --- | --- |
| **Admission foundations** | §3.1 one pipeline; F08/F09/F10/PR-07/08; I-06 parity | `agents/admission.py`, `admission_task_spec.py`, `runtime/admission_store.py`; enrolled transports + TaskSpec outbox **Done (tree)** (flags for durable interactive admit default **off**) | **No new code** — launch-slice Done |
| **Capability gateway** | I-01; PR-05; §4.3 | `runtime/gateway.py` product-on; env=`0` kill-switch; `test_pr05` green | **No new code** — Done (tree); **S0/G1 Not Go** (leap/Actions) |
| **Voice → gateway** | F29 | `tools/voice_handoff.py` + gateway authorize | **No new code** — Done (tree) |
| **Docs / versioning 0.2.0** | Checklist “Version strings 0.2.0”; README/release notes | Five package pins + PE `0.2.0.0` + `Cargo.lock` prometheus **0.2.0** on tree/index; HEAD still **0.1.6** | Pins **already aligned**; closed **stale handoff Wave36** + READY **688→current** drift |
| **Remote/A2A protocol negotiation** | Spec §12.1 | Sidecar has `PROTOCOL_VERSION`; remote/A2A HTTP surfaces registered; **no** general remote protocol-negotiate module | **Not closable as busywork** — Spec residual for remote ship; not S0 leap-blocker |
| **Full Spec §3.1 surface set** (CI watch, webhook, dreaming, social, A2A, …) | Must call `TaskAdmission.admit` | Launch-slice enrolled: stream/non_stream/multipart/schedule_wake/peer_ask/routine; F26 trigger registry; broader families not all on `ENROLLED_TRANSPORTS` | **Honest residual** — product-on soak + leap first; do not invent enrollment theater |

**Fake Go?** **No.** **Leap still #1.** **S0–S5 Not Go.**

---

## 1. What was audited

### Admission / gateway (modules + policies)

| Piece | Path / flag | Status |
| --- | --- | --- |
| Shared turn admission | `backend/agents/admission.py` | Done (tree) |
| TaskSpec + SQLite outbox | `admission_task_spec.py`, `runtime/admission_store.py`; `admit_task_spec` default **off** | Done (tree) |
| Central gateway + kill-switch | `runtime/gateway.py`; `PROMETHEUS_CAPABILITY_GATEWAY=0`; settings `capability_gateway` default **True** | Done (tree) |
| Voice handoff | `tools/voice_handoff.py` → `authorize(..., source=voice_handoff)` | Done (tree) |
| Transport enrollment suite | `test_s1_transport_enrollment` | **10** methods in this run’s enrollment module (batch **43 OK**) |
| Gateway suite | `test_pr05_capability_gateway` | Included in **43 OK** |
| Admission outbox suite | `test_s1_admission_outbox` | Included in **43 OK** |

### Docs / versioning pins (tree vs HEAD)

| File | HEAD | Tree / index |
| --- | --- | --- |
| `package.json` | 0.1.6 | **0.2.0** |
| `frontend/package.json` | 0.1.6 | **0.2.0** |
| `backend/pyproject.toml` | 0.1.6 | **0.2.0** |
| `src-tauri/Cargo.toml` | 0.1.6 | **0.2.0** |
| `src-tauri/tauri.conf.json` | 0.1.6 | **0.2.0** |
| `src-tauri/Cargo.lock` (`name = "prometheus"`) | 0.1.6 | **0.2.0** |
| `backend/prometheus-backend.version.txt` | older PE | **0.2.0.0** |
| Tag `v0.2.0` | — | **absent** (expected pre-leap) |

`test_g6_actions_local_canary` S0 packaging version methods: **pass** (tree aligned; HEAD pre-leap).

### Docs integrity mismatches closed this wave

| Mismatch | Fix |
| --- | --- |
| Handoff README scoreboard still **Wave36** | Reconciled to **Wave92** (same honest scoreboard: 28 Done / 2 Partial / S0–S5 Not Go) |
| READY + overlay claimed staged **688** after Wave91 (+soak runner) | Re-pin inventory: Wave90 **688** → pre-Wave92 **~695** → post-Wave92 staged **697** |

---

## 2. Honest objective-gap matrix (Spec vs only leap/lab/operator)

| # | Spec / objective requirement | Tree status | Who finishes it |
| ---: | --- | --- | --- |
| **1** | Commit product baseline **0.2.0** (leap) | Tree/index **0.2.0**; HEAD **0.1.6**; READY Go | Human: exact **`yes, commit the leap`** |
| **2** | CI/test gates green + deliberate-red canary | `ci.yml` Done (tree)+staged; remote success_count=0 | Leap → push → `post_leap_actions.ps1 -Execute` |
| **3** | Shared admission/gateway foundations | Done (tree) — PR-05 on; F08/F10/F29; flags for durable admit default off | Shipping product-on / soak decision (Wave88/91 runner ≠ defaults-on) |
| **4** | Docs/versioning reconcile to 0.2.0 | Pins Done (tree); Wave92 handoff/READY integrity Done (tree) | Leap makes HEAD match tree; then tag |
| **5** | S1/S2 store cutover product-on | Dual-write→off + soak runner Done (tree); defaults **off** | Operator product-on decision |
| **6** | S4 attested pilot | Prep Done (tree); `results.attested` false | Human attestation |
| **7** | F13 / F24 Partials | Accepted residuals | Clean-lab VM / x64 / elevated / Landlock / Seatbelt |
| **8** | Remote/A2A protocol-version negotiation (§12.1) | Not a general remote negotiate module | Future remote-ship work — **not** invent pre-leap |
| **9** | S0–S5 Go | All **Not Go** | After #1–#7 evidence per `s*-evidence.md` |

**No closable in-repo P0 product residual** beyond this docs/evidence integrity slice. Dual-write, soak wrappers, and Actions-in-tree already exhausted (Wave87–91).

---

## 3. Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest `
  tests.test_pr05_capability_gateway `
  tests.test_s1_transport_enrollment `
  tests.test_s1_admission_outbox `
  tests.test_g6_actions_local_canary.G6ActionsLocalCanaryTests.test_s0_packaging_inventory_versions_aligned_on_tree `
  tests.test_g6_actions_local_canary.G6ActionsLocalCanaryTests.test_s0_packaging_inventory_releases_and_pre_leap_head `
  -q
# Ran 43 tests … OK
```

---

## 4. Explicit non-claims

- Leap **not** committed / **not** pushed  
- **S0–S5** remain **Not Go**  
- No Actions remote green / success_count invented  
- No shipping product-defaults-on  
- No F13/F24 flipped to Done  
- No new gateway/admission runtime modules this wave  
- Canonical Registry Spec JSON **not** ticked  

## 5. Next human action

1. Say **`yes, commit the leap`** (#1)  
2. Post-leap Actions playbook (#2)  
3. Operator product-on / S4 attest / F13–F24 labs as capacity allows  
