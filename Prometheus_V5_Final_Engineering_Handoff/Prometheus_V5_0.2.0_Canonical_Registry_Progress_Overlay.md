# Prometheus V5 — Canonical Registry progress overlay (0.2.0)

**Open this file (or the Implementation Progress Checklist) for ticks.**  
Do **not** expect ticks inside `Prometheus_V5_Canonical_Test_Registry.json`.

| File | Role |
| --- | --- |
| `Prometheus_V5_Canonical_Test_Registry.json` | **Immutable Spec** — 490 design **requirements** (`TC-0001`…`TC-0490`). Fields are scenario/oracle/fixture stubs only. **No** `status` / `pass` / `tick` / `verified` fields. Spec: a catalog row is not coverage until an executable fixture + oracle + owner + last-green commit exist. |
| **This overlay** | Honest **launch-slice** progress for F01–F30, PR-04/05, G0, S0–S5. Mirror of the checklist. |
| `Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md` | **Authoritative** progress tracker (same ticks; longer notes + wave rollup). |

**As of:** 2026-12-01 (Wave108 public tip Actions all **404** / auth hard-stop; lab refresh no new path; Wave106 Landlock lab Done kept; F24 still Partial — elevate + Seatbelt open; F13/F24 still Partial) · **Leap:** **Yes** · **S0–S5 all Not Go** · CI unblock ≠ product S0 Go

### Tick legend

| Mark | Meaning |
| --- | --- |
| `[x]` | **Done (tree)** — fix/foundations on dirty main. **Not** release Go. |
| `[~]` | **Partial** — core landed; listed residual remains. |
| `[ ]` | Open / Not Go / unproven (incl. Actions, clean-lab, leap). |

### Counts (launch-slice board)

| Bucket | Count | Mark |
| --- | --- | --- |
| Findings Done (tree) | **28** / 30 | `[x]` F01–F12, F14–F23, F25–F30 |
| Findings Partial | **2** / 30 | `[~]` F13, F24 |
| Findings open | **0** / 30 | — |
| P0 packages Done (tree) | **2** / 2 | `[x]` PR-04, PR-05 |
| Version / docs Done (tree) | **2** | `[x]` version strings; S0–S5 evidence docs |
| G0 | **Partial / Not Go** | `[~]` local/synthetic NSIS + `/ready` Done (tree); Wave49 packaging inventory + local Actions canary; Wave99/100 Actions CI unblock Go; clean-lab still open |
| S0–S5 gates | **0 Go / 6 Not Go** | `[ ]` all Not Go (do not tick) |
| G2–G6 | **Not Go** | `[ ]` Actions CI unblock Go ≠ product G6 Go |

Machine-readable twin: [`Prometheus_V5_0.2.0_Canonical_Registry_Progress_Overlay.json`](./Prometheus_V5_0.2.0_Canonical_Registry_Progress_Overlay.json).

---

## Findings F01–F30

