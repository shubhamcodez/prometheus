import assert from 'node:assert/strict'
import test from 'node:test'
import { classifyWorkspaceReview, localFallbackAllowed } from './workspaceReviewLifecycle.js'

test('a blocked server write does not fall through to the local folder', () => {
  assert.equal(localFallbackAllowed({ ok: false, blocked: true, error: 'Ask mode' }), false)
  assert.equal(localFallbackAllowed({ ok: true }), false)
  assert.equal(localFallbackAllowed({ ok: false, error: 'disk' }), true)
  assert.equal(localFallbackAllowed(null), false)
})

test('review phase follows which files are still visible', () => {
  assert.equal(classifyWorkspaceReview({ pending: { files: [] } }), 'none')
  const pending = { files: [{ path: 'a.py' }, { path: 'b.py' }] }
  assert.equal(classifyWorkspaceReview({ pending, hiddenPaths: [] }), 'pending')
  assert.equal(classifyWorkspaceReview({ pending, hiddenPaths: ['a.py'] }), 'partial')
  assert.equal(classifyWorkspaceReview({ pending, hiddenPaths: ['a.py', 'b.py'] }), 'cleared')
})
