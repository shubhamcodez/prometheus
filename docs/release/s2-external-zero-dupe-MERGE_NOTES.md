# Merge notes — S2 external zero-dupe (`feat/v5-s2-external-zero-dupe`)

## Worktree

- Path: `C:\Users\007sh\.cursor\worktrees\s2-external-zero-dupe`
- Branch: `feat/v5-s2-external-zero-dupe` (from `e0ef7f3`)
- **Do not commit these changes on dirty `main`.** Merge via PR / cherry-pick / copy delta.

## Delivered (delta to take)

### New (prefer these as source of truth)

| File | Notes |
| --- | --- |
| `backend/runtime/effect_ledger.py` | ADR-06 intent/effect ledger (JSONL) |
| `backend/runtime/external_send.py` | At-most-once send + FakeProvider + scheduled tick |
| `backend/tests/test_s2_external_zero_dupe.py` | **12 OK** simulated zero-dupe suite |
| `docs/release/s2-external-zero-dupe.md` | Evidence + residual (live Google) |
| `docs/release/s2-external-zero-dupe-MERGE_NOTES.md` | This file |
| `docs/release/s2-evidence.md` | Updated: external-send row → **pass** (simulated) |

### Ported foundations (only if target lacks them)

This worktree also carries `backend/runtime/{effects,gateway,revocation,__init__}.py` and `backend/triggers/*` copied from dirty main so tests run on `e0ef7f3`. **If dirty main already has PR-05 runtime + F26 triggers, do not overwrite those from this branch** — take only the new ledger/send modules and fold exports into the existing `__init__.py`.

### Small product hook

`backend/agents/hitl.py` — `maybe_gate_google` wraps execute via `runtime.external_send.wrap_google_execute` so write ops with `idempotency_key` cannot double-send. Apply the same wrap on dirty main’s `maybe_gate_google` (approval path uses the wrapped callable too).

## Suggested merge order

1. Ensure PR-05 `runtime/` + F26 `triggers/` are already on the target tree.  
2. Copy **new** files listed above.  
3. Patch `runtime/__init__.py` exports to include ledger + external_send symbols (see worktree `__init__.py`).  
4. Patch `agents/hitl.py` `maybe_gate_google` as on this branch.  
5. Refresh `docs/release/s2-evidence.md` (or merge the external-send row).  
6. Re-run:
   ```text
   cd backend
   python -m unittest tests.test_s2_external_zero_dupe -q
   ```
   Expect **12 OK**. Optionally also `tests.test_f26_triggers` if present on target.

## Conflict hotspots

- `backend/runtime/__init__.py` — combine exports; keep gateway + ledger  
- `backend/agents/hitl.py` — `maybe_gate_google` only  
- `docs/release/s2-evidence.md` — preserve other rows; mark external-send **pass**

## Status claim after merge

| Item | Claim |
| --- | --- |
| Simulated zero-dupe Gmail/Calendar/social/MCP | **Done** (`test_s2_external_zero_dupe` 12 OK) |
| Ambiguous timeout → no blind retry | **Done** |
| Occurrence duplicate ticks | **Done** (`scheduled_send_tick`) |
| Live Google OAuth reconcile E2E | **Residual** — see `s2-external-zero-dupe.md` |
| Full S2 Go (always-on wall + leap) | **Still Partial** — external-send Go package alone does not close all S2 blockers |
