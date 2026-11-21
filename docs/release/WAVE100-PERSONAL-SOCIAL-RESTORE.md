# Wave100 — Personal social `create_post` restore

**Date:** 2026-11-21  
**Tree:** `D:\JARVIS` · branch `main`  
**Kind:** Restore interactive Personal-info posting beside F07 grants; re-enable CI suite.

## Outcome

| Item | Value |
| --- | --- |
| Restore SHA | `9bd5cfe` |
| Evidence tip | `3f37e70` |
| Green run | [44952487384](https://github.com/shubhamcodez/prometheus/actions/runs/44952487384) — **success** (all jobs, social suite on) |
| Local suite | `tests/test_personal_social.py` + `tests/test_unattended_ceiling.py` — **18 passed** |
| CI ignore | Removed `--ignore=tests/test_personal_social.py` from fail-closed pytest |
| F07 grants | Unchanged — ambient / agent posts still require `publish_with_grant` |
| S0 aggregator | `wave100-s0-local-readiness.json` pinned to `9bd5cfe` — `local_ok: true`, **S0–S5 all Not Go**, `fake_go: false` |

## Why it was disabled

The 0.2.0 leap shipped F07 grant APIs in `personal/publish.py` but dropped the interactive driver (`create_post` / `annotate_channels` / `save_media` / `run_due`) that `service.py` and `test_personal_social.py` still imported. Wave99 made the service import-safe and CI-ignored the suite so Actions could go green.

## What was restored

- New `backend/personal/posting.py`: plugin → Bluesky/Mastodon HTTPS → browser flow; sealed passwords scrubbed (`••••`); `other` logins refuse to post.
- Re-exported from `personal.publish` so existing imports and `_plugins` patches keep working.
- Scheduler tick runs user-authored `run_due` (posts.json) then F07 `run_due_publishes`.
- Security: F07 grant path and unattended ceiling tests remain green; create_post is the Personal page / local-token path, not ambient agent power.

## Gate honesty

| Gate | Verdict |
| --- | --- |
| Actions remote green + deliberate-red | Wave100 green [44952487384](https://github.com/shubhamcodez/prometheus/actions/runs/44952487384); Wave99 deliberate-red still stands |
| F13 / F24 | **Partial** (live ignored OK) |
| S0–S5 | **Not Go** (aggregator forced; Spec labs / S5 x64 / human attest open) |
| Tag `v0.2.0` | **Not created** |

## Next residual

1. Prefer checklist/evidence honesty + any remaining CI flake/disable cleanup (F13/F24 live ignores stay Partial OK).  
2. Toward S0–S5 Spec: clean-lab / S5 x64 / shipping product-on / human attest — not fake Go.  
3. Delete disposable branch `wave99-deliberate-red` when finished reviewing the canary run.
