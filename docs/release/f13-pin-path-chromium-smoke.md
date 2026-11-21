# F13 — pin-path Chromium smoke (Wave26)

**Date:** 2026-11-19  
**Tree:** `D:\JARVIS` dirty main (leap not committed)

## What closed (in-repo, Chromium-missing only)

| Item | Result |
| --- | --- |
| Poetry dev dep `playwright` | Added (`^1.65.2`) so in-repo browser smoke can import the driver |
| `poetry run playwright install chromium` | Chromium + headless shell downloaded; live launch OK |
| Pin-path smoke | Copy Chromium → temp `<data>/browsers/chromium`, `REQUIRE_PIN=1`, launch + `set_content` body assert |
| Hardening unit suite | `tests.test_browser_network_hardening` still **32 OK** |

```text
cd backend
poetry run playwright install chromium
poetry run python -m unittest tests.test_f13_pin_path_chromium_smoke -v
```

Expect **2 OK** (or skip if Chromium absent). Opt out: `PROMETHEUS_BROWSER_PIN_SMOKE=0`.

## What did **not** close (honest Partial)

1. **Clean-lab / clean-machine-without-Edge** — Wave36 ships Chromium; Wave38 closed **synthetic** PATH/env isolation without Edge fallback (see [`WAVE38-F13-CLEAN-LAB-WITHOUT-EDGE.md`](WAVE38-F13-CLEAN-LAB-WITHOUT-EDGE.md)); true clean-machine VM / Authenticode remains open.  
2. **`file://` fixture E2E** — with Chromium installed, `EdgeGateTests` still fail: F24 route policy aborts `file:` (`net::ERR_FAILED`). This is **not** a missing-Chromium residual; production egress must keep forbidding `file:`.  
3. **Default HTTPS DNS TOCTOU** — **Wave28 Done (tree)** (CONNECT pin proxy); see [`WAVE28-F24-HTTPS-TOCTOU.md`](WAVE28-F24-HTTPS-TOCTOU.md).
4. **OS process/network sandbox** — Wave37 closed live NET-* dial-oracle matrix (`WAVE37-F24-LIVE-NET-MATRIX.md`); OS jail still open.

## Checklist wording

- F13: **Partial** — pin/`REQUIRE_PIN` + local pin-path smoke + Wave36 ship path + Wave38 **clean-lab-without-Edge synthetic Done (tree)**; true VM / Authenticode still open.  
- F24: **Partial** — classifier/MCP/route + file:// harness + default HTTPS TOCTOU + live NET-* matrix Done (tree); OS process/network sandbox open.
