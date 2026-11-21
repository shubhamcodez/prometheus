# Wave43 — F13/F24 honest stop-line (in-repo launch-slice exhausted)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed)  
**Verdict:** In-repo **non-elevated** F24/F13 launch-slice Partials are **exhausted on this machine**. Do **not** invent Landlock / Seatbelt / elevated always-on firewall **Done**. F13 remains **Partial** (true clean-machine VM / Authenticode / x64 — host is ARM64). F24 remains **Partial** (always-on elevated firewall / Landlock·Seatbelt). Leap still **#1**. **S0–S5 all Not Go** (do not fake Go).

## Goal

Produce a crisp stop-line evidence note: what Waves 36–42 closed in-tree, what remains out-of-repo, refresh S0–S5 **Not Go**, confirm leap READY still awaits explicit **“yes, commit the leap”**.

## What Waves 36–42 closed (tree)

| Wave | Closed (tree) | Gate honesty |
| --- | --- | --- |
| **36** | F13 installer Chromium ship (`stage-packaged-chromium.ps1` + Tauri `browsers/chromium` + ARM64 NSIS + REQUIRE_PIN) | F13 **Partial** |
| **37** | F24 live NET-* matrix dial oracle (`test_f24_live_net_matrix` **6 OK**) | F24 **Partial** |
| **38** | F13 clean-lab-without-Edge **synthetic** (`test_f13_clean_lab_without_edge`) | F13 **Partial** |
| **39** | F24 OS process/network sandbox **foundations** (Job Object + firewall adjacency + require fail-closed; `test_f24_os_process_sandbox` **7 OK**) | F24 **Partial** |
| **40** | F24 AppContainer browser adjacency synthetic (`test_f24_appcontainer_browser_adjacency` **3 OK**) | F24 **Partial** |
| **41** | F24 product Chromium-in-AppContainer hard stop (`test_f24_chromium_appcontainer_hard_stop` **2 OK**; combined foundations **13 OK**) | F24 **Partial** |
| **42** | F24 public hostile DNS deny **synthetic** (`test_f24_hostile_dns_deny` **8 OK**; with pin-proxy pack **14 OK** class) | F24 **Partial** — residual = elevated / Landlock·Seatbelt |

Pointers: `WAVE36-F13-INSTALLER-CHROMIUM.md` … `WAVE42-F24-HOSTILE-DNS-DENY.md`.

## What remains out-of-repo (do not claim Done)

| Residual | Why not closable here |
| --- | --- |
| **Leap commit (#1)** | Explicit user **“yes, commit the leap”** required; READY pack only |
| **Actions green + `ci.yml` red canary** | `ci.yml` remote-absent until leap; Wave25: zero greens; desktop-release reds ≠ F20 canary |
| **Clean-machine VM** | True VM image / no Edge / signed install — not this dirty host |
| **Authenticode** | Signed installer E2E |
| **x64 lab** | This host is **ARM64**; no honest x64 NSIS/Chromium ship evidence without cross-build lab |
| **Always-on elevated firewall** | Product default stays best-effort; require-flag fail-closed only without elevation |
| **Landlock / Seatbelt** | Linux·macOS OS jail — unsupported fallback only on this Windows tree |
| **S0–S5 Go blockers** | Leap + Actions + flag soak / live Google / live Playwright / desktop VM / attested pilot / advertised OS / signed G6 — see `s0-evidence.md` §3 |

## Gate honesty (after Wave43)

| Gate | Status |
| --- | --- |
| **F13** | **Partial** — Wave36 ship + Wave38 clean-lab-without-Edge synthetic Done (tree); residual = true VM / Authenticode / **x64** |
| **F24** | **Partial** — Wave27–28–37–39–40–41–42 Done (tree); residual = **always-on elevated firewall / Landlock·Seatbelt** |
| **S0–S5** | **Not Go** (do not fake Go) |
| **Leap** | Still **#1** — READY awaits **“yes, commit the leap”** (do **not** commit in this wave) |

## Explicit non-claims

- Landlock **not** Done  
- Seatbelt **not** Done  
- Always-on elevated Windows Firewall network jail **not** Done  
- Real-internet hostile DNS / Chromium system-DNS hijack **not** Done  
- No S0/S3/S5 Go flip  

## Operator next step

1. Say **“yes, commit the leap”** when ready (see `v0.2.0-leap-commit-READY.md`).  
2. Then Actions green + deliberate-red `ci.yml` canary on the leap SHA.  
3. Then out-of-repo labs: clean-VM, Authenticode, x64 builder, elevated firewall image, Landlock/Seatbelt hosts.
