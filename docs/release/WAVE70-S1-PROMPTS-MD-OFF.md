# Wave70 — S1 prompts/identity markdown-off cutover foundations

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave70-s1-prompts-md-off.json`](wave70-s1-prompts-md-off.json)  
**Tests:** `backend/tests/test_s1_prompts_md_off.py` (**8 OK**) + regression `test_s1_prompts_sqlite` (**8 OK**) + `test_s1_task_events_jsonl_off` (**8 OK**)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–69 packs **not** re-done. Wave69 prompts/identity SQLite dual-write **Done (tree)**. Highest-value closable residual: **prompts markdown-off cutover** (explicit leftover after Wave69 — SQLite-primary identity reload / skip `identity/*.md` not claimed).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49–69 redo | **No** (excluded) |
| Prompts md-off cutover | **Yes** (opt-in flags default **off**; fail-closed without sqlite; unit-proven) |
| S4 I-08 cross-store lineage / attested pilot | **Deferred** (larger pack; not this wave) |
| S1–S5 flag product-on soak | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `config.prompts_md_off` / `PROMETHEUS_PROMPTS_MD_OFF` | **Done** — default **off**; fail-closed without sqlite |
| Skip `identity/*.md` when md_off armed | **Done** |
| SQLite-primary `read_identity` / `format_identity_for_prompt` | **Done** — ignores stale markdown |
| Inventory prompts md-off honesty | **Done** |
| Unit tests | **Done** — **8 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s1_prompts_md_off tests.test_s1_prompts_sqlite tests.test_s1_task_events_jsonl_off -v
# Ran 24 tests … OK
```

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Flag defaults remain **off** — operator soak / product-on decision separate
- Existing `identity/*.md` files are **not** deleted when the flag is armed
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave70 |
| --- | --- |
| **S1** | Prompts/identity markdown-off cutover foundations **Done (tree)**; gate still **Not Go** |
| **S2** | Unchanged — Wave53 effect-ledger JSONL-off **Done (tree)**; gate **Not Go** |
| **F13 / F24** | Unchanged **Partial** |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No product-default-on for prompts sqlite or md_off  
- F13/F24 residuals unchanged  
- Markdown-off is opt-in dual-path foundations — **not** an operator soak  
- Does **not** change `migration_004` import first-sha quarantine semantics
