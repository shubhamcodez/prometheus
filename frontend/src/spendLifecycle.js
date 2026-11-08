/**
 * Run allowance meter. Keep the thresholds in sync with
 * backend/agents/lifecycles/spend.py.
 */

export const SpendPhase = Object.freeze({
  OK: 'ok',
  WARN: 'warn',
  CRITICAL: 'critical',
  CAPPED: 'capped',
})

export function spendPercent(used, cap) {
  const limit = Number(cap) || 0
  if (limit <= 0) return 0
  const rounded = Math.round((Number(used) / limit) * 100)
  return Math.max(0, Math.min(100, rounded))
}

export function classifySpendPhase({ used = 0, cap = 0, warn = 0 } = {}) {
  const spent = Number(used) || 0
  const limit = Number(cap) || 0
  const warning = Number(warn) || 0
  const pct = spendPercent(spent, limit)
  if (spent >= limit) return SpendPhase.CAPPED
  if (pct >= 90) return SpendPhase.CRITICAL
  if (spent >= warning || pct >= 75) return SpendPhase.WARN
  return SpendPhase.OK
}

/** CSS suffix for the live meter. Capped and critical share the danger tone. */
export function spendMeterTone(phase) {
  if (phase === SpendPhase.CAPPED || phase === SpendPhase.CRITICAL) {
    return ' control-plane__meter--danger'
  }
  if (phase === SpendPhase.WARN) return ' control-plane__meter--warning'
  return ''
}

export function spendPhaseLabel(phase) {
  if (phase === SpendPhase.CAPPED) return 'Allowance used up'
  if (phase === SpendPhase.CRITICAL) return 'Allowance almost used up'
  if (phase === SpendPhase.WARN) return 'Allowance warning'
  return 'Allowance within limit'
}
