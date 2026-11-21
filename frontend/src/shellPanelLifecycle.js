/**
 * Primary shell navigation panel machine.
 */

export const ShellPanel = Object.freeze({
  CHATS: 'chats',
  ACTIVITY: 'activity',
  USAGE: 'usage',
  PLUGINS: 'plugins',
  PERSONAL: 'personal',
  SETTINGS: 'settings',
})

const ALL = new Set(Object.values(ShellPanel))

const TRANSITIONS = Object.freeze(
  Object.fromEntries([...ALL].map((panel) => [panel, new Set(ALL)])),
)

export function parseShellPanel(raw, fallback = ShellPanel.CHATS) {
  const text = String(raw || '').trim().toLowerCase()
  return ALL.has(text) ? text : fallback
}

export function canTransitionShellPanel(current, next) {
  const cur = parseShellPanel(current)
  const nxt = parseShellPanel(next)
  if (cur === nxt) return true
  return TRANSITIONS[cur]?.has(nxt) === true
}

export function setShellPanel(current, next, { strict = false } = {}) {
  const cur = parseShellPanel(current)
  const nxt = parseShellPanel(next, cur)
  if (canTransitionShellPanel(cur, nxt)) return nxt
  if (strict) throw new Error(`Illegal shell panel: ${cur} → ${nxt}`)
  return cur
}

export function shellPanelPath(panel) {
  const cur = parseShellPanel(panel)
  return cur === ShellPanel.CHATS ? '/' : `/${cur}`
}
