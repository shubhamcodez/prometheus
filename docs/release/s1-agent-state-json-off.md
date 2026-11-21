# S1 agent-state JSON-off cutover — foundations (0.2.0)

**Date:** 2026-11-20  
**Wave:** Wave64  
**Verdict:** Opt-in agent-state JSON-off cutover **Done (tree)** (`test_s1_agent_state_json_off` **8 OK**). **S1 gate remains Not Go.**  
**Parent:** [`s1-evidence.md`](s1-evidence.md) · Wave pack [`WAVE64-S1-AGENT-STATE-JSON-OFF.md`](WAVE64-S1-AGENT-STATE-JSON-OFF.md)

## Spec Go criterion (slice)

After Wave63 agent-state SQLite dual-write, Master Spec §18.3 / PR-09 adjacency still listed **agent-state JSON-off** as residual — blocked on missing **SQLite-primary product path**:

- When `agent_state_json_off` is armed (and `agent_state_sqlite` on), `agents/agent_state.py` skips `chats/agent-state/*.json` writes
- Reload seeds from `legacy_agent_state` and ignores stale JSON on disk
- `delete_state` under json_off purges SQLite ids
- Defaults stay **safe** (flag **off** → JSON still written under dual-write; fail-closed without sqlite)
- Does **not** delete existing files, flip product-on, or claim S1 Go

## What landed

| Piece | Path |
| --- | --- |
| Flag | `config.agent_state_json_off` / `PROMETHEUS_AGENT_STATE_JSON_OFF` (default **off**; fail-closed without sqlite) |
| Product path | `agents/agent_state.py` `save_state` / `load_state` / `delete_state` SQLite-primary when armed |
| Inventory | `runtime/store_migration.py` agent_state note |
| Oracle suite | `backend/tests/test_s1_agent_state_json_off.py` **8 OK** |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s1_agent_state_json_off tests.test_s1_agent_state_sqlite tests.test_s1_bookmarks_json_off -q
```

Expected: **8 OK** + **8 OK** + **8 OK**.

## Honest residuals (S1 still Not Go)

1. Leap commit + Actions reproducibility  
2. Flag defaults remain **off** — operator soak / product-on decision separate  
3. Existing `chats/agent-state/*.json` files are not deleted when the flag is armed  
4. ~~Task-snapshots dual-write~~ **Done (tree)** (Wave65) — opt-in only; JSON-off deferred  

Do **not** declare S1 Go from this evidence alone.
