# S1 agent-state SQLite dual-write — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave63  
**Verdict:** Opt-in agent-state SQLite dual-write **Done (tree)** (`test_s1_agent_state_sqlite` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE63-S1-AGENT-STATE-SQLITE.md`](WAVE63-S1-AGENT-STATE-SQLITE.md)

## Spec Go criterion (slice)

After Wave62 bookmarks JSON-off, Master Spec §18.3 / PR-09 adjacency still listed **agent-state** as residual — blocked on missing **product dual-write**:

- When `agent_state_sqlite` is armed, `agents/agent_state.py` `save_state` mirrors into `legacy_agent_state` while still writing `chats/agent-state/<id>.json`
- `delete_state` purges the JSON file and the SQLite row
- Defaults stay **safe** (flag **off** → JSON-only; no SQLite product writer)
- Does **not** flip JSON-off, delete existing files, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.agent_state_sqlite` / `PROMETHEUS_AGENT_STATE_SQLITE` (default **off**) |
| Store API | `MigrationStore.upsert_product_agent_state` / `delete_agent_state` / `get_agent_state` / `list_product_agent_states` |
| Product mirror | `agents/agent_state.py` `save_state` → `mirror_product_agent_state` |
| Delete | `agents/agent_state.py` `delete_state` → `purge_product_agent_state` |
| Inventory | `runtime/store_migration.py` agent_state note |
| Oracle suite | `backend/tests/test_s1_agent_state_sqlite.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_agent_state_sqlite tests.test_s1_bookmarks_json_off tests.test_s1_bookmarks_sqlite -q
```

Expected: **8 OK** + **8 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. ~~Agent-state JSON-off cutover~~ **Done (tree)** (Wave64) — opt-in only; defaults stay JSON-primary under dual-write

Do **not** declare S1 Go from this evidence alone.
