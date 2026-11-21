# Wave48 — F13 / F24 Partials: close what can still be closed for real

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Host:** Windows **ARM64**, agent token **Medium** (Administrators deny-only), free RAM ~6.1–6.9 GB  
**Companion JSON:** [`wave48-f13-f24-partials.json`](wave48-f13-f24-partials.json)

## Verdict

| Gate | After Wave48 | Exact residual |
| --- | --- | --- |
| **F13** | **Partial** | True clean-machine VM (Hyper-V / Windows Sandbox / Docker / healthy WSL2 all unavailable) / **native x64 builder** (Wave46 hard-stop kept; RAM not clearly >> ~5 GB) |
| **F24** | **Partial** | Live elevated arm+prove (UAC consent not granted; scheduled-task Highest Access Denied) / **Landlock Linux** (WSL2 VHDX missing) + **Seatbelt macOS** (not Darwin) |

**Authenticode residual closed (test-signed).** Production EV/OV remains out-of-band.  
Leap still **#1**. **S0–S5 all Not Go** (do not fake Go). **Leap not committed. Not pushed.**

## F13 — what closed / what stayed

| Piece | Status |
| --- | --- |
| Local Code Signing EKU test cert + PFX (CurrentUser) | **Done** — `CN=Prometheus Wave48 Test Code Signing`, EKU `1.3.6.1.5.5.7.3.3`, thumbprint `CB7CD381A9E0BB24944652057D1B30A8AB7EA033`; `scripts/new-test-codesign-cert.ps1` |
| Sign + verify chrome copy + sidecar copy | **Done** — `signtool verify /pa` exit 0; `Get-AuthenticodeSignature` **Status=Valid** |
| Production EV/OV Authenticode | **Out-of-band** (honest) |
| Clean-machine isolation hosts probe | **Done (tree)** — Hyper-V / Sandbox / Docker / WSL2 probed; **none ran** |
| True clean-lab REQUIRE_PIN smoke in isolation | **Not Done** — no isolation host |
| x64 | **Skipped** — free RAM ~6.1 GB not clearly >> Wave46 ~5 GB class |

Evidence: [`wave48-f13-authenticode.json`](wave48-f13-authenticode.json) · [`wave48-f13-clean-lab-hosts.json`](wave48-f13-clean-lab-hosts.json) · [`wave48-f13-x64-skip.json`](wave48-f13-x64-skip.json)

## F24 — what closed / what stayed

| Piece | Status |
| --- | --- |
| Elevated arm script + dial prove + DevAdmin path | **Done (tree)** — `-Prove` loopback OK / public deny; `-DevAdmin` fail-closed exit 3 when Medium IL |
| Live elevated arm+prove on this agent | **Blocked** — `Register-ScheduledTask -RunLevel Highest` → Access Denied `0x80070005`; `Start-Process -Verb RunAs` → UAC not granted within timeout |
| Landlock prove tools + `platform_guarantees` wiring | **Done (tree)** — `tools/landlock_prove.c` + `.sh`; detection via marker/evidence |
| Landlock Linux live prove | **Not Done** — WSL2 Ubuntu VHDX missing (`ERROR_FILE_NOT_FOUND`) |
| Seatbelt prove script | **Done (tree)** — `tools/seatbelt_prove.sh`; Windows host records explicit not-Darwin residual |
| Seatbelt macOS Done | **Not claimed** |

Evidence: [`wave48-f24-elevated-firewall-arm.json`](wave48-f24-elevated-firewall-arm.json) · [`wave48-f24-elevated-firewall-devadmin.json`](wave48-f24-elevated-firewall-devadmin.json) · [`wave48-f24-landlock-prove.json`](wave48-f24-landlock-prove.json) · [`wave48-f24-seatbelt-prove.json`](wave48-f24-seatbelt-prove.json)

## Suites

```text
cd backend
PYTHONPATH=. python -m unittest \
  tests.test_f13_authenticode \
  tests.test_f13_clean_machine_isolation \
  tests.test_f24_elevated_firewall \
  tests.test_f24_landlock_seatbelt_prove \
  tests.test_f24_os_process_sandbox -v
```

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 Go  
- No Landlock Linux Done / Seatbelt macOS Done  
- No live elevated firewall prove on this Medium-IL agent  
- No true clean-machine VM isolation run  
- No x64 NSIS on this ARM64 host  
- Authenticode is **test-signed only** (not EV/OV production)
