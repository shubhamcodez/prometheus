import assert from 'node:assert/strict'
import test from 'node:test'
import { voiceSocketMayAttach } from './voiceLifecycle.js'

test('a voice connect does not attach after hangup or a chat switch', () => {
  assert.equal(voiceSocketMayAttach('chat-a', 'chat-a', false), true)
  assert.equal(voiceSocketMayAttach('chat-a', 'chat-a', true), false)
  assert.equal(voiceSocketMayAttach('chat-a', 'chat-b', false), false)
  assert.equal(voiceSocketMayAttach('', 'chat-b', false), false)
  assert.equal(voiceSocketMayAttach('', '', false), true)
})
