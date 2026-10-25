import assert from 'node:assert/strict'
import test from 'node:test'
import { beginTurnSave, finishTurnSave, releaseTurnSave } from './voiceLog.js'

test('an older voice save cannot clear a newer one', () => {
  const holder = {}
  const older = beginTurnSave(holder, 'hi\nhello')
  const newer = beginTurnSave(holder, 'hi\nhello there')
  assert.ok(older)
  assert.ok(newer)
  assert.equal(finishTurnSave(holder, 'hi\nhello', older), false)
  assert.equal(holder.savedSignature, undefined)
  assert.equal(holder.pendingSignature, 'hi\nhello there')
  assert.equal(finishTurnSave(holder, 'hi\nhello there', newer), true)
  assert.equal(holder.savedSignature, 'hi\nhello there')
  assert.equal(holder.pendingSignature, '')
  assert.equal(beginTurnSave(holder, 'hi\nhello there'), 0)
})

test('a failed voice save can be tried again', () => {
  const holder = {}
  const generation = beginTurnSave(holder, 'a\nb')
  assert.equal(releaseTurnSave(holder, 'a\nb', generation), true)
  assert.equal(holder.pendingSignature, '')
  assert.ok(beginTurnSave(holder, 'a\nb'))
})

test('a failed older voice save does not drop the newer one', () => {
  const holder = {}
  const older = beginTurnSave(holder, 'a\nb')
  const newer = beginTurnSave(holder, 'a\nc')
  assert.ok(newer)
  assert.equal(releaseTurnSave(holder, 'a\nb', older), false)
  assert.equal(holder.pendingSignature, 'a\nc')
  assert.equal(beginTurnSave(holder, 'a\nc'), 0)
})
