# Wave93 — Registry pin + verify vs current tree

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Kind:** Objective-scoped **registry pin + verify** — starters treated as non-exhaustive; one real live-YAML drift gap closed; fail-closed verifier added.  
**Companion JSON:** [`wave93-registry-pin-verify.json`](wave93-registry-pin-verify.json)  
**Verifier:** [`verify_registry_pin.py`](verify_registry_pin.py)  
**Focused tests:** `test_registry_pin_verify` **5 OK** + `test_g0_introspection` **7 OK** + `test_g0_surface_registry` **9 OK** → **21 OK**

## Pin

| Field | Value |
| --- | --- |
| **HEAD** | `e0ef7f39b3044726a1cd1e79b3c22f968d2ddb93` |
| **Tag describe** | `v0.1.6-4-ge0ef7f3` |
| **Committed product** | **0.1.6** |
| **Tree pins** | **0.2.0** (uncommitted leap) |
| **Dirty** | yes (~697 staged before Wave93; porcelain dirty) |
| **Live YAML `source_commit`** | matches HEAD pin |

**Fake Go?** **No.** **Leap still #1.** **S0–S5 Not Go.**

---

## What was verified

| Registry | Path | Role | Result |
| --- | --- | --- | --- |
| Surface **starter** | `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_Surface_Registry_STARTER.yaml` | Illustrative (34 examples) | All `source_path` exist; 3 HTTP entrypoint style notes (starter `<token>`/`*`/`{id}` vs tree `{token}`/`{agent_id}` / router-hosted) |
| Trigger **starter** | `…/Prometheus_V5_Trigger_Registry_STARTER.yaml` | Illustrative (18 ids) | Id rename deltas vs live (e.g. `chat`→`chat_interactive`); **not** exhaustive |
| Canonical Test Registry | `…/Prometheus_V5_Canonical_Test_Registry.json` | Spec requirements (490) | `executable: false` on all; **no** progress tick fields; **not** mutated |
| Live callable surfaces | `docs/release/callable-surface-registry.yaml` | Authoritative inventory | **322→331**; static introspection **ok** after Wave93 merge |
| Live triggers | `docs/release/trigger-registry.yaml` | F26 attested (23) | All `source_path` exist; no `DEFINE` leftovers |

### Starter non-exhaustive deltas (honest)

- **181** `@app` routes in `backend/main.py` are **not** named in the Surface starter (sample in JSON).
- Trigger starter ids vs live: starter-only aliases (`chat`, `ide`, `voice_handoff`, `webhook`, `manual_test`) vs live renames/expansions (`chat_interactive`, `voice_session`, `webhook_wake`, `tauri_shell`, …).
- Canonical Registry remains design requirements only — **0** executable fixtures in Spec JSON.

Do **not** treat starter registries as complete coverage.

---

## Gap closed (one real closable)

**Static introspection was failing closed** on this tree: **9** first-party HTTP surfaces present in `backend/main.py` were missing from the live callable-surface YAML (S4 learning + assistance-mode routes added after the last inventory enrich).

| Missing surface_id (pre-Wave93) | Entrypoint |
| --- | --- |
| `http.get.learning.status` | `GET /learning/status` |
| `http.get.learning.pilot` | `GET /learning/pilot` |
| `http.post.learning.enroll` | `POST /learning/enroll` |
| `http.post.learning.revoke` | `POST /learning/revoke` |
| `http.get.learning.progress` | `GET /learning/progress` |
| `http.delete.learning.data` | `DELETE /learning/data` |
| `http.get.learning.export` | `GET /learning/export` |
| `http.get.learning.lineage` | `GET /learning/lineage` |
| `http.post.settings.assistance-mode` | `POST /settings/assistance-mode` |

**Fix:** inventory rows merged + `dump_enriched_yaml`; learning prefix attestation in `backend/surfaces/attestation.py` (`OWNER_LEARNING` / `POLICY_LEARNING` → `tests.test_learning_s4` / `tests.test_s4_pilot_ui`).  
**Guard:** `docs/release/verify_registry_pin.py` + `backend/tests/test_registry_pin_verify.py` fail closed if static gaps reopen.

Canonical Spec JSON: **unchanged** (no fake ticks).

---

## Residuals (Not Go / not closable here)

| Residual | Owner |
| --- | --- |
| Leap commit 0.2.0 | Human: exact **`yes, commit the leap`** |
| CI Actions green + deliberate-red | Leap → push → `post_leap_actions.ps1 -Execute` |
| S0–S5 gate Go | Evidence criteria in `s*-evidence.md` — still **Not Go** |
| F13/F24 Partials | Clean-lab / x64 / elevated / Landlock / Seatbelt |
| Starter completeness | By design non-exhaustive; live YAML + introspection are authoritative |
| Canonical TC→fixture mapping | Spec work; overlay/checklist only |

---

## Test results

```text
python -m unittest tests.test_registry_pin_verify tests.test_g0_introspection tests.test_g0_surface_registry -v
Ran 21 tests in ~2.1s
OK
```

| Suite | Count |
| --- | ---: |
| `test_registry_pin_verify` | **5** |
| `test_g0_introspection` | **7** |
| `test_g0_surface_registry` | **9** |
| **Total** | **21 OK** |

---

## Next human action

1. Review Wave93 evidence + staged Wave93 paths.  
2. When ready for the product baseline: exact phrase **`yes, commit the leap`**.  
3. After leap: push + Actions canary via post-leap playbook.  
4. Do **not** declare S0–S5 Go from this wave.
