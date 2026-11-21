# PR-00 baseline pin

| Field | Value |
| --- | --- |
| Product baseline before leap | `0.1.6` |
| Target release | `0.2.0` |
| Pinned commit | `e0ef7f39b3044726a1cd1e79b3c22f968d2ddb93` |
| Commit subject | `v 0.16 release` |
| `git describe` at pin | `v0.1.6-4-ge0ef7f3` |
| Existing tag (do not move) | `v0.1.6` |
| Worktree branch | `pr00-v0.2.0-launch` |
| Inventory generated | `2026-11-19T22:00:22Z` (UTC) |

## Gate G0 / S0 expectations (documentation)

From the V5 master spec:

- **G0 — Baseline reproducibility:** pin commit; generate route/command/tool/trigger registries; acknowledge failed/unrun tests; clean-clone + synthetic packaged data-dir upgrade fixtures landed (`test_g0_clean_clone_upgrade` / `g0-evidence.md`); **true installer upgrade E2E** still residual.
- **S0 — Safe baseline:** known critical bypasses contained, harness tracked, CI red/green trustworthy, baseline behavior recorded. **Go:** no P0 invariant escape in core negative tests.

This PR-00 slice records the pin and machine-readable inventories. F01–F07 runtime containment is owned by sibling agents; expected evidence for those remains negative tests + CI exit-code honesty (PR-01), not claimed green here.

## Inventory artifacts

| Artifact | Path |
| --- | --- |
| Callable surfaces | [`callable-surface-registry.yaml`](callable-surface-registry.yaml) |
| Triggers | [`trigger-registry.yaml`](trigger-registry.yaml) |
| Counts JSON | [`pr00-inventory-summary.json`](pr00-inventory-summary.json) |
| Handoff starters (non-authoritative) | `Prometheus_V5_Final_Engineering_Handoff/*_STARTER.yaml` |

### Counts at pin

| Family | Count |
| --- | --- |
| HTTP routes (decorator scan) | 191 |
| Slash builtins | 51 |
| SWE tools | 28 |
| Skills | 10 |
| Tauri IPC commands | 4 |
| Named tool modules | 11 |
| **Surfaces total** | **295** |
| Triggers inventoried | 17 |

Open gaps called out in the YAML headers: dynamic plugin MCP tools, workspace file-based slash commands, and runtime introspection comparison (PR-01+). **Owner/policy/test mapping for launch-critical surfaces** was closed in the G0 attestation pass (`backend/surfaces/`, `docs/release/g0-evidence.md`); remaining rows use honest `family_default` defaults — not a claim of per-route deep audit.

## Baseline test / install status (captured at pin)

| Check | Result |
| --- | --- |
| Python | 3.14.3 present |
| Node | v25.9.0 present |
| Poetry | 2.3.2 present |
| Unit test modules under `backend/tests/test_*.py` | 93 files discovered |
| Smoke: `python -m tests.test_agentignore` | **OK** (11 tests, 0.243s) |
| Full suite `test_swe_harness` / gold benchmarks | **Not run** in this PR-00 pass (time/cost); treat as unknown until CI |
| Packaged installer build | **Not run**; filenames below bump to `Prometheus_0.2.0_*` |
| Harness ignore / prompt override disposition (QA-1..77) | **Deferred** to containment/CI PRs — list not re-executed here |

## Doc reconciliations verified against code in this PR

| Claim | Code | Action |
| --- | --- | --- |
| `AGENTS.md` SWE loop “18 steps” | `agents/swe_loop.py` `_MAX_STEPS = 36` (comment: QA-56) | Updated to 36 |
| README / AGENTS “Desktop GUI control” | Settings UI label `Screen control` (`frontend/src/App.jsx`) | Aligned wording to Screen control |
| README slash table missing `/effort` | `BUILTIN_SLASH` includes `effort` | Added row |
| Cloud model defaults in README / `MODELS.md` | `agents/models/*` defaults (`gpt-5.4`, `grok-4.7`, …) | **No change** — matches |
| `AGENTS.md` `_CRITIC_RETRIES = 2` | `swe_loop.py` | **No change** — matches |

## Version leap note

Product version files move `0.1.6` → `0.2.0` as the launch prep leap (four minor steps from the 0.1.x line into 0.2.0). Existing git tag `v0.1.6` is left untouched; do not force-move tags.
