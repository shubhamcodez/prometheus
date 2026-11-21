# Wave31 — S5 a11y remaining keyboard flows

**Date:** 2026-11-19  
**Verdict:** Three more `keyboard_only` fixture flows **ready+tested** (mode / first-run / sidecar). **S5 remains Not Go.** Claim `a11y_e2e_flows_tested` stays unattested. Leap not committed.

## What closed

| Flow | Status | Evidence |
| --- | --- | --- |
| `mode_switch_while_running` | **ready** (keyboard_only) | Escape/ArrowDown + pinned-mode oracle + axe — `test_mode_switch_while_running_keeps_pinned_mode` |
| `first_run_no_model` | **ready** (keyboard_only) | Tab to Download / Not now — `test_first_run_no_model_alternate_path_keyboard` |
| `sidecar_unavailable` | **ready** (keyboard_only) | Retry Enter/Space + alert role + axe — `test_sidecar_unavailable_retry_keyboard` |

Prior Wave29 ready flows unchanged: `composer_send_keyboard`, `approval_confirm_keyboard`.

## Still open (honest)

| Flow | Status | Why |
| --- | --- | --- |
| `task_status_screen_reader` | `automated_partial` | Needs NVDA/VoiceOver AT oracle on packaged UI — aria-live smoke ≠ SR Go |
| `desktop_human_takeover` | `untested` | Needs Armed desktop / packaged shell — fixture stub only |

## Gate honesty

| Gate | Result |
| --- | --- |
| `a11y_readiness_report` | `ready_count: 5`, `all_flows_ready: false`, `s5_a11y_go: false` |
| Claim `accessibility_ready` | Denied (`a11y_e2e_flows_tested` unattested) |
| S5 Go | **Not Go** |

## Commands

```text
cd backend
poetry run python -m unittest tests.test_s5_a11y_e2e tests.test_s5_os_a11y_claims -v
```

Result this wave: **31 OK**.

Skip live browser: `PROMETHEUS_A11Y_E2E=0`.

## Explicit non-claims

- Not S5 Go / G6 Go
- Not public `accessibility_ready` marketing eligibility
- Not packaged-app React/Tauri mount E2E
- Not NVDA/VoiceOver attestation
- Not leap commit
