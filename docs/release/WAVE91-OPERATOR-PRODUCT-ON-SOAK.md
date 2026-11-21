# Wave91 — Operator product-on soak runner (+ Actions remote-gap honesty)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave91-operator-product-on-soak.json`](wave91-operator-product-on-soak.json)  
**Runner:** [`operator_product_on_soak.ps1`](operator_product_on_soak.ps1) · `runtime/operator_product_on_soak.py`  
**Tests:** `backend/tests/test_operator_product_on_soak.py` (**8 OK**) + Wave49 `test_g6_actions_local_canary` (**7 OK**) + Wave88 `test_s1_s2_product_flag_soak` (**8 OK**) → **23 OK** focused

## Audit choice

Wave90 named Actions remote (`ci.yml` absent remotely; success_count=0) as Go-blocker **#2**. Verified in-tree:

| Claim | Result |
| --- | --- |
| `.github/workflows/ci.yml` missing locally? | **No** — present, **154** lines, staged (`A`) |
| Incomplete vs G6/F20 / Wave49? | **No** — 4 jobs + `break_canary` + `PROMETHEUS_CI_CANARY_BREAK`; canary tests **7 OK** |
| Remote green / success_count>0? | **Still No** — requires leap + push (not closable pre-leap) |

Per Wave91 rule **#4**: do **not** invent Actions busywork. Highest closable in-repo gate that still moves S1/S2: **operator product-on soak runner** (isolated `PROMETHEUS_DATA_DIR` + env; **no** shipping defaults-on).

## Why Actions was not re-touched

`ci.yml` is already **Done (tree)** and aligned with `post_leap_actions.ps1` / playbook / Wave49 canary pack. Remote absence is leap-gated. Re-editing the workflow would not raise `success_count`.

## What closed (tree)

| Piece | Status |
| --- | --- |
| Verify Wave90 Actions claim | **Done** — local complete + staged; remote still Not Go |
| `runtime/operator_product_on_soak.py` | **Done** — isolated DATA_DIR + env-arm; refuses `user_data` / AppData Prometheus |
| `docs/release/operator_product_on_soak.ps1` | **Done** — safe no-op without `-Execute` |
| Unit tests | **Done** — **8 OK** |
| Checklist / overlay honesty | **Done** — workflow Done (tree); remote green Not Go; soak runner Done (tree); shipping product-on still open |
| Shipping yaml defaults-on | **Not done** (forbidden / operator decision) |
| Leap / push / Actions green+red | **Not done** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_operator_product_on_soak tests.test_g6_actions_local_canary tests.test_s1_s2_product_flag_soak -q
# Ran 23 tests … OK

# Operator script (isolated temp DATA_DIR):
powershell -NoProfile -File docs/release/operator_product_on_soak.ps1 -Execute
# exit 0; report docs/release/operator-product-on-soak-last.json
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Actions remote green + deliberate-red (`post_leap_actions.ps1 -Execute`) — Go-blocker **#2**
- Shipping / product-yaml defaults-on decision (runner ≠ product-default-on)
- S4 human-attested pilot; F13/F24 clean-lab / elevated / Landlock / Seatbelt
- S0–S5 remain **Not Go**

## Gate honesty

| Gate | After Wave91 |
| --- | --- |
| **F20 / G6 Actions local** | Unchanged **Done (tree)**; remote still **Not Go** |
| **S1 / S2** | Operator soak **runner** **Done (tree)**; shipping product-on open; gates **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No Actions `success_count>0` / invented green-red URLs  
- No shipping product-defaults-on  
- `ci.yml` **not** re-edited this wave (already complete)  
