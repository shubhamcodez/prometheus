# S2 evidence — Reliable always-on (Prometheus 0.2.0 / V5)

**Verdict: Not Go** (full S2). External-send Go package is **pass (simulated)**; always-on residual oracles **Done (tree)**; effect-ledger product dual-write foundations **Done (tree)**; leap / live Google still open.  
Parent audit: [`s0-evidence.md`](s0-evidence.md). Spec: Master Spec §20.2 S2 + G2 schedule/outbox adjacency.  
Zero-dupe package: [`s2-external-zero-dupe.md`](s2-external-zero-dupe.md).  
Always-on residual: [`s2-always-on-residual.md`](s2-always-on-residual.md).  
Effect-ledger product writer: [`s2-effect-ledger-writer.md`](s2-effect-ledger-writer.md).

| Field | Value |
| --- | --- |
| **Audit date** | 2026-11-20 (**Wave87** schedule-offers JSON-off — S2 still **Not Go**; no fake Go) |
| **HEAD** | `e0ef7f3` (0.1.6) — leap uncommitted; S2 foundations on dirty main |
| **Tree** | F06/F07/F22/F26 **Done (tree)** + external zero-dupe **pass** + always-on residual **Done (tree)** + conversation outbox SQLite foundations **Done (tree)** + effect-ledger product dual-write foundations **Done (tree)** |
| **Wave44 pointer** | Parent [`s0-evidence.md`](s0-evidence.md) · [`WAVE44-S0-S5-NOT-GO-MATRIX.md`](WAVE44-S0-S5-NOT-GO-MATRIX.md) · [`WAVE43-F13-F24-STOP-LINE.md`](WAVE43-F13-F24-STOP-LINE.md) — automated S2 launch-slice residuals exhausted; gate still **Not Go**; leap still **#1** |

## Spec Go criterion

Scheduled read-only custom agent runs and delivers **exactly once** at local chat-log level; stale worker and sleep recovery; quiet hours; unattended patch **stages only for approval**. **Go:** zero duplicate external sends in supported simulated fixtures.

## Requirement → evidence

| Requirement | Evidence | Verdict |
| --- | --- | --- |
| Unattended effect-site ceiling | `test_unattended_ceiling` **7 OK** (alone this pass) | **pass** (unit) |
| Schedule tool strip / publish grants | F06/F07 in unattended suite; social grant paths | **pass** (unit); broader social matrix **partial** |
| Trigger registry / MISFIRE | `test_f26_triggers` **11 OK** (this batch) | **pass** (focused unit) |
| Orchestrator schedules + quiet hours | `test_orchestrator_schedule` **31 OK** | **pass** (unit); quiet-hours mock prints expected stderr |
| Per-task mode/model pin on wake | `test_f22_task_pins` historically **8 OK** | **pass** (unit); all wake-path isolation **partial** |
| Exactly-once local chat delivery | Outbox helpers + OUT-01 reclaim oracle (`test_s2_always_on_residual` crash→one pair); durable SQLite conversation outbox foundations **Done (tree)** (`test_s1_chat_memory_outbox_migration` **10 OK**; flag default **off**) | **pass** (automated launch slice + opt-in WAL foundations); product default still process-local |
| Zero duplicate **external** sends (simulated) | `test_s2_external_zero_dupe` **12 OK** — Gmail/Calendar/social/MCP fakes; duplicate ticks; ambiguous timeout; reconcile | **pass** (simulated Go package) |
| Effect ledger product dual-write (PR-17 foundations) | `test_s2_effect_ledger_writer` **9 OK** — `PROMETHEUS_EFFECT_LEDGER_SQLITE` (default **off**); JSONL always written; WAL mirror + dual-read | **pass** (foundations); product default still JSONL-only |
| Effect ledger JSONL-off cutover | `test_s2_effect_ledger_jsonl_off` **9 OK** — `PROMETHEUS_EFFECT_LEDGER_JSONL_OFF` (default **off**; fail-closed without sqlite); skip `effects/ledger.jsonl`; SQLite-primary reload — see [`s2-effect-ledger-jsonl-off.md`](s2-effect-ledger-jsonl-off.md) / [`WAVE53-S2-EFFECT-LEDGER-JSONL-OFF.md`](WAVE53-S2-EFFECT-LEDGER-JSONL-OFF.md) | **pass** (opt-in foundations Done (tree); product-on soak not claimed) |
| Orchestrator-schedules SQLite dual-write | `test_s2_orchestrator_schedules_sqlite` **8 OK** — `PROMETHEUS_ORCHESTRATOR_SCHEDULES_SQLITE` (default **off**); `_save` → `legacy_orchestrator_schedules`; JSON still written — see [`s2-orchestrator-schedules-sqlite.md`](s2-orchestrator-schedules-sqlite.md) / [`WAVE84-S2-ORCHESTRATOR-SCHEDULES-SQLITE.md`](WAVE84-S2-ORCHESTRATOR-SCHEDULES-SQLITE.md) | **pass** (opt-in foundations Done (tree); product-on soak not claimed) |
| Orchestrator-schedules JSON-off cutover | `test_s2_orchestrator_schedules_json_off` **8 OK** — `PROMETHEUS_ORCHESTRATOR_SCHEDULES_JSON_OFF` (default **off**; fail-closed without sqlite); skip `orchestrator_schedules.json`; SQLite-primary reload — see [`s2-orchestrator-schedules-json-off.md`](s2-orchestrator-schedules-json-off.md) / [`WAVE85-S2-ORCHESTRATOR-SCHEDULES-JSON-OFF.md`](WAVE85-S2-ORCHESTRATOR-SCHEDULES-JSON-OFF.md) | **pass** (opt-in foundations Done (tree); product-on soak not claimed) |
| Schedule-offers SQLite dual-write | `test_s2_schedule_offers_sqlite` **8 OK** — `PROMETHEUS_SCHEDULE_OFFERS_SQLITE` (default **off**); `_write_offers` → `legacy_schedule_offers`; JSON still written — see [`s2-schedule-offers-sqlite.md`](s2-schedule-offers-sqlite.md) / [`WAVE86-S2-SCHEDULE-OFFERS-SQLITE.md`](WAVE86-S2-SCHEDULE-OFFERS-SQLITE.md) | **pass** (opt-in foundations Done (tree); product-on soak not claimed) |
| Schedule-offers JSON-off cutover | `test_s2_schedule_offers_json_off` **8 OK** — `PROMETHEUS_SCHEDULE_OFFERS_JSON_OFF` (default **off**; fail-closed without sqlite); skip `schedule_offers.json`; SQLite-primary reload — see [`s2-schedule-offers-json-off.md`](s2-schedule-offers-json-off.md) / [`WAVE87-S2-SCHEDULE-OFFERS-JSON-OFF.md`](WAVE87-S2-SCHEDULE-OFFERS-JSON-OFF.md) | **pass** (opt-in foundations Done (tree); product-on soak not claimed) |
| Product dual-write→off flag soak | `test_s1_s2_product_flag_soak` **8 OK** — 16-pair catalog; defaults-off + fail-closed + both-on + multi-store smoke — see [`s1-s2-product-flag-soak.md`](s1-s2-product-flag-soak.md) / [`WAVE88-S1-S2-PRODUCT-FLAG-SOAK.md`](WAVE88-S1-S2-PRODUCT-FLAG-SOAK.md) | **pass** (soak foundations Done (tree); operator product-default-on not claimed) |
| Always-on resident / inbox suite | `test_always_on_agents` **39 OK** (re-verified Wave10a) | **pass** (suite honesty) |
| Stale worker / sleep recovery | `reclaim_outbox` units + OUT-01 reclaim→exactly-once chat | **pass** (automated); broader sleep/reboot matrix thin |
| Unattended patch stages for approval only | `agents/unattended_patch.py` + staging oracles **6 OK**; ambient F06 deny preserved | **pass** (staging helper Done (tree)); full AA-09 candidate-workspace product path residual |

