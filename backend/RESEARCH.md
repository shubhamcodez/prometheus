# Prometheus Backend — Domain Map & Research Index

> **Tier 2 Domain Index** | **KB Constitution:** [`../knowledge_base/README.md`](../knowledge_base/README.md) | **Baseline Commit:** `602ece8`

This file indexes backend subsystems with active quantitative/architectural scoring contracts, maps cross-package invariants, and tracks archived experiment scripts (none deleted; all benchmarks live in deterministic pytest/unittest suites).

---

## 1. Indexed Modules & Scoring Contracts

| Subsystem | Leaf Folder & Ledger | KB System Page | Primary KPIs & Hard Gates | Verification Suite |
|---|---|---|---|---|
| **Unified Ontology Layer** | [`ontology/README.md`](ontology/README.md) | [`../knowledge_base/ontology/system-reference.md`](../knowledge_base/ontology/system-reference.md) | (`T-01` live): `0.0%` stale functional contradiction rate (`75.0% -> 0.0%`), `100.0%` 2-hop recall@4 (`0.0% -> 100.0%`), `0.73–0.79 ms` p95 latency; `0` false-allows + `100.0%` attested read recall (`40.0% -> 100.0%`) + `332` surfaces / `23` triggers G0 parity; `100.0%` transitive PROV-O lineage recall; `100.0%` multi-step plan non-clobbering (`30.0% -> 100.0%`) + `100.0%` I-07 disjointness (`50.0% -> 100.0%`). | `python -m pytest tests/test_ontology_*.py` |

---

## 2. Cross-Package Integration Contracts (Rules That Keep Getting Rediscovered)

1. **`ontology` $\leftrightarrow$ `memory` (`store.py`, `facts.py`, `writeback.py`, `retrieval.py`, `dreaming.py`, `prompt_assembly.py`):**
   - `MemoryStore` remains the primary vector/BM25-lexical hybrid index (`0.50 cosine + 0.20 lexical + 0.15 retention + 0.15 importance`). Do **not** alter `W_COSINE`, `W_LEXICAL`, `W_RETENTION`, or `W_IMPORTANCE`.
   - `OntologyStore` maintains canonical entities, aliases, and bi-temporal `FactClaim` rows. Functional supersession in `OntologyStore` retires the superseded `source_chunk_id` in `MemoryStore` so `FACTS FOR THIS TURN` never injects stale functional values alongside new ones.
   - `MemoryStore.delete(..., tombstone=True)` retracts any `OntologyStore` claims linked to `chunk_id` and records a tombstone so neither `MemoryStore` nor `OntologyStore` can resurrect deleted user facts across restarts or `revert_last_dream()`.
   - `stable_core_facts(limit=5)` and `_cached_stable_text` in `prompt_assembly.py` must remain deterministic and independent of per-turn queries so LLM provider KV-caches stay warm.

2. **`ontology` $\leftrightarrow$ `runtime` & `surfaces` (`effects.py`, `gateway.py`, `execution_policy.py`, `plugins/runtime.py`, `surfaces/registry.py`):**
   - `WRITE_KINDS` and `UNATTENDED_BLOCKED_KINDS` in `execution_policy.py` must stay exact-match aligned with `ontology.actions.derive_write_kinds()` and `derive_unattended_blocked_kinds()`.
   - `gateway.authorize_action(action_id, ...)` provides fine-grained `ActionSpec` authorization (admitting attested `PURE_READ` / `ACTIVE_READ` actions in Ask/Plan mode while blocking all mutating or unattested actions and flagging `requires_ledger` on irreversible `EXTERNAL_WRITE` actions).
   - Every static FastAPI route in `main.py` (including `GET /memory/ontology`) must be attested in `surfaces/attestation.py` and listed in `docs/release/callable-surface-registry.yaml`.

3. **`ontology` $\leftrightarrow$ `agents` & `tools` (`supervisor.py`, `router.py`, `skills.py`, `code_index.py`, `task_brief.py`):**
   - `_sanitize_plan_entry` in `supervisor.py` routes single-step mail/calendar requests to `google`, **except** when a step explicitly targets `coding` / `code-task` / `swe-fix` to compute/plot/analyze data referencing upstream mail/calendar text (`skills_dag.py`).
   - `code_index.py::build_index` keeps its fast incremental stamp loop intact; `workspace_graph.py::build_workspace_graph` layers cached structural edges (`imports`, `inherits`, `covers`, `governs`) without slowing `search_code`.
   - `task_brief.py` prefers structured file-read/file-write tool events when present before falling back to prose path regexes.

4. **`ontology` $\leftrightarrow$ `learning` & `lineage` (`lineage.py`, `repo_mining.py`, `practice_generator.py`, `assess.py`, `progress.py`):**
   - Every derived artifact (`writeback` fact, `dream` consolidation, `learning` item/assessment/progress, spilled `artifact://` note) records a PROV-O edge in `ontology_provenance`.
   - `verify_assessment_disjointness` enforces **I-07** on both `item_family` vs `held_out_family` strings and normalized hidden-case input/expected fingerprints.
   - Practice generation (`PracticeGenerator`, `HistoricalRepoMiner`) never sets `mastery_eligible=True` and never alters `docs/architecture/learning-claim-eligibility.yaml` (`attested: false`).

---

## 3. Code Archive (`ARCHIVE.md` Ledger)

No temporary experiment scripts have been deleted; all Control vs. Challenger evaluations and ablations are permanently reproducible in `backend/tests/test_ontology_eval.py`.
