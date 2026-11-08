import assert from 'node:assert/strict'
import test from 'node:test'
import { StreamPhase, acceptTerminalRuns, streamPhaseAccepts, setStreamPhase } from './streamLifecycle.js'
import { isOpenTaskStatus, TaskStatus } from './taskLifecycle.js'
import { CodingMode, setCodingMode } from './codingModeLifecycle.js'
import { LocalModelJobStatus } from './localModelJobLifecycle.js'

test('a finished stream does not accept another status row', () => {
  assert.equal(streamPhaseAccepts(StreamPhase.RUN), true)
  assert.equal(streamPhaseAccepts(StreamPhase.DONE), false)
  assert.equal(setStreamPhase(StreamPhase.DONE, StreamPhase.RUN), StreamPhase.DONE)
  assert.equal(setStreamPhase(StreamPhase.RUN, StreamPhase.DONE), StreamPhase.DONE)
})

test('a finished stream does not take a late terminal row', () => {
  assert.equal(acceptTerminalRuns(StreamPhase.RUN, false), true)
  assert.equal(acceptTerminalRuns(StreamPhase.DONE, false), false)
  assert.equal(acceptTerminalRuns(StreamPhase.RUN, true), false)
})

test('resume follows the open task statuses', () => {
  for (const status of ['pending', 'active', 'blocked', 'waiting_approval', 'paused', 'error']) {
    assert.equal(isOpenTaskStatus(status), true, status)
  }
  for (const status of [
    TaskStatus.COMPLETE,
    TaskStatus.COMPLETED,
    TaskStatus.CANCELLED,
    TaskStatus.CANCELED,
    TaskStatus.SKIPPED,
    '',
    'nope',
  ]) {
    assert.equal(isOpenTaskStatus(status), false, status)
  }
  assert.equal(isOpenTaskStatus('ERROR'), true)
  assert.equal(isOpenTaskStatus(' active '), true)
})

test('coding mode stays off or on and ignores an unknown value', () => {
  assert.equal(setCodingMode(CodingMode.OFF, 'banana'), CodingMode.OFF)
  assert.equal(setCodingMode(CodingMode.ON, 'nope'), CodingMode.ON)
  assert.equal(setCodingMode(CodingMode.OFF, CodingMode.ON), CodingMode.ON)
  assert.equal(setCodingMode(CodingMode.ON, false), CodingMode.OFF)
  assert.equal(setCodingMode(CodingMode.ON, CodingMode.OFF), CodingMode.OFF)
})

test('local model job statuses match the server enum', () => {
  assert.deepEqual(
    Object.values(LocalModelJobStatus).sort(),
    ['cancelled', 'downloading', 'error', 'idle', 'loading', 'ready', 'removing'],
  )
})
