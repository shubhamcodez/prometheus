# Merge notes — F28 / PR-04 handshake E2E (`fix/v5-f28-pr04-handshake-e2e`)

## Worktree

- Path: `C:\Users\007sh\.cursor\worktrees\f28-pr04-e2e-handshake`
- Branch: `fix/v5-f28-pr04-handshake-e2e` (from `e0ef7f3`)
- Related foundations worktree (earlier): `C:\Users\007sh\.cursor\worktrees\pr04-f28-8f2639cb` (`pr04-f28-8f2639cb`)

**Do not commit these changes on dirty `main`.** Merge via PR / cherry-pick.

## Delivered

1. Ported PR-04 foundations onto an isolated branch (`sidecar_handshake`, `/ready`, Tauri verify, strong token, origin gate).
2. Added **live process E2E** `backend/tests/test_sidecar_handshake_e2e.py` (strongest feasible without signed installer).
3. Documented residual packaged-Tauri installer gap in `docs/release/f28-pr04-handshake-e2e.md`.

## Suggested merge order

1. If dirty `main` already has the same foundation files staged, take **only the delta** from this branch:
   - `backend/tests/test_sidecar_handshake_e2e.py` (new)
   - `docs/release/f28-pr04-handshake-e2e.md` (new)
   - `docs/release/f28-pr04-MERGE_NOTES.md` (new)
   - Reconcile any drift in `sidecar_handshake.py` / `lib.rs` / `main.py` `/ready` with this branch as source of truth for handshake behavior.
2. Else merge the whole branch (foundations + E2E).
3. Re-run:
   ```text
   cd backend
   python -m unittest tests.test_sidecar_handshake tests.test_sidecar_handshake_e2e
   ```
4. Update progress checklist: F28 / PR-04 → **Done (tree)** with residual “installer Tauri E2E”.

## Conflict hotspots

- `backend/main.py` — `/ready` route + `origin_allowed` middleware
- `src-tauri/src/lib.rs` — `wait_for_sidecar_ready`, `PROMETHEUS_SIDECAR_TCP_READY`
- `backend/auth/local_token.py` — `is_strong_token`, CORS origins
- `backend/tools/product_asks.py` — `/ready` not exempt

## Status claim after merge

| Item | Claim |
| --- | --- |
| Authenticated `/ready` | Done (code + unit + live E2E) |
| Fail closed w/o strong token | Done (unit + live E2E) |
| Wrong-process-on-port | Done (live impostor E2E + unit verify) |
| Packaged Tauri installer E2E | **Residual** — see evidence doc |
