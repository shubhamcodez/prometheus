import assert from 'node:assert/strict'
import test from 'node:test'
import { recordsFromTerminalPayload } from './terminalRun.js'

test('recordsFromTerminalPayload reads one run and a batch', () => {
  const one = recordsFromTerminalPayload(
    JSON.stringify({ terminal: true, display: 'python train_grid.py', stdout: 'mean_return 0.696', ok: true }),
  )
  assert.equal(one.length, 1)
  assert.equal(one[0].stdout, 'mean_return 0.696')
  const batch = recordsFromTerminalPayload({
    terminal: true,
    runs: [{ display: 'python train_grid.py', ok: true }, { display: 'tests', ok: false }],
  })
  assert.equal(batch.length, 2)
  assert.equal(recordsFromTerminalPayload('not json').length, 0)
  assert.equal(recordsFromTerminalPayload('{"ok":true}').length, 0)
  assert.equal(recordsFromTerminalPayload('{"terminal":').length, 0)
})
