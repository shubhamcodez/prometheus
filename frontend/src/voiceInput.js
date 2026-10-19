/** Join every recognition result, including later phrases in one hold. */
export function speechTranscript(results) {
  const list = results || []
  let said = ''
  for (let i = 0; i < list.length; i += 1) {
    const row = list[i]
    const piece = row?.[0]?.transcript || row?.transcript || ''
    said += piece
  }
  return said.trim()
}

/** Replace the spoken part so interim results do not repeat the same words. */
export function composeTalk(prefix, said) {
  const spoken = (said || '').trim()
  const base = prefix || ''
  if (!spoken) return base
  if (!base) return spoken
  return base.endsWith(' ') ? `${base}${spoken}` : `${base} ${spoken}`
}
