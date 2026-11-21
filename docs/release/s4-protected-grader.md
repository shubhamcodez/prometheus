# S4 pack — protected grader + provenance/mutation deepen (Wave75)

**Status:** Done (tree) — protected grader foundations only. **S4 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Spec** | Master Spec §15.4 / Gate G5 / PR-24 adjacency |
| **Module** | `backend/learning/protected_grader.py` + `practice.py` / `assess.py` wire |
| **Tests** | `tests.test_s4_protected_grader` **8 OK** |
| **Wave** | [`WAVE75-S4-PROTECTED-GRADER.md`](WAVE75-S4-PROTECTED-GRADER.md) |

## Scope closed

1. **Protected seal** — `freeze_grader` hashes hidden cases + mutations + gold tokens (not prompt alone).
2. **Validation suite** — baseline must fail; reference must pass; mutations required when present; gold leak into prompt refuses.
3. **Noncanonical accept** — alternate correct solutions pass the same protected cases.
4. **Grade-time refuse** — altered seal + hardcoded gold tokens blocked; payload never exposes gold/expected.
5. **Practice wire** — `create_from_protected` / `grade_protected`; practice remains never mastery-eligible.
6. **Honesty** — claim catalog `heldout_grader_negatives.attested` stays **false**.

## Commands

```text
cd backend
$env:PYTHONPATH='.'
poetry run python -m unittest tests.test_s4_protected_grader tests.test_learning_s4 tests.test_s4_learning_jsonl_off -q
```

Expected: **8 OK** + **13 OK** + **8 OK**.

## Honest residuals (S4 still Not Go)

1. Leap commit + Actions reproducibility  
2. Attested usability pilot / claim-eligibility still open  
3. ~~Full coding-sandbox / repo-pattern practice generator E2E~~ **Foundations Done (tree)** (Wave76) + ~~historical-repo mining foundations~~ **Done (tree)** (Wave77) + ~~packaged coding-sandbox soak~~ **Done (tree)** (Wave79) — live product mining / NSIS soak still open
4. Catalog attestation rows remain unattested

Do **not** declare S4 Go from this evidence alone.
