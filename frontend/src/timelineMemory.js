export const TIMELINE_LIMIT = 80
export const TIMELINE_SHOTS = 4

/** Plumbing phases for a chat-only turn (no specialist plan). */
const CHAT_ONLY_PHASES = new Set(['supervisor', 'supervisor_done', 'context', 'stream'])

export function trimTimelineShots(rows, keep = TIMELINE_SHOTS) {
  const next = (rows || []).slice(-TIMELINE_LIMIT)
  let kept = 0
  for (let i = next.length - 1; i >= 0; i -= 1) {
    if (!next[i] || !next[i].screenshot) continue
    kept += 1
    if (kept > keep) next[i] = { ...next[i], screenshot: null }
  }
  return next
}

export function appendTimeline(prev, row) {
  return trimTimelineShots([...(prev || []), row])
}

/**
 * True when the live trail should stay expanded (agent steps, screenshots,
 * or a supervisor handoff into specialists). Chat-only plumbing stays compact.
 */
export function timelineIsRich(rows) {
  const list = rows || []
  for (const row of list) {
    if (!row) continue
    if (row.kind === 'step') return true
    if (row.screenshot) return true
    const phase = String(row.phase || '')
    if (phase === 'supervisor_done') {
      const msg = String(row.message || '')
      if (/no agent run/i.test(msg)) continue
      if (/→\s*(running|plan:)/i.test(msg)) return true
      if (String(row.detail || '').trim()) return true
      continue
    }
    if (phase && !CHAT_ONLY_PHASES.has(phase)) return true
  }
  return false
}

export function latestTimelineMessage(rows) {
  const list = rows || []
  for (let i = list.length - 1; i >= 0; i -= 1) {
    const msg = String(list[i]?.message || '').trim()
    if (msg) return msg
  }
  return ''
}

export function attachTimelineShot(prev, index, screenshot) {
  if (!prev || index < 0 || index >= prev.length) return prev || []
  const next = [...prev]
  next[index] = { ...next[index], screenshot }
  return trimTimelineShots(next)
}

export function rememberPendingShot(bag, step, screenshot, limit = 8) {
  bag[step] = screenshot
  const keys = Object.keys(bag)
  while (keys.length > limit) {
    delete bag[keys.shift()]
  }
  return bag
}
