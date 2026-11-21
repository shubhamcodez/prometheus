# S4 evidence — Differentiated learning coding MVP (Prometheus 0.2.0 / V5)

**Launch-slice verdict: IN 0.2.0** (Master Spec §20.2 S4 + Gate G5).  
**Gate verdict: Not Go** — foundations + pilot/UI + I-08 lineage foundations + Wave72 deepen + Wave73 learning SQLite dual-write + Wave74 learning JSONL-off + Wave75 protected grader + Wave76 practice generator + Wave77 historical-repo mining + Wave78 I-08 unscoped/offsite-when-marked + Wave79 packaged coding-sandbox soak + Wave80 learning-consent SQLite dual-write + Wave81 learning-consent JSON-off + Wave89 attested-pilot prep foundations landed; human-attested pilot + claim-eligibility still open.
Do **not** treat Done (tree) as S4 Go.

Parent audit: [`s0-evidence.md`](s0-evidence.md) (when present on leap tree). Spec: Master Spec §15 + §20.2 S4 + Gate G5.  
Pilot/UI pack: [`s4-pilot-ui.md`](s4-pilot-ui.md).  
I-08 lineage pack: [`s4-i08-lineage.md`](s4-i08-lineage.md) · [`WAVE71-S4-I08-LINEAGE.md`](WAVE71-S4-I08-LINEAGE.md) · [`WAVE72-S4-I08-LINEAGE-DEEPEN.md`](WAVE72-S4-I08-LINEAGE-DEEPEN.md) · [`WAVE78-S4-I08-UNSCOPED-OFFSITE.md`](WAVE78-S4-I08-UNSCOPED-OFFSITE.md).  
Learning SQLite pack: [`s4-learning-sqlite.md`](s4-learning-sqlite.md) · [`WAVE73-S4-LEARNING-SQLITE.md`](WAVE73-S4-LEARNING-SQLITE.md).  
Learning JSONL-off pack: [`s4-learning-jsonl-off.md`](s4-learning-jsonl-off.md) · [`WAVE74-S4-LEARNING-JSONL-OFF.md`](WAVE74-S4-LEARNING-JSONL-OFF.md).  
Protected grader pack: [`s4-protected-grader.md`](s4-protected-grader.md) · [`WAVE75-S4-PROTECTED-GRADER.md`](WAVE75-S4-PROTECTED-GRADER.md).  
Practice generator pack: [`s4-practice-generator.md`](s4-practice-generator.md) · [`WAVE76-S4-PRACTICE-GENERATOR.md`](WAVE76-S4-PRACTICE-GENERATOR.md).  
Repo mining pack: [`s4-repo-mining.md`](s4-repo-mining.md) · [`WAVE77-S4-REPO-MINING.md`](WAVE77-S4-REPO-MINING.md).  
Unscoped/offsite pack: [`s4-i08-unscoped-offsite.md`](s4-i08-unscoped-offsite.md) · [`WAVE78-S4-I08-UNSCOPED-OFFSITE.md`](WAVE78-S4-I08-UNSCOPED-OFFSITE.md).  
Packaged sandbox soak pack: [`s4-packaged-sandbox-soak.md`](s4-packaged-sandbox-soak.md) · [`WAVE79-S4-PACKAGED-SANDBOX-SOAK.md`](WAVE79-S4-PACKAGED-SANDBOX-SOAK.md).  
Learning-consent SQLite pack: [`s4-learning-consent-sqlite.md`](s4-learning-consent-sqlite.md) · [`WAVE80-S4-LEARNING-CONSENT-SQLITE.md`](WAVE80-S4-LEARNING-CONSENT-SQLITE.md).  
Learning-consent JSON-off pack: [`s4-learning-consent-json-off.md`](s4-learning-consent-json-off.md) · [`WAVE81-S4-LEARNING-CONSENT-JSON-OFF.md`](WAVE81-S4-LEARNING-CONSENT-JSON-OFF.md).  
Attested-pilot prep pack: [`s4-attested-pilot-prep.md`](s4-attested-pilot-prep.md) · [`WAVE89-S4-ATTESTED-PILOT-PREP.md`](WAVE89-S4-ATTESTED-PILOT-PREP.md).

