/**
 * Host shell strip. `busy` is the in-flight command latch and wins over an
 * open session id. The server reports open | closed | missing on the session
 * itself (agents.lifecycles.shell_session); this view adds the busy latch.
 */

export const ShellSessionPhase = Object.freeze({
  CLOSED: 'closed',
  OPEN: 'open',
  BUSY: 'busy',
})

export function classifyShellSession({ id = '', busy = false } = {}) {
  if (busy) return ShellSessionPhase.BUSY
  if (id) return ShellSessionPhase.OPEN
  return ShellSessionPhase.CLOSED
}

export function shellSessionAcceptsInput(phase) {
  return phase !== ShellSessionPhase.BUSY
}

export function shellSessionBusyLabel(phase, idleLabel) {
  if (phase === ShellSessionPhase.BUSY) return 'Running…'
  return idleLabel
}
