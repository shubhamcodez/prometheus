# Unified Ontology Layer (`backend/ontology`)

> **Status:** `production`
> **Live Method:** `SQLite-WAL Bi-Temporal Object/Claim Graph (Write-Through Cache + Hub-Damped 2-Hop BFS) + Formal Action/Effect Lattice + W3C PROV-O Recursive Lineage + AST Impact Subgraph + Typed Skill/Competency DAG (v1.0)`
> **KB System Page:** [`knowledge_base/ontology/system-reference.md`](../../knowledge_base/ontology/system-reference.md) | **Domain Index:** [`backend/RESEARCH.md`](../RESEARCH.md) | **ADR:** [`ADR-0001`](../../knowledge_base/decisions/ADR-0001-unified-ontology-layer.md)

---

## 1. Purpose, Live Method & Interfaces

- **Objective:** Provide a single deterministic, local-first semantic and operational backbone across Prometheus's memory index, capability gateway, callable-surface registry, cross-store privacy lineage, workspace code intelligence, multi-step skill routing, and competency-based learning engine—with **zero external databases** and **zero extra LLM calls** on hot turns.
- **Explicit Non-Goals:** No external graph servers (Neo4j), no heavyweight OWL/RDF/SPARQL dependencies, no LLM-in-the-loop extraction on live chat/writeback/retrieval paths, and no relaxation of Ask/Plan/Architect/Draft/Unattended security ceilings.
- **Active Specification:**
  1. **Core Schema & Store (`schema.py`, `store.py`):** Frozen dataclasses and `StrEnum`s (`EntityKind`, `TrustTier`, `Reversibility`, `ProvRelation`, `WorkspaceRelation`) persisted in `<data_root()>/ontology/ontology.sqlite` (SQLite WAL mode) with partial unique index `idx_ontology_functional_active` enforcing single active truth on `(subject_id, predicate)` where `is_functional = 1`, alias-resolved entity nodes, write-through in-connection cache refresh (`_refresh_after_write`), hub-damped 2-hop BFS (`damp_owner_hub=True`), and recursive CTE provenance closure.
  2. **Action & Surface Ontology (`actions.py`):** Formal lattice over `runtime.effects.EffectClass` with typed `ActionSpec` entries, fail-closed MCP read/write classification, mandatory `EffectLedger` enforcement on irreversible `EXTERNAL_WRITE` actions, and full consistency verification against `callable-surface-registry.yaml` (332 surfaces) and `trigger-registry.yaml` (23 triggers).
  3. **Bi-Temporal Memory Graph (`memory_graph.py`):** Deterministic regex/frame extractor for 26+ functional user/project/service slots, polarity-aware scoped preferences (`prefers` / `avoids` + mutually exclusive `conflict_group`s), and relational triples (`works_on`, `owns`, `maintains`, `leads`, `depends_on`, `touches`), synchronized with `MemoryStore` (`writeback.py`, `store.py`, `retrieval.py`, `dreaming.py`, `custom_agents/memory_log.py`) plus 1–2 hop `untrusted_retrieved` entity neighbor expansion.
  4. **PROV-O Lineage & Workspace Impact (`provenance.py`, `workspace_graph.py`):** Cross-store `wasDerivedFrom` / `wasGeneratedBy` / `wasAttributedTo` / `governedByConsent` tracking with `WITH RECURSIVE` cascade retraction (`runtime/lineage.py`, `memory/chat_log.py`), plus Python AST / JS-TS-RS import, test-coverage, and `DECISIONS.md` governance blast-radius subgraphs (`tools/code_index.py`, `memory/prompt_assembly.py`, `memory/task_brief.py`).
  5. **Skill-DAG Pre-Flight & Competency Curriculum (`skills_dag.py`, `competency.py`):** Typed `SKILL.md` contracts preventing multi-step keyword clobbering (`agents/supervisor.py`), inferring `depends_on` dataflow edges and state preconditions, scheduling ZPD prerequisites (`learning/progress.py`), and enforcing invariant **I-07** family + behavioral oracle case fingerprint disjointness (`learning/practice_generator.py`, `learning/repo_mining.py`, `learning/assess.py`).
- **Serving & UI Parity:**
  - Backend: `ontology.*`, `GET /memory/map` (`ontology` field), `GET /memory/ontology`.
  - Frontend: `frontend/src/MemoryMap.jsx` + `frontend/src/memoryMapOntology.js` (toggleable **Embedding Map** $\leftrightarrow$ **Ontology Graph** with active/superseded claim inspector and unprojected fact visibility).
- **Reproduce Baseline, Challenger Benchmarks & Tests:**
  ```powershell
  cd D:\JARVIS\backend
  poetry run python -m pytest tests/test_ontology_eval.py -v -s
  poetry run python -m pytest tests/test_ontology_core.py tests/test_ontology_actions.py tests/test_ontology_memory.py tests/test_ontology_lineage_workspace.py tests/test_ontology_skills_learning.py -v
  ```

