import { useCallback, useEffect, useMemo, useState } from 'react'
import { applyPatch, diffWordsWithSpace } from 'diff'
import { getOrBuildPatch, useLoadedWorkspaceFiles } from './workspaceReviewData'

const EMPTY_SET = new Set()

const IS_MAC =
  typeof navigator !== 'undefined' &&
  /mac|iphone|ipad|ipod/i.test(navigator.userAgentData?.platform || navigator.platform || '')
const MOD_KEY = IS_MAC ? '⌘' : 'Ctrl'
const SHIFT_KEY = IS_MAC ? '⇧' : 'Shift'

/** Word highlights pair similar removed/added lines; long lines and large runs are skipped to stay fast. */
const WORD_DIFF_MAX_CHARS = 400
const WORD_DIFF_MAX_PAIRS = 256
const WORD_DIFF_MIN_SIMILARITY = 0.5

const LINE_MARKS = { add: '+', del: '−', ctx: ' ', meta: '' }

/**
 * Apply only accepted hunks from a structured patch. Returns null if patch application fails.
 */
function mergeWithAcceptedHunks(base, proposed, acceptedHunkIndices) {
  const patch = getOrBuildPatch(base, proposed)
  const all = patch.hunks || []
  if (all.length === 0) return (proposed ?? '') === (base ?? '') ? base : proposed
  const set = new Set(acceptedHunkIndices)
  const picked = all.filter((_, i) => set.has(i))
  if (picked.length === 0) return base ?? ''
  if (picked.length === all.length) return proposed ?? ''
  try {
    const filtered = { ...patch, hunks: picked }
    const out = applyPatch(base ?? '', filtered)
    return typeof out === 'string' ? out : null
  } catch {
    return null
  }
}

function splitPath(path) {
  const p = String(path || '').replace(/\\/g, '/')
  const i = p.lastIndexOf('/')
  return i < 0 ? { name: p, dir: '' } : { name: p.slice(i + 1), dir: p.slice(0, i) }
}

function wordSegments(oldText, newText) {
  if (!oldText || !newText || oldText === newText) return null
  const parts = diffWordsWithSpace(oldText, newText)
  let same = 0
  for (const p of parts) if (!p.added && !p.removed) same += p.value.length
  const score = (2 * same) / (oldText.length + newText.length)
  if (score < WORD_DIFF_MIN_SIMILARITY) return null
  const visible = (p) => /\S/.test(p.value)
  return {
    score,
    del: parts.filter((p) => !p.added).map((p) => ({ text: p.value, hl: !!p.removed && visible(p) })),
    add: parts.filter((p) => !p.removed).map((p) => ({ text: p.value, hl: !!p.added && visible(p) })),
  }
}

/** Pair each removed line with the most similar later added line (in order) and keep word-level segments. */
function markWordDiffs(dels, adds) {
  if (!dels.length || !adds.length || dels.length * adds.length > WORD_DIFF_MAX_PAIRS) return
  let from = 0
  for (const d of dels) {
    if (d.text.length > WORD_DIFF_MAX_CHARS) continue
    let best = null
    let bestIdx = -1
    for (let i = from; i < adds.length; i += 1) {
      if (adds[i].text.length > WORD_DIFF_MAX_CHARS) continue
      const seg = wordSegments(d.text, adds[i].text)
      if (seg && (!best || seg.score > best.score)) {
        best = seg
        bestIdx = i
      }
    }
    if (best) {
      d.segments = best.del
      adds[bestIdx].segments = best.add
      from = bestIdx + 1
    }
  }
}

