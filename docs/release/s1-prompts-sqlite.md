# S1 prompts/identity SQLite dual-write (Wave69)

**Status:** Done (tree) — foundations only. **S1 gate Not Go.**

| Field | Value |
| --- | --- |
| Flag | `prompts_sqlite` / `PROMETHEUS_PROMPTS_SQLITE` (default **off**) |
| Writer | `memory/identity.write_identity` → markdown + optional SQLite mirror |
| SQLite helpers | `MigrationStore.upsert_product_prompt` / `list_product_prompts` / `get_prompt` |
| Paths | relative `identity/SOUL.md` · `identity/USER.md` · `identity/MEMORY.md` |
| Tests | `tests.test_s1_prompts_sqlite` **8 OK** |
| Evidence | [`WAVE69-S1-PROMPTS-SQLITE.md`](WAVE69-S1-PROMPTS-SQLITE.md) |

## Honesty

- Markdown remains the sole default product writer.
- Product upsert **updates** body/sha on rewrite (distinct from `migration_004` import first-sha quarantine).
- Does **not** delete identity files, claim S1 Go, or product-default-on.
- Markdown-off cutover: **Done (tree)** in Wave70 (`s1-prompts-md-off.md`) — opt-in only.
