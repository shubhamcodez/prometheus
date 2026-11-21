# Wave47 — F13 / F24 Partials completed as far as this machine allows

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Host:** Windows **ARM64**, agent token **Medium** (not elevated), ~5.2 GB free RAM  
**Companion JSON:** [`wave47-f13-f24-partials.json`](wave47-f13-f24-partials.json)  
**Related:** [`wave47-f13-authenticode.json`](wave47-f13-authenticode.json) · arm script evidence under same folder when elevated

## Verdict

Closed the maximum honest in-repo work for **F13** and **F24** Partials on this host. **Neither gate flips to Done.** Leap still **#1**. **S0–S5 all Not Go** (do not fake Go). **Leap not committed. Not pushed.**

| Gate | After Wave47 | Exact residual |
| --- | --- | --- |
| **F13** | **Partial** | True clean-machine **VM** (Hyper-V `Get-VM` unavailable) / **Code Signing EKU cert or PFX** (pipeline + dry-run Ready; no `1.3.6.1.5.5.7.3.3` private key) / **native x64 builder** (Wave46 hard-stop kept — free RAM still ~5 GB WoA class) |
| **F24** | **Partial** | Live **elevated** firewall arm+prove on this agent (Medium IL; UAC one-shot script Ready) / **Linux Landlock** + **macOS Seatbelt** still not in tree (Windows equivalents mapped + wired) |

## F24 — what landed

| Piece | Status |
| --- | --- |
| Always-on elevated firewall path | **Done (tree)** — elevated token → `network_jail_required()`; product `_launch` fail-closes if unarmed |
| REQUIRE / ALWAYS_ON fail-closed | **Done (tree)** — clear message + `scripts/arm-f24-elevated-firewall.ps1` hint |
| One-shot elevated arm script | **Done (tree)** — self-elevates via UAC; `-DryRun` / `-Disarm` |
| Landlock / Seatbelt → Windows primitives | **Done (tree)** — `platform_guarantees()` maps Landlock→Job Object, Seatbelt→Job+AppContainer adjacency+firewall; `landlock_linux_done=false`, `seatbelt_macos_done=false` |
| Live elevated arm+prove here | **Not possible** — agent not elevated; dry-run exit **3** (fail-closed) |

### Suite

```text
cd backend
PYTHONPATH=. python -m unittest tests.test_f24_elevated_firewall tests.test_f24_os_process_sandbox -v
```

**This host:** `test_f24_elevated_firewall` **8 OK**; `test_f24_os_process_sandbox` **7 OK**.

## F13 — what landed

| Piece | Status |
| --- | --- |
| Authenticode pipeline | **Done (tree)** — `scripts/sign-authenticode.ps1` + `tools/authenticode_sign.py`; signtool found |
| Live sign+verify | **Blocked** — residual = **no Code Signing EKU cert (1.3.6.1.5.5.7.3.3) with private key; no `PROMETHEUS_AUTHENTICODE_THUMBPRINT` / `PROMETHEUS_AUTHENTICODE_PFX`** |
| Clean-machine deepen | **Done (tree)** — isolated prefix; Edge+Chrome PATH scrub; REQUIRE_PIN; install-relative pin; AppLocker-like deny basenames; decoy Edge/Chrome never invoked |
| True Hyper-V / clean VM | **Unavailable** — `Get-VM` unavailable |
| x64 | **Hard-stop kept** — free RAM ~5.2 GB (same WoA OOM class as Wave46); **no** re-OOM attempt |

### Suite

```text
PYTHONPATH=. python -m unittest tests.test_f13_authenticode tests.test_f13_clean_machine_isolation -v
```

**This host:** Authenticode **6 OK**; clean-machine isolation **5 OK** + **1 skipped** (Playwright Chromium missing in this process PATH — wire units still green).

Combined Wave47-focused batch with foundations: **29 tests, 1 skipped, 0 failures**.

## Explicit non-claims

- Leap **not** committed / **not** pushed  
- No S0–S5 Go  
- No Landlock Linux Done / Seatbelt macOS Done  
- No signed NSIS/sidecar (cert missing)  
- No true clean-machine VM  
- No x64 NSIS on this ARM64 host  

## Operator next steps

1. Say **“yes, commit the leap”** when ready (still #1).  
2. Run elevated: `powershell -ExecutionPolicy Bypass -File scripts/arm-f24-elevated-firewall.ps1`  
3. Provide Code Signing cert/PFX → `scripts/sign-authenticode.ps1 -Path <nsis-or-sidecar>`  
4. Native windows-x64 builder lab (or substantially more free RAM) for F13 x64.  
5. Hyper-V / clean VM image for true clean-machine.
