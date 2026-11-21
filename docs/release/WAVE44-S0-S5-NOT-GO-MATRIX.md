# Wave44 — S0–S5 Not Go requirement matrix (Master Spec launch-slice)

**Date:** 2026-11-20  
**Tree:** `D:\JARVIS` dirty main (leap **not** committed; HEAD `e0ef7f3` / product baseline **0.1.6**)  
**Kind:** Evidence deepen — **no** product residual closed; **no** S0–S5 Go flip; **no** Landlock/Seatbelt/elevated firewall Done invented.  
**Companion JSON:** [`wave44-s0-s5-not-go-matrix.json`](wave44-s0-s5-not-go-matrix.json)

## Goal

After Wave43 exhausted in-repo non-elevated F13/F24 Partials on this ARM64 host, audit for any remaining closable in-repo P0. Finding **none**, deepen **S0–S5 Not Go** with a requirement-by-requirement matrix against Master Spec **§20.2** (vertical Go) and **§23** (G0–G6 measurable readiness), and name the exact next user-action that unblocks Go.

## Closable-residual audit (Wave44)

| Candidate | Status on tree | Closable in-repo without leap / Actions / clean-VM / elevation / other OS / x64 lab? |
| --- | --- | --- |
| F01–F12, F14–F23, F25–F30 | Done (tree) | **n/a** |
| F13 | Partial — Wave36/38 Done (tree) | **No** — residual = true clean-machine VM / Authenticode / **x64** (Wave43 stop-line) |
| F24 | Partial — Wave27–42 Done (tree) | **No** — residual = always-on elevated firewall / Landlock·Seatbelt (Wave43 stop-line) |
| PR-04 / PR-05 | Done (tree) | **No** — clean-lab/signed / leap+Actions soak |
| G0 | Partial | **No** — clean-lab / Authenticode / Actions |
| G1–G6 | Not Go | **No** — map to S0–S5 / ops labs |
| S1–S2 flag product-on / JSON-off | Foundations Done (tree); defaults **off** | **No** — soak excluded |
| S3 live Playwright / desktop VM / live Google | Foundations Done (tree) | **No** |
| S4 attested pilot / claim-eligibility | Foundations Done (tree) | **No** |
| S5 advertise OS / signed G6 / SRAT / Armed desktop | Foundations + Wave29–35 Done (tree) | **No** |

**Verdict:** **No** closable in-repo P0 / G0–G6 / S0–S5 foundation residual remains under the exclusion list. Wave44 = matrix + checklist/overlay refresh only.

## Normative sources

- Master Spec §20.2 Vertical slices and go/no-go  
- Master Spec §23 Release gates G0–G6  
- Checklist + overlay + `docs/release/s*-evidence.md`  
- Wave43 stop-line: [`WAVE43-F13-F24-STOP-LINE.md`](WAVE43-F13-F24-STOP-LINE.md)

Legend: **pass** = local/tree evidence supports the scoped bullet; **partial** = foundations exist but gate incomplete; **fail** = missing or contradicted for Go; **blocked** = requires named out-of-repo / user action.

---

## §20.2 — S0–S5 requirement matrix

### S0 — Safe baseline → **Not Go**

| Spec requirement | Tree evidence | Verdict | Unblocks Go |
| --- | --- | --- | --- |
| Known critical bypasses contained | PR-05 product-on; focused negatives; suite isolation fixed | **partial** | Leap SHA + Actions green/`ci.yml` red canary |
| Harness tracked; prompt stubs repaired | Harness not gitignored; `test_harness_prompts` historically green | **pass** (tree) | Leap still required for release evidence |
| CI red/green trustworthy | Local canary green+deliberate-red; gold 5/5; lint 0 err; Actions: zero greens; `ci.yml` remote-absent | **partial** / **fail** for Actions | Leap → push → Actions canary |
| Baseline working/repaired behavior recorded | `pr00-baseline.md` pins `e0ef7f3` / 0.1.6 | **partial** | Leap commit records 0.2.0 baseline |
| **Go:** no P0 invariant escape in core negatives | Strong local probes; not leap+Actions proven | **Not Go** | **#1** say **“yes, commit the leap”** |

