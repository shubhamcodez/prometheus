# S1 default checkpointed product router graph — feature-flag foundations (0.2.0)

**Date:** 2026-11-19  
**Wave:** Wave17  
**Verdict:** Default checkpointed product graph **feature-flag / dual-path foundations Done (tree)** (`test_s1_default_checkpointed_graph` **11 OK**; sibling S1 suites still green: ainvoke wiring **9 OK**, graph checkpointer **11 OK**, transport enrollment **10 OK**, admission outbox **7 OK**, task-machine E2E **4 OK**, F10 task machine **10 OK**, orchestrator schedule **31 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md)

## Spec Go criterion (slice)

Master Spec §1 F10 / §20.2 S1 adjacency after product `ainvoke` wiring:

- Product `_get_router_graph` / schedule / peer / routine can run a **checkpointed** router when opted in
- Bare `create_router_graph()` stays uncheckpointed (dual-path safe for legacy / unit callers)
- Flag default remains **off** (safe opt-path; no silent behavior change)

This pack closes the **default checkpointed product graph (safe opt-path / feature-flag)** residual named after Wave16 ainvoke wiring. It does **not** claim S1 Go, flip the product default to always-on checkpointing, automatic replan *execution*, or full JSON→SQLite migration.

## What landed

| Piece | Path |
| --- | --- |
| Flag + product factory | `backend/agents/graph_checkpoint.py` — `graph_checkpoint_enabled`, `get_product_router_graph`, `reset_product_router_graph_for_tests` |
| Env / settings | `PROMETHEUS_GRAPH_CHECKPOINT` (env wins); settings key `graph_checkpoint` default **False** in `config._DEFAULTS` |
| Interactive | `main._get_router_graph` → product factory (caches plain when off; checkpointed singleton when on) |
| Schedule / peer / routine | `orchestrator_schedule._fire_one`, `custom_agents.dialogue._typed_peer_reply`, `custom_agents.scheduler._invoke` |
| Router docstring | `agents/router.py` |
| Oracle suite | `backend/tests/test_s1_default_checkpointed_graph.py` **11 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Default off | env unset + settings false → `graph_checkpoint_enabled() is False` |
| Settings opt-in | env unset + settings true → on |
| Env opt-in / out | `1`/`true` on; `0`/`off` off |
| Flag off → plain | `get_product_router_graph` calls `create_router_graph()` with no checkpointer |
| Flag on → checkpointed | `get_state` works; process singleton reuse |
| Dual-path | bare `create_router_graph()` still uncheckpointed when flag on |
| Persist | `ainvoke_with_config` + reopen `get_state` |
| main | `_get_router_graph` respects flag |
| Surfaces | schedule / peer / routine source uses `get_product_router_graph` |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_default_checkpointed_graph tests.test_s1_ainvoke_wiring tests.test_s1_graph_checkpointer tests.test_s1_transport_enrollment tests.test_s1_admission_outbox tests.test_s1_task_machine_e2e tests.test_f10_pr07_task_machine tests.test_orchestrator_schedule -q
```

Expected: **11 OK** + **9 OK** + **11 OK** + **10 OK** + **7 OK** + **4 OK** + **10 OK** + **31 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Product flag default remains **off** — always-on checkpointed product default is a separate product decision (not claimed here)  
3. ~~Automatic replan *execution* beyond halt + refuse storms~~ **Done (tree)** — see [`s1-auto-replan-execution.md`](s1-auto-replan-execution.md)  
4. Full migration of JSON task snapshots / conversation outbox / effect ledger into one SQLite schema  
5. Broader admission surface wiring (`admit_task_spec` on every interactive turn)

Do **not** declare S1 Go from this evidence alone.
