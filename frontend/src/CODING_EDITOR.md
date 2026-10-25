# Coding editor contract (Tauri-first IDE parity)

Shared shape for workstreams A–D. Keep `App.jsx` as the owner of this state; extracted modules read/write through these helpers.

## State

| Field | Type | Meaning |
| --- | --- | --- |
| `openTabs` | `CodingTab[]` | Open editors, order = tab bar left→right |
| `activePath` | `string \| null` | `relPath` of the focused tab |
| `pendingEditsByPath` | `Record<string, PendingFileEdit>` | Agent proposals keyed by normalized `relPath` |

### `CodingTab`

```js
{
  relPath: string,       // workspace-relative, `/` separators
  title: string,         // display name (usually basename or label/relPath)
  body: string,          // last saved / disk text
  draft: string,         // editor buffer (may differ when dirty)
  dirty: boolean,        // draft !== body (images never dirty)
  kind: 'text' | 'image',
  loading?: boolean,
  error?: string | null,
  source?: string | null,
  imageUrl?: string | null,
}
```

### `PendingFileEdit`

```js
{
  path: string,
  content: string,       // proposed full-file text
  // optional: hunks derived client-side from base vs content
}
```

`pendingWorkspaceEdits` (session `{ id, files: [{ path, content }] }`) remains the chat-turn source; derive `pendingEditsByPath` from visible files (minus hidden paths).

## Helpers (implement in `codingEditorState.js`)

- `normalizeRelPath(p)`
- `upsertTab(tabs, partial)` → new tabs array (open or replace by path)
- `setActivePath(path)` / focus existing
- `closeTab(tabs, path)` → `{ tabs, activePath }` (next neighbor)
- `markSaved(tabs, path, body)` → clear dirty, set body=draft=body
- `upsertTabContent(tabs, path, draft)` → update draft + dirty
- `pendingEditsByPathFromSession(session, hiddenPaths)` → map

## Events

| Source | Action |
| --- | --- |
| Explorer click | `upsertTab` + `activePath = path` |
| Agent `prometheus-file` / file_edits | upsert tabs for each path; keep other tabs open; set active to first new or current |
| Tab click | `activePath = path` |
| Ctrl/Cmd+S | save active tab via desktop write helper |
| Ctrl/Cmd+W | close active (confirm if dirty) |
| Hunk accept | update draft toward proposal; may write disk; refresh pending map |
| Hunk reject | drop hunk / file from pending; buffer unchanged |
| Ghost complete | Tab inserts ghost at cursor; Esc clears |

## Layout rules

- Workbench always shows tab bar (when any tab open) + active `CodingEditor`.
- `WorkspaceFileReview` is a **strip below or beside** the editor when pending edits exist — it must **not** unmount the editor.
- Ghost completions only when Coding mode + desktop (Tauri) + setting on.

## Desktop write preference

`saveProjectFile` / hunk apply: if `workspaceDiskPath` (or backend-linked root) is available, prefer backend workspace write; else File System Access handle; else cache. Always record undo when content changes unless `skipUndoRecord`.
