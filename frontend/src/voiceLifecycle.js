/**
 * Voice session phase machine. Keep labels in sync with backend
 * agents.lifecycles.voice.VoicePhase (F29: barge-in / reconnect).
 */

export const VoicePhase = Object.freeze({
  IDLE: '',
  CONNECTING: 'connecting',
  LISTENING: 'listening',
  THINKING: 'thinking',
  SPEAKING: 'speaking',
  INTERRUPTED: 'interrupted',
  RECONNECTING: 'reconnecting',
  FAILED: 'failed',
})

const TRANSITIONS = Object.freeze({
  [VoicePhase.IDLE]: new Set([VoicePhase.CONNECTING]),
  [VoicePhase.CONNECTING]: new Set([
    VoicePhase.LISTENING,
    VoicePhase.THINKING,
    VoicePhase.RECONNECTING,
    VoicePhase.FAILED,
    VoicePhase.IDLE,
  ]),
  [VoicePhase.LISTENING]: new Set([
    VoicePhase.THINKING,
    VoicePhase.SPEAKING,
    VoicePhase.RECONNECTING,
    VoicePhase.INTERRUPTED,
    VoicePhase.IDLE,
  ]),
  [VoicePhase.THINKING]: new Set([
    VoicePhase.SPEAKING,
    VoicePhase.LISTENING,
    VoicePhase.RECONNECTING,
    VoicePhase.INTERRUPTED,
    VoicePhase.IDLE,
  ]),
  [VoicePhase.SPEAKING]: new Set([
    VoicePhase.LISTENING,
    VoicePhase.THINKING,
    VoicePhase.INTERRUPTED,
    VoicePhase.RECONNECTING,
    VoicePhase.IDLE,
  ]),
  [VoicePhase.INTERRUPTED]: new Set([
    VoicePhase.LISTENING,
    VoicePhase.THINKING,
    VoicePhase.RECONNECTING,
    VoicePhase.IDLE,
  ]),
  [VoicePhase.RECONNECTING]: new Set([
    VoicePhase.LISTENING,
    VoicePhase.THINKING,
    VoicePhase.CONNECTING,
    VoicePhase.FAILED,
    VoicePhase.IDLE,
  ]),
  [VoicePhase.FAILED]: new Set([VoicePhase.IDLE, VoicePhase.CONNECTING]),
})

export const VOICE_PHASE_LABEL = Object.freeze({
  [VoicePhase.CONNECTING]: 'Connecting…',
  [VoicePhase.LISTENING]: 'Listening…',
  [VoicePhase.THINKING]: 'Thinking…',
  [VoicePhase.SPEAKING]: 'Speaking…',
  [VoicePhase.INTERRUPTED]: 'Interrupted…',
  [VoicePhase.RECONNECTING]: 'Reconnecting…',
  [VoicePhase.FAILED]: 'Voice failed',
})

export function parseVoicePhase(raw) {
  const text = String(raw || '').trim().toLowerCase()
  if (!text) return VoicePhase.IDLE
  const values = Object.values(VoicePhase)
  return values.includes(text) ? text : VoicePhase.IDLE
}

export function canTransitionVoice(current, next) {
  const cur = parseVoicePhase(current)
  const nxt = parseVoicePhase(next)
  if (cur === nxt) return true
  return TRANSITIONS[cur]?.has(nxt) === true
}

export function setVoicePhase(current, next, { strict = false } = {}) {
  const cur = parseVoicePhase(current)
  const nxt = parseVoicePhase(next)
  if (canTransitionVoice(cur, nxt)) return nxt
  if (strict) throw new Error(`Illegal voice phase: ${cur} → ${nxt}`)
  return cur
}

export function voiceIsLive(phase) {
  const cur = parseVoicePhase(phase)
  return (
    cur === VoicePhase.CONNECTING ||
    cur === VoicePhase.LISTENING ||
    cur === VoicePhase.THINKING ||
    cur === VoicePhase.SPEAKING ||
    cur === VoicePhase.INTERRUPTED ||
    cur === VoicePhase.RECONNECTING
  )
}

/** A connect may open its socket only for the chat it started on. */
export function voiceSocketMayAttach(ownedChatId, currentChatId, closed) {
  if (closed) return false
  return String(currentChatId || '') === String(ownedChatId || '')
}
