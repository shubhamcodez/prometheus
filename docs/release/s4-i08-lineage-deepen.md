# S4 pack — I-08 / PR-37 lineage deepen (Wave72)

**Status:** Done (tree) — deepen only. **S4 gate still Not Go.**

| Field | Value |
| --- | --- |
| **Module** | `backend/runtime/lineage.py` (schema v2) |
| **Tests** | `tests.test_s4_i08_lineage_deepen` **8 OK** (+ Wave71 **8 OK**) |
| **Wave** | [`WAVE72-S4-I08-LINEAGE-DEEPEN.md`](WAVE72-S4-I08-LINEAGE-DEEPEN.md) |

## Scope closed

1. **Register expand** — `chat_logs`, `observability_traces`, `observability_actions`, `observability_screenshots`, `checkpoints`, `voice_logs`; learning backups deletion = `physical_shred_on_owner_delete`.
2. **Owner-tagged product traversal** — purge JSONL/NDJSON rows and screenshot/checkpoint artifacts tagged `learning_owner_id`; keep unscoped rows.
3. **Physical local backup shred** — overwrite+unlink under `backups/learning` on owner delete; report shredded count.
4. **Honest offsite deferred** — `backups/learning/.external_residual` → `partial` + deferred category `backup_copy_offsite`.

## Explicit non-claims

- Not S4 Go / Gate G5 Go  
- Not attested pilot results  
- Default delete still keeps unscoped rows (Wave78 adds marker-gated wipe)  
- Offsite residual marker remains deferred unless `.authorize_offsite_shred` (Wave78)  
 
- Leap still #1; S0–S5 all Not Go  
