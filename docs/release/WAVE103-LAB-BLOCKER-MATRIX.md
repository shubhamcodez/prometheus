# Wave103 — Lab-blocker matrix (S0 / S3 / F13 / F24 probes)

**Date:** 2026-11-21  
**Tree:** `D:\JARVIS` · branch `main` · HEAD at wave start `e9db10c` (post-Wave102)  
**Host:** Windows **ARM64** · Medium IL · ~8.0 GB available RAM  
**Kind:** Real lab probes only — **no** fake S0–S5 Go  
**Companion JSON:** [`wave103-lab-blocker-matrix.json`](wave103-lab-blocker-matrix.json)

## Verdict

Every Wave103 lab probe **hard-stopped** on this machine. In-repo product work remains exhausted (Wave102 stop-line holds). F13/F24 stay **Partial**. **S0–S5 all Not Go.** Goal **not** complete.

| Probe | Outcome | Gate impact |
| --- | --- | --- |
| Clean-lab / installer E2E | **Hard-stop** — no Hyper-V / Sandbox / Docker / healthy WSL2 | S0 / G0 / G6 Not Go |
| F13 x64 / ship residual | **Partial kept** — tiny x64 rustc OK; full NSIS/PyInstaller **not** re-attempted (Wave46 hard-stop; RAM not clearly ≫ OOM class); no `*x64-setup.exe` | F13 Partial |
| F24 elevated firewall | **Hard-stop** — DevAdmin exit 3; DryRun non-elevated; ScheduledTask Highest Access Denied; UAC RunAs canceled | F24 Partial |
| F24 Landlock | **Hard-stop** — WSL2 Ubuntu VHDX missing (`ERROR_FILE_NOT_FOUND`) | F24 Partial |
| F24 Seatbelt | **Hard-stop** — host not Darwin | F24 Partial |
| S3 live Playwright / desktop / Google | **Hard-stop** — local Chromium headless OK ≠ product live E2E; desktop not Armed; no Google OAuth token; no isolated desktop VM | S3 Not Go |
| S4 human attest | **Not attempted** (do not fake) | S4 Not Go |
| S5 advertise labs | **Not flipped** (prep Done tree only) | S5 Not Go |

## Machine capabilities (evidenced)

| Capability | Result | Exact command / check |
| --- | --- | --- |
| Arch | `ARM64` / `aarch64-pc-windows-msvc` | `$env:PROCESSOR_ARCHITECTURE`; `rustc -vV` |
| Integrity | **Medium** | `whoami /groups` → Medium Mandatory |
| Available RAM | **~8.036 GB** | `Get-Counter '\Memory\Available MBytes'` |
| Hyper-V `Get-VM` | **Unavailable** | `Get-Command Get-VM` → absent; `vmms` absent |
| Hyper-V feature query | Elevation required | `Get-WindowsOptionalFeature … Microsoft-Hyper-V-All` → elevation error |
| Windows Sandbox | **Unavailable** | `WindowsSandbox.exe` absent; feature query needs elevation |
| Docker | **Unavailable** | `docker` not on PATH |
| WSL2 | **Listed but broken** | `wsl -l -v` shows Ubuntu Stopped; `wsl -e true` → `MountVhd/HCS/ERROR_FILE_NOT_FOUND` (missing `ext4.vhdx`) |
| Staged Chromium | Present **AMD64** PE | `src-tauri/resources/browsers/chromium/chrome.exe` |
| x64 Rust target | Installed | `rustup target list --installed` includes `x86_64-pc-windows-msvc` |
| x64 NSIS artifact | **Absent** | no `releases/*x64*` |
| Desktop Armed | **False** | `hitl.is_desktop_armed()` |
| Google OAuth in data secrets | **Absent** | probed `user_data/secrets` + `%APPDATA%\Prometheus\secrets` |

Evidence: [`wave103-lab-capabilities.json`](wave103-lab-capabilities.json) · [`wave103-ram.json`](wave103-ram.json)

## Probe results

### 1) Clean-lab / installer E2E — hard-stop

No isolation host can run. Therefore **true** clean-machine installer E2E cannot start (not a soft skip).

Failed / unavailable checks:

```text
Get-Command Get-VM                          → unavailable
Get-Service vmms                            → absent
Get-Command WindowsSandbox.exe              → absent
Get-Command docker                          → absent
wsl -e true                                 → ERROR_FILE_NOT_FOUND (ext4.vhdx)
```

ARM64 `Prometheus_0.2.0_arm64-setup.exe` exists from prior waves; that is **local** NSIS, not clean-lab E2E.

### 2) F13 — ship path present; x64 still Partial

