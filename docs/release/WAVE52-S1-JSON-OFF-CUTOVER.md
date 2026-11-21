# Wave52 — S1 JSON-off task-store cutover foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave52-s1-json-off-cutover.json`](wave52-s1-json-off-cutover.json)  
**Tests:** `backend/tests/test_s1_json_off_cutover.py` (**8 OK**) + regression `test_s1_product_writer_cutover` (**9 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–51 packs **not** re-done. Highest-value closable in-repo residual: **S1 JSON-off cutover** (explicit residual after Wave20 product writer dual-write — SQLite-only / stop `tasks.json` writes not claimed).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–51 redo | **No** (excluded) |
| S1 JSON-off cutover foundations | **Yes** (opt-in flag default **off**; unit-proven) |
| S1–S5 flag product-on soak / attested pilot / advertise OS | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.task_store_json_off` / `PROMETHEUS_TASK_STORE_JSON_OFF` | **Done** — default **off** |
| Fail-closed without `task_store_sqlite` | **Done** |
| `legacy.product` full product blob in AdmissionStore spec | **Done** |
| `product_task_from_spec` / `list_legacy_mirrored_tasks` | **Done** |
| Product reads/writes skip `tasks.json` when json_off armed | **Done** |
| Unit tests | **Done** — **8 OK** (+ Wave20 **9 OK** regression) |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_json_off_cutover tests.test_s1_product_writer_cutover -v
# Ran 17 tests … OK
```

Coverage: defaults off; env override; fail-closed without sqlite; dual-write still writes JSON; json_off create skips JSON; cache-clear roundtrip; update/transition persist; `legacy.product` helper.

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Conversation-outbox / effect-ledger / chat JSONL JSON-off not in this slice
- Existing `tasks.json` files are **not** deleted when the flag is armed
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave52 |
| --- | --- |
| **S1** | JSON-off cutover foundations **Done (tree)**; gate still **Not Go** (leap/Actions + product-on soak) |
| **F13 / F24** | Unchanged **Partial** |
| **F16** | Unchanged **Done (tree)** (Wave50–51) |
| **G0–G6** | Unchanged Not Go / G0 Partial |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for sqlite or json_off  
- F13/F24 residuals unchanged  
- JSON-off is opt-in dual-path foundations — **not** an operator soak
