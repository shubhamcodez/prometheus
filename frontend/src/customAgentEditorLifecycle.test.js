import test from 'node:test'
import assert from 'node:assert/strict'
import { knowledgeUploadOutcome } from './customAgentEditorLifecycle.js'

const REFUSAL = 'That file has another name outside this check.'

test('refused knowledge upload: addedLength || selectedCount is 1 and ping is not Uploaded 1 file(s)', () => {
  const currentFiles = [{ name: 'notes.md', size: 24, indexed: true }]
  const response = {
    added: [],
    files: [],
    error: REFUSAL,
  }
  const selectedCount = 1
  const addedLength = response.added.length
  const oldCount = addedLength || selectedCount
  const oldPing = `Uploaded ${oldCount} file(s)`
  assert.equal(addedLength, 0)
  assert.equal(selectedCount, 1)
  assert.equal(oldCount, 1)
  assert.equal(oldPing, 'Uploaded 1 file(s)')

  const outcome = knowledgeUploadOutcome(response, selectedCount, currentFiles)
  assert.equal(outcome.ping, '')
  assert.notEqual(outcome.ping, oldPing)
  assert.equal(outcome.error, REFUSAL)
  assert.equal(outcome.knowledge, currentFiles)
  assert.notDeepEqual(outcome.knowledge, [])
})

test('mixed knowledge upload pings the added file and keeps the refusal', () => {
  const currentFiles = [{ name: 'notes.md', size: 24, indexed: true }]
  const inside = { name: 'inside.txt', size: 9, indexed: true }
  const response = {
    added: [inside],
    files: [inside],
    error: REFUSAL,
  }
  const outcome = knowledgeUploadOutcome(response, 2, currentFiles)
  assert.equal(outcome.ping, 'Uploaded 1 file(s)')
  assert.equal(outcome.error, REFUSAL)
  assert.equal(outcome.knowledge, response.files)
  assert.notEqual(outcome.knowledge, currentFiles)
})

test('successful knowledge upload pings the added file', () => {
  const currentFiles = [{ name: 'notes.md', size: 24, indexed: true }]
  const note = { name: 'readme.txt', size: 11, indexed: true }
  const response = {
    added: [note],
    files: [note],
  }
  const outcome = knowledgeUploadOutcome(response, 1, currentFiles)
  assert.equal(outcome.ping, 'Uploaded 1 file(s)')
  assert.equal(outcome.error, '')
  assert.equal(outcome.knowledge, response.files)
})

test('empty files with a non-empty added list keeps the current file and the file that was added', () => {
  const currentFiles = [{ name: 'notes.txt' }]
  const inside = { name: 'inside.txt' }
  const response = {
    added: [inside],
    files: [],
    error: REFUSAL,
  }
  const outcome = knowledgeUploadOutcome(response, 2, currentFiles)
  assert.deepEqual(outcome, {
    ping: 'Uploaded 1 file(s)',
    error: REFUSAL,
    knowledge: [{ name: 'notes.txt' }, { name: 'inside.txt' }],
  })
  assert.notDeepEqual(outcome.knowledge, [])
})
