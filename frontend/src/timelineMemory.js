export const TIMELINE_LIMIT = 80
export const TIMELINE_SHOTS = 4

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
