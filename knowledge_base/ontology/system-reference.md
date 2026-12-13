---
area: ontology
status: active
last_verified: 2026-12-01
verified_commit: 436845e
adr: ADR-0001
leaf_readme: ../../backend/ontology/README.md
domain_index: ../../backend/RESEARCH.md
---

# Unified Ontology Layer — System & Method Reference

> **Scope:** Active architecture, invariants, lattice laws, and cross-module contracts for `backend/ontology/`. For frozen evaluation splits and the 7-pillar forensic experiment ledger, see [`backend/ontology/README.md`](../../backend/ontology/README.md).

---

## 1. Action, Capability & Surface Ontology

- **Effect Lattice:** Actions are typed via `ActionSpec` `[verified: backend/ontology/schema.py::ActionSpec]` over `EffectClass` `[verified: backend/runtime/effects.py::EffectClass]`:
  $$\text{PURE\_READ} \prec \text{ACTIVE\_READ} \prec \text{STAGED\_WRITE} \prec \text{LOCAL\_WRITE} \prec \text{EXTERNAL\_WRITE} \prec \{\text{HIGH\_IMPACT}, \text{UNTRUSTED\_EXECUTION}\}$$
- **Hard Safety Laws:**
  1. Every action with `effect_class == EXTERNAL_WRITE` and `reversibility == IRREVERSIBLE` mandates `requires_ledger = True` (`runtime/effect_ledger.py`) `[verified: backend/ontology/actions.py::requires_effect_ledger]`.
  2. `derive_write_kinds()` and `derive_unattended_blocked_kinds()` match `agents/execution_policy.py::WRITE_KINDS` and `UNATTENDED_BLOCKED_KINDS` with zero silent widening `[verified: backend/ontology/actions.py::derive_write_kinds]`.
  3. `authorize_action(action_id, ...)` `[verified: backend/runtime/gateway.py::authorize_action]` admits attested `PURE_READ` / `ACTIVE_READ` operations (such as `google.calendar.read`, `google.gmail.read`, or explicitly registered read-only MCP tools) in `Ask`/`Plan` mode while denying all mutating or unattested actions (`google.gmail.send`, `google.calendar.write`, `mcp.write`, `shell`, `desktop`, `workspace_write`).
  4. `audit_surface_registry_consistency()` cross-checks every surface in `docs/release/callable-surface-registry.yaml` and every trigger in `docs/release/trigger-registry.yaml` against the Action Ontology `[verified: backend/ontology/actions.py::audit_surface_registry_consistency]`.

---

## 2. Bi-Temporal Entity & Claim Graph

- **Storage & Concurrency:** Persisted in `<data_root()>/ontology/ontology.sqlite` (`WAL` mode, `NORMAL` sync, foreign keys enabled) with write-through in-connection cache refresh (`_refresh_after_write`) and transaction-scoped connection closure (`< 0.8 ms` p95 hot-turn overhead, zero Windows file-handle leaks) `[verified: backend/ontology/store.py::OntologyStore]`.
- **Bi-Temporal Functional Invariant:**
  - Each `FactClaim` `[verified: backend/ontology/schema.py::FactClaim]` carries valid-time (`valid_from`, `valid_until`) and transaction-time (`asserted_at`, `retracted_at`, `superseded_by`).
  - SQLite enforces at most one active functional claim per `(subject_id, predicate)`:
    ```sql
    CREATE UNIQUE INDEX idx_ontology_functional_active
    ON ontology_claims(subject_id, predicate)
    WHERE is_functional = 1 AND valid_until IS NULL AND retracted_at IS NULL;
    ```
  - When a functional claim supersedes an earlier claim backed by `source_chunk_id` in `MemoryStore`, `writeback.py` / `memory_graph.py` retires the stale `MemoryStore` fact row so prompt assembly never surfaces contradictory attributes `[verified: backend/ontology/memory_graph.py::sync_fact_to_ontology]`.
- **Scoped Preferences & Polarity:** Multi-valued predicates (`prefers`, `avoids`, `constraint`) supersede only on opposite polarity for the same normalized target or mutually exclusive preference conflict group (e.g., `ui_theme: dark mode` vs `light mode`), preserving orthogonal preferences (`pytest`, `tea`).
- **Hub-Damped 2-Hop Untrusted Retrieval Expansion:** `expand_entity_neighbors` traverses up to 2 entity-claim hops from query-matched entities (`max_results=3..4`, `damp_owner_hub=True` so entity-specific queries do not pivot backward through the high-degree `owner:self` hub), returning provenance-tagged lines explicitly marked `trust_tier=untrusted_retrieved` `[verified: backend/ontology/memory_graph.py::expand_entity_neighbors]`.

---

## 3. W3C PROV-O Lineage & Structural Workspace Graph

- **Cross-Store PROV-O Closure:** `ontology_provenance` records `wasDerivedFrom`, `wasGeneratedBy`, `wasAttributedTo`, and `governedByConsent` edges across `chat:{id}`, `fact:{id}`, `chunk:{id}`, `dream:{ts}`, `artifact://{id}`, and `learning:{kind}:{id}` `[verified: backend/ontology/provenance.py::record_derivation]`.
- **Transitive Retraction (`WITH RECURSIVE`):** `cascade_retract_source(source_uri)` discovers all downstream artifacts in $O(\log N)$ indexed SQLite hops (cycle-safe) and retracts derived ontology claims and non-pinned derived memory items `[verified: backend/runtime/lineage.py::cascade_retract_source]`.
- **Workspace Blast-Radius Graph:** `build_workspace_graph(root)` indexes Python AST imports/inheritance, JS/TS/Rust module imports, `TestSuite --covers--> File|Surface` links, and `DECISIONS.md` governance edges, exposing `impact_subgraph(root, files)` for scoped decision injection in `memory/prompt_assembly.py` `[verified: backend/ontology/workspace_graph.py::impact_subgraph]`.

---

## 4. Typed Skill-DAG & Competency Curriculum

- **Typed `SKILL.md` Contracts:** `tools/skills.py::_parse_frontmatter` parses `domain_concepts`, `inputs`, `produces`, `actions_used`, `requires_state`, and `verifiers` into `SkillContract` `[verified: backend/ontology/skills_dag.py::skill_contract_from_record]`.
- **Non-Clobbering Multi-Step DAG Validation:** `validate_and_repair_plan_dag` `[verified: backend/ontology/skills_dag.py::validate_and_repair_plan_dag]` preserves downstream computation/plotting steps (`coding` / `code-task` / `swe-fix` producing `ComputedResult` or `PlotArtifact`) when their goals reference upstream `google` / `calendar` / `gmail` outputs, attaches `depends_on` edges where `Step[i].produces ∩ Step[j].inputs != ∅`, and evaluates `requires_state` preconditions (`DesktopArmed`, `ShellEnabled`, `WorkspaceLinked`, `GoogleOAuth`).
- **Competency DAG & I-07 Disjointness:** `ontology/competency.py` defines prerequisite relations over `SkillConcept` nodes for mastery-gated `recommend_next_skills(owner_id)` and enforces `verify_assessment_disjointness` over both family IDs and normalized hidden-case input/expected fingerprints `[verified: backend/ontology/competency.py::verify_assessment_disjointness]`.

---

## Change log

| Date | Commit | Summary |
|---|---|---|
| 2026-12-01 | `436845e` | `ADD` Initial Unified Ontology Layer specification (`ADR-0001`, baseline `602ece8 -> 436845e`) across `ontology/`, `runtime/`, `memory/`, `agents/`, `tools/`, `surfaces/`, `learning/`, and `MemoryMap.jsx`. |
