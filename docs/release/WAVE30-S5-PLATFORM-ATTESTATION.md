# Wave30 — S5 supported-platform capability attestation

**Date:** 2026-11-19  
**Verdict:** Maximum honest win32 **ARM64** host attestation **Done (tree)**. **S5 remains Not Go** (no advertised OS; G6 install drills open). Claim-eligibility stays deny. Leap not committed.

**Host fact:** `platform.machine()=ARM64` (Qualcomm). Do **not** attest `windows-x64` from this machine (I-11 / TC-0380).

## What closed

| Item | Evidence |
| --- | --- |
| Matrix honesty levels | `docs/architecture/supported-platform-capabilities.yaml` — `evidence_status_levels`; `windows-arm64` → `automated_partial`; `windows-x64` → `untested`; `advertised_supported: false` |
| Host platform id | `release_gates.platform_capabilities.detect_host_platform_id` → `windows-arm64` on this host |
| Host probes | Job Object API, DPAPI seal/open, data_root APPDATA contract, Playwright pin load |
| Fail-closed advertise | `advertise_platform` still requires `tested` + `advertised_supported` |
| Arch divergence (TC-0380) | `matrix_arch_divergence` — arm64 `automated_partial` vs x64 `untested` |
| Report | `platform_capabilities_report` → `s5_os_go: false`, `any_platform_advertised: false` |
| Tests | `backend/tests/test_s5_platform_attestation.py` (+ refreshed `test_s5_os_a11y_claims`) |

## Commands

```text
cd backend
poetry run python -m unittest tests.test_s5_platform_attestation tests.test_s5_os_a11y_claims -v
```

## Attested vs residual

| Surface (windows-arm64) | After Wave30 |
| --- | --- |
| `file_sandbox` | **automated_partial** (Job Object / path) |
| `process_pty` | **automated_partial** (KILL_ON_JOB_CLOSE creatable) |
| `secrets_store` | **automated_partial** (DPAPI roundtrip) |
| `data_root` | **automated_partial** (APPDATA contract) |
| `browser_runtime` | **automated_partial** (pin contract; installer Chromium residual) |
| `desktop_control` | **partial** (Armed units only; no Armed E2E / a11y-tree S5 proof) |
| `updater` | **unavailable** |

`windows-x64` surfaces: **unavailable** on this tree (no x64 host proof).

## Explicit non-claims

- Not S5 Go / G6 Go
- Not `advertised_supported: true` on any OS
- Not `evidence_status: tested` (packaging/G6 still open)
- Not Windows x64 support (host is ARM64)
- Not public `supported_multi_os` / `s5_gate_go` claim eligibility
- Not leap commit
