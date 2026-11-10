/**
 * Custom-agent editor drawer tab (one surface at a time) and
 * exclusive load view (loading | error | ready).
 */

export const CustomAgentEditorTab = Object.freeze({
  PROFILE: 'profile',
  MEMORY: 'memory',
  SKILLS: 'skills',
  TOOLS: 'tools',
  KNOWLEDGE: 'knowledge',
  SCHEDULE: 'schedule',
})

export const CustomAgentLoadView = Object.freeze({
  LOADING: 'loading',
  ERROR: 'error',
  READY: 'ready',
})

export function classifyCustomAgentLoadView({ agent, error }) {
  if (agent) return CustomAgentLoadView.READY
  if (error) return CustomAgentLoadView.ERROR
  return CustomAgentLoadView.LOADING
}

export const CUSTOM_AGENT_EDITOR_TABS = Object.freeze([
  { id: CustomAgentEditorTab.PROFILE, label: 'Profile' },
  { id: CustomAgentEditorTab.MEMORY, label: 'Memory' },
  { id: CustomAgentEditorTab.SKILLS, label: 'Skills' },
  { id: CustomAgentEditorTab.TOOLS, label: 'Tools' },
  { id: CustomAgentEditorTab.KNOWLEDGE, label: 'Knowledge' },
  { id: CustomAgentEditorTab.SCHEDULE, label: 'Routines' },
])

const ALL = new Set(Object.values(CustomAgentEditorTab))

const TRANSITIONS = Object.freeze(
  Object.fromEntries([...ALL].map((tab) => [tab, new Set([...ALL].filter((x) => x !== tab))])),
)

/** Labels for routine last_status (mirrors ScheduleFireStatus). */
export const ScheduleFireStatus = Object.freeze({
  OK: 'ok',
  ERROR: 'error',
  QUIET_HOURS: 'quiet_hours',
  SKIPPED: 'skipped',
  CANCELLED: 'cancelled',
})

const FIRE_LABELS = Object.freeze({
  [ScheduleFireStatus.OK]: { label: 'Succeeded', tone: 'success' },
  [ScheduleFireStatus.ERROR]: { label: 'Failed', tone: 'danger' },
  [ScheduleFireStatus.QUIET_HOURS]: { label: 'Held for quiet hours', tone: 'warning' },
  [ScheduleFireStatus.SKIPPED]: { label: 'Skipped', tone: 'neutral' },
  [ScheduleFireStatus.CANCELLED]: { label: 'Cancelled', tone: 'neutral' },
})

export function parseCustomAgentEditorTab(raw, fallback = CustomAgentEditorTab.PROFILE) {
  const text = String(raw || '').trim().toLowerCase()
  return ALL.has(text) ? text : fallback
}

export function setCustomAgentEditorTab(current, next, { strict = false } = {}) {
  const cur = parseCustomAgentEditorTab(current)
  const nxt = parseCustomAgentEditorTab(next, cur)
  if (cur === nxt) return nxt
  if (TRANSITIONS[cur]?.has(nxt)) return nxt
  if (strict) throw new Error(`Illegal editor tab: ${cur} → ${nxt}`)
  return cur
}

export function parseScheduleFireStatus(raw) {
  const text = String(raw || '').trim().toLowerCase()
  return Object.values(ScheduleFireStatus).includes(text) ? text : ''
}

export function scheduleFireLabel(raw) {
  const status = parseScheduleFireStatus(raw)
  if (status && FIRE_LABELS[status]) return FIRE_LABELS[status]
  return {
    label: status ? String(status).replace(/_/g, ' ') : 'Not run yet',
    tone: 'neutral',
  }
}

/**
 * HTTP 200 knowledge-upload body → toast, alert, and the list to show.
 * `selectedCount` is how many files the picker returned. The old ping was
 * `addedLength || selectedCount`. Added length 0 is a refusal, and that
 * expression became the selection count. This function does not read
 * `selectedCount`. A missing or empty `files` array does not replace `currentFiles`.
 * An `added` entry whose `name` is not already in that list is appended.
 * A non-empty `files` array is the list to show.
 */
export function knowledgeUploadOutcome(response, selectedCount, currentFiles) {
  const body = response && typeof response === 'object' ? response : {}
  const added = Array.isArray(body.added) ? body.added : []
  const addedLength = Array.isArray(body.added) && Number.isFinite(body.added.length) ? body.added.length : 0
  const ping = addedLength > 0 ? `Uploaded ${addedLength} file(s)` : ''
  const error = typeof body.error === 'string' && body.error.length > 0 ? body.error : ''
  const files = body.files
  let knowledge = currentFiles
  if (Array.isArray(files) && files.length > 0) {
    knowledge = files
  } else {
    const base = Array.isArray(currentFiles) ? currentFiles : []
    const names = new Set()
    for (const entry of base) {
      const name = entry && typeof entry.name === 'string' ? entry.name : ''
      if (name) names.add(name)
    }
    const extra = []
    for (const entry of added) {
      const name = entry && typeof entry.name === 'string' ? entry.name : ''
      if (!name || names.has(name)) continue
      names.add(name)
      extra.push(entry)
    }
    if (extra.length > 0) knowledge = base.concat(extra)
  }
  return { ping, error, knowledge }
}
