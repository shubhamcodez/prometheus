# Wave105 — Lab re-verify + S0–S5 matrix (2026-12-01)

**Date:** 2026-12-01  
**Tree:** `D:\JARVIS` · branch `main` · HEAD `509b6c54e9795550f8723e2e28905dc815e7c5b9` (`509b6c5`, Wave104 tip)  
**Host:** Windows **ARM64** · Medium IL · ~1.3–2.2 GB available RAM during probes  
**Kind:** Re-verify after Wave103/104 — **no** fake S0–S5 Go  
**Companion JSON:** [`wave105-lab-blocker-matrix.json`](wave105-lab-blocker-matrix.json)

## Verdict

Labs remain the gate. One in-repo closable landed: **arm64 0.2.0 installer SHA256 + updater `.sig` attestation** (matches Wave104; S5 prep only). `graphcast` WSL2 is newly healthy (compile/run Landlock tools), but **Landlock enforcement still fails** (`deny_after=0`). Elevate / clean-lab / x64 / S3 live / S4 attest / S5 advertise stay open. **S0–S5 all Not Go.** Goal **not** complete.

| Probe | Outcome | Gate impact |
| --- | --- | --- |
| Actions on tip `509b6c5` | **Unverified this wave** — bundled `gh` present but **not logged in**; private API 404; ConnectScm timed out | Keep Wave99/100 CI-unblock Go historically; **tip green not reconfirmed** |
| Clean-lab / installer E2E | **Hard-stop** — no Hyper-V / Sandbox / Docker; Ubuntu VHDX still missing; free RAM too low for safe NSIS re-smoke | S0 / G0 / G6 Not Go |
| Arm64 release attestation | **Closed (prep)** — 4 installers SHA256 match Wave104; all `.sig` 424B present | S5 prep only — **not** S5 Go |
| F13 x64 | **Partial kept** — free RAM ~1–2 GB ≪ Wave46 OOM class; no `*x64-setup.exe` | F13 Partial |
| F24 elevated firewall | **Hard-stop** — DevAdmin exit 3; DryRun non-elevated | F24 Partial |
| F24 Landlock | **Not proved** — `graphcast` WSL2 healthy; CRLF fix lets `landlock_prove.sh` run; compile OK; enforce fails | F24 Partial |
| F24 Seatbelt | **Hard-stop** — host not Darwin | F24 Partial |
| S3 live | **Hard-stop** — `desktop_armed: false`; no Google OAuth secret; no isolated VM | S3 Not Go |
| S4 human attest | **Not attempted** | S4 Not Go |
| S5 advertise | **Not flipped** — attestation prep only | S5 Not Go |

## What changed since Wave103 / Wave104

| Item | Wave103 (2026-11-21) | Wave104 | Wave105 (today) |
| --- | --- | --- | --- |
| HEAD | `e9db10c` start | build on `48d1e05`; evidence `509b6c5` | tip still `509b6c5` (clean tree aside Wave105 edits) |
| Arm64 NSIS in `releases/` | prior local | **Built** user+admin + versioned copies | **Re-hashed:** SHA256 match; versioned `.sig` present |
| WSL | Ubuntu listed; VHDX missing | (unchanged) | Ubuntu VHDX **still missing**; **`graphcast` distro healthy** (uname/gcc OK) |
| Landlock | hard-stop (no WSL) | — | Script CRLF fixed; runs on graphcast; **`proved: false`** |
| Free RAM | ~8 GB | ~6.8–8 GB at build | **~1.3–2.2 GB** during probes |
| Actions tip | Wave99/100 green URLs | push implied CI | **Cannot reconfirm tip** (`gh auth` missing) |
| Checklist / Overlay | As-of Wave103 | Wave104 **not linked** | Drift closed — Wave104/105 linked; S0–S5 stay Not Go |

## Machine capabilities (evidenced)

| Capability | Result |
| --- | --- |
| Arch | `ARM64` / `aarch64-pc-windows-msvc` |
| Integrity | **Medium** |
| Available RAM | **~1.3–2.2 GB** (total ~31.6 GB) |
| Hyper-V `Get-VM` / `vmms` | Unavailable / absent |
| Windows Sandbox | `WindowsSandbox.exe` absent |
| Docker | Not on PATH |
| WSL Ubuntu | Listed Stopped; **ext4.vhdx missing** |
| WSL `graphcast` | **Healthy** — `wsl -d graphcast -e true` exit 0; Linux 5.15.167.4 aarch64; gcc/cc present |
| x64 NSIS | **Absent** |
| Desktop Armed | **false** (config) |
| Google OAuth in secrets | **Absent** (only `prometheus-api-token`) |

