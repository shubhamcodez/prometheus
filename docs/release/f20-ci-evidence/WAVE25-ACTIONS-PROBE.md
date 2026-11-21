# F20 / S0 — Wave25 Actions proof attempt

**Date:** 2026-11-19  
**HEAD (committed):** `e0ef7f3` (still 0.1.6 pin)  
**Canonical GitHub repo:** `shubhamcodez/prometheus` (origin URL still says `JARVIS.git`; API resolves rename)  
**Verdict:** **Not Go** — authenticated Actions listing works; **no green** run URL; **no** `ci.yml` on remote; red desktop-release URLs exist but do **not** satisfy F20 green+red canary for the staged CI workflow.

## Probe matrix (this machine / session)

| Path | Result |
| --- | --- |
| Portable `gh` 2.62.0 under `D:\JARVIS\.tools\gh\` (downloaded zip) | **ok** (`*.exe` gitignored) |
| `winget` at `%LOCALAPPDATA%\Microsoft\WindowsApps\winget.exe` | **present** (not previously on bare PATH) |
| `choco` / `scoop` | **absent** |
| `act` (`nektos.act` via winget) | **not installed** — Docker absent; local Actions runner not usable |
| Docker | **absent** |
| Cursor `ConnectScm` for `shubhamcodez/JARVIS` | **timed out** (again) |
| Env `GH_TOKEN` / `GITHUB_TOKEN` / … | **absent** as env vars |
| Git Credential Manager `git credential fill` for `github.com` | **present** — username `shubhamcodez`; scopes `gist, repo, workflow` |
| `gh auth login --with-token` | **rejected** — CLI wants `read:org`; API via `GH_TOKEN` env still works |
| Unauthenticated `…/repos/shubhamcodez/JARVIS/actions/runs` | **404** |
| Authenticated API / `gh` against `shubhamcodez/prometheus` | **ok** — admin on private repo |

Artifact: [`gh-residual.txt`](./gh-residual.txt).

## What Actions exists on remote today

| Item | State |
| --- | --- |
| Workflows on `main` | **1** — `.github/workflows/desktop-release.yml` (“Desktop installers”) |
| Staged local `ci.yml` | **not on remote** (leap uncommitted) |
| Success runs (`status=success`) | **total_count = 0** |
| Failure runs | **2** (both Desktop installers) |

### Red run URLs (honest — release installer workflow only)

| Run | Tag / event | Conclusion | URL |
| --- | --- | --- | --- |
| 42862964862 | `v0.1.6` push | **failure** | https://github.com/shubhamcodez/prometheus/actions/runs/42862964862 |
| 40182312757 | `v0.1.5` push | **failure** | https://github.com/shubhamcodez/prometheus/actions/runs/40182312757 |

These are **not** F20 CI canary reds, and there is **no** paired green for either `desktop-release.yml` or the staged `ci.yml`.

## Exact residual (still blocks S0 / F20 Actions honesty)

1. **Leap commit + push** so `.github/workflows/ci.yml` exists on a real SHA (`e0ef7f3` / 0.1.6 still HEAD).
2. **Green** Actions URL for `ci.yml` on that SHA (jobs: `backend-unit`, `offline-eval`, `frontend-lint`, `rust-check`).
3. **Deliberate red canary** on Actions (`PROMETHEUS_CI_CANARY_BREAK=1` or temporary `_FORCE_RED`) with a red URL, then revert.
4. Optional: `gh auth login` with a token that includes `read:org` (or keep using GCM + `GH_TOKEN` for API-only).
5. Desktop-release green is a separate installer residual — do **not** substitute it for F20 CI proof.

## Exact next human step (auth / land)

1. Say **yes** to the 0.2.0 leap commit (still **#1** S0 blocker) — agent will not invent that yes.
2. Push leap SHA to `shubhamcodez/prometheus` (origin may still show `JARVIS.git`).
3. Confirm green `ci.yml` run URL; then deliberate-red canary URL; paste both into this pack + `docs/release/s0-evidence.md`.
4. If CLI login is desired: `gh auth login` (or a PAT with `repo` + `workflow` + `read:org`).

Until green+red **ci.yml** URLs exist: keep F20 **Done (tree)** for local foundations; keep Actions / S0 **Not Go**.

## Honesty

- Do **not** treat desktop-release failure URLs as F20 CI red canary.
- Do **not** invent a green URL (success count is zero).
- Do **not** claim Go from GCM auth alone.
- Leap commit remains the **#1** S0 hygiene blocker; Actions green+red on the leap SHA is the paired evidence blocker.
