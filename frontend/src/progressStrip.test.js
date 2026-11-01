import test from 'node:test'
import assert from 'node:assert/strict'
import {
  clipProgressDetail,
  groupStandaloneToolIndexes,
  preferCollapsedProcess,
  quietProgressLine,
  stepStatusLabel,
} from './progressStrip.js'

test('quietProgressLine prefers plan + latest step', () => {
  const line = quietProgressLine({
    plan: [
      { id: '1', text: 'localize', status: 'done' },
      { id: '2', text: 'patch login', status: 'active' },
    ],
    timeline: [{ label: 'Reading auth.py' }],
  })
  assert.match(line, /step 2\/2/)
  assert.match(line, /Reading auth\.py/)
})

test('preferCollapsedProcess collapses rich trails when quiet', () => {
  assert.equal(
    preferCollapsedProcess(true, [{ kind: 'step', message: 'Reading' }], []),
    true,
  )
  assert.equal(preferCollapsedProcess(false, [{ kind: 'step', message: 'Reading' }], []), false)
})

test('groupStandaloneToolIndexes hides middle tools in a run', () => {
  const msgs = [
    { role: 'user', content: 'hi' },
    { role: 'tool', content: '{}' },
    { role: 'tool', content: '{}' },
    { role: 'tool', content: '{}' },
    { role: 'assistant', content: 'done' },
  ]
  const folded = new Set()
  const groups = groupStandaloneToolIndexes(msgs, folded)
  assert.equal(groups.length, 1)
  assert.deepEqual(groups[0].indexes, [1, 2, 3])
})

test('stepStatusLabel and clipProgressDetail stay short', () => {
  assert.equal(stepStatusLabel({ label: 'Reading a.py' }), 'Reading a.py')
  assert.ok(clipProgressDetail('x'.repeat(500), 80).endsWith('…'))
  assert.ok(clipProgressDetail('x'.repeat(500), 80).length <= 80)
})
