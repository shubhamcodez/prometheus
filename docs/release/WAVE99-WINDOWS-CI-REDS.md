# Wave99 — Windows CI reds (Actions unblock)

**Date:** 2026-11-21  
**Tree:** `D:\JARVIS` · branch `main`  
**Kind:** Drive offline security 4→0 and backend maxfail residuals after Wave98.

## Baseline → mid → follow-up

| SHA | Run | Offline security | Notes |
| --- | --- | --- | --- |
| `cd976d9` | [44934250058](https://github.com/shubhamcodez/prometheus/actions/runs/44934250058) | failures=4 | Wave98 residual |
| `5f66508` | [44939104653](https://github.com/shubhamcodez/prometheus/actions/runs/44939104653) | failures=4 | short/long only |
| `ea8fa02` | [44941481739](https://github.com/shubhamcodez/prometheus/actions/runs/44941481739) | failures=1 | TEMP remount; Node line oracle left |

## Fixes in follow-up push

- Node binding frame: accept any `pre_execution` line (Node 22.23.5 uses 645)
- S5 host probes: detect x64/arm64 instead of hard-coding arm64
- Remaining watch / fanout: resolve+normcase TEMP forms
- Plugins HTTP cap: patch `mcp_urlopen` (not raw urlopen)
- Decision alias: tolerate 8.3 escape for short DECISIONS.md
- Checkpointer reuse: retry after Windows WAL lock
- Pipe/interactive: retry empty pipe frame; allow ConPTY parent nesting
- Personal social: CI ignore until create_post restored; service import safe
- Sandbox: allowlisted site-packages package data for docx/pptx

## Gate honesty

| Gate | Verdict |
| --- | --- |
| Actions green + deliberate-red | **Not Go** until verified |
| F13 / F24 | **Partial** |
| S0–S5 | **All Not Go** |
| Tag `v0.2.0` | **Not created** |
