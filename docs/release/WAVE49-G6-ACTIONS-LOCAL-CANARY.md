# Wave49 — G6 / F20 Actions local canary pack + S0 packaging inventory

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave49-g6-actions-local-canary.json`](wave49-g6-actions-local-canary.json)  
**Runner:** [`g6_actions_local_canary.ps1`](g6_actions_local_canary.ps1)  
**Tests:** `backend/tests/test_g6_actions_local_canary.py` (**7 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted). No other F0x P0 was product-closable without leap / clean-VM / elevation / other-OS / x64 lab. Highest-impact closable slice: **Actions/`ci.yml` readiness without leap-push** + durable **local canary pack** + **S0 packaging inventory**.

## What closed (tree)

| Piece | Status |
| --- | --- |
| `ci.yml` `workflow_dispatch.inputs.break_canary` | **Done** — boolean default false |
| Pytest step wires `PROMETHEUS_CI_CANARY_BREAK` from that input | **Done** — PR/push stay green |
| Local canary pack script (unittest + green + deliberate-red + gold + lint + cargo) | **Done** — all local gates **ok** |
| Unit tests locking the wiring + inventory | **Done** — **7 OK** |
| S0 packaging inventory | **Done (evidence)** — tree versions **0.2.0**; HEAD still **0.1.6**; local ARM64 NSIS 0.1.6 + 0.2.0 present; **no** x64 setup |
| Remote Actions probe | **Reconfirmed** — auth ok; only `desktop-release.yml`; **success_count = 0**; `ci.yml` still remote-absent |
| Post-leap playbook / `-CanaryGuide` | **Updated** — prefer dispatch `break_canary=true` |

## Local gate results

| Gate | Exit | Notes |
| --- | --- | --- |
| `tests.test_g6_actions_local_canary` | **0** | **7 OK** |
| Canary green (+ fail-closed) | **0** | **10 passed** |
| Deliberate red (`PROMETHEUS_CI_CANARY_BREAK=1`) | **1** | Nonzero proven |
| Gold suite | **0** | **5/5**, `ok: true`, `pass_rate: 1.0` |
| Frontend lint | **0** | **0 errors** / 7 warnings |
| `cargo check --locked` | **0** | Finished |

Workbench logs (gitignored): `test-artifacts/wave49-canary/`.

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Push leap SHA so `ci.yml` exists on remote
- Actions **green** URL + deliberate-red URL for workflow **CI**
- G6 clean-lab / signed installer / advertised OS
- F13/F24 lab residuals (unchanged Partial)
- Local Poetry **3.14** ≠ Actions **3.12**

## Gate honesty

| Gate | After Wave49 |
| --- | --- |
| **F13 / F24** | Unchanged **Partial** |
| **F20** | Local foundations + dispatch canary wiring **Done (tree)**; Actions still **Not Go** |
| **G0** | Still **Partial / Not Go** (inventory deepened; clean-lab / Actions residual) |
| **G6** | Still **Not Go** (local pack ≠ release/ops Go) |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## How to re-run

```powershell
# From repo root — safe, no push
powershell -NoProfile -File docs/release/g6_actions_local_canary.ps1

cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_g6_actions_local_canary -v
```

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No invented Actions green/red URLs  
- Desktop-release reds are **not** F20 CI canary  
- F13/F24 residuals unchanged
