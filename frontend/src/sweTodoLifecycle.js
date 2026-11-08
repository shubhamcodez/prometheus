/**
 * SWE todo strip statuses. Keep in sync with backend agents.lifecycles.swe.SweTodoStatus.
 */

export const SweTodoStatus = Object.freeze({
  PENDING: 'pending',
  ACTIVE: 'active',
  DONE: 'done',
})

const ALL = new Set(Object.values(SweTodoStatus))

const TRANSITIONS = Object.freeze({
  [SweTodoStatus.PENDING]: new Set([SweTodoStatus.ACTIVE, SweTodoStatus.DONE]),
  [SweTodoStatus.ACTIVE]: new Set([SweTodoStatus.PENDING, SweTodoStatus.DONE]),
  [SweTodoStatus.DONE]: new Set([SweTodoStatus.PENDING, SweTodoStatus.ACTIVE]),
})

export function parseSweTodoStatus(raw, fallback = SweTodoStatus.PENDING) {
  const text = String(raw || '').trim().toLowerCase()
  return ALL.has(text) ? text : fallback
}

export function setSweTodoStatus(current, next, { strict = false } = {}) {
  const cur = parseSweTodoStatus(current)
  const nxt = parseSweTodoStatus(next, cur)
  if (cur === nxt) return nxt
  if (TRANSITIONS[cur]?.has(nxt)) return nxt
  if (strict) throw new Error(`Illegal swe todo: ${cur} → ${nxt}`)
  return cur
}

export function sweTodoIsDone(raw) {
  return parseSweTodoStatus(raw) === SweTodoStatus.DONE
}

export function sweTodoIsActive(raw) {
  return parseSweTodoStatus(raw) === SweTodoStatus.ACTIVE
}
