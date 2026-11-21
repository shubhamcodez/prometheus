# S2 external zero-dupe send fixtures (0.2.0)

## Go criterion addressed

Master Spec §20.2 S2: **zero duplicate external sends in supported simulated fixtures.**

## What landed

| Piece | Path | Role |
| --- | --- | --- |
| Effect ledger | `backend/runtime/effect_ledger.py` | Intent → succeeded / failed / unknown / reconcile; duplicate keys refuse a new send |
| External send | `backend/runtime/external_send.py` | At-most-once executor + `FakeProvider` (gmail/calendar/social/mcp) + scheduled tick helper |
| Product hook | `backend/agents/hitl.py` `maybe_gate_google` | Write ops with `idempotency_key` in args are ledger-wrapped |
| Fixtures | `backend/tests/test_s2_external_zero_dupe.py` | Deterministic zero-dupe oracles (no live Google) |

## Oracle coverage

1. Duplicate Gmail send tick → one provider call  
2. Duplicate Calendar `event_create` tick → one provider call  
3. Social + MCP simulated publishes → one provider call each  
4. Ambiguous timeout → `unknown`; blind retry → **zero** additional sends  
5. Reconcile absent → exactly one retry send; further ticks dedupe  
6. Reconcile found → no resend  
7. F26 occurrence admit + send on duplicate scheduler ticks → one send  
8. High-impact misfire `catch_up` capped to one fire + ledger dedupe  
9. `maybe_gate_google` honors `idempotency_key` without calling live Google  

## How to run

```text
cd backend
python -m unittest tests.test_s2_external_zero_dupe -q
```

Expected: **12 OK** (alone).

## Residual (not required for this Go package)

| Residual | Notes |
| --- | --- |
| Live Google OAuth reconcile E2E | Not required for S2 simulated Go. Needs connected Google session + provider `get` probe after ambiguous timeout. Track under S3 Google approval/reconcile. |
| Full `test_always_on_agents` wall | Closed separately Wave10a — **39 OK** + `test_s2_always_on_residual` **6 OK** (see `s2-always-on-residual.md`). |
| SQLite WAL effect table | Opt-in product dual-write **Done (tree)** (`test_s2_effect_ledger_writer` **9 OK**; see [`s2-effect-ledger-writer.md`](s2-effect-ledger-writer.md); `PROMETHEUS_EFFECT_LEDGER_SQLITE` default **off**). JSONL remains default writer; JSONL-off cutover open. |
| Interactive Google writes without key | Legacy path unchanged — ledger activates only when `idempotency_key` is present (scheduled/external). |

## Spec mapping

- ADR-06 intent/effect ledger, unknown, no blind retries  
- ADR-07 high-impact misfire bound (no week of external sends)  
- F26 occurrence idempotency used by `scheduled_send_tick`  
