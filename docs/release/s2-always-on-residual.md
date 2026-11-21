# S2 always-on residual closeout (0.2.0)

**Date:** 2026-11-19  
**Verdict:** Named residuals **Done (tree)** (`test_s2_always_on_residual` **6 OK** + `test_always_on_agents` **39 OK**). **S2 gate remains Not Go** (leap commit, Actions, live Google reconcile still open).  
**Parent:** [`s2-evidence.md`](s2-evidence.md) · prior package [`s2-external-zero-dupe.md`](s2-external-zero-dupe.md)

## Spec Go criterion (slice)

Master Spec §20.2 S2 adjacency after simulated external zero-dupe:

- Always-on / inbox / outbox suite honesty
- Stale-worker reclaim tied to **chat-log exactly-once** (OUT-01 / AA-05)
- Unattended patch **stages only for approval** (AA-09 adjacency); ambient F06 deny stays

Simulated external zero-dupe remains the S2 Go package for external sends; this pack closes the always-on residual named in `s2-evidence.md`.

## What landed

| Piece | Path |
| --- | --- |
| Idempotent routine delivery | `custom_agents/scheduler.py` `_append_delivery` — `commit_turn_pair` only; no non-idempotent `append_chat_log` fallback |
| Unattended patch staging | `agents/unattended_patch.py` — `stage_unattended_coding_patch_for_approval` + ambient deny helper |
| Oracle suite | `backend/tests/test_s2_always_on_residual.py` **6 OK** |
| Always-on wall honesty | `tests.test_always_on_agents` **39 OK** (re-verified this pass; prior “residual fails” claim retired) |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Crash after chat append, before outbox `sent` | Reclaim → retry same `routine:<key>` → **one** user+assistant pair |
| `_append_delivery` source | No `append_chat_log` fallback |
| Ambient unattended live write | `admit_coding_patch_write` → `AuthorizationDenied`; live bytes unchanged |
| Schedule staging | `UnattendedPatchStaged` + pending approval; live unchanged until approve |
| Deny approval | Live tree stays clean |
| Stage without unattended scope | Denied |

## Verify

```text
cd backend
python -m unittest tests.test_s2_always_on_residual tests.test_always_on_agents tests.test_s2_external_zero_dupe tests.test_unattended_ceiling -q
```

Expected: **6 OK** + **39 OK** + **12 OK** + **7 OK**.

## Honest residuals (S2 still Not Go)

1. Leap commit + Actions reproducibility  
2. Live Google OAuth reconcile E2E (S3-adjacent; not required for simulated external Go)  
3. ~~Full SQLite WAL conversation outbox~~ — **foundations Done (tree)** (`test_s1_chat_memory_outbox_migration` **10 OK**; see [`s1-chat-memory-outbox-migration.md`](s1-chat-memory-outbox-migration.md); flag default **off**). ~~Effect-ledger product writer dual-path~~ — **foundations Done (tree)** (`test_s2_effect_ledger_writer` **9 OK**; see [`s2-effect-ledger-writer.md`](s2-effect-ledger-writer.md); flag default **off**; JSONL-off open).  
4. Broader AA-09 isolated candidate workspace product path beyond the staging helper

Do **not** declare S2 Go from this evidence alone.
