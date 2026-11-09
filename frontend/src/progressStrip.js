/** Quiet live progress: one calm line, tool dumps stay collapsed. */

import { latestTimelineMessage, timelineIsRich } from './timelineMemory.js'
import { planProgressLine } from './planProgress.js'

/** Prefer a short step label over a raw tool dump. */
export function stepStatusLabel(row) {
  if (!row || typeof row !== 'object') return ''
  const label = String(row.label || '').trim()
  if (label) return label
  const message = String(row.message || '').trim()
  if (message) return message
  return ''
}

/**
 * One-line status for the live strip.
 * Prefer plan progress, then the latest step label, then live_status.
 */
export function quietProgressLine({ timeline, plan, liveStatus } = {}) {
  const planLine = planProgressLine(plan)
  const latest = stepStatusLabel((timeline || []).slice(-1)[0]) || latestTimelineMessage(timeline)
  const live = String(liveStatus || '').trim()
  if (planLine && latest && !/step\s+\d+\/\d+/i.test(latest)) {
    return `${planLine} · ${latest}`.slice(0, 140)
  }
  if (latest) return latest.slice(0, 140)
  if (planLine) return planLine
  if (live) return live.slice(0, 140)
  return 'Working…'
}

/** When quiet mode is on, keep the full step trail behind a disclosure. */
export function preferCollapsedProcess(quietProgress, timeline, plan) {
  if (!quietProgress) return false
  const rich = timelineIsRich(timeline) || (Array.isArray(plan) && plan.length > 0)
  return rich || (timeline || []).length > 1
}

/**
 * Group consecutive standalone tool message indexes that were not folded into a reply.
 * Returns [{ start, end, indexes }] covering each run of tool rows.
 */
export function groupStandaloneToolIndexes(displayMessages, foldedSet) {
  const groups = []
  let current = null
  ;(displayMessages || []).forEach((msg, i) => {
    const folded = foldedSet && typeof foldedSet.has === 'function' ? foldedSet.has(i) : false
    if (msg?.role === 'tool' && !folded) {
      if (!current) current = { start: i, end: i, indexes: [i] }
      else {
        current.end = i
        current.indexes.push(i)
      }
      return
    }
    if (current) {
      groups.push(current)
      current = null
    }
  })
  if (current) groups.push(current)
  return groups
}

const UNVERIFIED_EDIT = new Set([
  'tests_failed',
  'no_suite_clean',
  'unverified_edit',
  'unverified_claim',
])

function objectFrom(value) {
  if (value && typeof value === 'object') return value
  if (typeof value !== 'string') return null
  const raw = value.trim()
  if (!raw.startsWith('{')) return null
  try {
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? parsed : null
  } catch {
    return null
  }
}

function verificationFields(obj) {
  if (!obj || (obj.verified === undefined && obj.verification === undefined)) return null
  return {
    verified: obj.verified === true,
    reason: String(obj.verification ?? '').trim().toLowerCase(),
  }
}

function toolIsPaused(outer, inner) {
  const reason = (obj) => String(obj?.verification ?? '').trim().toLowerCase()
  const phase = (obj) => String(obj?.phase ?? '').trim().toLowerCase()
  return Boolean(
    outer?.ask
    || outer?.pending_approval
    || inner?.ask
    || inner?.pending_approval
    || reason(outer) === 'paused'
    || reason(inner) === 'paused'
    || phase(outer) === 'paused'
    || phase(inner) === 'paused',
  )
}

/**
 * Status text for a chat tool card.
 * `ok: true` is not a verified edit. A pause stays unlabeled.
 */
export function toolMessageFailure(tool) {
  const outer = objectFrom(tool) || {}
  const inner = objectFrom(outer.result)
  if (toolIsPaused(outer, inner)) return { failed: false, status: '' }
  const fields = [verificationFields(inner), verificationFields(outer)].filter(Boolean)
  if (fields.some((item) => item.verified !== true && UNVERIFIED_EDIT.has(item.reason))) {
    return { failed: true, status: 'Not verified' }
  }
  if (inner && (inner.ok === false || !!inner.error)) return { failed: true, status: 'Failed' }
  return { failed: false, status: '' }
}

/** Clip a dump that should stay behind Details. */
export function clipProgressDetail(text, limit = 220) {
  const raw = String(text || '')
    .replace(/\s+/g, ' ')
    .trim()
  if (raw.length <= limit) return raw
  return `${raw.slice(0, Math.max(0, limit - 1)).trim()}…`
}