## Missing proof for full S2 Go

1. ~~Supported simulated fixtures proving zero duplicate external sends~~ **Done** — see `s2-external-zero-dupe.md` (simulated; live Google reconcile residual).
2. ~~Triage and green `test_always_on_agents`~~ **Done** — **39 OK**.
3. ~~Sleep / stale-worker reclaim E2E tied to chat-log exactly-once~~ **Done (tree)** for automated OUT-01 — see `s2-always-on-residual.md`.
4. ~~Schedule→approval-only patch staging E2E~~ **Done (tree)** — staging helper + oracles (**6 OK**).
5. ~~Effect-ledger product writer dual-path foundations~~ **Done (tree)** — see `s2-effect-ledger-writer.md` (flag default **off**). ~~JSONL-off cutover~~ **Done (tree)** — see `s2-effect-ledger-jsonl-off.md` (Wave53; flag default **off**). ~~Product flag soak foundations~~ **Done (tree)** — see `s1-s2-product-flag-soak.md` (Wave88; defaults stay **off**; operator product-on open).
6. ~~Orchestrator-schedules SQLite dual-write foundations~~ **Done (tree)** — see `s2-orchestrator-schedules-sqlite.md` (Wave84; flag default **off**). ~~JSON-off cutover~~ **Done (tree)** — see `s2-orchestrator-schedules-json-off.md` (Wave85; flag default **off**; fail-closed). ~~Schedule-offers SQLite dual-write~~ **Done (tree)** — see `s2-schedule-offers-sqlite.md` (Wave86; flag default **off**). ~~Offers JSON-off~~ **Done (tree)** — see `s2-schedule-offers-json-off.md` (Wave87; flag default **off**; fail-closed).
7. Leap commit + Actions.
8. Live Google provider reconcile E2E (explicit residual; not required for simulated Go package).

## Ranked S2 blockers (updated)

1. Leap commit (shared with S0) + Actions  
2. Live Google reconcile (S3-adjacent residual)  
3. ~~SQLite WAL conversation outbox~~ **foundations Done (tree)** (flag default **off**); ~~effect-ledger product writer dual-path~~ **foundations Done (tree)** (`test_s2_effect_ledger_writer` **9 OK**); ~~JSONL-off cutover~~ **Done (tree)** (`test_s2_effect_ledger_jsonl_off` **9 OK**; Wave53); ~~orchestrator-schedules SQLite dual-write~~ **Done (tree)** (`test_s2_orchestrator_schedules_sqlite` **8 OK**; Wave84); ~~schedules JSON-off~~ **Done (tree)** (`test_s2_orchestrator_schedules_json_off` **8 OK**; Wave85); ~~schedule-offers SQLite dual-write~~ **Done (tree)** (`test_s2_schedule_offers_sqlite` **8 OK**; Wave86); ~~offers JSON-off~~ **Done (tree)** (`test_s2_schedule_offers_json_off` **8 OK**; Wave87); ~~product flag soak foundations~~ **Done (tree)** (`test_s1_s2_product_flag_soak` **8 OK**; Wave88); flag defaults still **off** / operator product-on open; inventoried dual-write→JSON-off launch-slice chain exhausted (Wave87)