### S1 — Shared task runtime → **Not Go**

| Spec requirement | Tree evidence | Verdict | Unblocks Go |
| --- | --- | --- | --- |
| Interactive search + coding patch share admission/policy/task store/evidence/replay | Wave9–21 packs; conflict/denial **7 OK**; enrollment **10 OK**; task-machine E2E **4 OK**; outbox/checkpointer/migration/writer packs green | **pass** (automated launch slice) | — |
| **Go:** crash/reconnect/conflict/denial correct | Automated oracles Done (tree); flags default **off** | **partial** → gate **Not Go** | Leap/Actions + JSON-off / product-on soak |

### S2 — Reliable always-on → **Not Go**

| Spec requirement | Tree evidence | Verdict | Unblocks Go |
| --- | --- | --- | --- |
| Scheduled read-only custom agent exactly-once at chat-log | Always-on residual + OUT-01 reclaim; conversation outbox foundations (flag **off**) | **pass** (automated) | Product-on soak |
| Stale worker / sleep / quiet hours | Orchestrator + reclaim units | **pass** (automated); broader reboot thin | Optional lab deepen |
| Unattended patch stages for approval only | Staging helper + oracles **6 OK** | **pass** (foundations) | — |
| **Go:** zero duplicate external sends in simulated fixtures | `test_s2_external_zero_dupe` **12 OK** | **pass** (simulated) | Live Google reconcile still residual for full S2; leap/Actions + flag soak |

### S3 — Cross-modal verified → **Not Go**

| Spec requirement | Tree evidence | Verdict | Unblocks Go |
| --- | --- | --- | --- |
| Coding patch tested in browser preview | `test_s3_cross_modal` **18 OK** + product wire **11 OK** | **partial** | Live Playwright product E2E |
| Controlled desktop in isolated session | In-process session token + Armed gate | **partial** / **fail** vs VM Go | Isolated desktop VM lab |
| Google draft/send exact approval + reconcile | Exact-approval foundations + S2 mocks | **partial** | Live Google lab |
| **Go:** independent state evidence; no unauthorized egress | F11/F12 units; F13/F24 Partial (Wave43 stop-line) | **Not Go** | Live labs + out-of-repo F13/F24 residual + leap |

### S4 — Learning coding MVP → **Not Go**

| Spec requirement | Tree evidence | Verdict | Unblocks Go |
| --- | --- | --- | --- |
| Opted-in Coach; validated practice; held-out assessment | `test_learning_s4` **13 OK** | **partial** | Protected grader deepen |
| Private evidence-backed progress + deletion | Learning store cascade units | **partial** | Cross-store I-08 residual |
| **Go:** grader/provenance negatives; usability pilot meets criteria | Pilot protocol preregistered; `results.attested: false` | **fail** for attested pilot | Attested pilot + claim-eligibility + leap |

### S5 — Broaden responsibly → **Not Go**

| Spec requirement | Tree evidence | Verdict | Unblocks Go |
| --- | --- | --- | --- |
| Per-domain oracle before spreadsheet/writing broaden | Deferred / not Go | **fail** / deferred | Domain oracle labs |
| Privacy/safety contract readiness | Deny-by-default claim gates only | **fail** / deferred | Signed readiness contract |
| **Go:** truthful public claims; supported OS + E2E a11y tested | Wave29/31: **5** keyboard_only ready; Wave30: `windows-arm64`=`automated_partial`, x64 untested, advertise closed; Wave32–35 synthetic/local NSIS ≠ signed/clean-lab | **Not Go** | Advertised OS cells + signed G6 + SRAT/Armed/packaged a11y + leap |

---

## §23 — G0–G6 requirement matrix (adjacent gates)

### G0 — Baseline reproducibility → **Partial / Not Go**

