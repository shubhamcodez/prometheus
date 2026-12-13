---
name: handoff
description: Write a paste-ready session recap so the next chat or tool can continue. Use for /recap, /handoff, or "where did we leave off".
domain_concepts: recap, handoff, summary, continuity
inputs: ConversationHistory
produces: SessionRecap
actions_used: read
---

Write a short recap with:

- Current goal
- Decisions already made
- Files touched
- What failed
- Next concrete step

Do not dump the whole transcript.
