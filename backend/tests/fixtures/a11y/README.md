# Launch-critical accessibility surfaces (S5 harness)

Documented launch-critical a11y surface for Master Spec §9 / §16 / §20.2 S5 and
Appendix A TC-0481..TC-0489 (subset). Playwright + axe oracles in
`tests.test_s5_a11y_e2e` drive these pages — **not** a packaged Tauri install.

## Honesty

- Markup mirrors product ARIA patterns from `frontend/src/App.jsx`,
  `ControlPlane.jsx`, and `SetupPrompt.jsx` (composer Send, HITL Confirm/Deny,
  run-mode menu, task status live region, first-run dialog, sidecar retry).
- Keyboard reachability on this fixture is an independent oracle for
  `keyboard_only` flows. Wave31 marks composer / approval / mode / first-run /
  sidecar as fixture-ready under that persona. Screen-reader announcement
  success still needs a real AT oracle (NVDA / VoiceOver) on the packaged app —
  axe + `aria-live` smoke is **not** that oracle (`task_status_screen_reader`
  stays `automated_partial`).
- Desktop human-takeover remains residual (needs Armed desktop / packaged shell).
- Passing this suite does **not** flip claim `a11y_e2e_flows_tested` or S5 Go.

## Files

| File | Role |
| --- | --- |
| `launch-critical.html` | Surfaces under test |
| `harness.js` | Deterministic keyboard/oracle hooks |
| `axe.min.js` | Vendored axe-core 4.10.3 (CDN mirror; offline) |