| Spec bullet | Verdict | Residual |
| --- | --- | --- |
| Pin git commit + migration fixture | **partial** | Leap uncommitted |
| Registries vs runtime introspection | **partial** | 60 attested / 2 honest dynamic UNKNOWN |
| Clean checkout + packaged upgrade fixture | **partial** | Synthetic + local NSIS/`/ready` Done (tree); **true clean-lab / Authenticode / Actions** open |

### G1 — Authorization and OS effects → **Not Go**

| Spec bullet | Verdict | Residual |
| --- | --- | --- |
| Zero known P0 auth bypasses on claimed OS | **partial** | Leap; OS escape matrix incomplete |
| Negative symlink/junction/subprocess/network; Ask/Plan without host exec | **pass** (units) + **partial** (OS) | Packaged signed E2E |
| Tauri identity / token protocol | **partial** | Clean-lab / Authenticode F28 residual |

### G2 — Durability, data and upgrade → **Not Go**

| Spec bullet | Verdict | Residual |
| --- | --- | --- |
| Crash/restart idempotent or recoverable/unknown | **partial** | S1 automated slice; leap/Actions + flag soak |
| Duplicate ticks never multiply production effects | **pass** (simulated S2) | Live Google |
| Export/delete/restore without tombstone resurrection | **partial** | Broader lineage |
| Realistic upgrade/rollback | **partial** | Clean-lab packaged upgrade |

### G3 — Agent competence and verification → **Not Go**

| Spec bullet | Verdict | Residual |
| --- | --- | --- |
| `verified` needs independent state; false-success fails | **partial** | Live Playwright / desktop VM |
| Coding dirty-buffer / browser network / desktop stale-focus / artifacts | **partial** | F13/F24 out-of-repo; live labs |
| Precommitted baseline vs candidate | **partial** | Attested pilots / Actions |

### G4 — Integrations and cross-environment → **Not Go**

| Spec bullet | Verdict | Residual |
| --- | --- | --- |
| Gmail/Calendar/MCP exact approvals + mocks + reconcile | **partial** | Live Google |
| Cross-modal code→preview→browser isolated fixture | **partial** | Live Playwright |
| Voice handoff; desktop isolated + takeover; no silent unsupported fallback | **partial** | Armed desktop / VM |

### G5 — Learning product efficacy and trust → **Not Go**

| Spec bullet | Verdict | Residual |
| --- | --- | --- |
| Opt-in; no work-derived when disabled; authorship tracked | **partial** | Foundations only |
| Protected graders; held-out calibration | **partial** / **fail** for Go | Attested pilot |
| UI evidence + deletion; public claims eligibility | **fail** for claims | Claim-eligibility attestation |

### G6 — Release/operational readiness → **Not Go**

| Spec bullet | Verdict | Residual |
| --- | --- | --- |
| Fresh install / first-run / corrupt / backup / upgrade / uninstall on **advertised** OS/arch | **partial** | Synthetic **9 OK** + local ARM64 NSIS; **no** advertised OS; clean-lab/signed open |
| On-call/runbook / SLO | **fail** / thin | Ops ownership |
| Supply-chain / signing / crash diagnostics production-reviewed | **fail** | Authenticode + Actions |

---

## Exact next user-action (unblock Go path)

1. **Say `yes, commit the leap`** — only phrase that lands the 0.2.0 SHA (`v0.2.0-leap-commit-READY.md`). **Still #1.**  
2. Then: Actions green + deliberate-red `ci.yml` canary on that SHA (`post_leap_actions.ps1 -Execute` / Wave25 probe).  
3. Then: out-of-repo labs — clean-VM, Authenticode, x64 builder, elevated firewall image, Landlock/Seatbelt hosts, live Google / Playwright / desktop VM, attested S4 pilot, advertised OS + signed G6.

## Explicit non-claims

- No F13/F24 Done  
- No Landlock / Seatbelt / always-on elevated firewall Done  
- No S0–S5 / G0–G6 Go  
- Leap **not** committed in this wave

## Operator next step

**“yes, commit the leap”** when ready. Until then, leap READY remains accurate and S0–S5 stay **Not Go**.
