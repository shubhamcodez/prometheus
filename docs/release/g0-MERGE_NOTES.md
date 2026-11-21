# Merge notes — G0 static introspection (`fix/g0-introspection`)

## Worktree

| Field | Value |
| --- | --- |
| Path | `C:\Users\007sh\.cursor\worktrees\g0-introspection` |
| Branch | `fix/g0-introspection` |
| Base | `e0ef7f3` (`v 0.16 release` / 0.1.6 pin) |
| Siblings | `fix/g0-registry-closure`, `fix/g0-clean-clone-upgrade` |
| Do **not** | Commit or merge directly onto `main` without surgical review; do **not** bulk-unstage the Wave index on dirty main |

## What to merge

Prefer after registry-closure + clean-clone siblings (or fold their surfaces/docs if not yet on target).

```text
backend/surfaces/__init__.py
backend/surfaces/attestation.py
backend/surfaces/registry.py
backend/surfaces/introspection.py          # NEW
backend/tests/test_g0_introspection.py     # NEW
backend/tests/test_g0_surface_registry.py  # MAX_EXPLICIT_UNKNOWN=2; UNKNOWN allowlist
backend/tests/test_g0_clean_clone_upgrade.py  # copy introspection; UNKNOWN budget 2
docs/release/callable-surface-registry.yaml   # 322 rows; must_expand=false; 2 dynamic meta
docs/release/g0-coverage-report.json
docs/release/g0-introspection-report.json  # NEW
docs/release/g0-evidence.md
docs/release/g0-MERGE_NOTES.md             # this file
# Hand-merge only the G0 Partial / Not Go rows:
docs/release/s0-evidence.md
Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md
```

## Suggested surgical apply onto dirty main

Dirty `D:\JARVIS` already has Wave files staged. **Do not** `git reset` / bulk-unstage. Copy only Slice C deltas:

```powershell
$wt = "C:\Users\007sh\.cursor\worktrees\g0-introspection"
$main = "D:\JARVIS"
Copy-Item "$wt\backend\surfaces\introspection.py" "$main\backend\surfaces\" -Force
Copy-Item "$wt\backend\surfaces\__init__.py","$wt\backend\surfaces\attestation.py","$wt\backend\surfaces\registry.py" "$main\backend\surfaces\" -Force
Copy-Item "$wt\backend\tests\test_g0_introspection.py" "$main\backend\tests\" -Force
Copy-Item "$wt\backend\tests\test_g0_surface_registry.py","$wt\backend\tests\test_g0_clean_clone_upgrade.py" "$main\backend\tests\" -Force
Copy-Item "$wt\docs\release\callable-surface-registry.yaml","$wt\docs\release\g0-coverage-report.json","$wt\docs\release\g0-introspection-report.json" "$main\docs\release\" -Force
Copy-Item "$wt\docs\release\g0-evidence.md","$wt\docs\release\g0-MERGE_NOTES.md" "$main\docs\release\" -Force
# Hand-merge checklist + s0-evidence G0 rows (keep Not Go; introspection Partial).
```

After copy:

```powershell
cd D:\JARVIS\backend
$env:PYTHONPATH = "."
python -m unittest tests.test_g0_introspection tests.test_g0_surface_registry tests.test_g0_clean_clone_upgrade -v
```

Expected: introspection+registry **16 OK**; clean-clone suite **4 OK** (or skip only if deps missing).

## Conflicts to expect

- `docs/release/g0-evidence.md` / `g0-MERGE_NOTES.md` — take **this worktree** (introspection + installer residual).
- `docs/release/callable-surface-registry.yaml` — take this (322 rows; do not regress to UNKNOWN blanket or drop dynamic meta).
- `backend/tests/test_g0_surface_registry.py` — `MAX_EXPLICIT_UNKNOWN = 2`.
- Checklist / `s0-evidence.md` — merge G0 Partial wording; keep overall **Not Go**.

## Out of scope / do not claim

- G0 or S0 **Go**
- True signed installer / Tauri `%APPDATA%` upgrade E2E
- Per-tool attestation of all catalog / runtime MCP names
- Pinning workspace file-based slash command names
- Committing the 0.2.0 leap on `main`
- Bulk-unstage of Wave index on dirty main
