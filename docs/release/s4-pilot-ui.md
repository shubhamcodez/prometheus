# S4 pilot/UI foundations (0.2.0)

**Date:** 2026-11-19  
**Wave:** Wave15  
**Verdict:** Pilot/UI foundations **Done (tree)** (`test_s4_pilot_ui` **10 OK**; prior `test_learning_s4` **13 OK** still green). **S4 gate remains Not Go.**  
**Parent:** [`s4-evidence.md`](s4-evidence.md)

## Spec slice (in-scope)

Master Spec §15.1 / §15.8 / §20.2 S4 / Gate G5 / PR-23:

- Composer assistance preference (Do / Collaborate / Coach) orthogonal to Ask/Agent run mode
- Opt-in enroll before Coach persists; Collaborate ephemeral without enrollment
- Preregistered usability pilot protocol with fail-closed eligibility (`results.attested: false`)
- Runtime + HTTP surfaces expose learning status with `claims_allowed: false`

This pack closes the **S4 pilot/UI foundations** residual. It does **not** claim S4 Go, attested pilot results, protected grader Go, or public skill-improvement claims.

## What landed

| Piece | Path |
| --- | --- |
| Pilot protocol YAML | `docs/architecture/learning-pilot-protocol.yaml` |
| Pilot loader / eligibility | `backend/learning/pilot.py` |
| Product UI surface | `backend/learning/ui_surface.py` |
| Config assistance_mode | `backend/config.py` (`get`/`set_assistance_mode`, default `do`) |
| HTTP routes | `main.py` — runtime embed + `/settings/assistance-mode` + `/learning/*` |
| Composer menu | `frontend/src/ControlPlane.jsx` `AssistanceModeMenu` + `App.jsx` / `api.js` |
| Oracle suite | `backend/tests/test_s4_pilot_ui.py` **10 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Protocol deny-by-default | `results.attested=false` → `PILOT_NOT_ATTESTED` |
| Forged attested misses thresholds | `PILOT_THRESHOLD_MISS` |
| Runtime default Do, not enrolled | `runtime_learning_snapshot` |
| Coach without enroll | `LearningDenied` / HTTP 403 |
| Enroll → Coach persists | config + snapshot |
| Collaborate without enroll | allowed ephemeral |
| Revoke → Do | consent + mode reset |
| Progress claims denied | `claims_allowed=false` + pilot ineligible |
| Config get/set | fail-closed unknown mode |
| HTTP status/pilot/runtime | token-authed TestClient |

## Verify

```text
cd backend
PYTHONPATH=. python -m unittest tests.test_s4_pilot_ui tests.test_learning_s4 -q
```

Expected: **10 OK** + **13 OK**.

## Honest residuals (S4 still Not Go)

1. Leap commit + Actions reproducibility  
2. Real usability pilot execution + `results.attested: true` meeting thresholds  
3. Protected graders / broader provenance beyond unit foundations  
4. Full I-08 deletion/export lineage across chat/memory/backups  
5. Claim-eligibility evidence ids attested (still all `attested: false`)

Do **not** declare S4 Go from this evidence alone.
