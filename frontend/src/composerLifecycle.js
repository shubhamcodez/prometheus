/**
 * Composer primary-button + chat send pipeline machines.
 */

export const ComposerPrimary = Object.freeze({
  IDLE_WAVEFORM: 'idle_waveform',
  SEND_TEXT: 'send_text',
  VOICE_HANGUP: 'voice_hangup',
  STREAM_STOP: 'stream_stop',
})

/**
 * UI projection only — not an exclusive stored FSM.
 * `sending`, live-reply tokens, and queue length can coexist; this collapses
 * them for attributes/labels. App keeps boolean `sending` as the control plane.
 */
export const SendPipeline = Object.freeze({
  IDLE: 'idle',
  SENDING: 'sending',
  STREAMING: 'streaming',
  QUEUED: 'queued',
})

export function classifyComposerPrimary({ streamActive, inputText, voiceLive }) {
  if (streamActive) return ComposerPrimary.STREAM_STOP
  if (String(inputText || '').trim()) return ComposerPrimary.SEND_TEXT
  if (voiceLive) return ComposerPrimary.VOICE_HANGUP
  return ComposerPrimary.IDLE_WAVEFORM
}

/** Non-exclusive projection from independent send/reply/queue flags. */
export function classifySendPipeline({ sending, hasLiveReply, queued }) {
  if (queued) return SendPipeline.QUEUED
  if (sending && hasLiveReply) return SendPipeline.STREAMING
  if (sending) return SendPipeline.SENDING
  return SendPipeline.IDLE
}

export function composerPrimaryClass(mode) {
  switch (mode) {
    case ComposerPrimary.STREAM_STOP:
      return 'chat-primary-btn--stop'
    case ComposerPrimary.VOICE_HANGUP:
      return 'chat-primary-btn--live'
    case ComposerPrimary.IDLE_WAVEFORM:
      return 'chat-primary-btn--idle'
    default:
      return ''
  }
}
