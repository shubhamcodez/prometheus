/**
 * Local model download / load / remove job machine.
 * Keep labels in sync with backend agents.lifecycles.model_job.LocalModelJobStatus.
 */

export const LocalModelJobStatus = Object.freeze({
  IDLE: 'idle',
  DOWNLOADING: 'downloading',
  LOADING: 'loading',
  REMOVING: 'removing',
  READY: 'ready',
  ERROR: 'error',
  CANCELLED: 'cancelled',
})

const TRANSITIONS = Object.freeze({
  [LocalModelJobStatus.IDLE]: new Set([
    LocalModelJobStatus.DOWNLOADING,
    LocalModelJobStatus.LOADING,
    LocalModelJobStatus.REMOVING,
    LocalModelJobStatus.READY,
    LocalModelJobStatus.ERROR,
  ]),
  [LocalModelJobStatus.DOWNLOADING]: new Set([
    LocalModelJobStatus.LOADING,
    LocalModelJobStatus.READY,
    LocalModelJobStatus.ERROR,
    LocalModelJobStatus.CANCELLED,
    LocalModelJobStatus.IDLE,
  ]),
  [LocalModelJobStatus.LOADING]: new Set([
    LocalModelJobStatus.READY,
    LocalModelJobStatus.ERROR,
    LocalModelJobStatus.CANCELLED,
    LocalModelJobStatus.IDLE,
    LocalModelJobStatus.DOWNLOADING,
  ]),
  [LocalModelJobStatus.REMOVING]: new Set([
    LocalModelJobStatus.IDLE,
    LocalModelJobStatus.ERROR,
    LocalModelJobStatus.CANCELLED,
  ]),
  [LocalModelJobStatus.READY]: new Set([
    LocalModelJobStatus.IDLE,
    LocalModelJobStatus.DOWNLOADING,
    LocalModelJobStatus.LOADING,
    LocalModelJobStatus.REMOVING,
    LocalModelJobStatus.ERROR,
  ]),
  [LocalModelJobStatus.ERROR]: new Set([
    LocalModelJobStatus.IDLE,
    LocalModelJobStatus.DOWNLOADING,
    LocalModelJobStatus.LOADING,
    LocalModelJobStatus.REMOVING,
  ]),
  [LocalModelJobStatus.CANCELLED]: new Set([
    LocalModelJobStatus.IDLE,
    LocalModelJobStatus.DOWNLOADING,
    LocalModelJobStatus.LOADING,
  ]),
})

export function parseLocalModelJobStatus(raw, fallback = LocalModelJobStatus.IDLE) {
  const text = String(raw || '').trim().toLowerCase()
  return Object.values(LocalModelJobStatus).includes(text) ? text : fallback
}

export function canTransitionLocalModelJob(current, next) {
  const cur = parseLocalModelJobStatus(current)
  const nxt = parseLocalModelJobStatus(next)
  if (cur === nxt) return true
  return TRANSITIONS[cur]?.has(nxt) === true
}

export function setLocalModelJobStatus(current, next, { strict = false } = {}) {
  const cur = parseLocalModelJobStatus(current)
  const nxt = parseLocalModelJobStatus(next, cur)
  if (canTransitionLocalModelJob(cur, nxt)) return nxt
  if (strict) throw new Error(`Illegal local model job: ${cur} → ${nxt}`)
  return cur
}

/** Merge fields onto a job while advancing status through the machine. */
export function applyLocalModelJob(prev, nextStatus, fields = {}) {
  const status = setLocalModelJobStatus(prev?.status, nextStatus)
  return { ...(prev || {}), ...fields, status }
}

export function localModelJobIsBusy(status) {
  const cur = parseLocalModelJobStatus(status)
  return (
    cur === LocalModelJobStatus.DOWNLOADING ||
    cur === LocalModelJobStatus.LOADING ||
    cur === LocalModelJobStatus.REMOVING
  )
}

export function localModelJobIsTerminal(status) {
  const cur = parseLocalModelJobStatus(status)
  return (
    cur === LocalModelJobStatus.READY ||
    cur === LocalModelJobStatus.ERROR ||
    cur === LocalModelJobStatus.CANCELLED
  )
}
