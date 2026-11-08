/**
 * Plugins page exclusive form surface (none | create | mcp).
 * Catalog surface filters (all/chatgpt/…) are property filters, not this machine.
 */

export const PluginFormMode = Object.freeze({
  NONE: '',
  CREATE: 'create',
  MCP: 'mcp',
})

const ALL = new Set(Object.values(PluginFormMode))

const TRANSITIONS = Object.freeze({
  [PluginFormMode.NONE]: new Set([PluginFormMode.CREATE, PluginFormMode.MCP]),
  [PluginFormMode.CREATE]: new Set([PluginFormMode.NONE, PluginFormMode.MCP]),
  [PluginFormMode.MCP]: new Set([PluginFormMode.NONE, PluginFormMode.CREATE]),
})

export function parsePluginFormMode(raw, fallback = PluginFormMode.NONE) {
  if (raw === '' || raw == null) return PluginFormMode.NONE
  const text = String(raw).trim().toLowerCase()
  return ALL.has(text) ? text : fallback
}

export function setPluginFormMode(current, next, { strict = false } = {}) {
  const cur = parsePluginFormMode(current)
  const nxt = parsePluginFormMode(next, cur)
  if (cur === nxt) return nxt
  if (TRANSITIONS[cur]?.has(nxt)) return nxt
  if (strict) throw new Error(`Illegal plugin form: ${cur || 'none'} → ${nxt || 'none'}`)
  return cur
}
