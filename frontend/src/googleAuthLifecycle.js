/**
 * Google account row. Prefer the server `status` from
 * agents.lifecycles.google_auth. Fall back to the same priority when an
 * older payload has only booleans: error, connected, pending, not configured.
 */

export const GoogleAuthStatus = Object.freeze({
  NOT_CONFIGURED: 'not_configured',
  DISCONNECTED: 'disconnected',
  PENDING: 'pending',
  CONNECTED: 'connected',
  ERROR: 'error',
})

export const GmailProbe = Object.freeze({
  HIDDEN: 'hidden',
  OK: 'ok',
  UNAVAILABLE: 'unavailable',
})

const KNOWN = new Set(Object.values(GoogleAuthStatus))

export function parseGoogleAuthStatus(raw) {
  const text = String(raw || '').trim().toLowerCase()
  return KNOWN.has(text) ? text : ''
}

export function classifyGoogleAuth(row) {
  const known = parseGoogleAuthStatus(row?.status)
  if (known) return known
  if (row?.error) return GoogleAuthStatus.ERROR
  if (row?.connected) return GoogleAuthStatus.CONNECTED
  if (row?.pending) return GoogleAuthStatus.PENDING
  if (row?.configured === false) return GoogleAuthStatus.NOT_CONFIGURED
  return GoogleAuthStatus.DISCONNECTED
}

export function googleAuthChip(status) {
  switch (status) {
    case GoogleAuthStatus.CONNECTED:
      return { label: 'Connected', tone: 'success' }
    case GoogleAuthStatus.PENDING:
      return { label: 'Signing in', tone: 'warning' }
    case GoogleAuthStatus.ERROR:
      return { label: 'Could not connect', tone: 'danger' }
    case GoogleAuthStatus.NOT_CONFIGURED:
      return { label: 'Unavailable', tone: 'idle' }
    default:
      return { label: 'Not connected', tone: 'idle' }
  }
}

export function googleAuthChipClass(status) {
  const tone = googleAuthChip(status).tone
  if (tone === 'success') return 'ui-chip ui-chip--success settings-auth-pill'
  if (tone === 'warning') return 'ui-chip ui-chip--warning settings-auth-pill'
  if (tone === 'danger') return 'ui-chip ui-chip--danger settings-auth-pill'
  return 'ui-chip settings-auth-pill settings-auth-pill--idle'
}

export function googleAuthDescription(status, error) {
  switch (status) {
    case GoogleAuthStatus.CONNECTED:
      return 'Signed in. Sending and deleting still ask you first.'
    case GoogleAuthStatus.PENDING:
      return 'Sign-in is open in the browser. Finish it there, then come back.'
    case GoogleAuthStatus.ERROR:
      return error || 'Google sign-in did not finish. Try again.'
    case GoogleAuthStatus.NOT_CONFIGURED:
      return 'Calendar and Gmail are not connected on this computer yet.'
    default:
      return 'Connect an account to look at your calendar and mail. Sending and deleting still ask you first.'
  }
}

export function googleAuthCanSignIn(status) {
  return status !== GoogleAuthStatus.CONNECTED && status !== GoogleAuthStatus.NOT_CONFIGURED
}

export function classifyGmailProbe(row) {
  if (!row) return GmailProbe.HIDDEN
  if (row.ok) return GmailProbe.OK
  return GmailProbe.UNAVAILABLE
}
