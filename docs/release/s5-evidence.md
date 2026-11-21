# S5 evidence — Broaden responsibly (Prometheus 0.2.0 / V5)

**Verdict: Not Go** (foundations + Wave29/31 a11y fixture E2E + Wave30 host platform attestation + Wave32 G6 synthetic drills + Wave33 local NSIS build; no fake Go).  
Parent audit: [`s0-evidence.md`](s0-evidence.md) (when present on leap tree). Spec: Master Spec §20.2 S5 + Gate G6 adjacency + ADR-17 / ADR-20.

| Field | Value |
| --- | --- |
| **Audit date** | 2026-11-20 (**Wave44** Not Go matrix refresh — S5/G6 still **Not Go**; no fake Go) |
| **Branch / worktree** | Dirty main @ `e0ef7f3` base — **do not treat as main leap commit** |
| **In-slice scope** | OS capability matrix + a11y readiness + claim-eligibility fail-closed gates + Wave29/31 a11y E2E + Wave30 host attestation + Wave32 G6 synthetic install drills |
| **Out of slice / deferred** | Full spreadsheet/writing broaden Go; packaged multi-OS E2E; G6 **signed**/NSIS/Tauri install/upgrade/uninstall E2E; NVDA/VoiceOver attestation; Armed desktop takeover |
| **Wave29 pointer** | [`WAVE29-S5-A11Y-E2E.md`](WAVE29-S5-A11Y-E2E.md) — composer + approval keyboard_only ready |
| **Wave30 pointer** | [`WAVE30-S5-PLATFORM-ATTESTATION.md`](WAVE30-S5-PLATFORM-ATTESTATION.md) — windows-arm64 `automated_partial`; advertise closed; G6 residual |
| **Wave31 pointer** | [`WAVE31-S5-A11Y-KEYBOARD.md`](WAVE31-S5-A11Y-KEYBOARD.md) — mode / first-run / sidecar keyboard_only ready; SR + desktop residual |
| **Wave32 pointer** | [`WAVE32-G6-SYNTHETIC-INSTALL.md`](WAVE32-G6-SYNTHETIC-INSTALL.md) — synthetic fresh/first-run/corrupt/backup/uninstall/upgrade **9 OK**; signed installer residual |
| **Wave43 pointer** | [WAVE43-F13-F24-STOP-LINE.md](WAVE43-F13-F24-STOP-LINE.md) — stop-line; S5 still **Not Go**; leap still #1 |
| **Wave44 pointer** | [WAVE44-S0-S5-NOT-GO-MATRIX.md](WAVE44-S0-S5-NOT-GO-MATRIX.md) — §20.2/§23 Not Go matrix; no closable in-repo P0; leap still #1 |
| **Wave33 pointer** | [`WAVE33-NSIS-LOCAL-BUILD.md`](WAVE33-NSIS-LOCAL-BUILD.md) — local `Prometheus_0.2.0_arm64-setup*.exe` + `.sig` produced; clean-machine / upgrade E2E residual |

## In-slice verdict

**OS / a11y / claim-eligibility foundations are IN the 0.2.0 launch slice.**  
**Wave29** adds Playwright + axe on a launch-critical fixture (composer + approval).  
**Wave30** attests only what this host/checkout can prove for `windows-arm64` (`automated_partial` + probes; host `machine()=ARM64`). `windows-x64` stays **untested**.  
**Wave31** closes three more `keyboard_only` fixture flows (mode / first-run / sidecar). `task_status_screen_reader` stays `automated_partial`; `desktop_human_takeover` stays `untested`.  
**Wave32** closes maximum honest **synthetic** G6 install/upgrade/uninstall drills (`test_g6_synthetic_install_drills` **9 OK**). Claim id `g6_install_upgrade_uninstall` stays **`attested: false`**. **Advertise and S5 Go stay closed.**

Citations:

- Master Spec **§20.2 S5** Go: “truthful public claims, supported OS and end-to-end accessibility flows tested.”
- **I-11** Cross-platform honesty + **§18.1** OS capability matrix + **ADR-17**.
- **ADR-20** marketing / claim eligibility + **GAP-30**.
- Appendix **C.1** normative files: `supported-platform-capabilities.yaml`, `learning-claim-eligibility.yaml`.
- Appendix **A** TC-0481..TC-0489 / CG-089..CG-098; TC-0380 adjacency (arch divergence).

Full broaden (domain oracles + privacy/safety contract sign-off + advertised multi-OS + full a11y E2E including AT oracles on packaged UI) remains **deferred** — per §0.3 and honesty notes below.

## Spec Go criterion

Spreadsheet / writing / accessibility and extensions only after **per-domain oracle**, privacy and safety contract demonstrate readiness. **Go:** truthful public claims; supported OS and end-to-end accessibility flows tested.