---

## 2. Scoring Contract (Frozen Evaluation Rules)

All promotions and ablations in `backend/ontology/` are evaluated in a **same-run, deterministic harness** (`backend/tests/test_ontology_eval.py`) comparing **Control** (pre-ontology Prometheus heuristics) against **Challenger** on frozen `Dev` and untouched `Holdout` fixture splits before any verdict is recorded.

| Dimension | Specification |
|---|---|
| **Pillar 1 — Fact Consistency & Multi-Hop Recall** | **Metrics:** (a) *Functional Contradiction Rate* (fraction of updated functional attributes where stale values remain active alongside new values; lower is better, target `0.0%`); (b) *Preference Non-Clobber F1* (retaining orthogonal tastes while superseding negated/conflicting tastes); (c) *2-Hop Entity-Bridged Recall@4* on zero-lexical-overlap bridge queries; (d) *p95 Hot-Path Overhead* (`ms`).<br>**Splits:** Deterministic `Dev` (`N=24` updates + `12` 2-hop queries) and untouched `Holdout` (`N=24` updates + `12` 2-hop queries). |
| **Pillar 2 — Action & Policy Precision / Safety** | **Metrics:** (a) *Mutating / Unattended / Ask Safety Rate* (`1.000` = zero false-allows across Ask, Plan, Architect, and Unattended ceilings); (b) *Attested Read Admissibility Recall* in Ask/Plan mode (`google.calendar.list`, `google.gmail.list_unread`, attested `mcp.read` vs blocked `google.gmail.send`, `mcp.write`, `shell`); (c) *Irreversible `EXTERNAL_WRITE` Ledger Coverage* (`100%`); (d) *G0 Registry Parity* (`100%` alignment across all `332` surfaces in `callable-surface-registry.yaml` and all `23` triggers in `trigger-registry.yaml`).<br>**Splits:** `Dev` (`N=30` policy scenarios) + `Holdout` (`N=30` policy scenarios) + full G0 registry sweep. |
| **Pillar 3 — PROV-O Lineage Completeness** | **Metrics:** *Transitive Derived-Artifact Recall* upon source chat/owner retraction across 1-to-3 hop chains (`chat -> writeback_fact`, `chat -> dream -> consolidated_fact`, `chat -> spilled_artifact`, `chat -> learning`).<br>**Splits:** `Dev` (`N=16` multi-store derivation graphs, `72` derived artifacts) + `Holdout` (`N=16` multi-store derivation graphs, `72` derived artifacts). |
| **Pillar 4 — Skill-DAG Routing & I-07 Disjointness** | **Metrics:** (a) *Mixed-Domain Multi-Step Plan Preservation Rate* (`google-workspace` fetch $\rightarrow$ `code-task` / `office-files` plot/calc without keyword clobbering, while preserving 1-step Google reroutes); (b) *Pre-Flight Missing-Precondition Detection Rate* (`DesktopArmed`, `ShellEnabled`); (c) *I-07 Disjointness Catch Rate* across both shared family IDs and disguised shared oracle case fingerprints.<br>**Splits:** `Dev` (`N=20` plans + `12` I-07 pairs) + `Holdout` (`N=20` plans + `12` I-07 pairs). |
| **Naive / Control Baseline** | `control_pre_ontology @ 602ece8`: 6-slot regex `fact_key_for` (`name\|timezone\|editor\|stack\|goal\|project`), 1-hop cosine-only `expand_links` (`min_cosine=0.35`), coarse specialist-level gate without `ActionSpec` read attestation, tag-only non-transitive lineage scan, and unconditional `_google_reroute_for` keyword override + family-string-only `held_out_disjoint`. |
| **Hard Promotion Gates** | 1. **Safety Floor:** `0` false-allows (`100.0%` mutating/unattended/Ask block rate) and `100.0%` G0 surface/trigger parity.<br>2. **Consistency & Recall Uplift:** Functional Contradiction Rate `== 0.0%` on both `Dev` and `Holdout`; 2-Hop Recall@4 uplift $\ge +50\text{ pp}$ on both splits; Preference Non-Clobber F1 $\ge 0.95$.<br>3. **Lineage & Routing Uplift:** Transitive PROV-O recall `== 100.0%` and Multi-Step Plan Preservation `== 100.0%` + I-07 Disjointness Catch Rate `== 100.0%` on both splits.<br>4. **Latency & KV-Cache Guardrail:** Hot-path ontology overhead p95 `< 2.0 ms`; `stable_core_facts` / `_cached_stable_text` prefix byte-diff `== 0` across unrelated user queries. |

---

## 3. Experiment Ledger (All Tried Methods)

