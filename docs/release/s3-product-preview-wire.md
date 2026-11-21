# S3 product coding→preview→browser wire foundations (0.2.0)

**Date:** 2026-11-19  
**Wave:** Wave14  
**Verdict:** Product wire foundations **Done (tree)** (`test_s3_product_preview_wire` **11 OK**; prior `test_s3_cross_modal` **18 OK** still green). **S3 gate remains Not Go.**  
**Parent:** [`s3-evidence.md`](s3-evidence.md) · prior pack [`s3-cross-modal-foundations.md`](s3-cross-modal-foundations.md)

## Spec slice (in-scope)

Master Spec §20.2 S3 / Gate G4 / `V4-CM-01` / `XMO-01` / `XMO-02`:

- Coding candidate bound to approved sandbox preview origin
- Task ID preserved across the wire
- Independent-state oracle (trace-only gold phrase fails)
- Revision drift refuses browser evidence
- Unallowlisted HTTP origin refused; unbound sandbox host refused
- In-process preview browser fixture (no Playwright / no installer Chromium Go)

This pack closes the **product coding→preview→browser wire foundations** residual. It does **not** claim S3 Go, live Playwright driver E2E, packaged Chromium, isolated desktop VM, or live Google.

## What landed

| Piece | Path |
| --- | --- |
| Product wire | `backend/cross_modal/product_wire.py` |
| Package export | `backend/cross_modal/__init__.py` |
| Coding stamp + handoff publish | `agents/coding_agent.py` (sandbox + snippet paths) |
| Coding skill inline verify | `agents/skill_subagent.py` when goal asks for preview browser |
| Browser consumes handoff | `agents/browser_use/agent.py` (`prefer_coding_preview`) |
| Oracle suite | `backend/tests/test_s3_product_preview_wire.py` **11 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Sandbox coding preview verifies | Independent state `preview_ok` + task_id + revision |
| Trace-only gold phrase | Fails (`independent_state_mismatch` + `trace_only_false_positive`) |
| Revision drift | `revision_mismatch` |
| HTTP origin without allow-list | `origin_not_allowlisted` |
| Unbound sandbox host | `goto` refuse + state.refuse |
| Task ID preserved | bind + independent_state |
| Coding stamp → browser agent | Handoff publish/take; verified message |
| Preview tab lease fencing | Second holder `lease_held` |
| Skill coding path inline wire | `meta["preview_browser"].ok` |

## Verify

```text
cd backend
poetry run python -m unittest tests.test_s3_product_preview_wire tests.test_s3_cross_modal -q
```

Expected: **11 OK** + **18 OK**.

## Honest residuals (S3 still Not Go)

1. Leap commit + Actions reproducibility  
2. F13/F24 packaged Chromium + network-layer SSRF  
3. Live/sandboxed Playwright driver E2E beyond in-process fixture  
4. Isolated desktop VM/driver + takeover E2E  
5. Live Google OAuth draft/send reconcile  

Do **not** declare S3 Go from this evidence alone.