function buildHunkRows(hunk) {
  const rows = []
  let oldNo = hunk.oldStart
  let newNo = hunk.newStart
  for (const line of hunk.lines || []) {
    const c = line[0]
    const text = line.slice(1)
    if (c === '+') rows.push({ kind: 'add', newNo: newNo++, text })
    else if (c === '-') rows.push({ kind: 'del', oldNo: oldNo++, text })
    else if (c === '\\') rows.push({ kind: 'meta', text: text.trim() })
    else rows.push({ kind: 'ctx', oldNo: oldNo++, newNo: newNo++, text })
  }
  for (let i = 0; i < rows.length; ) {
    if (rows[i].kind !== 'del') {
      i += 1
      continue
    }
    const dels = []
    while (i < rows.length && (rows[i].kind === 'del' || rows[i].kind === 'meta')) {
      if (rows[i].kind === 'del') dels.push(rows[i])
      i += 1
    }
    const adds = []
    while (i < rows.length && (rows[i].kind === 'add' || rows[i].kind === 'meta')) {
      if (rows[i].kind === 'add') adds.push(rows[i])
      i += 1
    }
    markWordDiffs(dels, adds)
  }
  return rows
}

function hunkRangeLabel(hunk) {
  const useNew = hunk.newLines > 0
  const start = useNew ? hunk.newStart : hunk.oldStart
  const count = useNew ? hunk.newLines : hunk.oldLines
  return count > 1 ? `Lines ${start}–${start + count - 1}` : `Line ${start}`
}

function renderLineCode(row) {
  if (!row.segments) return row.text
  const cls = `workspace-file-review__word workspace-file-review__word--${row.kind}`
  return row.segments.map((s, i) =>
    s.hl ? (
      <span key={i} className={cls}>
        {s.text}
      </span>
    ) : (
      s.text
    ),
  )
}

function Icon({ className, children }) {
  return (
    <svg
      className={className}
      width="16"
      height="16"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  )
}

function FileIcon({ className }) {
  return (
    <Icon className={className}>
      <path d="M9.25 2.25H4.5a1.25 1.25 0 0 0-1.25 1.25v9a1.25 1.25 0 0 0 1.25 1.25h7a1.25 1.25 0 0 0 1.25-1.25V5.75Z" />
      <path d="M9.25 2.25v3.5h3.5" />
    </Icon>
  )
}

function ChevronIcon({ dir }) {
  const d = {
    left: 'M10 3.5 5.5 8l4.5 4.5',
    right: 'M6 3.5 10.5 8 6 12.5',
    up: 'M3.5 10 8 5.5l4.5 4.5',
    down: 'M3.5 6 8 10.5 12.5 6',
  }[dir]
  return (
    <Icon>
      <path d={d} />
    </Icon>
  )
}

function CloseIcon() {
  return (
    <Icon>
      <path d="M4 4l8 8M12 4l-8 8" />
    </Icon>
  )
}

function CheckIcon() {
  return (
    <Icon>
      <path d="M3.25 8.5 6.5 11.75l6.25-7" />
    </Icon>
  )
}

function UndoIcon() {
  return (
    <Icon>
      <path d="M5.75 3.75 3 6.5l2.75 2.75" />
      <path d="M3.25 6.5h6a3.5 3.5 0 0 1 0 7H7.5" />
    </Icon>
  )
}

function OpenIcon() {
  return (
    <Icon>
      <path d="M9.5 2.75h3.75V6.5" />
      <path d="M13.25 2.75 7.75 8.25" />
      <path d="M11.75 9.25v3a1 1 0 0 1-1 1h-7a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1h3" />
    </Icon>
  )
}

function AlertIcon() {
  return (
    <Icon className="workspace-file-review__error-icon">
      <circle cx="8" cy="8" r="5.75" />
      <path d="M8 5.25v3.25" />
      <path d="M8 10.75h.01" />
    </Icon>
  )
}

function Keys({ keys, className = '' }) {
  return (
    <span className={`workspace-file-review__keys ${className}`.trim()} aria-hidden="true">
      {keys.map((k) => (
        <kbd key={k} className="ui-kbd">
          {k}
        </kbd>
      ))}
    </span>
  )
}

