/**
 * Coding-mode workbench host: tabs + editor + ghost + inline hunks + review strip.
 * App owns openTabs / activePath / pendingWorkspaceEdits; this composes the UI.
 */
import { useCallback, useMemo, useRef } from 'react'
import { CodingWorkbench } from './CodingWorkbench'
import { CodingHunkBar } from './CodingHunkBar'
import { WorkspaceFileReview } from './WorkspaceFileReview'
import { Icon } from './icons'
import {
  normalizeRelPath,
  pendingEditsByPathFromSession,
} from './codingEditorState'
import {
  acceptHunkText,
  rejectHunkText,
  buildInlineHunkExtensions,
} from './codingInlineHunks'
import {
  createGhostCompleteExtension,
  readGhostCompleteEnabled,
} from './codingGhostComplete'
import { requestCodingComplete } from './api'
import { isCodingDesktop } from './codingDesktopWrite'

export function CodingIdeHost({
  tabs,
  activePath,
  onSelect,
  onClose,
  onSave,
  onRun,
  onDraftChange,
  colorScheme,
  pendingSession,
  workspaceLabel,
  resolveBaseContent,
  onWriteFile,
  onDismissReview,
  onOpenFile,
  activeFileIndex,
  onActiveFileIndexChange,
  onFileRemovedFromQueue,
  hideInlineDiffs,
  onAcceptHunkApplied,
  onRejectHunkApplied,
  onAcceptFileApplied,
  onRejectFileApplied,
  emptyState,
}) {
  const active = useMemo(() => {
    const list = Array.isArray(tabs) ? tabs : []
    const norm = activePath ? normalizeRelPath(activePath) : null
    return (norm && list.find((t) => t.relPath === norm)) || list[0] || null
  }, [tabs, activePath])

  const pendingByPath = useMemo(
    () => pendingEditsByPathFromSession(pendingSession, new Set()),
    [pendingSession],
  )
  const pending = active?.relPath ? pendingByPath[active.relPath] : null

  const pathRef = useRef(active?.relPath || '')
  pathRef.current = active?.relPath || ''

  const ghostExt = useMemo(
    () =>
      createGhostCompleteExtension({
        enabled: () =>
          Boolean(pathRef.current) &&
          isCodingDesktop() &&
          readGhostCompleteEnabled(),
        getContext: () => ({ path: pathRef.current, language: undefined }),
        fetchComplete: (prefix, suffix, { signal, path, language }) =>
          requestCodingComplete({ path, prefix, suffix, language, signal }),
      }),
    [],
  )

  const handleAcceptHunk = useCallback(
    (index) => {
      if (!active?.relPath || !pending) return
      const draft = active.draft ?? active.body ?? ''
      const next = acceptHunkText(draft, pending.content, index)
      if (next == null) return
      onAcceptHunkApplied?.(active.relPath, next, pending.content)
    },
    [active, pending, onAcceptHunkApplied],
  )

  const handleRejectHunk = useCallback(
    (index) => {
      if (!active?.relPath || !pending) return
      const draft = active.draft ?? active.body ?? ''
      const nextProposed = rejectHunkText(draft, pending.content, index)
      onRejectHunkApplied?.(active.relPath, draft, nextProposed, pending.content)
    },
    [active, pending, onRejectHunkApplied],
  )

  const handleAcceptFile = useCallback(() => {
    if (!active?.relPath || !pending) return
    onAcceptFileApplied?.(active.relPath, pending.content)
  }, [active, pending, onAcceptFileApplied])

  const handleRejectFile = useCallback(() => {
    if (!active?.relPath || !pending) return
    onRejectFileApplied?.(active.relPath)
  }, [active, pending, onRejectFileApplied])

  const hunkExt = useMemo(() => {
    if (!pending || !active || active.kind === 'image') return []
    const baseText = active.draft ?? active.body ?? ''
    return buildInlineHunkExtensions({
      baseText,
      proposedText: pending.content,
      onAcceptHunk: handleAcceptHunk,
      onRejectHunk: handleRejectHunk,
    })
  }, [pending, active, handleAcceptHunk, handleRejectHunk])

  const extensionsExtra = useMemo(() => [...ghostExt, ...hunkExt], [ghostExt, hunkExt])

  const hunkBar =
    pending && active && active.kind !== 'image' && !hideInlineDiffs ? (
      <CodingHunkBar
        path={active.relPath}
        baseText={active.draft ?? active.body ?? ''}
        proposedText={pending.content}
        onAcceptHunk={handleAcceptHunk}
        onRejectHunk={handleRejectHunk}
        onAcceptFile={handleAcceptFile}
        onRejectFile={handleRejectFile}
      />
    ) : null

  const reviewStrip =
    pendingSession?.files?.length && !hideInlineDiffs ? (
      <div className="coding-ide-host__strip">
        {hunkBar}
        <WorkspaceFileReview
          variant="strip"
          session={pendingSession}
          workspaceLabel={workspaceLabel || ''}
          resolveBaseContent={resolveBaseContent}
          onWriteFile={onWriteFile}
          onDismiss={onDismissReview}
          onOpenFile={onOpenFile}
          activeFileIndex={activeFileIndex}
          onActiveFileIndexChange={onActiveFileIndexChange}
          onFileRemovedFromQueue={onFileRemovedFromQueue}
        />
      </div>
    ) : hunkBar

  return (
    <CodingWorkbench
      tabs={tabs}
      activePath={activePath}
      onSelect={onSelect}
      onClose={onClose}
      onSave={onSave}
      onRun={onRun}
      onDraftChange={onDraftChange}
      colorScheme={colorScheme}
      extensionsExtra={extensionsExtra}
      reviewStrip={reviewStrip}
      emptyState={
        emptyState ?? (
          <div className="coding-workbench-empty">
            <div className="coding-workbench-empty__inner">
              <span className="coding-workbench-empty__icon" aria-hidden>
                <Icon name="code" />
              </span>
              <h2 className="coding-workbench-empty__title">Coding workspace</h2>
              <p className="coding-workbench-empty__text">
                Files you open and edits Prometheus proposes show up here.
              </p>
            </div>
          </div>
        )
      }
    />
  )
}

export default CodingIdeHost
