/**
 * Hold-to-dictate on the composer mic. Exclusive with a live voice session:
 * voice owns the microphone, so dictation cannot enter listening over it.
 */

export const DictationPhase = Object.freeze({
  IDLE: 'idle',
  LISTENING: 'listening',
})

export function parseDictationPhase(raw) {
  return raw === DictationPhase.LISTENING ? DictationPhase.LISTENING : DictationPhase.IDLE
}

export function setDictationPhase(current, next, { voiceLive = false } = {}) {
  if (voiceLive) return DictationPhase.IDLE
  return parseDictationPhase(next)
}

export function dictationIsListening(phase) {
  return parseDictationPhase(phase) === DictationPhase.LISTENING
}
