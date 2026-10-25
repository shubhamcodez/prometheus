/**
 * Pure helpers for Coding-mode editor tabs. See CODING_EDITOR.md for the contract.
 * No React, no DOM: safe to run under `node --test`.
 */

/** Workspace-relative path with `/` separators, no leading `./` or `/`, no empty segments. */
export function normalizeRelPath(p) {
  const raw = String(p ?? '').trim().replace(/\\/g, '/')
  const parts = []
  for (const seg of raw.split('/')) {
    if (!seg || seg === '.') continue
    parts.push(seg)
  }
  return parts.join('/')
}

function baseName(relPath) {
  return relPath.split('/').pop() || relPath
}

function computeDirty(tab) {
  if (tab.kind === 'image' || tab.loading || tab.error) return false
  return (tab.draft ?? '') !== (tab.body ?? '')
}

/**
 * Open a tab or merge `partial` into the existing tab with the same relPath.
 * An unchanged-body reload never clobbers a dirty buffer: `draft` is only replaced when
 * `partial.draft` is given or the tab was clean.
 */
export function upsertTab(tabs, partial) {
  const list = Array.isArray(tabs) ? tabs : []
  const relPath = normalizeRelPath(partial?.relPath)
  if (!relPath) return list
  const idx = list.findIndex((t) => t.relPath === relPath)
  const prev = idx >= 0 ? list[idx] : null
  const next = {
    kind: 'text',
    body: '',
    loading: false,
    error: null,
    source: null,
    imageUrl: null,
    ...(prev || {}),
    ...partial,
    relPath,
  }
  if (!next.title) next.title = baseName(relPath)
  if (partial.draft !== undefined) {
    next.draft = partial.draft ?? ''
  } else if (prev && prev.dirty) {
    next.draft = prev.draft ?? ''
  } else {
    next.draft = next.body ?? ''
  }
  next.dirty = computeDirty(next)
  if (idx < 0) return [...list, next]
  const out = list.slice()
  out[idx] = next
  return out
}

/**
 * Close one tab. If it was active, focus the right neighbour, else the left, else null.
 * Closing a non-active (or unknown) path keeps `activePath`.
 */
export function closeTab(tabs, activePath, pathToClose) {
  const list = Array.isArray(tabs) ? tabs : []
  const target = normalizeRelPath(pathToClose)
  const active = activePath == null ? null : normalizeRelPath(activePath) || null
  const idx = list.findIndex((t) => t.relPath === target)
  if (idx < 0) return { tabs: list, activePath: active }
  const remaining = list.filter((_, i) => i !== idx)
  if (active !== target) return { tabs: remaining, activePath: active }
  const neighbour = remaining[idx] || remaining[idx - 1] || null
  return { tabs: remaining, activePath: neighbour ? neighbour.relPath : null }
}

/** After a successful save: body = draft = `body`, not dirty. */
export function markSaved(tabs, path, body) {
  const target = normalizeRelPath(path)
  return (Array.isArray(tabs) ? tabs : []).map((t) =>
    t.relPath === target ? { ...t, body, draft: body, dirty: false } : t,
  )
}

/** Update the editor buffer for a tab and recompute dirty. */
export function upsertTabContent(tabs, path, draft) {
  const target = normalizeRelPath(path)
  return (Array.isArray(tabs) ? tabs : []).map((t) => {
    if (t.relPath !== target) return t
    const next = { ...t, draft }
    next.dirty = computeDirty(next)
    return next
  })
}

/**
 * Derive `{ [relPath]: { path, content } }` from a pending session
 * (`{ id, files: [{ path, content }] }`), skipping paths in `hiddenPathsSet`.
 * Later entries for the same path win.
 */
export function pendingEditsByPathFromSession(session, hiddenPathsSet) {
  const out = {}
  const files = Array.isArray(session?.files) ? session.files : []
  const hidden = hiddenPathsSet instanceof Set ? hiddenPathsSet : new Set(hiddenPathsSet || [])
  const hiddenNorm = new Set(Array.from(hidden, (p) => normalizeRelPath(p)))
  for (const f of files) {
    const path = normalizeRelPath(f?.path)
    if (!path || hiddenNorm.has(path)) continue
    out[path] = { path, content: String(f?.content ?? '') }
  }
  return out
}

/** Turn an App `ChatFilePreview`-shaped object into a tab partial for `upsertTab`. */
export function tabFromPreview(preview) {
  if (!preview) return null
  const relPath = normalizeRelPath(preview.relPath)
  if (!relPath) return null
  const partial = {
    relPath,
    title: preview.title || baseName(relPath),
    body: preview.body ?? '',
    kind: preview.kind === 'image' ? 'image' : 'text',
    loading: !!preview.loading,
    error: preview.error ?? null,
    source: preview.source ?? null,
    imageUrl: preview.imageUrl ?? null,
  }
  if (preview.draft !== undefined) partial.draft = preview.draft
  return partial
}
