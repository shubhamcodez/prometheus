import { pushWorkspaceEdit } from './workspaceUndoHistory.js'

function browserWindow() {
  return typeof window === 'undefined' ? null : window
}

/**
 * Coding saves should prefer the backend in Tauri because it writes directly to
 * the linked project directory. Keep this check aligned with api.js.
 */
export function isCodingDesktop(windowLike = browserWindow()) {
  return Boolean(windowLike?.__TAURI_INTERNALS__ || windowLike?.__TAURI__)
}

/**
 * A desktop session or a known disk-backed project should use /workspace/file
 * before browser handles or the IndexedDB preview cache.
 */
export function preferBackendWorkspaceWrite(diskPath = '', windowLike = browserWindow()) {
  return isCodingDesktop(windowLike) || Boolean(String(diskPath || '').trim())
}

function normalizedDiskPath(path) {
  const raw = String(path || '')
    .trim()
    .replace(/[\\/]+$/, '')
    .replace(/\\/g, '/')
  return /^[a-z]:\//i.test(raw) || raw.startsWith('//') ? raw.toLowerCase() : raw
}

/**
 * Ensure /workspace/file targets the disk project shown by the coding UI.
 * App.saveProjectFile already calls writeWorkspaceFile first; call this before
 * that write when preferBackendWorkspaceWrite(workspaceDiskPath) is true.
 */
export async function ensureWorkspaceLinked(diskPath) {
  const path = String(diskPath || '').trim()
  if (!path) {
    return {
      ok: false,
      error: 'No disk project path is available. Reopen the project folder and try saving again.',
    }
  }

  try {
    const { getWorkspaceStatus, linkWorkspace } = await import('./api.js')
    const status = await getWorkspaceStatus()
    if (
      status?.linked &&
      normalizedDiskPath(status.path) === normalizedDiskPath(path)
    ) {
      return { ...status, ok: true, alreadyLinked: true }
    }

    const linked = await linkWorkspace(path)
    if (linked?.ok) return linked
    return {
      ok: false,
      error: workspaceWriteErrorMessage(linked, path),
    }
  } catch (error) {
    return {
      ok: false,
      error: workspaceWriteErrorMessage(error, path),
    }
  }
}

/** Turn a backend write/link failure into an actionable coding-IDE message. */
export function workspaceWriteErrorMessage(errorOrResult, diskPath = '') {
  const raw = String(
    errorOrResult?.error || errorOrResult?.message || errorOrResult || '',
  ).trim()
  const path = String(diskPath || '').trim()
  if (/no workspace folder is linked|workspace.+not linked/i.test(raw)) {
    return path
      ? `Prometheus is no longer linked to ${path}. Reopen the project folder and try saving again.`
      : 'No project folder is linked. Open the project folder and try saving again.'
  }
  if (raw) {
    return path ? `Could not save to ${path}: ${raw}` : `Could not save the project file: ${raw}`
  }
  return path
    ? `Could not save to ${path}. Reopen the project folder and try again.`
    : 'Could not save the project file. Open the project folder and try again.'
}

/** Record one undo entry only when a persisted file actually changed. */
export async function recordWorkspaceUndoIfChanged(label, relPath, before, after) {
  const root = String(label || '').trim()
  const path = String(relPath || '').trim()
  const previous = before == null ? '' : String(before)
  const next = after == null ? '' : String(after)
  if (!root || !path || previous === next) return false
  await pushWorkspaceEdit(root, path, previous, next)
  return true
}
