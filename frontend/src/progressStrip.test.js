import test from 'node:test'
import assert from 'node:assert/strict'
import {
  clipProgressDetail,
  groupStandaloneToolIndexes,
  preferCollapsedProcess,
  quietProgressLine,
  stepStatusLabel,
  toolMessageFailure,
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

function sweCard(verification, extra = {}) {
  const verified = verification === 'tests_passed'
  const result = {
    verified,
    verification,
    ok: true,
    phase: extra.phase || 'finished',
    changed: ['pkg.py'],
    completion: verified ? 'verified' : 'executed',
  }
  return {
    name: 'swe_loop',
    input: 'Fix pkg.py',
    verified,
    verification,
    result: JSON.stringify(result),
    ...extra.tool,
  }
}

test('an unverified edit is not shown as a finished success', () => {
  for (const reason of ['tests_failed', 'no_suite_clean', 'unverified_edit', 'unverified_claim']) {
    const card = toolMessageFailure(sweCard(reason))
    assert.equal(card.failed, true, reason)
    assert.equal(card.status, 'Not verified', reason)
    assert.notEqual(card.status, 'Done', reason)
    assert.notEqual(card.status.toLowerCase(), 'verified', reason)
    assert.notEqual(card.status.toLowerCase(), 'done', reason)
  }
  const failedPhase = toolMessageFailure(sweCard('tests_failed', { phase: 'failed' }))
  assert.equal(failedPhase.status, 'Not verified')
  const filesOnly = toolMessageFailure({
    name: 'swe_loop',
    result: JSON.stringify({ ok: true, phase: 'finished', changed: ['pkg.py'] }),
  })
  assert.equal(filesOnly.status, '')
  assert.notEqual(filesOnly.status, 'Done')
})

test('a verified pass still looks successful and a pause stays unlabeled', () => {
  const passed = toolMessageFailure(sweCard('tests_passed'))
  assert.equal(passed.failed, false)
  assert.equal(passed.status, '')
  const paused = toolMessageFailure(sweCard('paused', { phase: 'paused' }))
  assert.equal(paused.failed, false)
  assert.equal(paused.status, '')
  const waiting = toolMessageFailure(sweCard('tests_failed', { tool: { pending_approval: true } }))
  assert.equal(waiting.failed, false)
  assert.equal(waiting.status, '')
  const crashed = toolMessageFailure({
    name: 'shell',
    result: JSON.stringify({ ok: false, error: 'nope' }),
  })
  assert.equal(crashed.failed, true)
  assert.equal(crashed.status, 'Failed')
})
