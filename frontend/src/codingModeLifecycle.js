/**
 * Coding / project-context mode arm (off ↔ on).
 */

export const CodingMode = Object.freeze({
  OFF: 'off',
  ON: 'on',
})

const TRANSITIONS = Object.freeze({
  [CodingMode.OFF]: new Set([CodingMode.ON]),
  [CodingMode.ON]: new Set([CodingMode.OFF]),
})

export function parseCodingMode(raw, fallback = CodingMode.OFF) {
  if (raw === true || raw === 1 || raw === '1') return CodingMode.ON
  if (raw === false || raw === 0 || raw === '0') return CodingMode.OFF
  const text = String(raw || '').trim().toLowerCase()
  if (text === 'on' || text === 'true' || text === 'enabled') return CodingMode.ON
  if (text === 'off' || text === 'false' || text === 'disabled') return CodingMode.OFF
  return fallback
}

export function codingModeEnabled(raw) {
  return parseCodingMode(raw) === CodingMode.ON
}

export function setCodingMode(current, next, { strict = false } = {}) {
  const cur = parseCodingMode(current)
  const want =
    typeof next === 'boolean' ? (next ? CodingMode.ON : CodingMode.OFF) : parseCodingMode(next, cur)
  if (cur === want) return want
  if (TRANSITIONS[cur]?.has(want)) return want
  if (strict) throw new Error(`Illegal coding mode: ${cur} → ${want}`)
  return cur
}
