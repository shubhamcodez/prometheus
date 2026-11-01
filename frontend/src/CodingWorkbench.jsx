/*
 * WIRING NOTE (App.jsx owns the state; see CODING_EDITOR.md and codingEditorState.js)
 *
 *   const [openTabs, setOpenTabs] = useState([])        // CodingTab[]
 *   const [activePath, setActivePath] = useState(null)  // relPath | null
 *
 *   // Explorer click / agent file edit:
 *   setOpenTabs((t) => upsertTab(t, tabFromPreview(preview)))   // or { relPath, body, ... }
 *   setActivePath(normalizeRelPath(path))
 *
 *   // Close (confirm first if tab.dirty):
 *   const r = closeTab(openTabs, activePath, path)
 *   setOpenTabs(r.tabs); setActivePath(r.activePath)
 *
 *   // Editor events:
 *   onDraftChange = (p, d) => setOpenTabs((t) => upsertTabContent(t, p, d))
 *   onSave = async (p, text) => { const r = await saveProjectFile(p, text)
 *                                 if (r?.ok) setOpenTabs((t) => markSaved(t, p, text)); return r }
 *
 *   <CodingWorkbench
 *     tabs={openTabs} activePath={activePath}
 *     onSelect={setActivePath} onClose={closeByPath}
 *     onSave={onSave} onRun={onRun} onDraftChange={onDraftChange}
 *     colorScheme={scheme} extensionsExtra={ghostAndHunkExtensions}
 *     reviewStrip={pending ? <WorkspaceFileReview ... /> : null}
 *   />
 *
 * The review strip renders BELOW the editor and never unmounts it.
 */
import { useMemo } from 'react'
import { CodingTabBar } from './CodingTabBar'
import { CodingEditor } from './CodingEditor'

export function CodingWorkbench({
  tabs,
  activePath,
  onSelect,
  onClose,
  onSave,
  onRun,
  colorScheme,
  onDraftChange,
  onSelectionChange,
  extensionsExtra,
  reviewStrip,
  children,
  emptyState,
}) {
  const list = useMemo(() => (Array.isArray(tabs) ? tabs : []), [tabs])
  const active = useMemo(
    () => list.find((t) => t.relPath === activePath) || list[0] || null,
    [list, activePath],
  )
  const strip = reviewStrip ?? children ?? null

  return (
    <div className="coding-editor-pane">
      {list.length ? (
        <CodingTabBar tabs={list} activePath={active?.relPath ?? null} onSelect={onSelect} onClose={onClose} />
      ) : null}
      {active ? (
        <CodingEditor
          key={active.relPath}
          tab={active}
          showTab={false}
          onClose={() => onClose?.(active.relPath)}
          onSave={onSave}
          onRun={onRun}
          colorScheme={colorScheme}
          onDraftChange={onDraftChange}
          onSelectionChange={onSelectionChange}
          extensionsExtra={extensionsExtra}
        />
      ) : (
        <div className="coding-editor-pane__empty" role="status">
          {emptyState ?? <span>Open a file from the explorer to start editing.</span>}
        </div>
      )}
      {strip ? <div className="coding-editor-pane__review">{strip}</div> : null}
    </div>
  )
}

export default CodingWorkbench
