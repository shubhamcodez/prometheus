import { getWorkspaceStatus, linkWorkspace } from './api.js'
import { workspaceWriteErrorMessage } from './codingSaveKind.js'
import { pushWorkspaceEdit } from './workspaceUndoHistory.js'

export {
  isCodingDesktop,
  isDurableDiskSave,
  preferBackendWorkspaceWrite,
  saveResultKind,
  workspaceSaveKind,
  workspaceWriteErrorMessage,
} from './codingSaveKind.js'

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
