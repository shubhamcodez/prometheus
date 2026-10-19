/** Every user question in a long chat, not only the ones on screen. */
export function outlineEntries(messages) {
  return (Array.isArray(messages) ? messages : [])
    .map((msg, index) => ({
      index,
      role: msg?.role,
      text: String(msg?.content || '').trim(),
    }))
    .filter((row) => row.role === 'user' && row.text)
    .map((row) => ({ index: row.index, label: row.text.slice(0, 80) }))
}

/** A window of the transcript. Null keeps the latest page. */
export function transcriptWindow(length, from, size = 200) {
  const total = Math.max(0, Number(length) || 0)
  const cap = Math.max(1, Number(size) || 200)
  if (!total) return { start: 0, end: 0 }
  if (from == null) {
    const start = total > cap ? total - cap : 0
    return { start, end: total }
  }
  const start = Math.max(0, Math.min(Number(from) || 0, total - 1))
  return { start, end: Math.min(total, start + cap) }
}
