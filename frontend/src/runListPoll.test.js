import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'
import { attachRunListPoll, runListPollMs, RUN_LIST_POLL_IDLE_MS } from './runListPoll.js'

function delay(ms) {
  return new Promise((resolve) => {
    setTimeout(resolve, ms)
  })
}

test('a workspace file run is visible to Stop before the old 5s poll', async () => {
  assert.equal(runListPollMs(false), RUN_LIST_POLL_IDLE_MS)
  assert.equal(RUN_LIST_POLL_IDLE_MS, 5000)
  const fast = runListPollMs(true)
  assert.ok(fast >= 50 && fast < 1000, `file-run poll stayed on the old interval: ${fast}`)

  // The run is not on the list at the instant the poll arms. The server
  // publishes it a moment later. Stop can use the id only after a tick sees it.
  const runId = 'file-run'
  let listed = null
  const arm = setTimeout(() => {
    listed = { run_id: runId }
  }, 40)

  let seenDelay = null
  let seenId = ''
  const started = Date.now()
  const stop = attachRunListPoll({
    workspaceFileRun: true,
    tick: () => {
      if (!listed || seenDelay != null) return
      seenDelay = Date.now() - started
      seenId = listed.run_id
    },
  })
  await delay(1000)
  stop()
  clearTimeout(arm)

  assert.ok(seenDelay != null, 'run stayed invisible to Stop for the old 5s interval')
  assert.ok(seenDelay < 1000, `Stop waited ${seenDelay}ms`)
  assert.equal(seenId, runId)
  console.log(`FILE_RUN_SEEN_MS ${seenDelay}`)

  let idleSeen = null
  const idleStart = Date.now()
  const stopIdle = attachRunListPoll({
    workspaceFileRun: false,
    tick: () => {
      idleSeen = Date.now() - idleStart
    },
  })
  await delay(1000)
  stopIdle()
  assert.equal(idleSeen, null, `idle poll fired at ${idleSeen}ms`)

  const app = fs.readFileSync(new URL('./App.jsx', import.meta.url), 'utf8')
  const wired = app.indexOf('attachRunListPoll({')
  assert.ok(wired !== -1, 'App.jsx does not arm the run-list poll')
  assert.match(app.slice(wired, wired + 180), /workspaceFileRun/)
  const fnAt = app.indexOf('const runOpenWorkspaceFile')
  const fn = app.slice(fnAt, app.indexOf('const restoreCheckpointById'))
  const flag = fn.indexOf('setWorkspaceFileRun(true)')
  const post = fn.indexOf('runWorkspaceFile(path, 120)')
  assert.ok(flag !== -1 && post !== -1 && flag < post, 'file run does not arm the poll before the request')
})