Evidence: [`wave105-lab-capabilities.json`](wave105-lab-capabilities.json)

## Closable this wave

### 1) Arm64 installer attestation (S5 prep) — Done

| Artifact | Bytes | SHA256 matches Wave104 | `.sig` |
| --- | ---: | --- | --- |
| `Prometheus_0.2.0_arm64-setup.exe` | 315748683 | yes | 424 |
| `Prometheus_0.2.0_arm64-setup-admin.exe` | 315812132 | yes | 424 |
| `…-48d1e05-20261121.exe` (user+admin) | same | yes | 424 |

Updater minisign ≠ Authenticode/SmartScreen. **Does not** claim S5 Go or clean-lab Go.

Evidence: [`wave105-arm64-installer-attestation.json`](wave105-arm64-installer-attestation.json)

### 2) `tools/landlock_prove.sh` CRLF → LF

Script previously failed under bash (`set: pipefail` / `invalid option name` from `CRLF`). Converted to LF; script now executes on `graphcast`.

### 3) Checklist / Overlay drift

Wave104 release-build + Wave105 matrix linked; as-of stamps moved to 2026-12-01 without flipping any S0–S5 tick.

## Lab probes that stayed hard-stop / Not Go

### Clean-lab / NSIS E2E

No isolation host. Free RAM too low to responsibly re-run Wave34-style isolated NSIS+sidecar smoke on this pass. Prior Wave34/35 local smokes remain Done (tree) ≠ clean-lab Go.

### F13

No x64 builder capacity (RAM). Partial kept.

### F24 elevate

```text
arm-f24-elevated-firewall.ps1 -DevAdmin -Prove  → exit 3 (not elevated)
arm-f24-elevated-firewall.ps1 -DryRun -NoElevate → exit 3 (elevated=False)
```

Evidence: [`wave105-f24-elevated-firewall.json`](wave105-f24-elevated-firewall.json)

### F24 Landlock

`graphcast` unblocks compile/run. Prove JSON: `proved: false` (`deny_after=0` — `/etc/passwd` still readable after `restrict_self`). **Not** Landlock Done.

Evidence: [`wave105-f24-landlock-graphcast.json`](wave105-f24-landlock-graphcast.json)

### S3 live

`desktop_armed: false`; no Google OAuth token; no isolated desktop VM.

Evidence: [`wave105-s3-live-probe.json`](wave105-s3-live-probe.json)

## Gate honesty (after Wave105)

| Gate | Status |
| --- | --- |
| **S0** | **Not Go** — clean-lab hard-stop; tip Actions unverified this wave |
| **S1** | **Not Go** (Spec opt-in; flags default off) |
| **S2** | **Not Go** (live Google residual) |
| **S3** | **Not Go** — live labs hard-stop |
| **S4** | **Not Go** — human attest not faked |
| **S5** | **Not Go** — arm64 artifact attestation + claim prep Done (tree); advertise/x64/clean-lab open |
| **F13** | **Partial** |
| **F24** | **Partial** (Landlock path improved, still not proved; elevate open) |
| **Goal complete?** | **No** |

## Remaining blockers (ranked)

1. True clean-lab VM / Sandbox / healthy isolation installer E2E (+ production EV/OV)  
2. Native windows-x64 builder (or much more free RAM + proven WoA freeze)  
3. Elevated Windows image for live firewall arm+prove; Landlock **enforcement** on a capable Linux/WSL kernel; macOS Seatbelt  
4. Re-auth `gh` / Actions tip green on `509b6c5`+  
5. S3 live Playwright product E2E + Armed desktop + live Google  
6. S4 human-attested pilot  
7. S5 advertise OS / x64 / claim eligibility  
8. Optional shipping product-defaults-on canary  

## Explicit non-claims

- No S0–S5 Go  
- No F13/F24 Done  
- No Landlock / Seatbelt / elevated firewall Done  
- No tip Actions green invented  
- No clean-lab installer Go from local attestation  
- Goal **not** complete — do **not** UpdateGoal complete  

## Operator next step

1. `gh auth login` (or Connect GitHub) and reconfirm Actions on tip.  
2. Provide out-of-band lab: Hyper-V/Sandbox/Docker, native x64, elevated admin, Landlock-capable kernel, or macOS Seatbelt — then re-run the matching probe.
