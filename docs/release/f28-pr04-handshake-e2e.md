# F28 / PR-04 — packaged sidecar handshake E2E evidence (0.2.0)

**Date:** 2026-11-19  
**Worktree:** `C:\Users\007sh\.cursor\worktrees\f28-pr04-e2e-handshake`  
**Branch:** `fix/v5-f28-pr04-handshake-e2e`  
**Do not merge via dirty main leap-commit; cherry-pick / PR this branch.**

## Goal

Close the **Partial** on F28 / PR-04 by proving the authenticated `/ready` path:

1. **Fail closed** with no token / weak token  
2. **Succeed** with a strong loopback token and identity fields (product, protocol, launch nonce, data-root, build)  
3. **Reject** another local process on the port (TC-0410 / CG-018)

## What ran (automated)

| Suite | Command | Result (2026-11-19, this machine) |
| --- | --- | --- |
| Unit + TestClient | `python -m unittest tests.test_sidecar_handshake -v` | **12 OK** — payload, impostor verify, `/ready` 401→200 |
| Live process E2E | `python -m unittest tests.test_sidecar_handshake_e2e -v` | **3 OK** — sidecar spawn fail-closed / strong-token success; TC-0410 impostor reject; empty-token probe |

Live E2E details: spawns `prometheus_sidecar.py` on an ephemeral loopback port; asserts `/ready` **401** without token and with weak token; reads strong token from `<data>/secrets/prometheus-api-token`; `/ready` **200** + `verify_handshake`; shell probe accepts live sidecar and rejects impostors (`health_only` → `impostor_no_ready`, `ready_401` → `impostor_or_foreign_listener`, `ready_unauth` → identity fail).

Shell probe mirrors Tauri `wait_for_sidecar_ready` outcomes: `missing_api_token`, `impostor_or_foreign_listener`, `impostor_no_ready`, identity mismatch reasons from `auth.sidecar_handshake.verify_handshake`.

Packaged-mode env used in the live spawn: `PROMETHEUS_PACKAGED=1`, `PROMETHEUS_DATA_DIR` temp, `PROMETHEUS_LAUNCH_NONCE`, `PROMETHEUS_BUILD_VERSION=0.2.0`, `PORT=<ephemeral>`.

## Wave24 adjacency — synthetic packaged upgrade → `/ready` (G0∩F28)

Additional automated coverage (still **not** installer E2E):

| Suite | What | Result |
| --- | --- | --- |
| `tests.test_g0_clean_clone_upgrade` | Legacy `.secrets` layout upgrade, then TestClient `/ready` 401→200 + `verify_handshake` under `PROMETHEUS_PACKAGED=1` | **OK** (part of **6 OK** G0 suite) |

See `docs/release/g0-evidence.md` Slice D. This deepens the synthetic packaged data-dir fixture; it does **not** close the Tauri installer residual below.

## Wave26 adjacency — packaging dry-run (not installer Go)

Additional automated coverage (still **not** installer E2E):

| Suite | What | Result |
| --- | --- | --- |
| `tests.test_f28_packaging_dry_run` | Tauri `0.2.0` conf + NSIS assets + sidecar spec + local binary inventory + optional `cargo check` | **6 OK** on this machine |

See [`f28-packaging-dry-run.md`](f28-packaging-dry-run.md). Deepens packaging surface honesty; does **not** close the Tauri installer residual below.

## Residual (true packaged Tauri E2E)

**Not run in this environment:**

- Signed / PyInstaller `prometheus-backend` sidecar binary under a Tauri release build  
- Full `tauri::run` GUI setup that calls `spawn_packaged_backend` + `wait_for_sidecar_ready` against port **8000**  
- Installer first-run with real `%APPDATA%\Prometheus` while a hostile process already owns `:8000`
- Full `scripts/build-windows.ps1` / NSIS publish as a release-job artifact (Wave26 dry-run inventory only)

**Why:** no signed installer artifact / CI-packaged sidecar in this worktree pass; GUI Tauri harness is out of scope for headless unittest.

**Mitigation already in tree:** `src-tauri/src/lib.rs` performs authenticated `/ready` (not TCP-only) unless `PROMETHEUS_SIDECAR_TCP_READY=1` (dev escape hatch). Live Python E2E covers the same decision table the Rust shell uses. Synthetic G0 upgrade → `/ready` covers layout migration + identity on TestClient only.

**Follow-up to fully close residual:** add a release-job step that launches the packaged app (or a headless harness calling the same Rust helpers) with a deliberately bound impostor on `:8000` and asserts the handshake error path / user-visible failure.

## Files (this branch)

| Path | Role |
| --- | --- |
| `backend/auth/sidecar_handshake.py` | Identity payload + `verify_handshake` |
| `backend/auth/local_token.py` | Strong-token mint/verify, origin allow-list |
| `backend/prometheus_sidecar.py` | Packaged entry (localhost bind, data-dir prep) |
| `backend/main.py` | `GET /ready` + foreign-origin fail-closed |
| `backend/tools/product_asks.py` | `/ready` not token-exempt |
| `src-tauri/src/lib.rs` | Tauri authenticated readiness |
| `backend/tests/test_sidecar_handshake.py` | Unit / TestClient |
| `backend/tests/test_sidecar_handshake_e2e.py` | Live process + impostor E2E |
| `docs/release/f28-pr04-handshake-e2e.md` | This evidence note |

## Merge notes

1. Foundations may already be staged on dirty `main` from an earlier PR-04 pass — **prefer merging this branch** (or cherry-picking its E2E + docs) rather than leap-committing the whole dirty tree.  
2. Conflict hotspots: `backend/main.py` (`/ready`, origin gate), `src-tauri/src/lib.rs`, `backend/auth/local_token.py`.  
3. After merge, re-run both unittest modules with the repo Poetry interpreter.  
4. Checklist / S0: mark F28 / PR-04 **Done (tree)** for handshake evidence; keep **residual** line for installer-Tauri E2E until a release job covers it. G1 remains blocked on other items (PR-05 flag-off, S0 commit hygiene).
