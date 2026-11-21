# Wave32 — G6 / S5 synthetic install drills

**Date:** 2026-11-19  
**Tree:** `D:\JARVIS` dirty main (leap not committed)  
**Verdict:** Maximum honest **synthetic** packaged install/upgrade/uninstall drills **Done (tree)**. **G6 / S5 remain Not Go.** Do **not** claim true Tauri/NSIS installer E2E Go. Leap still **#1**.

## Goal

Close the strongest automated slice of Master Spec §23 Gate G6 (fresh install, first-run/no-model/offline, sidecar health, corrupt settings, existing-user upgrade, backup restore, uninstall/data-retention) that can run without a signed installer on a clean machine — beyond Wave24 G0 deepen + Wave26 packaging dry-run.

## What closed (synthetic)

| G6 criterion | Synthetic proof | Suite |
| --- | --- | --- |
| Fresh install | Empty `%AppData%\Prometheus` + `PROMETHEUS_PACKAGED=1` → seed defaults, mint strong token, `/health` + `/ready` handshake | `test_fresh_packaged_install_seeds_defaults_and_ready` |
| First-run / no-model / offline | No `llm-keys.json`, cloud key env cleared, no local model id; `/settings/runtime` keys all false; health still ok | `test_first_run_no_model_offline_keys_absent_but_health_ok` |
| Sidecar health | `/health` packaged + `/ready` token handshake on fresh + restored + upgraded dirs | same + backup/upgrade tests |
| Corrupt settings | Packaged data-dir corrupt YAML → last-good restore + repair flag + quarantine file | `test_corrupt_settings_recovers_last_good_under_packaged_data_dir` |
| Existing-user upgrade | Legacy `.secrets` + unstamped YAML → layout rename + schema stamp; token survives second boot | `test_existing_user_upgrade_stamp_survives_second_boot` (+ Wave24 G0 **6 OK**) |
| Backup restore | Filesystem backup → wipe live → restore preserves token + `USER.md` + `/ready` | `test_backup_restore_preserves_token_and_identity` |
| Uninstall / data-retention | Remove synthetic `ProgramFiles\Prometheus` leaves AppData; explicit purge deletes AppData; NSIS `DeleteAppDataCheckbox` still present | `test_uninstall_retains_user_data_until_explicit_purge` |

```text
cd backend
set PYTHONPATH=.
python -m unittest tests.test_g6_synthetic_install_drills -v
```

## Still open (honest residual — do not flip Go)

- Clean-machine install of `Prometheus_*_setup.exe` (Wave33 produced local ARM64 NSIS artifacts — see [`WAVE33-NSIS-LOCAL-BUILD.md`](WAVE33-NSIS-LOCAL-BUILD.md); still not a clean-machine E2E)  
- Upgrade over prior real `%APPDATA%\Prometheus` via Tauri updater / reinstall  
- Authenticode / SmartScreen + SBOM / supply-chain production review  
- Model-download E2E under packaged offline→online  
- On-call runbook owners + observed SLO/error budgets  
- Advertised OS/arch cells (`g6_install_upgrade_uninstall` claim evidence stays **`attested: false`**)  
- True GUI / Armed desktop / NVDA packaged a11y after install  

## Gate honesty

| Gate | After Wave32 |
| --- | --- |
| **G6** | **Not Go** — synthetic drills Done (tree); true installer/signed/ops residual open |
| **S5** | **Not Go** — G6 adjacency still blocks advertise/claim; a11y/OS residuals unchanged |
| **G0** | **Partial / Not Go** — synthetic upgrade + Wave32 drills deepen data-dir proof; installer E2E residual unchanged |
| **S0–S5** | **all Not Go** |
| **Leap** | still **#1** (awaiting user yes) |

## Related

- Wave24 G0 deepen: `g0-evidence.md` Slice D (`test_g0_clean_clone_upgrade` **6 OK**)  
- Wave26 packaging dry-run: `f28-packaging-dry-run.md` (`test_f28_packaging_dry_run` **6 OK**)  
- Post-leap Actions playbook: [`post-leap-actions-playbook.md`](post-leap-actions-playbook.md) · [`post_leap_actions.ps1`](post_leap_actions.ps1)  