| Field | Value |
| --- | --- |
| **Audit date** | 2026-11-20 (**Wave89** attested-pilot prep — S4 still **Not Go**; no fake Go) |
| **Source** | Dirty main surgical land (prior `feat/v5-s4-learning-mvp` foundations + Wave15 pilot/UI + Wave71 lineage + Wave72 deepen + Wave73 learning SQLite + Wave74 JSONL-off + Wave75 protected grader + Wave76 practice generator + Wave77 repo mining + Wave78 unscoped/offsite + Wave79 packaged sandbox soak + Wave80–81 consent SQLite/JSON-off + Wave89 attested-pilot prep) |
| **HEAD base** | `e0ef7f3` (0.1.6) — leap uncommitted on main |
| **Tree** | `backend/learning/` Coach / Practice / Assess + pilot/UI + protected grader + practice generator + repo mining + packaged sandbox soak + consent SQLite/JSON-off + attested-pilot prep + `runtime/lineage.py` I-08 (incl. Wave78 markers) + opt-in learning SQLite dual-write + JSONL-off (**Done (tree)**; gate **Not Go**) |
| **Wave89 pointer** | [`WAVE89-S4-ATTESTED-PILOT-PREP.md`](WAVE89-S4-ATTESTED-PILOT-PREP.md) — attested-pilot prep foundations **Done (tree)** (checklist + consent/lineage dry pack + Not-Go report); human-attested pilot still open; leap still #1 |
| **Wave81 pointer** | [`WAVE81-S4-LEARNING-CONSENT-JSON-OFF.md`](WAVE81-S4-LEARNING-CONSENT-JSON-OFF.md) — learning-consent JSON-off cutover **Done (tree)** (flag default **off**; fail-closed without sqlite); attested pilot still open; leap still #1 |
| **Wave80 pointer** | [`WAVE80-S4-LEARNING-CONSENT-SQLITE.md`](WAVE80-S4-LEARNING-CONSENT-SQLITE.md) — learning-consent SQLite dual-write foundations **Done (tree)** (`consent.json` still written; flag default **off**); JSON-off closed in Wave81; attested pilot still open; leap still #1 |
| **Wave79 pointer** | [`WAVE79-S4-PACKAGED-SANDBOX-SOAK.md`](WAVE79-S4-PACKAGED-SANDBOX-SOAK.md) — packaged coding-sandbox soak foundations **Done (tree)** (real `run_sandboxed_code` install-reject + grade); live product mining / NSIS soak not claimed; attested pilot still open; leap still #1 |
| **Wave78 pointer** | [`WAVE78-S4-I08-UNSCOPED-OFFSITE.md`](WAVE78-S4-I08-UNSCOPED-OFFSITE.md) — I-08 unscoped wipe + offsite shred **when marked** foundations **Done (tree)**; operator attestation ≠ remote-tape proof; attested pilot still open; leap still #1 |
| **Wave77 pointer** | [`WAVE77-S4-REPO-MINING.md`](WAVE77-S4-REPO-MINING.md) — §15.4 historical-repo mining foundations **Done (tree)** (consent + MiningGrant + fixture patterns); live product mining / packaged soak not claimed; `heldout_grader_negatives` stays unattested; attested pilot still open; leap still #1 |
| **Wave76 pointer** | [`WAVE76-S4-PRACTICE-GENERATOR.md`](WAVE76-S4-PRACTICE-GENERATOR.md) — §15.4 practice generator + injectable sandbox grade foundations **Done (tree)**; live historical-repo mining not claimed; `heldout_grader_negatives` stays unattested; attested pilot still open; leap still #1 |
| **Wave75 pointer** | [`WAVE75-S4-PROTECTED-GRADER.md`](WAVE75-S4-PROTECTED-GRADER.md) — protected grader + mutation/noncanonical/seal foundations **Done (tree)**; `heldout_grader_negatives` stays unattested; attested pilot still open; leap still #1 |
| **Wave74 pointer** | [`WAVE74-S4-LEARNING-JSONL-OFF.md`](WAVE74-S4-LEARNING-JSONL-OFF.md) — `PROMETHEUS_LEARNING_JSONL_OFF` cutover **Done (tree)** (default **off**; fail-closed without sqlite); attested pilot still open; leap still #1 |
| **Wave73 pointer** | [`WAVE73-S4-LEARNING-SQLITE.md`](WAVE73-S4-LEARNING-SQLITE.md) — `PROMETHEUS_LEARNING_SQLITE` dual-write **Done (tree)** (default **off**); attested pilot still open; leap still #1 |
| **Wave72 pointer** | [`WAVE72-S4-I08-LINEAGE-DEEPEN.md`](WAVE72-S4-I08-LINEAGE-DEEPEN.md) — chat/trace/screenshot/checkpoint/voice owner-tagged traversal + local learning-backup shred **Done (tree)**; attested pilot still open; leap still #1 |
| **Wave71 pointer** | [`WAVE71-S4-I08-LINEAGE.md`](WAVE71-S4-I08-LINEAGE.md) — cross-store lineage register + verified deletion/export + restore reconcile **Done (tree)** |
| **Wave44 pointer** | Parent [`s0-evidence.md`](s0-evidence.md) · [`WAVE44-S0-S5-NOT-GO-MATRIX.md`](WAVE44-S0-S5-NOT-GO-MATRIX.md) · [`WAVE43-F13-F24-STOP-LINE.md`](WAVE43-F13-F24-STOP-LINE.md) — remaining S4 Go work is attested pilot / claim-eligibility / leap |

