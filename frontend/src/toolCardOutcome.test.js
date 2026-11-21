import assert from 'node:assert/strict'
import test from 'node:test'
import { toolCardOutcome } from './toolCardOutcome.js'

test('the tool card text includes the outcome word', () => {
  for (const word of ['verified', 'unverified', 'conflict', 'blocked', 'cancelled', 'failed']) {
    const shown = toolCardOutcome({ name: 'coding_harness', outcome: word })
    assert.equal(shown, word)
    assert.match(shown, new RegExp(word))
  }
})

test('a missing outcome leaves the tool card text unchanged', () => {
  assert.equal(toolCardOutcome({ name: 'coding_harness' }), '')
  assert.equal(toolCardOutcome({ name: 'coding_harness', outcome: 'saved' }), '')
})
