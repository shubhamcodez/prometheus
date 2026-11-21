# Wave29 — S5 accessibility E2E (maximum automated slice)

**Date:** 2026-11-19  
**Verdict:** Automated Playwright + axe slice **Done (tree)** on documented launch-critical fixture. **S5 remains Not Go.** Claim `a11y_e2e_flows_tested` stays unattested. Leap not committed.

## What closed

| Item | Evidence |
| --- | --- |
| Launch-critical a11y fixture | `backend/tests/fixtures/a11y/` (`launch-critical.html`, `harness.js`, vendored `axe.min.js` 4.10.3) |
| Playwright keyboard + axe oracles | `backend/tests/test_s5_a11y_e2e.py` |
| Fail-closed YAML honesty | `docs/architecture/accessibility-readiness.yaml` — 2 keyboard_only flows `ready+tested`; SR/mixed `automated_partial`; desktop `untested` |
| Gate report | `release_gates.a11y_readiness.a11y_readiness_report` → `s5_a11y_go: false`, `all_flows_ready: false` |
| Product label parity | `frontend/src/App.jsx` composer `aria-label="Message"` |

## Commands

```text
cd backend
poetry run python -m unittest tests.test_s5_a11y_e2e tests.test_s5_os_a11y_claims -v
```

Skip live browser: `PROMETHEUS_A11Y_E2E=0`.

## Ready vs residual

| Flow | Status after Wave29 |
| --- | --- |
| `composer_send_keyboard` | **ready** (fixture keyboard oracle) |
| `approval_confirm_keyboard` | **ready** (fixture keyboard oracle) |
| `task_status_screen_reader` | automated_partial — needs NVDA/VoiceOver |
| `mode_switch_while_running` | Wave29 partial → **Wave31 ready** (keyboard_only) — see `WAVE31-S5-A11Y-KEYBOARD.md` |
| `first_run_no_model` | Wave29 partial → **Wave31 ready** (keyboard_only) |
| `sidecar_unavailable` | Wave29 partial → **Wave31 ready** (keyboard_only) |
| `desktop_human_takeover` | **untested** — needs Armed desktop / installer |

## Explicit non-claims

- Not S5 Go / G6 Go
- Not public `accessibility_ready` marketing eligibility
- Not packaged-app React mount E2E
- Not leap commit