## In-slice citation (do not silently skip)

Master Spec **§20.2 Vertical slices and go/no-go** lists S4 as a launch vertical:

> **S4 — Differentiated learning coding MVP:** opted-in Coach, validated practice task, held-out assessment, private evidence-backed progress and deletion. **Go:** grader and provenance negative controls pass; usability pilot meets precommitted criteria.

The 0.2.0 checklist tracks **S0–S5 launch Go/No-Go** (including S4). Foundations + pilot/UI are **Done (tree)** on dirty main; gate remains **Not Go** (attested pilot / claim-eligibility open). S4 stays **in** the 0.2.0 launch slice, not deferred.

## Spec Go criterion

Opted-in **Coach**, validated **practice** task, held-out **assessment**, private evidence-backed progress and deletion. **Go:** grader and provenance negative controls pass; usability pilot meets precommitted criteria.

## Requirement → evidence

| Requirement | Evidence | Verdict |
| --- | --- | --- |
| Opt-in Coach assistance mode (`do` / `collaborate` / `coach`) | `backend/learning/modes.py`, `coach.py`, `consent.py`, `ui_surface.py`; composer `AssistanceModeMenu`; `/settings/assistance-mode`; off by default; Coach denied without enrollment (`test_learning_s4` + `test_s4_pilot_ui`) | **partial** — product UI wire Done (tree); not gate Go |
| Validated practice tasks from consented/sanitized patterns | `backend/learning/practice.py` + `protected_grader.py` + `practice_generator.py` + `repo_mining.py` + `sandbox_soak.py` — sanitize/novelize/refuse-unsafe + sealed create_from_protected + injectable sandbox grade + consented grant mining + packaged soak; `mastery_eligible=False` always | **partial** — generator (Wave76) + mining (Wave77) + packaged soak (Wave79); live product mining / NSIS soak not claimed |
| Held-out assessment with independent grader + provenance | `backend/learning/assess.py` + Wave75 protected seal adjacency — leakage + authorship/independence fail-closed; unknown/agent/mixed exclude mastery; calibration note | **partial** — unit negatives + protected suite; attested pilot still open |
| Private progress + deletion cascade for learning records | `backend/learning/progress.py` + `store.py` delete_owner + consent revoke; `DELETE /learning/data` | **partial** — learning cascade Done; broadened by Wave71 I-08 |
| I-08 cross-store lineage / export / restore reconcile | `runtime/lineage.py` + `test_s4_i08_lineage` **8 OK** — register + verified deletion + export + restore — see [`s4-i08-lineage.md`](s4-i08-lineage.md) / Wave71 | **pass** (foundations Done (tree)) |
| I-08 deepen — chat/trace/screenshot + backup shred | `test_s4_i08_lineage_deepen` **8 OK** — owner-tagged product purge + local `backups/learning` shred + offsite marker deferred — see [`s4-i08-lineage-deepen.md`](s4-i08-lineage-deepen.md) / Wave72 | **pass** (deepen Done (tree)) |
| I-08 unscoped wipe + offsite shred when marked | `test_s4_i08_unscoped_offsite` **8 OK** — `.authorize_unscoped_wipe` / `.authorize_offsite_shred` gated; default keeps unscoped; fail-closed without marker — see [`s4-i08-unscoped-offsite.md`](s4-i08-unscoped-offsite.md) / Wave78 | **pass** (foundations Done (tree); remote-tape proof not claimed) |
| Learning-store SQLite dual-write | `test_s4_learning_sqlite` **8 OK** — `PROMETHEUS_LEARNING_SQLITE` (default **off**); practice/assessments/progress/tombstone mirror; JSONL still written — see [`s4-learning-sqlite.md`](s4-learning-sqlite.md) / Wave73 | **pass** (opt-in foundations Done (tree); product-on soak not claimed) |
| Learning-store JSONL-off cutover | `test_s4_learning_jsonl_off` **8 OK** — `PROMETHEUS_LEARNING_JSONL_OFF` (default **off**; fail-closed without sqlite); skip `learning/*.jsonl`; SQLite-primary list/delete — see [`s4-learning-jsonl-off.md`](s4-learning-jsonl-off.md) / Wave74 | **pass** (opt-in foundations Done (tree); product-on soak not claimed) |
| Protected grader + mutation / noncanonical / seal | `test_s4_protected_grader` **8 OK** — hidden/mutation cases, gold leak refuse, noncanonical accept, altered seal refuse, grade payload honesty — see [`s4-protected-grader.md`](s4-protected-grader.md) / Wave75 | **pass** (foundations Done (tree); catalog attestation not claimed) |
| Coding practice generator / sandbox grade | `test_s4_practice_generator` **8 OK** — refuse unsafe, sanitize secrets/paths, consent gate, generate+validate, gold refuse, injectable sandbox accept/reject — see [`s4-practice-generator.md`](s4-practice-generator.md) / Wave76 | **pass** (foundations Done (tree); live product mining / attested pilot not claimed) |
| Historical-repo mining (consented grant / fixture) | `test_s4_repo_mining` **8 OK** — consent, grant, escape, forbidden/binary/oversized refuse, sanitize → `historical_approved` PatternSource, mine_and_generate never mastery — see [`s4-repo-mining.md`](s4-repo-mining.md) / Wave77 | **pass** (foundations Done (tree); live product mining not claimed) |
| Packaged coding-sandbox soak (real runner) | `test_s4_packaged_sandbox_soak` **8 OK** — injectable refuse, install-reject (TC-0337), correct/wrong grade via `run_sandboxed_code`, mine→soak `live_product_mining=false`, catalog unattested — see [`s4-packaged-sandbox-soak.md`](s4-packaged-sandbox-soak.md) / Wave79 | **pass** (foundations Done (tree); live product mining / NSIS soak / attested pilot not claimed) |
| Learning-consent SQLite dual-write | `test_s4_learning_consent_sqlite` **8 OK** — `PROMETHEUS_LEARNING_CONSENT_SQLITE` (default **off**); enroll/revoke sync into `legacy_learning_consents`; JSON still written — see [`s4-learning-consent-sqlite.md`](s4-learning-consent-sqlite.md) / Wave80 | **pass** (opt-in foundations Done (tree); product-on soak not claimed) |
| Learning-consent JSON-off cutover | `test_s4_learning_consent_json_off` **8 OK** — `PROMETHEUS_LEARNING_CONSENT_JSON_OFF` (default **off**; fail-closed without sqlite); skip `consent.json`; SQLite-primary reload — see [`s4-learning-consent-json-off.md`](s4-learning-consent-json-off.md) / Wave81 | **pass** (opt-in foundations Done (tree); product-on soak not claimed) |
| Grader + provenance negative controls | `tests.test_learning_s4` — **13 OK** + Wave75 protected suite **8 OK** + Wave76 generator **8 OK** + Wave77 mining **8 OK** + Wave79 soak **8 OK** | **partial** — unit negatives pass; not full G5 / attested package |
| Composer / runtime assistance surface | `test_s4_pilot_ui` **10 OK** — enroll gates, HTTP 403 Coach, runtime embed, claims denied | **partial** — foundations Done (tree) |
| Usability pilot vs precommitted criteria | `docs/architecture/learning-pilot-protocol.yaml` + `learning.pilot` + Wave89 `learning.attested_pilot_prep` — protocol preregistered; prep checklist/report emits Not Go; `results.attested: false`; eligibility deny | **partial** foundation — **fail** for attested pilot Go |
| Attested-pilot prep (checklist + Not-Go report) | `test_s4_attested_pilot_prep` **8 OK** — Waves 71–81 foundation catalog + consent/lineage dry pack + forced Not Go writer — see [`s4-attested-pilot-prep.md`](s4-attested-pilot-prep.md) / Wave89 | **pass** (prep foundations Done (tree); human-attested pilot not claimed) |
| Observability `/feedback-assess` | Complaint feedback assessment exists on main leap tree — **not** held-out skill mastery | **partial** unrelated |

