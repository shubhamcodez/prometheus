/**
 * Live preview / shareable canvas exclusive tab (preview ↔ source).
 */

export const PreviewTab = Object.freeze({
  PREVIEW: 'preview',
  SOURCE: 'source',
})

const ALL = new Set(Object.values(PreviewTab))

const TRANSITIONS = Object.freeze({
  [PreviewTab.PREVIEW]: new Set([PreviewTab.SOURCE]),
  [PreviewTab.SOURCE]: new Set([PreviewTab.PREVIEW]),
})

export function parsePreviewTab(raw, fallback = PreviewTab.PREVIEW) {
  const text = String(raw || '').trim().toLowerCase()
  return ALL.has(text) ? text : fallback
}

export function setPreviewTab(current, next, { strict = false } = {}) {
  const cur = parsePreviewTab(current)
  const nxt = parsePreviewTab(next, cur)
  if (cur === nxt) return nxt
  if (TRANSITIONS[cur]?.has(nxt)) return nxt
  if (strict) throw new Error(`Illegal preview tab: ${cur} → ${nxt}`)
  return cur
}
