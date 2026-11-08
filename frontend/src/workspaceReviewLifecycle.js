/**
 * Workspace edit review queue machine.
 */

export const WorkspaceReviewPhase = Object.freeze({
  NONE: 'none',
  PENDING: 'pending',
  PARTIAL: 'partial',
  CLEARED: 'cleared',
})

/** A mode gate from the API must not fall through to a local folder write. */
export function localFallbackAllowed(serverResult) {
  if (!serverResult || serverResult.ok) return false
  return serverResult.blocked !== true
}

export function classifyWorkspaceReview({ pending, hiddenPaths }) {
  const files = pending?.files || []
  if (!files.length) return WorkspaceReviewPhase.NONE
  const hidden = hiddenPaths instanceof Set ? hiddenPaths : new Set(hiddenPaths || [])
  const visible = files.filter((f) => !hidden.has(f.path))
  if (!visible.length) return WorkspaceReviewPhase.CLEARED
  if (visible.length < files.length) return WorkspaceReviewPhase.PARTIAL
  return WorkspaceReviewPhase.PENDING
}
