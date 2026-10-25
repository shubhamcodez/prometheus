import assert from 'node:assert/strict'
import test from 'node:test'
import { resumeChatId, shouldAbortComposer } from './runTarget.js'

test('stopping another run leaves the open composer alone', () => {
  assert.equal(shouldAbortComposer('run-other', 'run-composer'), false)
  assert.equal(shouldAbortComposer('run-composer', 'run-composer'), true)
  assert.equal(shouldAbortComposer('run-other', ''), false)
})

test('resume uses the task chat', () => {
  assert.equal(resumeChatId({ chat_id: 'chat-task' }, 'chat-open'), 'chat-task')
  assert.equal(resumeChatId({ chat_id: '' }, 'chat-open'), 'chat-open')
})