export function WorkspaceFileReview({
  session,
  workspaceLabel,
  resolveBaseContent,
  onWriteFile,
  onDismiss,
  onOpenFile,
  variant = 'default',
  activeFileIndex: controlledFileIndex,
  onActiveFileIndexChange,
  onFileRemovedFromQueue,
}) {
  const loadedFiles = useLoadedWorkspaceFiles(session, resolveBaseContent)
  const [removedPaths, setRemovedPaths] = useState(() => new Set())
  const filesState = useMemo(
    () => loadedFiles.filter((f) => !removedPaths.has(f.path)),
    [loadedFiles, removedPaths],
  )

  const [internalFileIndex, setInternalFileIndex] = useState(0)
  const [acceptedByPath, setAcceptedByPath] = useState(() => new Map())
  const [applyError, setApplyError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [focusHunkIndex, setFocusHunkIndex] = useState(0)

  const isWorkbench = variant === 'workbench'

  const activeIndex = controlledFileIndex !== undefined ? controlledFileIndex : internalFileIndex

  const setFileIndex = useCallback(
    (next) => {
      const n = typeof next === 'function' ? next(activeIndex) : next
      const clamped = Math.max(0, Math.min(n, Math.max(0, filesState.length - 1)))
      if (onActiveFileIndexChange) onActiveFileIndexChange(clamped)
      else setInternalFileIndex(clamped)
    },
    [activeIndex, filesState.length, onActiveFileIndexChange],
  )

  useEffect(() => {
    setInternalFileIndex(0)
    setRemovedPaths(new Set())
  }, [session?.id])

  useEffect(() => {
    if (filesState.length === 0) return
    setAcceptedByPath((prev) => {
      const next = new Map()
      for (const { path, base, proposed } of filesState) {
        if (prev.has(path)) {
          next.set(path, prev.get(path))
          continue
        }
        const patch = getOrBuildPatch(base, proposed)
        const n = patch.hunks?.length ?? 0
        next.set(path, n ? new Set(Array.from({ length: n }, (_, i) => i)) : new Set())
      }
      return next
    })
  }, [filesState])

  useEffect(() => {
    if (filesState.length === 0) return
    if (controlledFileIndex !== undefined && controlledFileIndex >= filesState.length) {
      onActiveFileIndexChange?.(Math.max(0, filesState.length - 1))
    }
  }, [filesState.length, controlledFileIndex, onActiveFileIndexChange])

  const active = filesState[activeIndex] || null

  const patch = useMemo(() => {
    if (!active) return null
    return getOrBuildPatch(active.base, active.proposed)
  }, [active])

  const hunks = patch?.hunks || []
  const acceptedSet = useMemo(
    () => (active ? acceptedByPath.get(active.path) || EMPTY_SET : EMPTY_SET),
    [active, acceptedByPath],
  )

  const diffView = useMemo(() => {
    let add = 0
    let del = 0
    let maxLine = 1
    const rows = (patch?.hunks || []).map((h) => {
      maxLine = Math.max(maxLine, h.oldStart + h.oldLines, h.newStart + h.newLines)
      const list = buildHunkRows(h)
      for (const r of list) {
        if (r.kind === 'add') add += 1
        else if (r.kind === 'del') del += 1
      }
      return list
    })
    return { rows, add, del, numCh: Math.max(2, String(maxLine).length) }
  }, [patch])

  useEffect(() => {
    setFocusHunkIndex(0)
  }, [activeIndex, filesState])

  const focusHunk = Math.min(focusHunkIndex, Math.max(0, hunks.length - 1))

  useEffect(() => {
    if (!isWorkbench || hunks.length === 0) return
    const el = document.getElementById(`workbench-hunk-${focusHunk}`)
    const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    el?.scrollIntoView({ block: 'nearest', behavior: reduceMotion ? 'auto' : 'smooth' })
  }, [isWorkbench, focusHunk, hunks.length, active?.path])

  const toggleHunk = useCallback(
    (hunkIdx) => {
      if (!active) return
      setAcceptedByPath((prev) => {
        const m = new Map(prev)
        const s = new Set(m.get(active.path) || [])
        if (s.has(hunkIdx)) s.delete(hunkIdx)
        else s.add(hunkIdx)
        m.set(active.path, s)
        return m
      })
    },
    [active],
  )

  const keepAllHunksForActive = useCallback(() => {
    if (!active || !hunks.length) return
    setAcceptedByPath((prev) => {
      const m = new Map(prev)
      m.set(active.path, new Set(Array.from({ length: hunks.length }, (_, i) => i)))
      return m
    })
  }, [active, hunks.length])

  const rejectAllHunksForActive = useCallback(() => {
    if (!active) return
    setAcceptedByPath((prev) => {
      const m = new Map(prev)
      m.set(active.path, new Set())
      return m
    })
  }, [active])

  const onKeepFile = useCallback(async () => {
    if (!active || busy) return
    setBusy(true)
    setApplyError(null)
    try {
      const r = await onWriteFile(active.path, active.proposed)
      if (!r?.ok) {
        setApplyError(r?.error || 'Could not write file.')
        return
      }
      const ap = active.path
      const nextCount = filesState.filter((f) => f.path !== ap).length
      onFileRemovedFromQueue?.(ap)
      setRemovedPaths((prev) => new Set(prev).add(ap))
      setAcceptedByPath((prev) => {
        const m = new Map(prev)
        m.delete(ap)
        return m
      })
      if (nextCount === 0) onDismiss()
      else setFileIndex((i) => Math.min(i, nextCount - 1))
    } finally {
      setBusy(false)
    }
  }, [active, busy, onWriteFile, filesState, setFileIndex, onDismiss, onFileRemovedFromQueue])

  const onDiscardFile = useCallback(() => {
    if (!active || busy) return
    const ap = active.path
    const nextCount = filesState.filter((f) => f.path !== ap).length
    onFileRemovedFromQueue?.(ap)
    setRemovedPaths((prev) => new Set(prev).add(ap))
    setAcceptedByPath((prev) => {
      const m = new Map(prev)
      m.delete(ap)
      return m
    })
    if (nextCount === 0) onDismiss()
    else setFileIndex((i) => Math.min(i, nextCount - 1))
  }, [active, busy, filesState, setFileIndex, onDismiss, onFileRemovedFromQueue])

  const onApplyMerged = useCallback(async () => {
    if (!active || busy) return
    const idxArr = [...acceptedSet].sort((a, b) => a - b)
    const merged = mergeWithAcceptedHunks(active.base, active.proposed, idxArr)
    if (merged == null) {
      setApplyError("The kept changes conflict with each other. Keep the whole file instead, or edit it by hand.")
      return
    }
    setBusy(true)
    setApplyError(null)
    try {
      const r = await onWriteFile(active.path, merged)
      if (!r?.ok) {
        setApplyError(r?.error || 'Could not write file.')
        return
      }
      const ap = active.path
      const nextCount = filesState.filter((f) => f.path !== ap).length
      onFileRemovedFromQueue?.(ap)
      setRemovedPaths((prev) => new Set(prev).add(ap))
      setAcceptedByPath((prev) => {
        const m = new Map(prev)
        m.delete(ap)
        return m
      })
      if (nextCount === 0) onDismiss()
      else setFileIndex((i) => Math.min(i, nextCount - 1))
    } finally {
      setBusy(false)
    }
  }, [active, acceptedSet, busy, onWriteFile, filesState, setFileIndex, onDismiss, onFileRemovedFromQueue])

  useEffect(() => {
    const onKey = (e) => {
      if (!session?.files?.length) return
      if (e.target.closest?.('textarea, input:not([type="checkbox"]):not([type="radio"]), [contenteditable="true"]')) {
        return
      }
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault()
        if (!busy) void onKeepFile()
      }
      if ((e.ctrlKey || e.metaKey) && e.key === 's') {
        e.preventDefault()
        if (!busy) void onKeepFile()
      }
      if (isWorkbench && hunks.length > 0 && (e.ctrlKey || e.metaKey)) {
        if (e.key === 'n' && !e.shiftKey) {
          e.preventDefault()
          toggleHunk(focusHunk)
        }
        if (e.shiftKey && (e.key === 'y' || e.key === 'Y')) {
          e.preventDefault()
          if (!acceptedSet.has(focusHunk)) toggleHunk(focusHunk)
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [session?.files?.length, busy, onKeepFile, isWorkbench, hunks.length, focusHunk, acceptedSet, toggleHunk])

  if (!session?.files?.length) return null
  if (filesState.length === 0) {
    return (
      <div
        className={`workspace-file-review workspace-file-review--loading${isWorkbench ? ' workspace-file-review--workbench' : ''}`}
        role="status"
      >
        <span className="workspace-file-review__spinner" aria-hidden="true" />
        Loading changes…
      </div>
    )
  }

  const fileIdxLabel = `${activeIndex + 1} of ${filesState.length}`
  const { name: fileName, dir: fileDir } = splitPath(active?.path)
  const changeWord = hunks.length === 1 ? 'change' : 'changes'
  const focusKept = acceptedSet.has(focusHunk)

  const statChips = active ? (
    <span className="workspace-file-review__stats">
      {diffView.add > 0 ? (
        <span className="workspace-file-review__stat workspace-file-review__stat--add" aria-hidden="true">
          +{diffView.add}
        </span>
      ) : null}
      {diffView.del > 0 ? (
        <span className="workspace-file-review__stat workspace-file-review__stat--del" aria-hidden="true">
          −{diffView.del}
        </span>
      ) : null}
      <span className="sr-only">
        {diffView.add} lines added, {diffView.del} removed
      </span>
    </span>
  ) : null

  const hunkNav =
    hunks.length > 0 ? (
      <div className="workspace-file-review__hunk-float" role="group" aria-label="Change navigation">
        <button
          type="button"
          className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
          disabled={focusHunk <= 0}
          onClick={() => setFocusHunkIndex((i) => Math.max(0, i - 1))}
          aria-label="Previous change"
          title="Previous change"
        >
          <ChevronIcon dir="up" />
        </button>
        <span className="workspace-file-review__hunk-float-label">
          <span className="workspace-file-review__float-text">Change </span>
          {focusHunk + 1} of {hunks.length}
        </span>
        <button
          type="button"
          className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
          disabled={focusHunk >= hunks.length - 1}
          onClick={() => setFocusHunkIndex((i) => Math.min(hunks.length - 1, i + 1))}
          aria-label="Next change"
          title="Next change"
        >
          <ChevronIcon dir="down" />
        </button>
        <span className="workspace-file-review__float-divider" aria-hidden="true" />
        <button
          type="button"
          className={`ui-btn ui-btn--sm ${focusKept ? 'ui-btn--ghost' : 'ui-btn--soft'}`}
          onClick={() => toggleHunk(focusHunk)}
          aria-label={focusKept ? 'Undo change' : 'Keep change'}
        >
          {focusKept ? <UndoIcon /> : <CheckIcon />}
          <span className="workspace-file-review__float-text">{focusKept ? 'Undo change' : 'Keep change'}</span>
        </button>
        <span className="workspace-file-review__float-divider workspace-file-review__hints-divider" aria-hidden="true" />
        <span
          className="workspace-file-review__hints"
          title={`${MOD_KEY}+N keeps or undoes this change · ${MOD_KEY}+${SHIFT_KEY}+Y keeps it · ${MOD_KEY}+S or ${MOD_KEY}+Enter keeps the file`}
        >
          <span className="workspace-file-review__hint">
            <Keys keys={[MOD_KEY, 'N']} />
            Toggle
          </span>
          <span className="workspace-file-review__hint">
            <Keys keys={[MOD_KEY, 'S']} />
            Keep file
          </span>
        </span>
      </div>
    ) : null

  return (
    <div
      className={`workspace-file-review${isWorkbench ? ' workspace-file-review--workbench' : ''}`}
      role="region"
      aria-label="Workspace file changes"
    >
      <div className="workspace-file-review__header">
        {isWorkbench ? (
          <div className="workspace-file-review__file" title={active?.path}>
            <FileIcon className="workspace-file-review__file-icon" />
            <span className="workspace-file-review__title">
              <span className="workspace-file-review__file-name">{fileName || '—'}</span>
              {fileDir ? <span className="workspace-file-review__file-dir">{fileDir}</span> : null}
            </span>
            {statChips}
          </div>
        ) : (
          <div className="workspace-file-review__file">
            <span className="workspace-file-review__title">
              <span className="workspace-file-review__file-name">Review changes</span>
              {workspaceLabel ? <span className="workspace-file-review__file-dir">{workspaceLabel}</span> : null}
            </span>
          </div>
        )}
        {filesState.length > 1 ? (
          <div className="workspace-file-review__nav" role="group" aria-label="Files to review">
            <button
              type="button"
              className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
              disabled={activeIndex <= 0}
              onClick={() => setFileIndex((i) => Math.max(0, i - 1))}
              aria-label="Previous file"
              title="Previous file"
            >
              <ChevronIcon dir="left" />
            </button>
            <span className="workspace-file-review__counter">{fileIdxLabel}</span>
            <button
              type="button"
              className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
              disabled={activeIndex >= filesState.length - 1}
              onClick={() => setFileIndex((i) => Math.min(filesState.length - 1, i + 1))}
              aria-label="Next file"
              title="Next file"
            >
              <ChevronIcon dir="right" />
            </button>
          </div>
        ) : null}
        <div className="workspace-file-review__file-actions">
          <button
            type="button"
            className="ui-btn ui-btn--sm"
            disabled={busy}
            onClick={onDiscardFile}
            title="Drop the proposed changes to this file"
          >
            Undo file
          </button>
          <button
            type="button"
            className="ui-btn ui-btn--sm ui-btn--primary"
            disabled={busy}
            onClick={onKeepFile}
            title={`Keep every change in this file (${MOD_KEY}+S)`}
          >
            <CheckIcon />
            <span>{busy ? 'Saving…' : 'Keep file'}</span>
            <Keys keys={[MOD_KEY, 'S']} className="workspace-file-review__keys--button" />
          </button>
        </div>
        <button
          type="button"
          className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm workspace-file-review__close"
          onClick={onDismiss}
          aria-label="Dismiss review"
          title="Close review"
        >
          <CloseIcon />
        </button>
      </div>

      {applyError ? (
        <div className="workspace-file-review__error" role="alert">
          <AlertIcon />
          <span>{applyError}</span>
        </div>
      ) : null}

      {active ? (
        <>
          {!isWorkbench ? (
            <div className="workspace-file-review__path-row">
              <FileIcon className="workspace-file-review__file-icon" />
              <button
                type="button"
                className="workspace-file-review__path-link"
                onClick={() => onOpenFile?.(active.path)}
                title="Open in file preview"
              >
                {active.path}
              </button>
              {statChips}
            </div>
          ) : null}

          {isWorkbench || hunks.length > 1 ? (
            <div className="workspace-file-review__toolbar" role="group" aria-label="Changes in this file">
              {hunks.length === 1 ? (
                <span className="workspace-file-review__toolbar-count">
                  1 change{acceptedSet.size === 0 ? ', undone' : ''}
                </span>
              ) : hunks.length > 1 ? (
                <>
                  <span className="workspace-file-review__toolbar-count">
                    {acceptedSet.size} of {hunks.length} {changeWord} kept
                  </span>
                  <div className="workspace-file-review__bulk">
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--sm"
                      onClick={keepAllHunksForActive}
                      disabled={acceptedSet.size === hunks.length}
                      title="Mark every change in this file as kept"
                    >
                      Keep all
                    </button>
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--sm"
                      onClick={rejectAllHunksForActive}
                      disabled={acceptedSet.size === 0}
                      title="Mark every change in this file as undone"
                    >
                      Undo all
                    </button>
                  </div>
                </>
              ) : (
                <span className="workspace-file-review__toolbar-count">No line changes</span>
              )}
              <div className="workspace-file-review__toolbar-end">
                {hunks.length > 1 ? (
                  <button
                    type="button"
                    className="ui-btn ui-btn--soft ui-btn--sm"
                    disabled={busy || acceptedSet.size === hunks.length || acceptedSet.size === 0}
                    onClick={onApplyMerged}
                    title="Write the file with only the changes you kept"
                  >
                    Apply kept
                  </button>
                ) : null}
                {isWorkbench ? (
                  <button
                    type="button"
                    className="ui-btn ui-btn--ghost ui-btn--sm"
                    onClick={() => onOpenFile?.(active.path)}
                    title="Open in file preview"
                  >
                    <OpenIcon />
                    Open file
                  </button>
                ) : null}
              </div>
            </div>
          ) : null}

          <div className="workspace-file-review__body">
            <div
              className={`workspace-file-review__diff-wrap${isWorkbench ? ' workspace-file-review__diff-wrap--unified' : ''}`}
              style={{ '--review-num-ch': diffView.numCh }}
            >
              {hunks.length === 0 ? (
                <div className="workspace-file-review__same">
                  <p className="workspace-file-review__same-title">No line changes</p>
                  <p className="workspace-file-review__same-text">
                    The proposed version matches the current file, or both are empty.
                  </p>
                </div>
              ) : (
                hunks.map((hunk, hi) => {
                  const kept = acceptedSet.has(hi)
                  const isFocus = isWorkbench && hunks.length > 1 && hi === focusHunk
                  return (
                    <div
                      key={`${active.path}-${hi}`}
                      id={isWorkbench ? `workbench-hunk-${hi}` : undefined}
                      className={`workspace-file-review__hunk${kept ? '' : ' workspace-file-review__hunk--rejected'}${isFocus ? ' workspace-file-review__hunk--focus' : ''}`}
                    >
                      <div className="workspace-file-review__hunk-toolbar">
                        <span className="workspace-file-review__hunk-meta">
                          Change {hi + 1} of {hunks.length}
                        </span>
                        <span className="workspace-file-review__hunk-range">{hunkRangeLabel(hunk)}</span>
                        {!kept ? <span className="workspace-file-review__hunk-state">Undone</span> : null}
                        <div className="workspace-file-review__hunk-actions">
                          <button
                            type="button"
                            className={`ui-btn ui-btn--sm workspace-file-review__hunk-btn ${kept ? 'ui-btn--ghost' : 'ui-btn--soft'}`}
                            onClick={() => toggleHunk(hi)}
                            aria-label={`${kept ? 'Undo' : 'Keep'} change ${hi + 1}`}
                          >
                            {kept ? <UndoIcon /> : <CheckIcon />}
                            {kept ? 'Undo' : 'Keep'}
                          </button>
                        </div>
                      </div>
                      <div className="workspace-file-review__hunk-pre">
                        {diffView.rows[hi].map((row, li) => (
                          <div
                            key={li}
                            className={`workspace-file-review__ln workspace-file-review__ln--${row.kind}`}
                            data-old={row.oldNo ?? ''}
                            data-new={row.newNo ?? ''}
                            data-num={row.newNo ?? ''}
                          >
                            <span className="workspace-file-review__ln-mark">{LINE_MARKS[row.kind]}</span>
                            <span className="workspace-file-review__ln-code">{renderLineCode(row)}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )
                })
              )}
            </div>
            {isWorkbench ? hunkNav : null}
          </div>
        </>
      ) : null}
    </div>
  )
}
