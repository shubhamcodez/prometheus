# Wave42 — F24 public hostile DNS deny synthetic

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed)  
**Verdict:** Public hostile DNS deny **synthetic Done (tree)** — loopback UDP nameserver answers A records with private / metadata / CGNAT / mixed RDATA for public-looking names; product classify / `pinned_browser_continue` / CONNECT pin refuse those wire answers; rebind-after-pin CONNECT still dials the registered public IP. **No elevation.** **F24 remains Partial** (always-on elevated firewall / Landlock·Seatbelt still open — not closable in-repo without elevation / other OS). **F13 unchanged Partial** (true clean-machine VM / Authenticode / x64 — host is ARM64). Leap still **#1**. Do **not** claim S0/S3 Go.

## Goal

Close the maximum honest in-repo residual among:

1. **Prefer:** public hostile DNS deny synthetic for F24 network residual (unit/live without elevation) — **closed here**.
2. Else: honest stop-line — in-repo launch-slice Partials exhausted — not needed as primary; residual after this wave is out-of-repo / elevated.

## What landed (tree)

| Change | Purpose |
| --- | --- |
| `agents/browser_use/hostile_dns_synthetic.py` | Loopback UDP `HostileDnsServer` + wire `query_a` + `prove_public_hostile_dns_deny` + `platform_dns_guarantees` |
| `tests.test_f24_hostile_dns_deny` | Codec + full deny matrix + CGNAT/loopback extras (**8 OK**) |
| `https_pin_proxy` / `os_process_sandbox` doc honesty | Point residual at Wave42 synthetic; keep elevated / other-OS open |
| This evidence + JSON | Checklist / overlay refresh |

## Suite

```text
cd backend
PYTHONPATH=. python -m unittest tests.test_f24_hostile_dns_deny tests.test_https_pin_proxy tests.test_browser_network_hardening -v
```

**This host:** `tests.test_f24_hostile_dns_deny` **8 OK** (no elevation; loopback UDP only).

## Proof shape (synthetic — not real internet DNS)

| Check | Result |
| --- | --- |
| UDP A for `evil.prometheus.test` → `10.66.66.66` | Wire answers match |
| UDP A for `meta.prometheus.test` → `169.254.169.254` | Wire answers match |
| Mixed public+loopback answers | Classify `PRIVATE_ADDRESS`; continue aborts |
| CONNECT with hostile pin | `403`; zero dials |
| Rebind flip after public pin | Second wire → metadata; classify refuses; CONNECT dials pinned `8.8.8.8` |
| Elevation | **Not** required |
| Chromium/system DNS hijack | **Not** claimed |
| Real internet hostile DNS | **Not** claimed |

## Still open (honest residual — do not flip Go)

### In-repo / product (F24 still Partial)

- **Always-on Windows Firewall network jail without elevation** — product default remains best-effort; require-flag fail-closed only.
- **Landlock / Seatbelt / Linux·macOS OS jail** — unsupported fallback only.

### Out-of-repo / machine (stop-line)

- **F13** true clean-machine VM / Authenticode / **x64** (this host is ARM64).
- **Leap commit (#1)** + **Actions** green/`ci.yml` canary.
- Elevated always-on firewall policy on a managed image.
- Forcing Chromium onto a hostile public resolver / real internet rebind E2E.

## Gate honesty

| Gate | After Wave42 |
| --- | --- |
| **F24** | **Partial** — Wave27–28–37–39–40–41 + **Wave42 public hostile DNS deny synthetic Done (tree)**; residual = always-on elevated / Landlock·Seatbelt |
| **F13** | **Partial** — unchanged (true VM / Authenticode / x64); x64 not producible on this ARM64 host |
| **S0–S5** | **Not Go** (do not fake Go) |
| **Leap** | Still **#1** (do not commit in this wave; READY doc only) |
