/** Quiet strip text: step 2/3 · tests passed. */
export function planProgressLine(plan) {
  const items = (Array.isArray(plan) ? plan : []).filter((it) => it && typeof it === 'object')
  const total = items.length
  if (!total) return ''
  const done = items.filter((it) => String(it.status || '') === 'done').length
  let current = items.find((it) => String(it.status || '') === 'active')
  if (!current && done < total) current = items.find((it) => String(it.status || '') !== 'done')
  if (!current) return `step ${total}/${total} · done`
  const index = items.indexOf(current) + 1
  const text = String(current.text || '')
    .split(/\s+/)
    .filter(Boolean)
    .join(' ')
  let line = `step ${index}/${total}`
  if (text) line = `${line} · ${text}`
  return line.slice(0, 120)
}
