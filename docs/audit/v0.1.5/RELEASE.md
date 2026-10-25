# Release report — Prometheus 0.1.5

## Version

| Artifact | Version |
| --- | --- |
| Root `package.json` | 0.1.5 |
| `frontend/package.json` | 0.1.5 |
| `backend/pyproject.toml` | 0.1.5 |
| `src-tauri/Cargo.toml` / `tauri.conf.json` | 0.1.5 |
| README / DESKTOP.md | 0.1.5 |

## Installer

- Present locally: `releases/Prometheus_0.1.5_arm64-setup.exe` (built 2026-10-24).
- README documents Intel/ARM Windows, Linux, and macOS names; publish/deploy of installers is **out of scope** without separate authorization.

## Git tag

- No `v0.1.5` tag was observed on the local clone during this audit continuation. Creating/pushing an annotated tag should be an explicit operator step if desired.

## Release gate status

| Gate | Status |
| --- | --- |
| Version bump + changelog notes in README | Done |
| Critical/high store + SSRF + handoff fixes with tests | Done (including post-release follow-ups) |
| Focused hardening unittest batch | Pass (40 OK sample 2026-10-25) |
| Full discover + benchmarks gold | Not re-confirmed in this continuation |
| Dependency CVE scan | Not completed |
| Tag + publish | Not authorized / tag not verified |

## Declaration

**0.1.5 is released as a product build** (version files + installer + README).  
**Do not treat the audit goal as “gates fully closed”** until full suite/CI, dependency scan, and optional tag are explicitly completed. Post-release hardening on `main` after `36737fc` is intentional and documented in `CHANGE.md` and sibling reports.
