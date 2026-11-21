# F20 / S0 — Wave24 Actions proof attempt

**Date:** 2026-11-19  
**HEAD (committed):** `e0ef7f3` (still 0.1.6 pin)  
**Verdict:** **Not Go** — no green Actions URL, no red canary Actions URL.

## Probe matrix (this machine)

| Path | Result |
| --- | --- |
| `gh` on PATH / common install dirs | **absent** |
| `act` local runner | **absent** |
| Docker (typical `act` backend) | **absent** |
| `winget` / `choco` / `scoop` to install `gh` | **absent** |
| Env `GH_TOKEN` / `GITHUB_TOKEN` / `GITHUB_PAT` / `GH_PAT` / `GIT_TOKEN` | **absent** |
| Unauthenticated GitHub API `…/repos/shubhamcodez/JARVIS/actions/runs` | **404** (private / no public Actions surface) |
| Cursor `ConnectScm` for `shubhamcodez/JARVIS` | **timed out** (no session auth established) |
| Local `.github/workflows/ci.yml` YAML dry-parse | **ok** — jobs `backend-unit`, `offline-eval`, `frontend-lint`, `rust-check` |
| Local canary green + deliberate red | **already proven** (prior F20 pack; not Actions) |

Artifact: [`gh-residual.txt`](./gh-residual.txt).

## Exact residual (still blocks S0 Go)

1. No authenticated way on this agent session to list or dispatch Actions runs for the private repo.
2. Staged `ci.yml` is not a shipped leap SHA — Actions proof on dirty-main landings is not release evidence.
3. Local Poetry is **3.14**; CI pins **3.12** — even after leap, need Actions (or an Actions-identical runner) for gate honesty.

## How to prove later (operator checklist)

After the user authorizes the **0.2.0 leap commit** and GitHub auth is available (`gh auth login`, Actions UI, or a scoped `GH_TOKEN`):

1. Push the leap SHA (or a disposable branch from it).
2. Confirm a **green** `ci.yml` run URL for that SHA (all four jobs).
3. On a disposable follow-up commit/branch, set `PROMETHEUS_CI_CANARY_BREAK=1` on the Pytest step **or** temporarily `_FORCE_RED = True` in `tests/test_ci_canary.py`; confirm **red** `backend-unit` and junit upload.
4. Revert the break; confirm green follow-up (or record honest residual).
5. Paste both URLs into this pack and `docs/release/s0-evidence.md`; only then reconsider S0 Actions honesty.

Until those URLs exist: keep F20 **Done (tree)** for local foundations; keep Actions / S0 **Not Go**.

## Honesty

- Do **not** treat local canary/gold/lint as Actions green.
- Do **not** invent run URLs.
- Leap commit remains the **#1** S0 hygiene blocker; Actions URL proof is the paired evidence blocker once a SHA exists.
