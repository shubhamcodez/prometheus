# MERGE NOTES — S4 pilot/UI foundations (Wave15)

**Onto:** dirty main @ `e0ef7f3` base (leap uncommitted)  
**Do not commit.** Stage only listed paths. Do not bulk-unstage Wave index.

## Paths

- `docs/architecture/learning-pilot-protocol.yaml` (new)
- `backend/learning/pilot.py` (new)
- `backend/learning/ui_surface.py` (new)
- `backend/learning/__init__.py`
- `backend/release_gates/_paths.py`
- `backend/config.py` (`assistance_mode` default + get/set)
- `backend/main.py` (runtime embed + learning routes)
- `backend/tests/test_s4_pilot_ui.py` (new)
- `frontend/src/ControlPlane.jsx` (`AssistanceModeMenu`)
- `frontend/src/App.jsx` (composer wire)
- `frontend/src/api.js` (learning client helpers)
- `frontend/src/icons.jsx` (do/collaborate/coach aliases)
- `docs/release/s4-pilot-ui.md`
- `docs/release/s4-pilot-ui-MERGE_NOTES.md`
- `docs/release/s4-evidence.md`
- `docs/release/s0-evidence.md` (S4 rows only)
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`

## Tests

```text
PYTHONPATH=. python -m unittest tests.test_s4_pilot_ui tests.test_learning_s4 -q
```

→ **10 OK** + **13 OK**

## Gate honesty

S4 remains **Not Go**. Pilot/UI foundations Done (tree) only — not attested pilot / claim-eligibility Go.
