/**
 * Pure helpers for Coding-mode editor tabs. See CODING_EDITOR.md for the contract.
 * No React, no DOM: safe to run under `node --test`.
 */

import {
  CodingPreviewView,
  classifyCodingPreviewView,
  codingPreviewShowsEditor,
} from './codingPreviewLifecycle.js'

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
  if (!codingPreviewShowsEditor(classifyCodingPreviewView(tab))) return false
  return (tab.draft ?? '') !== (tab.body ?? '')
}

export { CodingPreviewView, classifyCodingPreviewView, codingPreviewShowsEditor }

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
    t.relPath === target ? { ...t, body, draft: body, dirty: false, conflict: false } : t,
  )
}

/** A conflict save is not a clean save. The draft stays, and the tab stays dirty. */
export function markConflict(tabs, path) {
  const target = normalizeRelPath(path)
  return (Array.isArray(tabs) ? tabs : []).map((t) =>
    t.relPath === target ? { ...t, conflict: true, dirty: true } : t,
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

function safeRel(p) {
  const rel = normalizeRelPath(p)
  if (!rel || rel.split('/').includes('..')) return ''
  return rel
}

/** Caret or highlighted span from the editor. A caret has empty text and a line. */
export function normalizeSelection(selection) {
  if (!selection) return null
  const start = Number(selection.startLine ?? selection.start_line)
  const end = Number(selection.endLine ?? selection.end_line)
  if (!Number.isInteger(start) || start < 1) return null
  const endLine = Number.isInteger(end) && end >= start ? end : start
  const text = String(selection.text || '').slice(0, 4000)
  return { start_line: start, end_line: endLine, text, empty: !text }
}

/** Other tabs in the workbench. Dirty text is included so the agent edits the buffer. */
export function openTabsPayload(tabs, activePath) {
  const active = safeRel(activePath)
  const list = Array.isArray(tabs) ? tabs : []
  const out = []
  for (const tab of list) {
    if (out.length >= 12) break
    const path = safeRel(tab?.relPath || tab?.path)
    if (!path || path === active) continue
    const kind = tab?.kind === 'image' ? 'image' : 'text'
    const item = { path, kind, dirty: !!tab?.dirty }
    if (item.dirty && kind === 'text') {
      item.text = String(tab.draft ?? tab.body ?? tab.text ?? '').slice(0, 4000)
    }
    out.push(item)
  }
  return out
}

/** Payload for a coding turn: the file open in the middle window, text capped. */
export function activeFilePayload(preview, extra) {
  const relPath = safeRel(preview?.relPath)
  if (!relPath) return null
  const kind = preview.kind === 'image' ? 'image' : 'text'
  const text =
    kind === 'image'
      ? String(preview.body ?? '').slice(0, 2000)
      : String(preview.draft ?? preview.body ?? '').slice(0, 12000)
  const payload = {
    path: relPath,
    kind,
    dirty: !!preview.dirty,
    text,
  }
  const selection = normalizeSelection(extra?.selection)
  if (selection) payload.selection = selection
  const tabs = openTabsPayload(extra?.openTabs, relPath)
  if (tabs.length) payload.open_tabs = tabs
  return payload
}

const RICH_FILE = /\.(pdf|docx|pptx|xlsx)$/i
const IMAGE_FILE = /\.(png|jpe?g|gif|webp|bmp)$/i

/** pdf, office, and image files are opened from the workspace read, not as raw bytes. */
export function workspaceFileKind(relPath) {
  const base = String(relPath || '').split(/[/\\]/).pop() || ''
  if (IMAGE_FILE.test(base)) return 'image'
  if (RICH_FILE.test(base)) return 'rich'
  return 'text'
}

/**
 * Map `GET /workspace/file` onto a tab partial.
 * Images carry a data URL. PDF and Office files carry their extracted text.
 * Returns null when the response has nothing the editor can show.
 */
export function tabPartialFromWorkspaceRead(relPath, remote) {
  const path = normalizeRelPath(relPath)
  if (!path || !remote?.ok) return null
  if (remote.kind === 'image' && typeof remote.image === 'string' && remote.image) {
    return {
      relPath: path,
      kind: 'image',
      body: typeof remote.content === 'string' ? remote.content : '',
      imageUrl: remote.image,
      source: 'workspace',
      loading: false,
      error: null,
    }
  }
  if (typeof remote.content !== 'string') return null
  return {
    relPath: path,
    kind: 'text',
    body: remote.content,
    imageUrl: null,
    source: 'workspace',
    loading: false,
    error: null,
  }
}

/**
 * Reload a clean tab from a workspace read. Dirty buffers stay as the user left them.
 * Returns the next tab list, or the same list when nothing changed.
 */
export function refreshTabFromWorkspaceRead(tabs, relPath, remote) {
  const list = Array.isArray(tabs) ? tabs : []
  const path = normalizeRelPath(relPath)
  const current = list.find((tab) => tab.relPath === path)
  if (!current || current.dirty || current.loading) return list
  const partial = tabPartialFromWorkspaceRead(path, remote)
  if (!partial) return list
  if (partial.kind === 'image') {
    if (current.imageUrl === partial.imageUrl && current.body === partial.body) return list
  } else if (current.body === partial.body) {
    return list
  }
  return upsertTab(list, partial)
}

/**
 * Choose tab text when a disk read and a cached preview may both exist.
 * Disk-only stays a normal workspace tab. A differing cache stays the draft.
 */
export function tabFromDiskAndCache(relPath, diskText, cacheText) {
  const path = normalizeRelPath(relPath)
  if (!path) return null
  const hasDisk = diskText != null
  const hasCache = cacheText != null
  if (!hasDisk && !hasCache) return null
  if (hasDisk && hasCache) {
    const disk = String(diskText)
    const cache = String(cacheText)
    if (disk !== cache) {
      return {
        relPath: path,
        kind: 'text',
        body: disk,
        draft: cache,
        dirty: true,
        conflict: true,
        source: 'cache',
        save_kind: 'preview_only',
        imageUrl: null,
        loading: false,
        error: null,
      }
    }
    return {
      relPath: path,
      kind: 'text',
      body: disk,
      draft: disk,
      dirty: false,
      conflict: false,
      source: 'workspace',
      imageUrl: null,
      loading: false,
      error: null,
    }
  }
  if (hasDisk) return tabPartialFromWorkspaceRead(path, { ok: true, content: String(diskText) })
  return {
    relPath: path,
    kind: 'text',
    body: String(cacheText),
    source: 'cache',
    save_kind: 'preview_only',
    imageUrl: null,
    loading: false,
    error: null,
  }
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
  if (preview.conflict != null) partial.conflict = !!preview.conflict
  if (preview.save_kind) partial.save_kind = preview.save_kind
  return partial
}