## Honesty note

- **In slice ≠ Go.** Foundations + pilot/UI exist so S4 is not silently skipped; Gate G5 / §20.2 Go still **Not Go**.
- Do **not** redefine S4 success around `coding_v2` Done (tree) or Wave4 F11/F12. Those are coding-runtime quality, not the learning MVP.
- `claims_allowed` on private progress cards stays **false** until pilot eligibility + claim-eligibility attestations.

## Commands

```text
cd backend
PYTHONPATH=. python -m unittest tests.test_learning_s4 tests.test_s4_pilot_ui tests.test_s4_i08_lineage tests.test_s4_i08_lineage_deepen tests.test_s4_i08_unscoped_offsite tests.test_s4_learning_sqlite tests.test_s4_learning_jsonl_off tests.test_s4_learning_consent_sqlite tests.test_s4_learning_consent_json_off tests.test_s4_protected_grader tests.test_s4_practice_generator tests.test_s4_repo_mining tests.test_s4_packaged_sandbox_soak tests.test_s4_attested_pilot_prep -v
# → 13+10+8+8+8+8+8+8+8+8+8+8+8+8 OK (2026-11-20, dirty main after Wave89 attested-pilot prep)
```


## Missing proof for S4 Go

1. ~~Product UI / composer assistance-mode surfaces wired to `learning.*`.~~ **Done (tree)** (`test_s4_pilot_ui` **10 OK**).  
2. ~~Protected graders + broader provenance/mutation suite beyond caller-boolean foundations.~~ **Done (tree)** (Wave75 — `test_s4_protected_grader` **8 OK**; catalog attestation not claimed).  
3. ~~Full deletion/export lineage across chat/memory/backups (I-08).~~ **Foundations Done (tree)** (Wave71) + **deepen Done (tree)** (Wave72) + ~~unscoped wipe / offsite shred when marked~~ **Done (tree)** (Wave78 — marker-gated; remote-tape proof not claimed).  
4. ~~Learning-store SQLite dual-write foundations.~~ **Done (tree)** (Wave73 — `test_s4_learning_sqlite` **8 OK**; flag default **off**).  
5. ~~Learning-store JSONL-off cutover foundations.~~ **Done (tree)** (Wave74 — `test_s4_learning_jsonl_off` **8 OK**; flag default **off**; fail-closed without sqlite).  
6. ~~Coding practice generator / sandbox grade foundations.~~ **Done (tree)** (Wave76 — `test_s4_practice_generator` **8 OK**).  
7. ~~Historical-repo mining foundations (consented grant / fixture).~~ **Done (tree)** (Wave77 — `test_s4_repo_mining` **8 OK**; live product mining not claimed).  
8. ~~Packaged coding-sandbox soak foundations (real runner).~~ **Done (tree)** (Wave79 — `test_s4_packaged_sandbox_soak` **8 OK**; live product mining / NSIS soak not claimed).  
9. ~~Learning-consent SQLite dual-write foundations.~~ **Done (tree)** (Wave80 — `test_s4_learning_consent_sqlite` **8 OK**; flag default **off**). ~~Consent JSON-off~~ **Done (tree)** (Wave81). Residual: product-on soak.  
10. ~~Attested-pilot prep checklist + Not-Go report.~~ **Done (tree)** (Wave89 — `test_s4_attested_pilot_prep` **8 OK**; dry pack ready ≠ Go).  
11. Pre-registered usability pilot **results** meeting criteria (`results.attested: true`). Protocol YAML + prep harness are foundations only.  
12. Leap commit + Actions proof (shared S0 prerequisite).

