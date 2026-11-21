import assert from 'node:assert/strict'
import test from 'node:test'
import {
  VoicePhase,
  canTransitionVoice,
  setVoicePhase,
  voiceSocketMayAttach,
} from './voiceLifecycle.js'

test('a voice connect does not attach after hangup or a chat switch', () => {
  assert.equal(voiceSocketMayAttach('chat-a', 'chat-a', false), true)
  assert.equal(voiceSocketMayAttach('chat-a', 'chat-a', true), false)
  assert.equal(voiceSocketMayAttach('chat-a', 'chat-b', false), false)
  assert.equal(voiceSocketMayAttach('', 'chat-b', false), false)
  assert.equal(voiceSocketMayAttach('', '', false), true)
})

test('F29 barge-in moves speaking → interrupted', () => {
  assert.equal(canTransitionVoice(VoicePhase.SPEAKING, VoicePhase.INTERRUPTED), true)
  assert.equal(setVoicePhase(VoicePhase.SPEAKING, VoicePhase.INTERRUPTED), VoicePhase.INTERRUPTED)
  assert.equal(setVoicePhase(VoicePhase.INTERRUPTED, VoicePhase.LISTENING), VoicePhase.LISTENING)
})

test('F29 reconnect path is restart-safe', () => {
  assert.equal(canTransitionVoice(VoicePhase.LISTENING, VoicePhase.RECONNECTING), true)
  assert.equal(setVoicePhase(VoicePhase.RECONNECTING, VoicePhase.LISTENING), VoicePhase.LISTENING)
  assert.equal(setVoicePhase(VoicePhase.CONNECTING, VoicePhase.FAILED), VoicePhase.FAILED)
})
