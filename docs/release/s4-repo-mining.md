# S4 pack — historical-repo mining foundations (Wave77)

**Gate:** S4 still **Not Go** (attested pilot / claim-eligibility open).  
**Evidence:** [`WAVE77-S4-REPO-MINING.md`](WAVE77-S4-REPO-MINING.md) · [`wave77-s4-repo-mining.json`](wave77-s4-repo-mining.json)

## Scope (Master Spec §15.4 / PR-24)

Fixture / consented-grant historical pattern mining foundations:

1. **Consent** — enrollment required (`LearningDenied` otherwise)
2. **MiningGrant** — explicit approved local root; unapproved refused
3. **Path honesty** — outside-grant + symlink escape refused
4. **Pattern dirs** — `patterns/<id>/{meta.json,baseline.py,reference.py}`
5. **Refuse** — forbidden classes, binary, oversized
6. **Sanitize** — secrets/emails/home paths stripped into `PatternSource`
7. **Wire** — `source_kind=historical_approved` → `PracticeGenerator.generate`
8. **Honesty** — `live_mining=false`; never mastery_eligible; claim catalog stays unattested

## Tests

`tests.test_s4_repo_mining` — **8 OK**

## Honest residuals (S4 still Not Go)

1. Attested usability pilot / claim-eligibility still open
2. Live historical-repo mining product E2E not claimed — ~~packaged coding-sandbox soak~~ **Done (tree)** (Wave79; fixture mine→soak ≠ live mining)
3. Catalog attestation rows remain unattested
4. ~~I-08 unscoped wipe / offsite shred when marked~~ **Done (tree)** (Wave78) — residual = remote-tape proof / attested pilot
5. Leap commit (#1) + Actions still open

Do **not** declare S4 Go from this evidence alone.
