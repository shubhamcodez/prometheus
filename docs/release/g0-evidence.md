# G0 baseline reproducibility — Prometheus 0.2.0 launch slice

| Field | Value |
| --- | --- |
| **Date** | 2026-11-19 (**Wave24** deepen + **Wave26** packaging dry-run + **Wave32** G6 synthetic + **Wave33** local NSIS) |
| **Worktree (introspection)** | `C:\Users\007sh\.cursor\worktrees\g0-introspection` (`fix/g0-introspection`) |
| **Worktree (registry)** | `C:\Users\007sh\.cursor\worktrees\g0-registry-closure` (`fix/g0-registry-closure`) |
| **Worktree (clean-clone / upgrade)** | `C:\Users\007sh\.cursor\worktrees\g0-clean-clone-upgrade` (`fix/g0-clean-clone-upgrade`) |
| **Inventory pin** | `e0ef7f39b3044726a1cd1e79b3c22f968d2ddb93` |
| **Verdict** | **Partial / Not Go** — registries + static introspection green; automated clean-clone / synthetic packaged data-dir upgrade (+ Wave24 idempotent layout + `/ready` handshake) green; Wave26 packaging dry-run inventory green (`test_f28_packaging_dry_run` **6 OK**); Wave32 G6 synthetic install drills green (`test_g6_synthetic_install_drills` **9 OK**); Wave33 local ARM64 NSIS publish green (`Prometheus_0.2.0_arm64-setup*.exe` on this host — [`WAVE33-NSIS-LOCAL-BUILD.md`](WAVE33-NSIS-LOCAL-BUILD.md)); **clean-machine install / Tauri upgrade E2E** still residual |

## What G0 requires (Master Spec §23)

- Pin commit; registries with owner / policy / test; migration outcome.
- One clean dev checkout and one representative packaged upgrade fixture (user data redacted or synthetic).
- Runtime / static introspection comparison vs version-controlled coverage registry (this slice).

## Slice A — Registry closure (prior)

`docs/release/callable-surface-registry.yaml` inventoried first-party surfaces with launch-critical owner/policy/test closed.

## Slice B — Clean-clone + packaged data-dir upgrade fixtures (prior)

See prior evidence: synthetic packaged data-dir upgrade + fresh registry materialization. **Installer / Tauri %APPDATA% E2E still residual.**

## Slice D — Wave24 synthetic upgrade deepen (dirty main)

Master Spec §23 G0 asks for **one** representative packaged upgrade fixture (synthetic / redacted). Slice B already met that floor. Wave24 deepens the same synthetic surface without claiming installer Go:

| Check | What it proves | Result |
| --- | --- | --- |
| Idempotent layout rename | `.secrets` / `.voice-logs` → `secrets` / `voice-logs`; second pass is a no-op; custom-agent stub preserved | **OK** |
| Strong token preserved | Legacy strong hex survives upgrade (weak all-`a` tokens are reminted by `is_strong_token`) | **OK** |
| G0∩F28 `/ready` after upgrade | TestClient `/health` + `/ready` 401→200 + `verify_handshake` under `PROMETHEUS_PACKAGED=1` on upgraded data-dir | **OK** |

```text
cd backend
set PYTHONPATH=.
python -m unittest tests.test_g0_clean_clone_upgrade -v
```

**Result (Wave24):** **6 OK** (was 4). Still **Not Go** for G0 overall — no signed installer / Tauri `%APPDATA%` upgrade E2E.

## Slice E — Wave26 packaging dry-run (dirty main)

| Check | What it proves | Result |
| --- | --- | --- |
| Tauri/NSIS/sidecar inventory | `0.2.0` conf, NSIS assets, PyInstaller spec, local sidecar binaries when present | **OK** |
| Optional `cargo check` | `src-tauri` compiles | **OK** (this machine) |

```text
cd backend && poetry run python -m unittest tests.test_f28_packaging_dry_run -v
```

See `docs/release/f28-packaging-dry-run.md`. **Does not** close installer upgrade E2E.

## Slice F — Wave33 local NSIS publish (dirty main)

| Check | What it proves | Result |
| --- | --- | --- |
| `build-windows.ps1 -Arch arm64 -Fast` | Local Tauri → NSIS current-user + admin + updater `.sig` at `0.2.0` | **OK** (after sandbox `CARGO_TARGET_DIR` fix) |
| PE + hash smoke | `Prometheus.exe` ProductVersion `0.2.0`; release SHA256 inventory | **OK** on this host |

See [`WAVE33-NSIS-LOCAL-BUILD.md`](WAVE33-NSIS-LOCAL-BUILD.md). **Does not** close clean-machine install/upgrade E2E.

## Slice C — Runtime / static introspection vs YAML (this worktree)

### What ran

| Check | What it proves | Suite | Result (2026-11-19) |
| --- | --- | --- | --- |
| Static inventory | FastAPI route decorators, `BUILTIN_SLASH`, Tauri invokes, skills, SWE tools, named tool modules | `surfaces.introspection.inventory_static_surfaces` | **320** on dirty-main sources; **295** on e0ef7f3 worktree sources |
| Diff vs YAML | Every static first-party surface must appear in registry; new route fails closed | `tests.test_g0_introspection` | **OK** (0 `static_missing_from_yaml`) |
| Dynamic MCP | Catalog prints **3449** tool names across **265** connectors; **626** connectors have no printed tools; runtime `list_tools` still expands further | reported only | **not fail-closed**; meta row `dynamic.mcp_runtime_tools` |
| File-based slash | `discover_commands` under `.agents/commands` (and peers) | fixture in `test_g0_introspection` | **not fail-closed**; meta row `dynamic.workspace_file_slash` |
| Registry validate | Launch-critical + silent UNKNOWN rules + 2 honest explicit_unknown | `tests.test_g0_surface_registry` | **OK** |

