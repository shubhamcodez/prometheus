import assert from 'node:assert/strict'
import test from 'node:test'
import {
  isCodingDesktop,
  isDurableDiskSave,
  preferBackendWorkspaceWrite,
  saveResultKind,
  workspaceSaveKind,
} from './codingSaveKind.js'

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

test('a conflict is not a durable disk save', () => {
  assert.equal(workspaceSaveKind({ ok: true, save_kind: 'conflict', status: 'conflict' }), 'conflict')
  assert.equal(isDurableDiskSave({ ok: true, save_kind: 'conflict' }), false)
  assert.equal(isDurableDiskSave({ ok: true, save_kind: 'durable_disk_write' }), true)
  assert.equal(workspaceSaveKind({ ok: false, status: 'failed' }), 'failed')
})

test('save kinds stay distinct', () => {
  assert.equal(saveResultKind('backend', { ok: true, save_kind: 'durable_disk_write' }), 'durable_disk_write')
  assert.equal(saveResultKind('handle', { ok: true }), 'browser_handle_write')
  assert.equal(saveResultKind('preview', { ok: true }), 'preview_only')
  assert.equal(saveResultKind('handle', { ok: false }), 'failed')
  assert.equal(saveResultKind('preview', { ok: false }), 'failed')
  assert.equal(saveResultKind('backend', { ok: false, save_kind: 'failed' }), 'failed')
  assert.equal(isDurableDiskSave({ ok: true, save_kind: 'browser_handle_write' }), false)
  assert.equal(isDurableDiskSave({ ok: true, save_kind: 'preview_only', cacheOnly: true }), false)
  assert.equal(workspaceSaveKind({ ok: true, cacheOnly: true }), 'preview_only')
})

test('preferBackendWorkspaceWrite prefers desktop or a disk-linked path', () => {
  assert.equal(preferBackendWorkspaceWrite('', {}), false)
  assert.equal(preferBackendWorkspaceWrite('   ', {}), false)
  assert.equal(preferBackendWorkspaceWrite('D:\\projects\\prometheus', {}), true)
  assert.equal(preferBackendWorkspaceWrite('', { __TAURI__: {} }), true)
})
