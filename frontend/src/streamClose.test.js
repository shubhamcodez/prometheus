import assert from 'node:assert/strict'
import test from 'node:test'
import { closedStreamError } from './streamClose.js'

test('a closed stream is an error unless the caller aborted', () => {
  const closed = closedStreamError(null)
  assert.equal(closed.code, 'STREAM_CLOSED')
  const aborted = closedStreamError({ aborted: true })
  assert.equal(aborted.name, 'AbortError')
})
