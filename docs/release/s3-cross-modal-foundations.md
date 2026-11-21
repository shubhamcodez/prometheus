# S3 cross-modal foundations (0.2.0)

**Date:** 2026-11-19  
**Verdict:** Foundations **Done (tree)** (`test_s3_cross_modal` **18 OK**; F11/F12 **10 OK** + S2 zero-dupe **12 OK** + PR-05 **24 OK** still green in batch). **S3 gate remains Not Go.**  
**Parent:** [`s3-evidence.md`](s3-evidence.md)

## Spec Go criterion (slice)

Master Spec §20.2 S3 / Gate G4 / XMO-* / V4-CM-*:

- Coding revision bound to browser preview evidence (independent state)
- Unattended desktop requires isolated session (ADR-12)
- Google draft/send exact-bound approval + reconcile helpers (mock)
- Modality fences: intersection ≠ union; coding ≠ desktop; no escalate/bypass

This pack closes the **cross-modal foundations** residual. It does **not** claim S3 Go, live Google, installer Chromium, or VM desktop E2E.

## What landed

| Piece | Path |
| --- | --- |
| Preview bind + oracle | `backend/cross_modal/preview.py` |
| Isolated desktop gate | `backend/cross_modal/isolated_desktop.py` |
| Exact Google approval | `backend/cross_modal/exact_approval.py` |
| Modality fences | `backend/cross_modal/modality.py` |
| Resource leases | `backend/cross_modal/leases.py` |
| HITL wire | `agents/hitl.py` — exact digest enqueue/resolve; ADR-12 in `require_desktop_armed` |
| Oracle suite | `backend/tests/test_s3_cross_modal.py` **18 OK** |

### Oracle matrix

| Case | Proof |
| --- | --- |
| Sandbox preview + independent state | Bind revision → grade ok |
| Trace-only gold phrase | Fails without state (`trace_only_false_positive`) |
| Revision drift | Browser evidence refused |
| HTTP origin allow-list | Non-allowlisted host refused |
| Scheduled desktop w/o isolated session | `isolated_session_required` |
| Isolated session + takeover | Allows then human_takeover halts |
| Exact send digest mismatch | `ExactApprovalDenied` |
| HITL mutated args | `approval_digest_mismatch` |
| Coding ≠ desktop | Fence code |
| ∩ ≠ ∪ | Effective grants = intersection |
| Browser shell escalate | Refused |
| Desktop approval bypass via browser | Refused |
| Tab lease fencing | Typed vs scheduled compete |

## Verify

```text
cd backend
python -m unittest tests.test_s3_cross_modal tests.test_f11_f12_swe_browser tests.test_s2_external_zero_dupe -q
```

Expected: **18 OK** + **10 OK** + **12 OK**.

## Honest residuals (S3 still Not Go)

1. Leap commit + Actions reproducibility  
2. F13/F24 packaged Chromium + network-layer SSRF  
3. Product-wired coding→preview→browser wire foundations — **Done (tree)** in Wave14 (`s3-product-preview-wire.md`); live Playwright driver E2E still open  
4. Isolated desktop VM/driver + takeover E2E (in-process session token ≠ Go)  
5. Live Google OAuth draft/send reconcile  

Do **not** declare S3 Go from this evidence alone.
