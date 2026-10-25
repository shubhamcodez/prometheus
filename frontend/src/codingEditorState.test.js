import assert from 'node:assert/strict'
import test from 'node:test'
import {
  closeTab,
  markSaved,
  normalizeRelPath,
  pendingEditsByPathFromSession,
  tabFromPreview,
  upsertTab,
  upsertTabContent,
} from './codingEditorState.js'

test('normalizeRelPath unifies separators and trims prefixes', () => {
  assert.equal(normalizeRelPath('.\\src\\a.js'), 'src/a.js')
  assert.equal(normalizeRelPath('/src//a.js'), 'src/a.js')
  assert.equal(normalizeRelPath(null), '')
})

test('upsertTab opens then replaces by path', () => {
  let tabs = upsertTab([], { relPath: 'src\\a.js', body: 'one' })
  assert.equal(tabs.length, 1)
  assert.equal(tabs[0].relPath, 'src/a.js')
  assert.equal(tabs[0].title, 'a.js')
  assert.equal(tabs[0].draft, 'one')
  assert.equal(tabs[0].dirty, false)
  tabs = upsertTab(tabs, { relPath: 'b.js', body: 'x' })
  tabs = upsertTab(tabs, { relPath: 'src/a.js', body: 'two' })
  assert.deepEqual(tabs.map((t) => t.relPath), ['src/a.js', 'b.js'])
  assert.equal(tabs[0].body, 'two')
  assert.equal(tabs[0].draft, 'two')
})

test('upsertTab keeps a dirty draft when disk body reloads', () => {
  let tabs = upsertTab([], { relPath: 'a.js', body: 'one' })
  tabs = upsertTabContent(tabs, 'a.js', 'edited')
  tabs = upsertTab(tabs, { relPath: 'a.js', body: 'disk-new' })
  assert.equal(tabs[0].draft, 'edited')
  assert.equal(tabs[0].body, 'disk-new')
  assert.equal(tabs[0].dirty, true)
})

test('dirty tracks draft vs body; images never dirty', () => {
  let tabs = upsertTab([], { relPath: 'a.js', body: 'one' })
  tabs = upsertTabContent(tabs, 'a.js', 'two')
  assert.equal(tabs[0].dirty, true)
  tabs = upsertTabContent(tabs, 'a.js', 'one')
  assert.equal(tabs[0].dirty, false)
  const img = upsertTab([], { relPath: 'p.png', kind: 'image', body: '', draft: 'zzz' })
  assert.equal(img[0].dirty, false)
})

test('markSaved clears dirty and syncs body/draft', () => {
  let tabs = upsertTab([], { relPath: 'a.js', body: 'one' })
  tabs = upsertTabContent(tabs, 'a.js', 'two')
  tabs = markSaved(tabs, './a.js', 'two')
  assert.equal(tabs[0].body, 'two')
  assert.equal(tabs[0].draft, 'two')
  assert.equal(tabs[0].dirty, false)
})

test('closeTab focuses right neighbour, then left, then null', () => {
  let tabs = []
  for (const p of ['a', 'b', 'c']) tabs = upsertTab(tabs, { relPath: p, body: '' })
  let r = closeTab(tabs, 'b', 'b')
  assert.deepEqual(r.tabs.map((t) => t.relPath), ['a', 'c'])
  assert.equal(r.activePath, 'c')
  r = closeTab(r.tabs, 'c', 'c')
  assert.equal(r.activePath, 'a')
  r = closeTab(r.tabs, 'a', 'a')
  assert.equal(r.activePath, null)
  assert.equal(r.tabs.length, 0)
})

test('closeTab on a background tab keeps active; unknown path is a no-op', () => {
  let tabs = []
  for (const p of ['a', 'b']) tabs = upsertTab(tabs, { relPath: p, body: '' })
  let r = closeTab(tabs, 'a', 'b')
  assert.equal(r.activePath, 'a')
  assert.equal(r.tabs.length, 1)
  r = closeTab(tabs, 'a', 'nope')
  assert.equal(r.tabs, tabs)
  assert.equal(r.activePath, 'a')
})

test('pendingEditsByPathFromSession drops hidden paths', () => {
  const session = {
    id: 's1',
    files: [
      { path: 'src\\a.js', content: 'A' },
      { path: 'b.js', content: 'B' },
    ],
  }
  const map = pendingEditsByPathFromSession(session, new Set(['b.js']))
  assert.deepEqual(Object.keys(map), ['src/a.js'])
  assert.equal(map['src/a.js'].content, 'A')
  assert.deepEqual(pendingEditsByPathFromSession(null, new Set()), {})
})

test('tabFromPreview maps preview fields', () => {
  assert.equal(tabFromPreview(null), null)
  const p = tabFromPreview({ relPath: 'x\\y.py', title: 'x/y.py', body: 'print(1)', source: 'disk' })
  assert.equal(p.relPath, 'x/y.py')
  assert.equal(p.kind, 'text')
  assert.equal(p.source, 'disk')
})
