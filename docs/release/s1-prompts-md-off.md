# S1 prompts/identity markdown-off cutover — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave70  
**Verdict:** Opt-in prompts markdown-off cutover **Done (tree)** (`test_s1_prompts_md_off` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE70-S1-PROMPTS-MD-OFF.md`](WAVE70-S1-PROMPTS-MD-OFF.md)

## Spec Go criterion (slice)

After Wave69 prompts/identity SQLite dual-write, Master Spec §18.3 / PR-09 adjacency still listed **prompts markdown-off** as residual — blocked on missing **SQLite-primary product path**:

- When `prompts_md_off` is armed (and `prompts_sqlite` on), `memory/identity.py` skips `identity/*.md` writes
- Reload / format seeds from `legacy_prompts` and ignores stale markdown on disk
- Defaults stay **safe** (flag **off** → markdown still written under dual-write; fail-closed without sqlite)
- Does **not** delete existing files, flip product-on, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.prompts_md_off` / `PROMETHEUS_PROMPTS_MD_OFF` (default **off**; fail-closed without sqlite) |
| Product path | `memory/identity.py` `write_identity` / `read_identity` / `format_identity_for_prompt` SQLite-primary when armed |
| Inventory | `runtime/store_migration.py` prompts note |
| Oracle suite | `backend/tests/test_s1_prompts_md_off.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_prompts_md_off tests.test_s1_prompts_sqlite tests.test_s1_task_events_jsonl_off -q
```

Expected: **8 OK** + **8 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `identity/*.md` files are not deleted when the flag is armed  
4. S4 I-08 / attested pilot still open

Do **not** declare S1 Go from this evidence alone.
