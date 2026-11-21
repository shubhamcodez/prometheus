# MERGE NOTES — S2/PR-17 effect-ledger product writer (Wave22)

## Land onto dirty main (surgical)

Stage **only** these paths (do **not** bulk-unstage Wave index; do **not** commit unless asked):

```text
backend/runtime/effect_ledger_store.py
backend/runtime/effect_ledger.py
backend/runtime/__init__.py
backend/runtime/store_migration.py
backend/config.py
backend/tests/test_s2_effect_ledger_writer.py
docs/release/s2-effect-ledger-writer.md
docs/release/s2-effect-ledger-writer-MERGE_NOTES.md
docs/release/s2-evidence.md
docs/release/s2-always-on-residual.md
docs/release/s2-external-zero-dupe.md
docs/release/s1-chat-memory-outbox-migration.md
Prometheus_V5_Final_Engineering_Handoff/Prometheus_V5_0.2.0_Implementation_Progress_Checklist.md
```

## Conflict hints

- `backend/config.py` — `_DEFAULTS` flag block next to `conversation_outbox_sqlite`; keep default **False**
- `backend/runtime/effect_ledger.py` — preserve JSONL primary path; dual-write is best-effort mirror only
- `backend/runtime/store_migration.py` — `InventoryReport.effect_ledger_product` additive; legacy `import_effect_ledger` unchanged
- Evidence/checklist — append Wave22; keep **S2 Not Go**

## Do not claim

- S2 Go / PR-17 complete
- Flag default-on
- JSONL-off product cutover
- Live Google reconcile
- Leap / Actions / installer / Playwright / attested pilot