| Step | Result |
| --- | --- |
| Installer Chromium ship scripts | Present (`stage-packaged-chromium.ps1`, `build-windows.ps1`) |
| Staged chrome PE | AMD64 |
| Tiny `rustc --target x86_64-pc-windows-msvc` hello | **OK** (`wave103-x64-ok`, PE `0x8664`) |
| Full `build-windows.ps1 -Arch x64` | **Not re-attempted** — available ~8.0 GB not clearly ≫ Wave46 WoA OOM (~5.5 GB free during Analysis); Wave46 hard-stop kept |
| `Prometheus_*_x64-setup.exe` | **None** |
| Stale Oct-21 x64 sidecar | Still present; empty FileVersion — **not** a 0.2.0 ship candidate |

Evidence: [`wave103-f13-x64-ship-probe.json`](wave103-f13-x64-ship-probe.json) · prior [`WAVE46-F13-X64-HARD-STOP.md`](WAVE46-F13-X64-HARD-STOP.md)

### 3) F24 — elevate / Landlock / Seatbelt hard-stops

| Command | Result |
| --- | --- |
| `arm-f24-elevated-firewall.ps1 -DevAdmin -Prove` | **exit 3** — `dev-admin refused: not elevated` |
| `arm-f24-elevated-firewall.ps1 -DryRun -NoElevate` | **exit 3** — dry-run only; elevated=False |
| `Register-ScheduledTask -RunLevel Highest` | **Access is denied** |
| `Start-Process -Verb RunAs` (15s) | **Canceled by the user** / UAC not granted |
| `wsl … tools/landlock_prove.sh` | VHDX missing — cannot compile/run Landlock |
| `tools/seatbelt_prove.sh` | Not Darwin |

Synthetic foundations still green this wave: AppContainer / elevated-firewall / landlock-seatbelt / clean-machine-isolation unittests **23 ran, OK (1 skipped)**.

Evidence: [`wave103-f24-elevated-firewall-devadmin.json`](wave103-f24-elevated-firewall-devadmin.json) · [`wave103-f24-elevated-firewall-dryrun.json`](wave103-f24-elevated-firewall-dryrun.json) · [`wave103-f24-uac-runas.json`](wave103-f24-uac-runas.json) · [`wave103-f24-scheduled-highest.json`](wave103-f24-scheduled-highest.json) · [`wave103-f24-landlock-prove.json`](wave103-f24-landlock-prove.json) · [`wave103-f24-seatbelt-prove.json`](wave103-f24-seatbelt-prove.json) · [`wave103-f24-unittest-result.json`](wave103-f24-unittest-result.json)

### 4) S3 live — hard-stop (do not claim Go)

| Check | Result |
| --- | --- |
| Playwright import | OK |
| Local Chromium headless `set_content` | OK (`wave103-s3`) |
| Product live Playwright E2E module | **None** |
| Desktop Armed | **False** |
| Live Google OAuth token | **Absent** |
| Isolated desktop VM | **Unavailable** (same as clean-lab hosts) |

Local Chromium headless ≠ Spec S3 Go (live product Playwright / isolated desktop / live Google).

Evidence: [`wave103-s3-live-probe.json`](wave103-s3-live-probe.json)

### 5) Explicit non-claims

- No S0–S5 Go  
- No F13/F24 Done  
- No shipping defaults flip (Wave102 Spec opt-in stands)  
- No human attest / advertise OS flip  
- No invented Landlock / Seatbelt / elevated firewall Done  
- Goal **not** complete  

## Gate honesty (after Wave103)

| Gate | Status |
| --- | --- |
| **S0** | **Not Go** — clean-lab installer E2E hard-stopped |
| **S1** | **Not Go** (unchanged; Spec opt-in) |
| **S2** | **Not Go** (live Google residual) |
| **S3** | **Not Go** — live labs hard-stopped |
| **S4** | **Not Go** — human attest not faked |
| **S5** | **Not Go** — prep Done (tree); advertise/x64/clean-lab open |
| **F13** | **Partial** |
| **F24** | **Partial** |
| **Goal complete?** | **No** |

## Remaining blockers (ranked)

1. True clean-lab VM / Sandbox / healthy WSL2 / Docker installer E2E (+ production EV/OV)  
2. Native windows-x64 builder (or substantially more free RAM + proven WoA freeze)  
3. Elevated Windows image for live firewall arm+prove; Linux host for Landlock; macOS for Seatbelt  
4. S3 live Playwright product E2E + isolated desktop VM + live Google  
5. S4 human-attested pilot  
6. S5 advertise OS / x64 / claim eligibility labs  
7. Optional canary: shipping product-defaults-on (not Spec-required)

## Operator next step

Provide an out-of-band lab host with at least one of: Hyper-V VM, Windows Sandbox, healthy WSL2, Docker, native x64 builder, elevated admin consent, Linux Landlock host, or macOS Seatbelt host — then re-run the matching probe from this matrix.