## Ranked S4 blockers

1. Human-attested usability pilot results / claim-eligibility absent → **Not Go**  
2. ~~No product UI enrollment / Coach surface yet~~ **Done (tree)** — pilot/UI foundations  
3. ~~I-08 cross-store lineage foundations~~ **Done (tree)** (Wave71) + ~~chat/trace/screenshot + local backup shred~~ **Done (tree)** (Wave72) + ~~unscoped wipe / offsite when marked~~ **Done (tree)** (Wave78) — residual = human-attested pilot / remote-tape proof  
4. ~~Learning SQLite dual-write~~ **Done (tree)** (Wave73) + ~~JSONL-off~~ **Done (tree)** (Wave74) — residual = product-on soak  
5. ~~Learning-consent SQLite dual-write~~ **Done (tree)** (Wave80) + ~~JSON-off~~ **Done (tree)** (Wave81) — residual = product-on soak  
6. ~~Protected grader / mutation / noncanonical suite~~ **Done (tree)** (Wave75) + ~~practice generator / sandbox grade~~ **Done (tree)** (Wave76) + ~~historical-repo mining foundations~~ **Done (tree)** (Wave77) + ~~packaged coding-sandbox soak~~ **Done (tree)** (Wave79) — residual = catalog attestation + live product mining / human-attested pilot  
7. ~~Attested-pilot prep checklist / Not-Go report~~ **Done (tree)** (Wave89) — residual = human-attested pilot execution  
8. Leap commit (shared with S0)  
9. Do not conflate coding_v2 held-outs with S4
