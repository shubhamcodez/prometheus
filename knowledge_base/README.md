# Prometheus Knowledge Base — Constitution & Subsystem Router

> **Tier 0 Constitution & Router** | **Baseline Commit:** `602ece8` | **Last Verified:** `2026-12-01`

This directory is the canonical **Tier 0 / Tier 1** architectural and experimental router for Prometheus (`D:\JARVIS`), governed by the 4-tier `develop-systematically` hierarchy:
1. **Tier 0 (`knowledge_base/README.md`, `knowledge_base/decisions/`):** Global invariants, subsystem task router, Sharp Edges, and Architecture Decision Records (ADRs).
2. **Tier 1 (`knowledge_base/<area>/`):** Active system specifications, mathematical formulas, lattice laws, and `[verified: path::Symbol]` code citations.
3. **Tier 2 (`backend/RESEARCH.md`):** Domain map indexing leaf packages, scoring contracts, and cross-package rules.
4. **Tier 3 (`backend/<module>/README.md`):** Leaf module live methods, frozen scoring contracts, and 7-pillar forensic experiment ledgers.

---

## 1. Global Architectural & Safety Constitution

1. **Local-First & Zero External Infrastructure:** No external graph databases (Neo4j), no RDF/OWL/SPARQL engines, no Docker dependencies. Structured state uses pure Python (`dataclass`, `StrEnum`, `sqlite3` WAL mode) rooted under `config.data_root()`.
2. **Zero Extra Hot-Path LLM Calls:** Entity extraction, functional slot supersession, 2-hop graph expansion, PROV-O lineage recording, AST workspace indexing, and skill-DAG pre-flight validation execute deterministically in `< 2.0 ms` p95 without extra model calls.
3. **Hard Runtime Execution Ceilings:** Run-mode gates (`Ask`, `Plan`, `Architect`, `Draft`, `Agent`), `UNATTENDED_BLOCKED_KINDS`, capability gateway (`runtime/gateway.py`), and G0 surface/trigger registries fail closed in code, never by prompt instruction alone.
4. **Prefix KV-Cache Byte-Stability & Untrusted Data Boundary:** Stable prompt prefixes (`memory/prompt_assembly.py::_cached_stable_text`, `memory/facts.py::stable_core_facts`) remain deterministic and order-invariant across query/retention shifts. All retrieved episodic chunks and ontology claims enter the dynamic prompt tagged `untrusted_retrieved`—never as instructions.
5. **Benchmark Fixture Immutability:** Never modify `backend/benchmarks/fixtures/*/tests`.

---

## 2. Subsystem Task Router

| Task / Area | Tier 1 System Reference | Tier 2 Domain Index | Tier 3 Leaf Contract & Ledger | Primary Code Surface |
|---|---|---|---|---|
| **Unified Ontology Layer** (Entities, Bi-Temporal Claims, Actions, PROV-O, Workspace Graph, Skill DAG, Competency) | [`ontology/system-reference.md`](ontology/system-reference.md) | [`../backend/RESEARCH.md`](../backend/RESEARCH.md) | [`../backend/ontology/README.md`](../backend/ontology/README.md) | `backend/ontology/` |
| **Memory, Retrieval & Dreaming** | [`ontology/system-reference.md#2-bi-temporal-entity--claim-graph`](ontology/system-reference.md) | [`../backend/RESEARCH.md`](../backend/RESEARCH.md) | [`../backend/ontology/README.md`](../backend/ontology/README.md) | `backend/memory/` |
| **Capability Gateway, Effects & Surface Attestation (G0)** | [`ontology/system-reference.md#1-action-capability--surface-ontology`](ontology/system-reference.md) | [`../backend/RESEARCH.md`](../backend/RESEARCH.md) | [`../backend/ontology/README.md`](../backend/ontology/README.md) | `backend/runtime/`, `backend/surfaces/`, `backend/agents/execution_policy.py` |
| **Orchestrator, Supervisor & Typed Skills** | [`ontology/system-reference.md#4-typed-skill-dag--competency-curriculum`](ontology/system-reference.md) | [`../backend/RESEARCH.md`](../backend/RESEARCH.md) | [`../backend/ontology/README.md`](../backend/ontology/README.md) | `backend/agents/supervisor.py`, `backend/agents/router.py`, `backend/tools/skills.py`, `.agents/skills/` |
| **Learning Pilot, Protected Grader & Lineage (I-07 / I-08)** | [`ontology/system-reference.md#3-w3c-prov-o-lineage--workspace-graph`](ontology/system-reference.md) | [`../backend/RESEARCH.md`](../backend/RESEARCH.md) | [`../backend/ontology/README.md`](../backend/ontology/README.md) | `backend/learning/`, `backend/runtime/lineage.py` |

### Architecture Decision Records (`decisions/`)
- [`ADR-0001-unified-ontology-layer.md`](decisions/ADR-0001-unified-ontology-layer.md) — Embedded SQLite WAL Unified Ontology Layer across Memory, Actions, PROV-O Lineage, Workspace Impact, and Skill/Competency DAGs.

---

## 3. Global Sharp Edges (Do Not Rediscover)

- **Windows SQLite Handle Locking (`WinError 32`):** Tests frequently wrap `config.data_root` inside `tempfile.TemporaryDirectory()` scopes that exit *before* `TestCase.tearDown`. Any SQLite store under `data_root()` must close connections at transaction boundaries (while serving hot reads from a file-stamp-validated in-memory cache) and register reset hooks in `backend/tests/_isolation.py::reset_process_test_state`.
- **CI Default `run_mode` vs Test Fixture Default:** Product default in `config.py::_DEFAULTS["run_mode"]` is `"ask"`, while `backend/tests/conftest.py` seeds `"agent"` for pytest and gate tests explicitly patch `get_run_mode` back to `"ask"` or `"plan"`. Generic `apply_supervisor_gates` in Ask/Plan mode must continue dropping untyped mutating specialists (`shell`, `desktop`, `browser`, `mcp`, generic `google`), while action-level `authorize_action` admits explicitly attested `PURE_READ` / `ACTIVE_READ` operations (`google.calendar.read`, `google.gmail.read`, attested read-only MCP tools).
- **Static Surface Introspection Gate (G0):** Every `@app.<method>` route added to `backend/main.py` is statically scanned by `surfaces/introspection.py::inventory_http_routes` and must have a matching attested entry in `docs/release/callable-surface-registry.yaml` or `test_g0_introspection.py` / `verify_registry_pin.py` fails closed.
- **`MemoryStore` Hybrid Weights Pin:** `W_COSINE=0.50`, `W_LEXICAL=0.20`, `W_RETENTION=0.15`, `W_IMPORTANCE=0.15` in `backend/memory/store.py` are pinned by `test_memory_bank.py` and `test_perf_paths.py`. Ontology graph expansion augments `expand_links` / `retrieve_facts` without altering the hybrid rank weights.
