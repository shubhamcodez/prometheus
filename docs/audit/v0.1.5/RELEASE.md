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

- Annotated tag `v0.1.5` → `36737fc` (*Release 0.1.5 with a local Usage page and the audit hardening notes.*), pushed to `origin`.
- Post-release hardening continues on `main` after that commit (documented in `CHANGE.md`).

## Release gate status

| Gate | Status | Evidence |
| --- | --- | --- |
| Version bump + changelog notes in README | Done | Version files + README / DESKTOP.md |
| Critical/high store + SSRF + handoff fixes with tests | Done | See `SECURITY.md`, `CHANGE.md` |
| Full `unittest discover` (default, Edge opt-in) | Pass | 1014 ran, 101 skipped, 0 fail (~33–46s), 2026-10-25 |
| Playwright Edge E2E | Opt-in | `PROMETHEUS_BROWSER_E2E=1` (~20+ min); not a default gate |
| Benchmarks gold | Pass | `python -m benchmarks.runner --suite gold` → pass_rate 1.0 (5/5) |
| Dependency CVE scan | Done (residual tooling) | `pip-audit`: 135 → 34 → **9** (only `pip` / `setuptools`) |
| Tag | Done | `v0.1.5` @ `36737fc` |
| Publish / deploy installers | Not authorized | Explicitly out of scope |

## Declaration

**0.1.5 is released** (version files, installer build, README, annotated tag `v0.1.5`).  
Audit gates above are closed for the default suite, gold fixtures, and dependency floors. Remaining: optional Edge E2E opt-in run, and tooling-only pip/setuptools advisories outside the app lockfile runtime path. Publish/deploy of installers still requires separate authorization.