| Tick | ID | Status | One-line |
| --- | --- | --- | --- |
| [x] | F01 | Done (tree) | Harness stub quarantine |
| [x] | F02 | Done (tree) | Track `backend/harness/` |
| [x] | F03 | Done (tree) | Shell risk classifier |
| [x] | F04 | Done (tree) | Ask/Architect host_exec gates |
| [x] | F05 | Done (tree) | Autonomy tiers truthful |
| [x] | F06 | Done (tree) | Unattended ceiling at effect site |
| [x] | F07 | Done (tree) | Social grants + interactive create_post (Wave100) |
| [x] | F08 | Done (tree) | Admission parity (flags default off) |
| [x] | F09 | Done (tree) | Server-owned chat commit/seq |
| [x] | F10 | Done (tree) | Durable task machine foundations |
| [x] | F11 | Done (tree) | SWE critic hold-by-default |
| [x] | F12 | Done (tree) | Browser grader independence |
| [~] | F13 | Partial | Wave48 Authenticode test-signed Done. **Wave105:** isolation hosts still unavailable; free RAM ~1–2 GB; full x64 NSIS not re-attempted (Wave46 hard-stop). Residual = true clean-machine VM / native x64 builder |
| [x] | F14 | Done (tree) | Desktop verify ≠ screenshot hash |
| [x] | F15 | Done (tree) | Memory tombstones |
| [x] | F16 | Done (tree) | Wave50 encrypted traces/checkpoints + retention; Wave51 non-Windows app vault (`vault-hmac-sha256`, key outside `data_root`) |
| [x] | F17 | Done (tree) | Dreaming cloud consent default off |
| [x] | F18 | Done (tree) | Effort vs spend honesty |
| [x] | F19 | Done (tree) | Local GGUF / signed manifest |
| [x] | F20 | Done (tree) | Local CI + Wave49 `break_canary` + Wave95 `s0-local-readiness` job; Wave96 release-gate re-green; Wave99/100 Actions CI unblock **Go** (green + deliberate-red); Wave107 tip Actions on `3b1f47a` **unverified** (ConnectScm timeout; `gh` not logged in; API 404) |
| [x] | F21 | Done (tree) | Fail-closed graders (local) |
| [x] | F22 | Done (tree) | Per-task mode/model pin |
| [x] | F23 | Done (tree) | Custom-agent / peer grants honesty |
| [~] | F24 | Partial | Wave48 foundations Done (tree). **Wave106 Landlock Done (lab)** on graphcast (`deny_after=-13`, `proved:true`). **Wave107:** elevate DryRun exit 3 (Medium IL). Residual = live elevated arm+prove / Seatbelt macOS |
| [x] | F25 | Done (tree) | Settings YAML schema repair |
| [x] | F26 | Done (tree) | Unified trigger registry / MISFIRE |
| [x] | F27 | Done (tree) | Artifact roundtrip foundations |
| [x] | F28 | Done (tree) | Sidecar handshake + local NSIS `/ready` 200; clean-lab/signed open |
| [x] | F29 | Done (tree) | Voice → typed gateway handoff |
| [x] | F30 | Done (tree) | `/improve` protected eval + human promote |

## Related P0 packages

| Tick | ID | Status |
| --- | --- | --- |
| [x] | PR-04 | Done (tree) → F28; clean-lab/signed residual |
| [x] | PR-05 | Done (tree) product-on; **S0/G1 Not Go** |

## Release / gate row (do **not** mark Go)

| Tick | Gate | Status |
| --- | --- | --- |
| [x] | Version strings `0.2.0` in tree | Done (tree) — **not** leap-committed / tagged |
| [x] | Docs / S0–S5 evidence files | Done (tree) — does **not** claim vertical Go |
| [~] | G0 Baseline reproducibility | **Not Go** (Partial) — Wave49 inventory/canary deepen; Wave99/100 Actions CI unblock Go; clean-lab residual |
| [ ] | S0 Safe baseline | **Not Go** — leap committed; Wave99/100 Actions CI unblock **Go** (in-repo); **Wave108** clean-lab E2E hard-stop + public tip Actions all 404 / auth hard-stop; F13·F24 Partial open |
| [ ] | G1 Authorization | **Not Go** |
| [ ] | S1 Shared task runtime | **Not Go** — Wave52–70 + Wave82/83 dual-write/off + Wave88 soak + Wave91 operator soak + Wave102 Spec **opt_in_only** (shipping defaults-on not Spec-required); flags default **off**; leap+Actions CI evidenced |
| [ ] | S2 Reliable always-on | **Not Go** — Wave53 + Wave84–87 dual-write/off + Wave88/91 soak + Wave102 Spec opt-in; flags default **off**; live Google open; leap+Actions CI evidenced |
| [ ] | S3 Cross-modal verified | **Not Go** — Wave108: desktop not Armed; no Google OAuth; no isolated desktop VM |
| [ ] | S4 Learning coding MVP | **Not Go** — Wave71 I-08 foundations + Wave72 deepen + Wave73 learning SQLite dual-write + Wave74 learning JSONL-off + Wave75 protected grader + Wave76 practice generator + Wave77 historical-repo mining + Wave78 I-08 unscoped/offsite-when-marked + Wave79 packaged coding-sandbox soak + Wave80 learning-consent SQLite dual-write + Wave81 learning-consent JSON-off + Wave89 attested-pilot prep Done (tree); human-attested pilot open |
| [ ] | S5 Broaden responsibly | **Not Go** — Wave102 claim/advertise prep + Wave104 arm64 NSIS + Wave105 SHA256/`.sig` attestation Done (prep); advertise still closed; x64/clean-lab open |
| [ ] | G2–G6 | **Not Go** — Actions CI unblock Go ≠ product G6 |

