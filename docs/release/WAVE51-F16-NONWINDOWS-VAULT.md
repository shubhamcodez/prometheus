# Wave51 — F16 non-Windows encrypted app vault

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Companion JSON:** [`wave51-f16-nonwindows-vault.json`](wave51-f16-nonwindows-vault.json)  
**Tests:** `backend/tests/test_secrets_privacy.py` (**22 OK**, +3 Wave51)

## Audit choice

F13/F24 left **Partial** (lab residuals accepted; excluded). Wave49–50 packs **not** re-done. Highest-value closable in-repo residual: **F16 non-Windows vault** (Master Spec §13.4 / platform matrix: keychain **or** encrypted app vault; key outside `data_root()`).

| Candidate | Closable in-repo this wave? |
| --- | --- |
| F13 / F24 lab | **No** (excluded) |
| Wave49 Actions / Wave50 encrypt redo | **No** (excluded) |
| F16 non-Windows vault | **Yes** (unit-proven via linux-platform mocks + temp vault dir) |
| S1–S5 flag soak / attested pilot / advertise OS | **No** (excluded soaks/labs) |
| Leap commit | **No** (awaits **“yes, commit the leap”**) |

## What closed (tree)

| Piece | Status |
| --- | --- |
| `auth/secret_box.py` `ALG_VAULT` (`vault-hmac-sha256`) | **Done** |
| Wrapping key outside `data_root()` | **Done** — `PROMETHEUS_VAULT_DIR` or XDG / Application Support / LocalAppData defaults |
| Refuse vault under `data_root()` | **Done** — falls through to labeled software-obfuscation |
| Seal order | DPAPI → keychain → **vault** → software KDF |
| Unit tests | **Done** — **22 OK** |

## Test results

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_secrets_privacy -v
# Ran 22 tests … OK
```

New coverage: vault roundtrip with key outside data_root; vault dir refuses under data_root; linux default vault path under `XDG_DATA_HOME`.

## Still open (honest — do not flip Go)

- Leap commit (**#1**) — awaiting **“yes, commit the leap”**
- Live Darwin `security` / Linux `secret-tool` keychain on real non-Windows hosts (best-effort; vault is the durable fallback)
- Software-KDF remains last-resort when vault unwritable / misconfigured under data_root
- F13/F24 lab residuals unchanged Partial
- Actions remote / S0–S5 gates still **Not Go**

## Gate honesty

| Gate | After Wave51 |
| --- | --- |
| **F16** | Encrypted traces/checkpoints + retention (Wave50) **and** non-Windows app vault **Done (tree)** — drop `*` residual |
| **F13 / F24** | Unchanged **Partial** |
| **G0–G6** | Unchanged Not Go / G0 Partial |
| **S0–S5** | **All Not Go** (do not fake Go) |
| **Leap** | Still **#1** — **not** committed / **not** pushed |

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 / G0 / G6 Go  
- No live macOS/Linux keychain host prove  
- F13/F24 residuals unchanged  
- Vault is a local file outside data_root — **not** a hardware root of trust
