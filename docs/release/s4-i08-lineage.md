# S4 pack — I-08 / PR-37 cross-store lineage foundations (Wave71) + deepen (Wave72) + unscoped/offsite (Wave78)

**Status:** Done (tree) — foundations + deepen + marker-gated unscoped/offsite. **S4 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Module** | `backend/runtime/lineage.py` (schema v3) |
| **HTTP** | `GET /learning/export`, `GET /learning/lineage`; `DELETE /learning/data` uses verified report |
| **Tests** | `tests.test_s4_i08_lineage` **8 OK** + `tests.test_s4_i08_lineage_deepen` **8 OK** + `tests.test_s4_i08_unscoped_offsite` **8 OK** |
| **Waves** | [`WAVE71-S4-I08-LINEAGE.md`](WAVE71-S4-I08-LINEAGE.md) · [`WAVE72-S4-I08-LINEAGE-DEEPEN.md`](WAVE72-S4-I08-LINEAGE-DEEPEN.md) · [`WAVE78-S4-I08-UNSCOPED-OFFSITE.md`](WAVE78-S4-I08-UNSCOPED-OFFSITE.md) |

## Scope closed (Wave71)

1. Machine-readable **store lineage register** (learning JSONLs, consent, memory items, fact tombstones, owner tombstones, learning backups).
2. **Verified deletion** for a learning owner: cascade practice/assess/progress, revoke consents, purge learning-tagged memory, append owner tombstone.
3. **Export** pack with scores, evidence metadata, model/rubric fields when present, and consent rows (`claims_allowed: false`).
4. **Restore reconcile** — replay owner tombstones onto a restored `learning/` tree so deleted owners cannot resurface.

## Scope closed (Wave72 deepen)

5. Register expand to chat / traces / screenshots / checkpoints / voice (schema v2).
6. Owner-tagged purge across those product stores (unscoped rows kept by default).
7. Physical local `backups/learning` shred; `.external_residual` honest deferred by default.

## Scope closed (Wave78)

8. Schema v3 / wave 78 marker catalog.
9. `lineage/.authorize_unscoped_wipe` gated unscoped product purge (fail-closed without marker).
10. `.authorize_offsite_shred` + `.external_residual` → operator-attested offsite clearance.

## Explicit non-claims

- Not S4 Go / Gate G5 Go  
- Not attested pilot results  
- Default delete still keeps unscoped rows; remote-tape / cloud backup destruction proof not claimed  
- Wave78 pack: [`s4-i08-unscoped-offsite.md`](s4-i08-unscoped-offsite.md)  
- Leap still #1; S0–S5 all Not Go  
