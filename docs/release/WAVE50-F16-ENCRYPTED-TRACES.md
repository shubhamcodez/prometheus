# Wave50 — F16 encrypted traces / checkpoints + retention

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave50-f16-encrypted-traces.json`](wave50-f16-encrypted-traces.json)  
**Tests:** `backend/tests/test_secrets_privacy.py` (**19 OK**, +5 Wave50)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted). Wave49 Actions local canary pack **not** re-done. Highest-value closable in-repo residual: **F16 encrypted traces retention** (Windows host; non-Windows vault still out of scope).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49 Actions remote | **No** (excluded / Not Go) |
| F16 non-Windows vault | **No** (this host is Windows) |
| F16 plaintext traces/checkpoints + retention | **Yes** |
| S1–S5 flag soak / attested pilot / advertise OS | **No** (excluded soaks/labs) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `observability/secure_persist.py` | **Done** — seal/unwrap envelopes, age prune |
| `PROMETHEUS_ENCRYPT_TRACES=1` | **Done** — opt-in; default plaintext |
| `PROMETHEUS_ENCRYPT_CHECKPOINTS=1` | **Done** — opt-in; restore/list unwrap |
| `PROMETHEUS_TRACE_RETENTION_DAYS` / `CHECKPOINT` (default 30; `0` disables) | **Done** — prune on rotate + API |
| `read_jsonl_records` unwrap for sealed lines | **Done** |
| Unit tests | **Done** — **19 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_secrets_privacy -v
# Ran 19 tests … OK
```

New coverage: sealed trace hides secrets on disk; prune drops old sealed+plain; retention `0` skips; sealed checkpoint restore/list; checkpoint age prune.

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- F16 **non-Windows vault** residual (software-obfuscation label remains when DPAPI/keychain unavailable)
- Encrypt defaults remain **off** (opt-in; no silent product-on)
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave50 |
| --- | --- |
| **F16** | Encrypted traces/checkpoints + retention **Done (tree)**; non-Windows vault residual remains (`Done (tree)*`) |
| **F13 / F24** | Unchanged **Partial** |
| **G0–G6** | Unchanged Not Go / G0 Partial |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No non-Windows keychain Done  
- Encrypt not product-default on  
- F13/F24 residuals unchanged
