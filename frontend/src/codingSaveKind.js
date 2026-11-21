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

/** durable_disk_write, browser_handle_write, preview_only, conflict, or failed. */
export function workspaceSaveKind(result) {
  const kind = String(result?.save_kind || '')
  if (
    kind === 'durable_disk_write' ||
    kind === 'browser_handle_write' ||
    kind === 'preview_only' ||
    kind === 'conflict' ||
    kind === 'failed'
  ) {
    return kind
  }
  if (result?.status === 'conflict') return 'conflict'
  if (result?.cacheOnly) return 'preview_only'
  if (result?.ok) return 'durable_disk_write'
  return 'failed'
}

/**
 * Kind for one save attempt.
 * backend: keep durable_disk_write from PUT /workspace/file.
 * handle: the File System Access write.
 * preview: IndexedDB only.
 * A thrown or rejected write is failed.
 */
export function saveResultKind(source, result) {
  const channel = String(source || '')
  if (channel === 'backend') {
    const kind = workspaceSaveKind(result)
    if (kind === 'durable_disk_write' || kind === 'conflict' || kind === 'preview_only' || kind === 'failed') {
      return kind
    }
    return 'failed'
  }
  if (channel === 'handle') return result?.ok ? 'browser_handle_write' : 'failed'
  if (channel === 'preview') return result?.ok ? 'preview_only' : 'failed'
  return 'failed'
}

export function isDurableDiskSave(result) {
  return workspaceSaveKind(result) === 'durable_disk_write'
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