## Requirement → evidence

| Requirement | Evidence | Verdict |
| --- | --- | --- |
| Per-domain oracle for spreadsheet/writing before broaden claims | Office checker may exist on dirty leap tree; not proven here as S5 domain-oracle Go | **fail** / deferred for full broaden |
| Privacy / safety contract for broaden | Not a signed S5 readiness contract in this package | **fail** / deferred |
| Extension / plugin SDK contract | Out of this OS/a11y/claim slice package | **deferred** |
| Truthful public claims / claim-eligibility audit | `learning-claim-eligibility.yaml` + `release_gates.claim_eligibility` — **default deny**; `a11y_e2e_flows_tested` / `os_matrix_tested_for_claim` **unattested** | **partial** foundation — **fail** for S5 Go |
| Supported OS matrix published + tested | Wave30: `windows-arm64` = `automated_partial` with host probes; `windows-x64` = `untested`; **no** `advertised_supported: true` / `evidence_status: tested` | **partial** host attestation — **fail** for advertise/support Go |
| End-to-end accessibility flows | YAML + `test_s5_a11y_e2e` — **5** keyboard_only flows **ready+tested** on fixture; SR `automated_partial`; desktop `untested`; `s5_a11y_go: false` | **partial** automated E2E — **fail** for full a11y Go |
| Fresh install / upgrade / uninstall (G6) | Wave32 synthetic drills **9 OK** + Wave33 local NSIS publish (artifacts on host); claim evidence unattested; **no** clean-machine install/upgrade E2E | **partial** synthetic+local build — **fail** for G6/S5 Go |

## Foundations + Wave29–32 artifacts (Not Go)

| Artifact | Role |
| --- | --- |
| `docs/architecture/supported-platform-capabilities.yaml` | Fail-closed OS/arch × surface matrix (ADR-17 / §18.1); Wave30 host attestation levels |
| `docs/architecture/learning-claim-eligibility.yaml` | Fail-closed public claim rules (ADR-20 / GAP-30); `g6_install_upgrade_uninstall` still unattested |
| `docs/architecture/accessibility-readiness.yaml` | Fail-closed a11y flow contract (§9 / §16 / S5); Wave31 keyboard residual close |
| `backend/release_gates/*.py` | Loaders + deny-by-default evaluators + Wave30 host probes/report |
| `backend/tests/test_s5_os_a11y_claims.py` | Unit proof claims/OS stay closed; a11y Go never auto-promotes |
| `backend/tests/test_s5_platform_attestation.py` | Wave30 host id / probes / advertise fail-closed / arch divergence |
| `backend/tests/fixtures/a11y/` + `test_s5_a11y_e2e.py` | Wave29/31 Playwright + axe keyboard/oracle suite |
| `backend/tests/test_g6_synthetic_install_drills.py` | Wave32 G6 synthetic install/upgrade/uninstall drills |
| `frontend/src/App.jsx` (`aria-label="Message"`) | Composer name parity with fixture |

## Honesty note

Green unit tests that **deny** unsupported OS advertising and public claims remain **required**. Wave29/31 a11y fixture E2E, Wave30 win32 host attestation, and Wave32 synthetic G6 drills are required progress toward S5, **not** S5 Go. Do not flip release notes or checklist to Go without: all a11y flows ready (including AT oracles), attested claim evidence ids, advertised OS cells `tested`, and **signed**/true installer G6 drills.

## Missing proof for S5 Go

1. Per-domain oracles with independent render/recalc evidence for claimed formats.  
2. Published supported OS/arch capability matrix cells with `evidence_status: tested` and `advertised_supported: true` only where proven (Wave30 stops at `automated_partial`).  
3. Claim-eligibility evidence ids attested before any public broaden/mastery/multi-OS/a11y language.  
4. Remaining a11y flows: NVDA/VoiceOver on packaged UI; live React/Tauri parity; Armed desktop takeover.  
5. G6 **signed**/clean-machine install/upgrade/uninstall + SBOM for advertised targets (Wave32 synthetic + Wave33 local NSIS publish only).  
6. Leap commit after earlier gates.

## Ranked S5 blockers

1. No platform cell is tested + advertised (Wave30 host attestation ≠ advertise)  
2. A11y not fully gate-proven (SR AT + desktop + packaged residuals after Wave31)  
3. All public claim rules ineligible (`a11y_e2e_flows_tested` / `os_matrix_tested_for_claim` / `g6_install_upgrade_uninstall` unattested)  
4. True packaged install/upgrade drills (G6 signed/NSIS/Tauri) open — synthetic Done (tree) only  
5. Leap commit (shared with S0 — still #1 overall launch blocker)
