import assert from 'node:assert/strict'
import test from 'node:test'
import {
  activeFilePayload,
  closeTab,
  markSaved,
  markConflict,
  normalizeRelPath,
  pendingEditsByPathFromSession,
  tabFromPreview,
  tabFromDiskAndCache,
  upsertTab,
  upsertTabContent,
  refreshTabFromWorkspaceRead,
  tabPartialFromWorkspaceRead,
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

test('a conflict save leaves the draft dirty', () => {
  let tabs = upsertTab([], { relPath: 'a.js', body: 'one' })
  tabs = upsertTabContent(tabs, 'a.js', 'draft text')
  tabs = markConflict(tabs, './a.js')
  assert.equal(tabs[0].draft, 'draft text')
  assert.equal(tabs[0].body, 'one')
  assert.equal(tabs[0].dirty, true)
  assert.equal(tabs[0].conflict, true)
  tabs = markSaved(tabs, 'a.js', 'draft text')
  assert.equal(tabs[0].dirty, false)
  assert.equal(tabs[0].conflict, false)
  assert.equal(tabs[0].draft, 'draft text')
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

test('activeFilePayload is the open editor file', () => {
  assert.equal(activeFilePayload(null), null)
  const file = activeFilePayload({
    relPath: 'envs\\gridworld.py',
    kind: 'text',
    body: 'old',
    draft: 'step_penalty = -0.01',
    dirty: true,
  })
  assert.equal(file.path, 'envs/gridworld.py')
  assert.equal(file.dirty, true)
  assert.equal(file.text, 'step_penalty = -0.01')
  const image = activeFilePayload({ relPath: 'assets/mark.png', kind: 'image', body: 'PNG image 64x64' })
  assert.equal(image.kind, 'image')
  assert.equal(image.text, 'PNG image 64x64')
})

test('activeFilePayload carries the selection and the other open tabs', () => {
  const file = activeFilePayload(
    { relPath: 'envs/gridworld.py', kind: 'text', body: 'x', draft: 'x', dirty: false },
    {
      selection: { startLine: 8, endLine: 9, text: 'step_penalty=-0.04' },
      openTabs: [
        { relPath: 'envs/gridworld.py', kind: 'text', dirty: false },
        { relPath: 'train_grid.py', kind: 'text', dirty: true, draft: 'print(1)\n' },
        { relPath: 'notes/lab.md', kind: 'text', dirty: false },
        { relPath: '../secret.py', kind: 'text', dirty: true, draft: 'nope' },
      ],
    },
  )
  assert.equal(file.selection.start_line, 8)
  assert.equal(file.selection.end_line, 9)
  assert.equal(file.selection.text, 'step_penalty=-0.04')
  assert.equal(file.selection.empty, false)
  assert.equal(file.open_tabs.length, 2)
  assert.equal(file.open_tabs[0].path, 'train_grid.py')
  assert.equal(file.open_tabs[0].text, 'print(1)\n')
  assert.equal(file.open_tabs[1].path, 'notes/lab.md')
  assert.equal(file.open_tabs[1].text, undefined)
  const caret = activeFilePayload(
    { relPath: 'envs/gridworld.py', kind: 'text', body: 'x' },
    { selection: { startLine: 3, endLine: 3, text: '', empty: true } },
  )
  assert.equal(caret.selection.empty, true)
  assert.equal(caret.selection.start_line, 3)
})

test('disk and cache text choose the tab body and draft', () => {
  const differ = tabFromDiskAndCache('src/a.js', 'disk line', 'cache line')
  assert.equal(differ.body, 'disk line')
  assert.equal(differ.draft, 'cache line')
  assert.equal(differ.dirty, true)
  assert.equal(differ.conflict, true)
  assert.notEqual(differ.save_kind, 'durable_disk_write')
  const tabs = upsertTab([], differ)
  assert.equal(tabs[0].body, 'disk line')
  assert.equal(tabs[0].draft, 'cache line')
  assert.equal(tabs[0].dirty, true)
  assert.equal(tabs[0].conflict, true)
  const same = tabFromDiskAndCache('src/a.js', 'same', 'same')
  assert.equal(same.body, 'same')
  assert.equal(same.draft, 'same')
  assert.equal(same.dirty, false)
  assert.equal(same.conflict, false)
  const diskOnly = tabFromDiskAndCache('src/a.js', 'from disk', null)
  assert.equal(diskOnly.body, 'from disk')
  assert.equal(diskOnly.draft, undefined)
  assert.equal(diskOnly.source, 'workspace')
  assert.equal(upsertTab([], diskOnly)[0].draft, 'from disk')
  assert.equal(upsertTab([], diskOnly)[0].dirty, false)
})

test('a clean pdf, office, or image tab reloads from the workspace read', () => {
  const opened = tabPartialFromWorkspaceRead('notes/sheet.pdf', {
    ok: true,
    kind: 'rich',
    content: 'Step penalty is -0.04.',
  })
  assert.equal(opened.kind, 'text')
  assert.equal(opened.body, 'Step penalty is -0.04.')
  const tabs = [{ relPath: 'notes/sheet.pdf', kind: 'text', body: 'Step penalty is -0.04.', draft: 'Step penalty is -0.04.', dirty: false, imageUrl: null }]
  const same = refreshTabFromWorkspaceRead(tabs, 'notes/sheet.pdf', { ok: true, kind: 'rich', content: 'Step penalty is -0.04.' })
  assert.equal(same, tabs)
  const next = refreshTabFromWorkspaceRead(tabs, 'notes/sheet.pdf', { ok: true, kind: 'rich', content: 'Step penalty is -0.01.' })
  assert.equal(next[0].body, 'Step penalty is -0.01.')
  assert.equal(next[0].draft, 'Step penalty is -0.01.')
  const dirty = [{ ...tabs[0], dirty: true, draft: 'mine' }]
  const kept = refreshTabFromWorkspaceRead(dirty, 'notes/sheet.pdf', { ok: true, content: 'Step penalty is -0.01.' })
  assert.equal(kept[0].draft, 'mine')
  const image = refreshTabFromWorkspaceRead(
    [{ relPath: 'assets/mark.png', kind: 'image', body: '', draft: '', dirty: false, imageUrl: 'data:image/png;base64,AAA' }],
    'assets/mark.png',
    { ok: true, kind: 'image', content: 'PNG image 64x64', image: 'data:image/png;base64,BBB' },
  )
  assert.equal(image[0].imageUrl, 'data:image/png;base64,BBB')
  assert.equal(image[0].kind, 'image')
})
