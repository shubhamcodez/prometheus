# ADR-0001: Unified Ontology Layer (SQLite WAL Object, Action, PROV-O, Workspace & Skill Graph)

- **Status:** Accepted
- **Date:** 2026-12-01
- **Baseline Commit:** `602ece8`
- **Owners:** `runtime-security`, `memory-privacy`, `coding-swe`, `learning-pilot`

---

## Context

Prior to this ADR, Prometheus maintained strong point guardrails (`EffectClass`, `SurfaceAttestation`, `MemoryStore`, `LearningStore`, `SKILL.md` playbooks, and Wave78 `runtime/lineage.py`), but lacked a formal relational/action/provenance ontology connecting them:

1. **Flat Memory Slots & 1-Hop Cosine Blindness:** `memory/writeback.py` recognized only 6 hardcoded first-person slots (`name`, `timezone`, `editor`, `stack`, `goal`, `project`). Updates to any other functional attribute (`role`, `company`, `port`, `branch`, `deadline`, service owner, or negated preferences) accumulated contradictory rows in `MemoryStore`, and `expand_links` could not traverse 2-hop entity bridges (`Owner -> Project -> Service/Port`) when surface vocabulary did not overlap.
2. **Coarse Runtime Specialist Gating:** `WRITE_KINDS`, `UNATTENDED_BLOCKED_KINDS`, `HIGH_IMPACT_GOOGLE_OPS`, and `SurfaceAttestation` duplicated policy tables without a single formal `ActionSpec` contract tying `EffectClass`, `Reversibility`, `requires_ledger`, and preconditions together.
3. **Ad-Hoc Cross-Store Lineage:** `runtime/lineage.py` scanned owner-tagged files linearly, without W3C PROV-O `wasDerivedFrom` / `wasGeneratedBy` edges linking `chat:{id}` to write-back facts, dream consolidations, spilled `artifact://` notes, and derived learning records.
4. **Keyword Clobbering in Multi-Step Plans & Implicit Skill Contracts:** `supervisor.py::_sanitize_plan_entry` checked `_google_reroute_for(low)` unconditionally, clobbering `coding` steps into `google` whenever a downstream Python plotting/analysis goal mentioned upstream `"gmail"` or `"calendar"` findings. Similarly, `learning/` lacked a formal `SkillConcept` prerequisite DAG and structural case-fingerprint disjointness gate on invariant **I-07**.

## Decision

Introduce a pure-Python, zero-external-dependency **Unified Ontology Layer** in `backend/ontology/`, backed by `<data_root()>/ontology/ontology.sqlite` (SQLite WAL mode with stamp-validated in-memory caches and transaction-scoped connection closure for Windows handle safety):

1. **Core Schema & Bi-Temporal Store (`ontology/schema.py`, `ontology/store.py`):**
   - Typed `EntityKind`, `TrustTier`, `Reversibility`, and `ProvRelation` enums.
   - `ontology_entities` + `ontology_aliases` for deterministic $O(1)$ canonical entity resolution.
   - `ontology_claims` with bi-temporal columns (`valid_from`, `valid_until`, `asserted_at`, `retracted_at`, `superseded_by`) and a partial unique index `ON ontology_claims(subject_id, predicate) WHERE is_functional = 1 AND valid_until IS NULL AND retracted_at IS NULL`.
   - `ontology_provenance` supporting `WITH RECURSIVE` upstream/downstream closure queries in $O(\log N)$ indexed hops.
   - `ontology_workspace_edges` storing AST imports/inheritance, `TestSuite --covers--> File|Surface`, and `Decision --governs--> File|Module`.

2. **Action & Capability Lattice (`ontology/actions.py`):**
   - Formal `ActionSpec` catalog over `EffectClass` (`PURE_READ < ACTIVE_READ < STAGED_WRITE < LOCAL_WRITE < EXTERNAL_WRITE < HIGH_IMPACT / UNTRUSTED_EXECUTION`).
   - Deterministic derivations (`derive_write_kinds`, `derive_unattended_blocked_kinds`, `requires_effect_ledger`, `authorize_action`, `audit_surface_registry_consistency`) wired into `runtime/gateway.py`, `agents/execution_policy.py`, `plugins/runtime.py`, and `surfaces/registry.py`.

3. **Deterministic Memory & Workspace Integration (`ontology/memory_graph.py`, `ontology/provenance.py`, `ontology/workspace_graph.py`):**
   - Zero-LLM extractor covering 24+ user/entity functional attributes, polarity-aware scoped preferences, and relational triples, keeping `MemoryStore` facts synchronized on supersession, tombstoning, and dream revert.
   - 1–2 hop entity-bridged retrieval augmentation tagged `TrustTier.UNTRUSTED_RETRIEVED`.
   - Blast-radius `impact_subgraph` prioritizing file-relevant `DECISIONS.md` entries in `prompt_assembly.py` and structured file-event precedence in `task_brief.py`.

4. **Typed Skill-DAG & Competency Curriculum (`ontology/skills_dag.py`, `ontology/competency.py`):**
   - Extended `SKILL.md` frontmatter (`domain_concepts`, `inputs`, `produces`, `actions_used`, `requires_state`, `verifiers`), preserving multi-step mixed-domain plans (`google -> coding`) against keyword clobbering and checking pre-flight preconditions.
   - `SkillConcept` prerequisite DAG (`recommend_next_skills`) and runtime `verify_assessment_disjointness` enforcing **I-07** across family IDs and normalized oracle case fingerprints.

## Consequences

- **Positive:** Eliminates stale functional fact contradictions, unlocks 2-hop entity recall with $< 1\text{ ms}$ overhead, provides $100\%$ transitive PROV-O retraction, prevents multi-step supervisor keyword clobbering, and unifies G0 surface/trigger auditing under one formal schema.
- **Constraints:** All ontology extractors and validators must remain deterministic Python/SQLite with zero LLM calls on hot turns, and must preserve $100\%$ backward compatibility with existing Ask/Plan/Unattended ceilings and `MemoryStore` hybrid weights.
