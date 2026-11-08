/**
 * Voice WebSocket + session readiness machine (parallel to VoicePhase).
 */

export const VoiceReady = Object.freeze({
  CLOSED: 'closed',
  OPENING: 'opening',
  SOCKET_OPEN: 'socket_open',
  READY: 'ready',
})

const TRANSITIONS = Object.freeze({
  [VoiceReady.CLOSED]: new Set([VoiceReady.OPENING]),
  [VoiceReady.OPENING]: new Set([VoiceReady.SOCKET_OPEN, VoiceReady.CLOSED]),
  [VoiceReady.SOCKET_OPEN]: new Set([VoiceReady.READY, VoiceReady.CLOSED]),
  [VoiceReady.READY]: new Set([VoiceReady.CLOSED]),
})

export function parseVoiceReady(raw) {
  const text = String(raw || '').trim().toLowerCase()
  return Object.values(VoiceReady).includes(text) ? text : VoiceReady.CLOSED
}

export function classifyVoiceReady({ closed, socketOpen, sessionReady }) {
  if (closed) return VoiceReady.CLOSED
  if (sessionReady && socketOpen) return VoiceReady.READY
  if (socketOpen) return VoiceReady.SOCKET_OPEN
  return VoiceReady.OPENING
}

export function canTransitionVoiceReady(current, next) {
  const cur = parseVoiceReady(current)
  const nxt = parseVoiceReady(next)
  if (cur === nxt) return true
  return TRANSITIONS[cur]?.has(nxt) === true
}

export function setVoiceReady(current, next, { strict = false } = {}) {
  const cur = parseVoiceReady(current)
  const nxt = parseVoiceReady(next)
  if (canTransitionVoiceReady(cur, nxt)) return nxt
  if (strict) throw new Error(`Illegal voice ready: ${cur} → ${nxt}`)
  return cur
}

export function voiceCanFlushAudio(ready) {
  return parseVoiceReady(ready) === VoiceReady.READY
}
