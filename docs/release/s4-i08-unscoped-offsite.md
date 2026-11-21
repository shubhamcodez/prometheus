# S4 pack — I-08 unscoped wipe + offsite shred when marked (Wave78)

**Status:** Done (tree) — foundations only. **S4 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Module** | `backend/runtime/lineage.py` (schema v3) |
| **Tests** | `tests.test_s4_i08_unscoped_offsite` **8 OK** (+ Wave72 deepen **8 OK** + Wave71 **8 OK**) |
| **Wave** | [`WAVE78-S4-I08-UNSCOPED-OFFSITE.md`](WAVE78-S4-I08-UNSCOPED-OFFSITE.md) |

## Scope closed

1. **Register** — schema_version **3**, wave **78**, marker catalog (`unscoped_wipe` / `offsite_shred` / `external_residual`).
2. **Default honesty** — owner delete still keeps unscoped product rows; `.external_residual` alone still `partial` + deferred.
3. **Unscoped wipe when marked** — `lineage/.authorize_unscoped_wipe` → purge untagged chat/trace/voice/screenshot/checkpoint artifacts; marker shredded; fail-closed without marker.
4. **Offsite shred when marked** — `.authorize_offsite_shred` + `.external_residual` → operator-attested clearance, markers shredded, status can be `complete`.

## Explicit non-claims

- Not S4 Go / Gate G5 Go  
- Not attested pilot results  
- Not remote-tape / cloud-backup destruction proof  
- Leap still #1; S0–S5 all Not Go  