**Explicitly not ticked as done:** production EV/OV Authenticode; clean-lab VM installer E2E; live elevated firewall prove; Seatbelt macOS; shipping product-defaults-on **yaml flip** (Wave102: optional canary only — Spec opt-in accepted); S0–S5 Go; product G6 Go. (**Done / evidenced:** leap commit; Wave99/100 Actions green + deliberate-red CI unblock; Wave48 local **test-signed** Authenticode; Wave49 local Actions pack + `break_canary`; Wave95 `s0-local-readiness` job; Wave102 Spec opt-in verdict + S5 claim/advertise prep; Wave103 lab-blocker matrix; **Wave104 arm64 NSIS**; **Wave105 attestation + lab re-verify**; **Wave106 Landlock enforcement on graphcast**; **Wave107 honesty matrix**; **Wave108 public tip Actions check** — still unverified / auth hard-stop.)

**Wave108:** Public tip Actions check + lab refresh — see [`docs/release/WAVE108-LAB-BLOCKER-MATRIX.md`](../docs/release/WAVE108-LAB-BLOCKER-MATRIX.md).
**Wave107:** Tip Actions + honesty matrix — see [`docs/release/WAVE107-LAB-BLOCKER-MATRIX.md`](../docs/release/WAVE107-LAB-BLOCKER-MATRIX.md).
**Wave106:** Landlock enforcement proved on graphcast — see [`docs/release/WAVE106-F24-LANDLOCK-PROVE.md`](../docs/release/WAVE106-F24-LANDLOCK-PROVE.md).
**Wave105:** Lab re-verify + arm64 installer attestation — see [`docs/release/WAVE105-LAB-BLOCKER-MATRIX.md`](../docs/release/WAVE105-LAB-BLOCKER-MATRIX.md).
**Wave104:** Arm64 0.2.0 NSIS release build — see [`docs/release/WAVE104-RELEASE-BUILD.md`](../docs/release/WAVE104-RELEASE-BUILD.md).  
**Wave103:** Lab-blocker matrix — all clean-lab / F13 x64 full build / F24 elevate·Landlock·Seatbelt / S3 live probes **hard-stopped** — see [`docs/release/WAVE103-LAB-BLOCKER-MATRIX.md`](../docs/release/WAVE103-LAB-BLOCKER-MATRIX.md).  
**Wave43:** Honest stop-line — see [`docs/release/WAVE43-F13-F24-STOP-LINE.md`](../docs/release/WAVE43-F13-F24-STOP-LINE.md).  
**Wave44:** No closable in-repo P0; §20.2/§23 Not Go matrix — see [`docs/release/WAVE44-S0-S5-NOT-GO-MATRIX.md`](../docs/release/WAVE44-S0-S5-NOT-GO-MATRIX.md).  
**Wave45:** Leap dry-run ready — see [`docs/release/WAVE45-LEAP-DRY-RUN.md`](../docs/release/WAVE45-LEAP-DRY-RUN.md). Leap READY still awaits **“yes, commit the leap”**.  
**Wave46:** F13 x64 hard-stop + local release-gate suite — see [`docs/release/WAVE46-F13-X64-HARD-STOP.md`](../docs/release/WAVE46-F13-X64-HARD-STOP.md).  
**Wave47:** F13/F24 Partials deepened — see [`docs/release/WAVE47-F13-F24-PARTIALS.md`](../docs/release/WAVE47-F13-F24-PARTIALS.md).  
**Wave48:** F13/F24 close-what-can — see [`docs/release/WAVE48-F13-F24-PARTIALS.md`](../docs/release/WAVE48-F13-F24-PARTIALS.md).  
**Wave49:** G6/F20 Actions local canary + S0 packaging inventory — see [`docs/release/WAVE49-G6-ACTIONS-LOCAL-CANARY.md`](../docs/release/WAVE49-G6-ACTIONS-LOCAL-CANARY.md).  
**Wave50:** F16 encrypted traces/checkpoints + retention — see [`docs/release/WAVE50-F16-ENCRYPTED-TRACES.md`](../docs/release/WAVE50-F16-ENCRYPTED-TRACES.md).  
**Wave51:** F16 non-Windows encrypted app vault — see [`docs/release/WAVE51-F16-NONWINDOWS-VAULT.md`](../docs/release/WAVE51-F16-NONWINDOWS-VAULT.md).  
**Wave52:** S1 JSON-off task-store cutover — see [`docs/release/WAVE52-S1-JSON-OFF-CUTOVER.md`](../docs/release/WAVE52-S1-JSON-OFF-CUTOVER.md).  
**Wave53:** S2 effect-ledger JSONL-off cutover — see [`docs/release/WAVE53-S2-EFFECT-LEDGER-JSONL-OFF.md`](../docs/release/WAVE53-S2-EFFECT-LEDGER-JSONL-OFF.md).  
**Wave54:** S1 conversation-outbox / chat JSONL-off — see [`docs/release/WAVE54-S1-CONVERSATION-OUTBOX-CHAT-JSONL-OFF.md`](../docs/release/WAVE54-S1-CONVERSATION-OUTBOX-CHAT-JSONL-OFF.md).  
**Wave55:** S1 approvals JSON-off — see [`docs/release/WAVE55-S1-APPROVALS-JSON-OFF.md`](../docs/release/WAVE55-S1-APPROVALS-JSON-OFF.md).  
**Wave56:** S1 list_chats SQLite-only enumeration — see [`docs/release/WAVE56-S1-LIST-CHATS-SQLITE.md`](../docs/release/WAVE56-S1-LIST-CHATS-SQLITE.md).  
**Wave57:** S1 delete_chat / chat_exists SQLite-only CRUD — see [`docs/release/WAVE57-S1-DELETE-CHAT-SQLITE.md`](../docs/release/WAVE57-S1-DELETE-CHAT-SQLITE.md).  
**Wave58:** S1 rename_chat / create_new_chat SQLite meta — see [`docs/release/WAVE58-S1-RENAME-CREATE-CHAT-SQLITE.md`](../docs/release/WAVE58-S1-RENAME-CREATE-CHAT-SQLITE.md).  
**Wave59:** S1 memory-items SQLite dual-write — see [`docs/release/WAVE59-S1-MEMORY-ITEMS-SQLITE.md`](../docs/release/WAVE59-S1-MEMORY-ITEMS-SQLITE.md).  
**Wave60:** S1 memory-items JSONL-off cutover — see [`docs/release/WAVE60-S1-MEMORY-ITEMS-JSONL-OFF.md`](../docs/release/WAVE60-S1-MEMORY-ITEMS-JSONL-OFF.md).  
**Wave61:** S1 bookmarks SQLite dual-write — see [`docs/release/WAVE61-S1-BOOKMARKS-SQLITE.md`](../docs/release/WAVE61-S1-BOOKMARKS-SQLITE.md).  
**Wave62:** S1 bookmarks JSON-off cutover — see [`docs/release/WAVE62-S1-BOOKMARKS-JSON-OFF.md`](../docs/release/WAVE62-S1-BOOKMARKS-JSON-OFF.md).  
**Wave63:** S1 agent-state SQLite dual-write — see [`docs/release/WAVE63-S1-AGENT-STATE-SQLITE.md`](../docs/release/WAVE63-S1-AGENT-STATE-SQLITE.md).  
**Wave64:** S1 agent-state JSON-off cutover — see [`docs/release/WAVE64-S1-AGENT-STATE-JSON-OFF.md`](../docs/release/WAVE64-S1-AGENT-STATE-JSON-OFF.md).  
**Wave65:** S1 task-snapshots SQLite dual-write — see [`docs/release/WAVE65-S1-TASK-SNAPSHOTS-SQLITE.md`](../docs/release/WAVE65-S1-TASK-SNAPSHOTS-SQLITE.md).  
**Wave66:** S1 task-snapshots JSON-off cutover — see [`docs/release/WAVE66-S1-TASK-SNAPSHOTS-JSON-OFF.md`](../docs/release/WAVE66-S1-TASK-SNAPSHOTS-JSON-OFF.md).  
**Wave67:** S1 task-events SQLite dual-write — see [`docs/release/WAVE67-S1-TASK-EVENTS-SQLITE.md`](../docs/release/WAVE67-S1-TASK-EVENTS-SQLITE.md).  
**Wave68:** S1 task-events JSONL-off cutover — see [`docs/release/WAVE68-S1-TASK-EVENTS-JSONL-OFF.md`](../docs/release/WAVE68-S1-TASK-EVENTS-JSONL-OFF.md).  
**Wave69:** S1 prompts/identity SQLite dual-write — see [`docs/release/WAVE69-S1-PROMPTS-SQLITE.md`](../docs/release/WAVE69-S1-PROMPTS-SQLITE.md).  
**Wave70:** S1 prompts/identity markdown-off cutover — see [`docs/release/WAVE70-S1-PROMPTS-MD-OFF.md`](../docs/release/WAVE70-S1-PROMPTS-MD-OFF.md).  
**Wave71:** S4 I-08 / PR-37 cross-store lineage — see [`docs/release/WAVE71-S4-I08-LINEAGE.md`](../docs/release/WAVE71-S4-I08-LINEAGE.md).  
**Wave72:** S4 I-08 lineage deepen — see [`docs/release/WAVE72-S4-I08-LINEAGE-DEEPEN.md`](../docs/release/WAVE72-S4-I08-LINEAGE-DEEPEN.md).  
**Wave73:** S4 learning SQLite dual-write — see [`docs/release/WAVE73-S4-LEARNING-SQLITE.md`](../docs/release/WAVE73-S4-LEARNING-SQLITE.md).  
**Wave74:** S4 learning JSONL-off cutover — see [`docs/release/WAVE74-S4-LEARNING-JSONL-OFF.md`](../docs/release/WAVE74-S4-LEARNING-JSONL-OFF.md).  
**Wave75:** S4 protected grader deepen — see [`docs/release/WAVE75-S4-PROTECTED-GRADER.md`](../docs/release/WAVE75-S4-PROTECTED-GRADER.md).  
**Wave76:** S4 coding practice generator — see [`docs/release/WAVE76-S4-PRACTICE-GENERATOR.md`](../docs/release/WAVE76-S4-PRACTICE-GENERATOR.md).  
**Wave77:** S4 historical-repo mining — see [`docs/release/WAVE77-S4-REPO-MINING.md`](../docs/release/WAVE77-S4-REPO-MINING.md).  
**Wave78:** S4 I-08 unscoped wipe + offsite shred when marked — see [`docs/release/WAVE78-S4-I08-UNSCOPED-OFFSITE.md`](../docs/release/WAVE78-S4-I08-UNSCOPED-OFFSITE.md).  
**Wave79:** S4 packaged coding-sandbox soak — see [`docs/release/WAVE79-S4-PACKAGED-SANDBOX-SOAK.md`](../docs/release/WAVE79-S4-PACKAGED-SANDBOX-SOAK.md).  
**Wave80:** S4 learning-consent SQLite dual-write — see [`docs/release/WAVE80-S4-LEARNING-CONSENT-SQLITE.md`](../docs/release/WAVE80-S4-LEARNING-CONSENT-SQLITE.md).  
**Wave81:** S4 learning-consent JSON-off cutover — see [`docs/release/WAVE81-S4-LEARNING-CONSENT-JSON-OFF.md`](../docs/release/WAVE81-S4-LEARNING-CONSENT-JSON-OFF.md).  
**Wave82:** S1 memory-strength SQLite dual-write — see [`docs/release/WAVE82-S1-MEMORY-STRENGTH-SQLITE.md`](../docs/release/WAVE82-S1-MEMORY-STRENGTH-SQLITE.md).  
**Wave83:** S1 memory-strength JSON-off cutover — see [`docs/release/WAVE83-S1-MEMORY-STRENGTH-JSON-OFF.md`](../docs/release/WAVE83-S1-MEMORY-STRENGTH-JSON-OFF.md).  
**Wave84:** S2 orchestrator-schedules SQLite dual-write — see [`docs/release/WAVE84-S2-ORCHESTRATOR-SCHEDULES-SQLITE.md`](../docs/release/WAVE84-S2-ORCHESTRATOR-SCHEDULES-SQLITE.md).  
**Wave85:** S2 orchestrator-schedules JSON-off cutover — see [`docs/release/WAVE85-S2-ORCHESTRATOR-SCHEDULES-JSON-OFF.md`](../docs/release/WAVE85-S2-ORCHESTRATOR-SCHEDULES-JSON-OFF.md).  
**Wave86:** S2 schedule-offers SQLite dual-write — see [`docs/release/WAVE86-S2-SCHEDULE-OFFERS-SQLITE.md`](../docs/release/WAVE86-S2-SCHEDULE-OFFERS-SQLITE.md).  
**Wave87:** S2 schedule-offers JSON-off cutover — see [`docs/release/WAVE87-S2-SCHEDULE-OFFERS-JSON-OFF.md`](../docs/release/WAVE87-S2-SCHEDULE-OFFERS-JSON-OFF.md).  
**Wave88:** S1/S2/S4 product dual-write→off flag soak — see [`docs/release/WAVE88-S1-S2-PRODUCT-FLAG-SOAK.md`](../docs/release/WAVE88-S1-S2-PRODUCT-FLAG-SOAK.md).  
**Wave89:** S4 attested-pilot prep — see [`docs/release/WAVE89-S4-ATTESTED-PILOT-PREP.md`](../docs/release/WAVE89-S4-ATTESTED-PILOT-PREP.md).  
**Wave90:** Completion audit + exact Go-blocker matrix + leap dry-run refresh — see [`docs/release/WAVE90-COMPLETION-AUDIT.md`](../docs/release/WAVE90-COMPLETION-AUDIT.md).  
**Wave91:** Actions gap honesty + operator product-on soak runner — see [`docs/release/WAVE91-OPERATOR-PRODUCT-ON-SOAK.md`](../docs/release/WAVE91-OPERATOR-PRODUCT-ON-SOAK.md).  
**Wave92:** Admission/gateway + docs/versioning objective gap matrix — see [`docs/release/WAVE92-ADMISSION-GATEWAY-DOCS-GAP.md`](../docs/release/WAVE92-ADMISSION-GATEWAY-DOCS-GAP.md).  
**Wave93:** Registry pin + verify vs tree (starters non-exhaustive; 9 learning/assistance surfaces merged; fail-closed verifier) — see [`docs/release/WAVE93-REGISTRY-PIN-VERIFY.md`](../docs/release/WAVE93-REGISTRY-PIN-VERIFY.md).  
**Wave94:** S0 local readiness aggregator (local proofs + forced Not Go for S0–S5 / Actions / leap / labs / human attest) — see [`docs/release/WAVE94-S0-LOCAL-READINESS.md`](../docs/release/WAVE94-S0-LOCAL-READINESS.md).  
**Wave95:** Wire S0 local readiness into CI (`s0-local-readiness` job + Wave49 canary lock; remote success_count honesty 0) — see [`docs/release/WAVE95-S0-CI-WIRE.md`](../docs/release/WAVE95-S0-CI-WIRE.md).  
**Wave96:** Release-gate + full S0 re-verify + Spec §20.2 criteria inventory (forced Not Go) — see [`docs/release/WAVE96-RELEASE-GATE-REVERIFY.md`](../docs/release/WAVE96-RELEASE-GATE-REVERIFY.md).  
**Wave99:** Windows CI reds → Actions green + deliberate-red — see [`docs/release/WAVE99-WINDOWS-CI-REDS.md`](../docs/release/WAVE99-WINDOWS-CI-REDS.md).  
**Wave100:** Personal social `create_post` restore + S0 re-pin Not Go — see [`docs/release/WAVE100-PERSONAL-SOCIAL-RESTORE.md`](../docs/release/WAVE100-PERSONAL-SOCIAL-RESTORE.md).  
**Wave101:** Post-Actions S0–S5 honesty audit + remaining-Go matrix — see [`docs/release/WAVE101-S0-S5-HONESTY-AUDIT.md`](../docs/release/WAVE101-S0-S5-HONESTY-AUDIT.md).

---

## Why the Canonical JSON looks “empty”

Each `tests[]` row looks like:

```json
{
  "id": "TC-0001",
  "executable": false,
  "fixture_id": null,
  "last_green_commit": null,
  "owner": null
}
```

That is **by design**. The registry warning says: *“All entries are design requirements, not tests executed or passed.”* Closing a TC requires fixtures and CI evidence — not an `implementation_status` flag invented for findings. Finding progress lives here and in the Implementation Progress Checklist.

Full notes / wave rollup: [`Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`](./Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md).
