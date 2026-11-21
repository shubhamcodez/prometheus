# S1 transport enrollment — launch-slice adapters

**Date:** 2026-11-19  
**Verdict:** Launch-slice adapters **Done (tree)** (`schedule_wake` / `peer_ask` / `custom_agent_routine` share pin freeze + `admit_write_kind`). **S1 gate remains Not Go** (leap commit, Actions still open; LangGraph checkpointer foundations — see [`s1-graph-checkpointer.md`](s1-graph-checkpointer.md); TaskSpec/SQLite outbox — see [`s1-admission-outbox.md`](s1-admission-outbox.md); task-machine E2E — see [`s1-task-machine-e2e.md`](s1-task-machine-e2e.md)).  
**Parent:** [`s1-evidence.md`](s1-evidence.md)

## Spec Go criterion (slice)

F08 / I-06: streaming, non-streaming, scheduled, and delegated work use the **same** admission / policy logic — transport adapters only. S1 Go still needs crash/reconnect/conflict/denial correct **and** leap/Actions proof; this pack closes the **schedule / peer / custom-agent adapter enrollment** residual named in `s1-evidence.md`.

## What “full transport enrollment” means in-repo

| Layer | Meaning |
| --- | --- |
| Surfaces | Interactive `stream` / `non_stream` already call `admit_turn_preamble` in `main.py` |
| Gateway / write-gate | Every enrolled transport evaluates writes through `admit_write_kind` (unattended ceiling on schedule + routine) |
| Admission adapters | Internal wakes must call `enroll_internal_transport` before the graph — pin freeze + `orchestrator_fire` + shared meta |
| Not claimed | Voice/webhook/A2A/CI families, leap commit, Actions; TaskSpec/SQLite outbox foundations are a sibling pack ([`s1-admission-outbox.md`](s1-admission-outbox.md)) |

## What landed

| Piece | Path |
| --- | --- |
| Registry + enroll API | `backend/agents/admission.py` — `ENROLLED_TRANSPORTS`, `enroll_internal_transport`, `enrollment_write_gate` |
| Schedule wake adapter | `agents/orchestrator_schedule._fire_one` |
| Custom-agent routine adapter | `custom_agents/scheduler._invoke` |
| Peer `ask <name>` adapter | `custom_agents/dialogue._typed_peer_reply` (+ server `commit_turn_pair`) |
| Oracle suite | `backend/tests/test_s1_transport_enrollment.py` **10 OK** |

### Trigger / ceiling matrix

| Transport | Trigger | Unattended | Skips schedule re-parse |
| --- | --- | --- | --- |
| `stream` / `non_stream` | interactive (or delegated via preamble) | no | no (unless `orchestrator_fire`) |
| `schedule_wake` | scheduled | yes | yes |
| `custom_agent_routine` | scheduled | yes | yes |
| `peer_ask` | delegated | no | yes |

## Verify

```text
cd backend
python -m unittest tests.test_s1_transport_enrollment -q
```

Expected: **10 OK**. Related: `tests.test_orchestrator_schedule` + `tests.test_agent_dialogue` still green.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. ~~Full TaskSpec / SQLite durable admission outbox foundations~~ **Done (tree)** — see [`s1-admission-outbox.md`](s1-admission-outbox.md); broader surface wiring / full store migration still open  
3. ~~Broader LangGraph persistence / auto-replan / hard budget exhaustion E2E (task-machine residual)~~ **Done (tree)** for automated launch slice — see [`s1-task-machine-e2e.md`](s1-task-machine-e2e.md); ~~LangGraph checkpointer foundations~~ **Done (tree)** — see [`s1-graph-checkpointer.md`](s1-graph-checkpointer.md); ~~product `ainvoke` wiring~~ **Done (tree)** — see [`s1-ainvoke-wiring.md`](s1-ainvoke-wiring.md); auto-replan *execution* + default checkpointed graph still open  
4. Non-launch-slice triggers (voice raw path, webhook, A2A, …) — out of this named residual

Do **not** declare S1 Go from this evidence alone.
