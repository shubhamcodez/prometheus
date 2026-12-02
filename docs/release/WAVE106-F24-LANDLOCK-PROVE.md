# Wave106 — F24 Landlock enforcement prove on graphcast (2026-12-01)

**Date:** 2026-12-01  
**Tree:** `D:\JARVIS` · branch `main` · start HEAD `2d7792e` (Wave105 tip)  
**Host:** Windows ARM64 · WSL2 distro **`graphcast`** · kernel `5.15.167.4-microsoft-standard-WSL2` aarch64  
**Kind:** Prove Landlock **enforcement** (`deny_after` / `proved:true`) — no fake S0–S5 Go  
**Companion JSON:** [`wave106-f24-landlock-prove.json`](wave106-f24-landlock-prove.json)

## Verdict

**Landlock enforcement: proved** on `graphcast` WSL2 after fixing a wrong ABI bit in `tools/landlock_prove.c`.

| Item | Result |
| --- | --- |
| `proved` | **true** |
| `deny_after` | **-13** (`EACCES`) for `/etc/passwd` and a tmp deny file |
| `allow_after` | **0** (allow dir still readable) |
| `landlock_linux_done` | **true** |
| `tools/landlock_prove.sh` exit | **0** |
| Marker | `tools/landlock-prove-ok.marker` written |
| **F24 overall** | Still **Partial** (elevated firewall + Seatbelt open) |
| **F24 Landlock subsection** | **Done (lab)** on graphcast |
| **S0–S5** | All **Not Go** |
| **Goal complete?** | **No** |

## Root cause of Wave105 `deny_after=0`

Wave105 correctly observed compile/run on graphcast but **`proved:false`**. That was **not** a dead WSL Landlock LSM.

`tools/landlock_prove.c` used self-contained fallbacks (header not `#include`d) and defined:

```c
LANDLOCK_ACCESS_FS_READ_FILE (1ULL << 0)  /* WRONG — bit 0 is EXECUTE */
```

Kernel uapi (`/usr/include/linux/landlock.h` on graphcast):

| Symbol | Correct bit |
| --- | --- |
| `LANDLOCK_ACCESS_FS_EXECUTE` | `1ULL << 0` |
| `LANDLOCK_ACCESS_FS_WRITE_FILE` | `1ULL << 1` |
| `LANDLOCK_ACCESS_FS_READ_FILE` | `1ULL << 2` |
| `LANDLOCK_ACCESS_FS_READ_DIR` | `1ULL << 3` |

So `handled_access_fs` was effectively **EXECUTE | READ_DIR**, not **READ_FILE | READ_DIR**. `restrict_self` succeeded, but `open(..., O_RDONLY)` on `/etc/passwd` was never a handled access → `deny_after=0`.

## Fix

Corrected ABI v1 bit layout in `tools/landlock_prove.c`. Re-ran `bash tools/landlock_prove.sh` inside `wsl -d graphcast`.

## Kernel / lab snapshot (honest)

| Probe | Result |
| --- | --- |
| `CONFIG_SECURITY_LANDLOCK` | `y` |
| dmesg | `landlock: Up and running.` |
| ABI version syscall | **1** |
| `/sys/kernel/security` | **Unavailable** — cannot `mkdir` (`EPERM`); securityfs not mounted. Does **not** block syscall enforcement here |
| Ubuntu default VHDX | Still missing (not used this wave) |
| `gh` / tip Actions | **Not reconfirmed** (`gh` not on PATH / not logged in) — do not invent |

## Evidence artifacts

| Path | Role |
| --- | --- |
| [`wave106-f24-landlock-prove.json`](wave106-f24-landlock-prove.json) | Wave106 summary |
| [`wave48-f24-landlock-prove.json`](wave48-f24-landlock-prove.json) | Canonical prove-tool output slot (now `proved:true`) |
| `tools/landlock-prove-ok.marker` | Platform-guarantees marker |
| `test-artifacts/wave106-lab/` | Diag logs / fixed prove JSON copies |

## Gate honesty (after Wave106)

| Gate | Status |
| --- | --- |
| **S0–S5** | **Not Go** (unchanged) |
| **F13** | **Partial** (unchanged) |
| **F24** | **Partial** — Landlock lab **Done**; residual = **live elevated firewall** + **macOS Seatbelt** |
| **Goal complete?** | **No** — do **not** UpdateGoal complete |

## Explicit non-claims

- No F24 Done (elevate + Seatbelt remain)
- No S0–S5 Go
- No clean-lab / x64 / elevated / Seatbelt invented success
- No tip Actions green invented

## Operator next step

1. Elevated Windows image for live firewall arm+prove.  
2. macOS Seatbelt prove host.  
3. Clean-lab / x64 / S3 live / S4 attest / S5 advertise as before.  
4. Optional: `gh auth login` to reconfirm tip Actions.
