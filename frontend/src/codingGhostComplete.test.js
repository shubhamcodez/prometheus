import assert from 'node:assert/strict'
import test from 'node:test'
import { acceptGhostCompletion } from './codingGhostComplete.js'

const same = {
  sentVersion: 3,
  currentVersion: 3,
  sentHead: 12,
  currentHead: 12,
  sentDocLength: 40,
  currentDocLength: 40,
  text: 'return ',
}

test('a stale ghost is dropped when the document or cursor changed', () => {
  assert.equal(acceptGhostCompletion({ ...same, currentVersion: 4 }), false)
  assert.equal(acceptGhostCompletion({ ...same, currentHead: 13 }), false)
  assert.equal(acceptGhostCompletion({ ...same, currentDocLength: 41 }), false)
  assert.equal(acceptGhostCompletion({ ...same, text: '' }), false)
})

test('a matching ghost version may still apply', () => {
  assert.equal(acceptGhostCompletion(same), true)
})