```text
cd backend
set PYTHONPATH=.
python -m unittest tests.test_g0_introspection tests.test_g0_surface_registry tests.test_g0_clean_clone_upgrade -v
```

**Combined result:** introspection + registry **16 OK**; clean-clone / upgrade suite **6 OK** (Wave24); `MAX_EXPLICIT_UNKNOWN=2`.

### Counts (post-introspection enrich)

| Metric | Count |
| --- | --- |
| Surfaces total | 331 (Wave93: +9 learning/assistance HTTP after static-introspection drift close) |
| `surface_attested` | 60 |
| `family_default` | 260 |
| `explicit_unknown` | 2 (dynamic MCP + workspace file slash only) |
| Launch-critical gaps | 0 |
| Catalog MCP tools (printed) | 3449 |
| Static missing from YAML (dirty main) | 0 |

Header flag: `must_expand_via_runtime_introspection: false` (static first-party closed). Dynamic meta residuals remain `explicit_unknown`.

Report artifacts: [`g0-introspection-report.json`](g0-introspection-report.json), [`g0-coverage-report.json`](g0-coverage-report.json).

### Gaps closed in this slice

- 25 dirty-main static surfaces that were absent from the prior 295-row YAML (personal/social, chat helpers, voice confirm/propose, improve promote/reject, `slash.spend`, readiness, settings repair/capability-gateway route, etc.) were **enriched into the registry**.
- Fail-closed unit: inventing `http.post.evil.unregistered` without a YAML row fails `validate_introspection`.

### Honest UNKNOWN (dynamic-only)

| surface_id | Why UNKNOWN |
| --- | --- |
| `dynamic.mcp_runtime_tools` | Tool names from enabled-plugin `list_tools` / partial catalog prints; default deny until `approve_mcp_tool`; gated by `skill.plugin-task` / `swe_tool.mcp_call` |
| `dynamic.workspace_file_slash` | Workspace-local markdown commands; names cannot be pinned in the release YAML |

## Slice F — Wave32 G6 synthetic install drills (dirty main)

Beyond Wave24 deepen: fresh packaged seed + `/ready`, first-run/no-model/offline keys-absent, corrupt→last-good, backup/restore, uninstall-retain vs purge, upgrade stamp second boot. Suite: `tests.test_g6_synthetic_install_drills` (**9 OK**). Evidence: [`WAVE32-G6-SYNTHETIC-INSTALL.md`](WAVE32-G6-SYNTHETIC-INSTALL.md).

**Still Not Go** for G0/G6 installer E2E — synthetic data-dir only.

## Residual — true packaged installer / Tauri upgrade E2E

**Still open (unchanged):** signed / NSIS (or MSI) install + upgrade over prior `%APPDATA%\Prometheus`; packaged sidecar `/health` after installer upgrade; full GUI smoke.

**Do not** declare G0 **Go** while this installer residual remains.

## Honesty rules used

- Owners are module ids — not invented people.
- Policies cite existing gates.
- Static introspection fails closed; dynamic MCP / file slash are reported, not invented as attested per-tool rows.
- Packaged upgrade in Slice B means synthetic data-dir + schema/layout migration — **not** a signed installer E2E.

## Code / docs landed (Slice C)

| Path | Role |
| --- | --- |
| `backend/surfaces/introspection.py` | Static inventory + diff + validate |
| `backend/surfaces/attestation.py` | Two explicit_unknown dynamic meta residuals |
| `backend/surfaces/registry.py` | Header note / `must_expand_via_runtime_introspection: false` |
| `backend/tests/test_g0_introspection.py` | Fail-closed + dynamic reporting |
| `backend/tests/test_g0_surface_registry.py` | Allow ≤2 honest UNKNOWN |
| `backend/tests/test_g0_clean_clone_upgrade.py` | Clean-clone + upgrade + Wave24 idempotent/`/ready` |
| `docs/release/callable-surface-registry.yaml` | +25 static + 2 dynamic meta |
| `docs/release/g0-introspection-report.json` | Diff artifact |
| `docs/release/g0-evidence.md` | This file |
| `docs/release/g0-MERGE_NOTES.md` | Surgical merge notes |

## Residuals (G0 still Not Go overall)

1. **True packaged installer / Tauri upgrade E2E** — residual.
2. **Dynamic MCP per-tool pinning** — intentional UNKNOWN meta (default deny).
3. **Workspace file-based slash pinning** — intentional UNKNOWN meta.
4. **`family_default` depth** — deepen to `surface_attested` as routes are audited.
5. **Leap commit / Actions** — unchanged S0 blockers.

## Gate row recommendation

| Gate | Status after this slice |
| --- | --- |
| **G0 Baseline reproducibility** | **Not Go** (Partial) — registries + static introspection + automated clean-clone / synthetic packaged data-dir upgrade (+ Wave24 `/ready` + Wave32 G6 drills) green; **installer upgrade residual** remains |
| **S0 Safe baseline** | **Not Go** — unchanged |

Do **not** declare G0 Go from this evidence alone.
