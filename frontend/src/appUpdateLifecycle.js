/**
 * Desktop updater phase machine (check → offer → download → install).
 */

export const AppUpdatePhase = Object.freeze({
  IDLE: 'idle',
  CHECKING: 'checking',
  CURRENT: 'current',
  AVAILABLE: 'available',
  DOWNLOADING: 'downloading',
  INSTALLING: 'installing',
})

const TRANSITIONS = Object.freeze({
  [AppUpdatePhase.IDLE]: new Set([
    AppUpdatePhase.CHECKING,
    AppUpdatePhase.CURRENT,
    AppUpdatePhase.AVAILABLE,
  ]),
  [AppUpdatePhase.CHECKING]: new Set([
    AppUpdatePhase.IDLE,
    AppUpdatePhase.CURRENT,
    AppUpdatePhase.AVAILABLE,
  ]),
  [AppUpdatePhase.CURRENT]: new Set([AppUpdatePhase.IDLE, AppUpdatePhase.CHECKING]),
  [AppUpdatePhase.AVAILABLE]: new Set([
    AppUpdatePhase.DOWNLOADING,
    AppUpdatePhase.IDLE,
    AppUpdatePhase.CHECKING,
  ]),
  [AppUpdatePhase.DOWNLOADING]: new Set([
    AppUpdatePhase.INSTALLING,
    AppUpdatePhase.AVAILABLE,
    AppUpdatePhase.IDLE,
  ]),
  [AppUpdatePhase.INSTALLING]: new Set([AppUpdatePhase.AVAILABLE, AppUpdatePhase.IDLE]),
})

export function parseAppUpdatePhase(raw, fallback = AppUpdatePhase.IDLE) {
  const text = String(raw || '').trim().toLowerCase()
  return Object.values(AppUpdatePhase).includes(text) ? text : fallback
}

export function canTransitionAppUpdate(current, next) {
  const cur = parseAppUpdatePhase(current)
  const nxt = parseAppUpdatePhase(next)
  if (cur === nxt) return true
  return TRANSITIONS[cur]?.has(nxt) === true
}

export function setAppUpdatePhase(current, next, { strict = false } = {}) {
  const cur = parseAppUpdatePhase(current)
  const nxt = parseAppUpdatePhase(next)
  if (canTransitionAppUpdate(cur, nxt)) return nxt
  if (strict) throw new Error(`Illegal app update phase: ${cur} → ${nxt}`)
  return cur
}

export function appUpdateIsBusy(phase) {
  const cur = parseAppUpdatePhase(phase)
  return cur === AppUpdatePhase.DOWNLOADING || cur === AppUpdatePhase.INSTALLING
}