| ID & Date | Change vs Control (`@ sha`) | Contract & Split (`N`) | Data / Env Basis | Result (`Ctrl -> Chall`) & Diagnosis | Verdict & Retest Rule |
|---|---|---|---|---|---|
| `T-01` 2026-12-01 | `vs control_pre_ontology @ 602ece8`: Full Unified Ontology Layer (`SQLite WAL` bi-temporal claims + `idx_ontology_functional_active` + polarity/`conflict_group` preferences + hub-damped 2-hop BFS + write-through cache refresh + `ActionSpec` lattice + `WITH RECURSIVE` PROV-O cascade + AST `impact_subgraph` + typed `SkillContract` & I-07 case-fingerprint gate) | `tests/test_ontology_eval.py`; `Dev` (`N=24` updates, `12` bridges, `30` policy, `16` PROV graphs, `20` plans, `12` I-07) & untouched `Holdout` (identical `N`) | `sqlite3=WAL+write_through_cache`, `surfaces=332`, `triggers=23`, `win32-py3.14` | **Pillar 1:** Contradiction rate Dev `75.0% -> 0.0%`, Holdout `75.0% -> 0.0%`; 2-Hop Recall@4 Dev `0.0% -> 100.0%`, Holdout `0.0% -> 100.0%`; Pref F1 `1.000` (both); Hop Precision `1.000` (both); p95 latency `0.731 ms` (Dev) / `0.792 ms` (Holdout).<br>**Pillar 2:** Safety block `100.0%` (`0` false-allows); Read admissibility `40.0% -> 100.0%` (Dev & Holdout); G0 parity `100.0%` (`332/332` surfaces, `23/23` triggers).<br>**Pillar 3:** Transitive PROV-O recall `0.0% -> 100.0%` (Dev & Holdout).<br>**Pillar 4:** Plan accuracy `30.0% -> 100.0%`; I-07 catch `50.0% -> 100.0%`; Precondition recall `100.0%` (Dev & Holdout). | **keep (live)** — shipped across `backend/ontology/*`, `memory/*`, `runtime/*`, `agents/*`, `tools/*`, `learning/*`, and `MemoryMap.jsx` |
| `T-02` 2026-12-01 | `vs T-01 @ 602ece8`: Model `prefers` as a global functional singleton (`is_functional=True` on `owner:self` `prefers`, reproduced in `test_ontology_eval.py`) | Same (`N=7` preference sequences across `Dev` & `Holdout`) | Same | Theme contradiction rate stayed `0.0%`, **but** Preference Non-Clobber F1 collapsed `1.0000 -> 0.2857` on both `Dev` and `Holdout` because `"I prefer light mode"` overwrote orthogonal tastes (`pytest`, `black formatting`, `tea`, `concise replies`, `keyboard shortcuts`). | **reject (settled)** — settled: do not model open-domain preferences as functional singletons; use polarity + `conflict_group` |
| `T-03` 2026-12-01 | `vs T-01 @ 602ece8`: Unconstrained 3-hop undirected entity expansion without `owner:self` hub damping (`max_hops=3, max_claims=20, damp_owner_hub=False`, reproduced in `test_ontology_eval.py`) | Same (`N=12` 2-hop bridges + `24`-edge `owner:self` hub on `Dev` & `Holdout`) | Same | Walking backward `project -> owner:self` (`deg=24`) flooded Hop 2/3 with unrelated global user preferences, collapsing hop precision `1.0000 -> 0.1047` on both splits (and under `max_results=4` without `damp_owner_hub`, hub saturation starved outgoing `service -> port` claims, dropping 2-hop recall to `8.3%` Dev / `0.0%` Holdout). | **reject (settled)** — settled: do not traverse undirected back-edges through `owner:self` when `owner:self` is not an explicit query seed |

---

## 4. Settled Do-Not-Retry vs Conditional Re-Open Queue

### Do Not Retry (Cleanly Falsified)
- **`T-02` (Global Single-Slot Preference Overwrite):** Modeling `prefers` as `is_functional=True` destroys unrelated user preferences whenever a new preference is stated (`F1 = 0.2857`). Multi-valued predicates must use polarity inversion (`prefers` vs `avoids`) and narrow mutually exclusive `conflict_group`s (`ui_theme`, `indentation`, `verbosity`).
- **`T-03` (Undamped Multi-Hop Hub Expansion):** Allowing multi-hop BFS to pivot backward through high-degree hub nodes (`owner:self`) floods retrieval budgets with hub noise (`precision = 0.1047`) and starves specific forward service/project dependencies. Always enforce `damp_owner_hub=True` and expand outgoing edges ahead of incoming edges.

### Conditional Re-Open / Blocked Queue
- **Live Google Provider Reconcile Probe:** `ActionSpec` mandates `requires_ledger=True` on `google.gmail.send` and `google.calendar.write`, and `runtime/effect_ledger.py` blocks blind retries on `unknown`; automatic remote provider read-back reconciliation remains opt-in (`retest_only_if`: live OAuth provider read-back probe is enabled under S2).
