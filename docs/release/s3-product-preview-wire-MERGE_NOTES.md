# MERGE NOTES — S3 product coding→preview→browser wire (Wave14)

**Onto:** dirty main @ `e0ef7f3` base (leap uncommitted)  
**Do not commit.** Stage only listed paths. Do not bulk-unstage Wave index.

## Paths

- `backend/cross_modal/product_wire.py` (new)
- `backend/cross_modal/__init__.py`
- `backend/agents/coding_agent.py` (preview stamp)
- `backend/agents/skill_subagent.py` (inline wire on coding+preview goal)
- `backend/agents/browser_use/agent.py` (handoff consume)
- `backend/tests/test_s3_product_preview_wire.py` (new)
- `docs/release/s3-product-preview-wire.md`
- `docs/release/s3-product-preview-wire-MERGE_NOTES.md`
- `docs/release/s3-evidence.md`
- `docs/release/s3-cross-modal-foundations.md` (residual pointer)
- `docs/release/s0-evidence.md` (S3 rows only)
- `Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md`

## Tests

```text
poetry run python -m unittest tests.test_s3_product_preview_wire tests.test_s3_cross_modal -q
```

→ **11 OK** + **18 OK**

## Gate honesty

S3 remains **Not Go**. Product wire foundations Done (tree) only — not live Playwright / installer / desktop VM / live Google Go.
