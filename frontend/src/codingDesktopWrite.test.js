import assert from 'node:assert/strict'
import test from 'node:test'
import {
  isCodingDesktop,
  preferBackendWorkspaceWrite,
} from './codingDesktopWrite.js'

test('isCodingDesktop recognizes both Tauri window markers', () => {
  assert.equal(isCodingDesktop({}), false)
  assert.equal(isCodingDesktop({ __TAURI__: {} }), true)
  assert.equal(isCodingDesktop({ __TAURI_INTERNALS__: {} }), true)
})

test('isCodingDesktop reads a mocked global window', (t) => {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'window')
  t.after(() => {
    if (descriptor) Object.defineProperty(globalThis, 'window', descriptor)
    else delete globalThis.window
  })

  globalThis.window = { __TAURI_INTERNALS__: { invoke() {} } }
  assert.equal(isCodingDesktop(), true)
})

test('preferBackendWorkspaceWrite prefers desktop or a disk-linked path', () => {
  assert.equal(preferBackendWorkspaceWrite('', {}), false)
  assert.equal(preferBackendWorkspaceWrite('   ', {}), false)
  assert.equal(preferBackendWorkspaceWrite('D:\\projects\\prometheus', {}), true)
  assert.equal(preferBackendWorkspaceWrite('', { __TAURI__: {} }), true)
})
