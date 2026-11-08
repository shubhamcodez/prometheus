import { useState, useEffect, useLayoutEffect, useRef, useCallback, useMemo } from 'react'
import CodeMirror from '@uiw/react-codemirror'
import { Prec } from '@codemirror/state'
import { EditorView, keymap } from '@codemirror/view'
import { languageExtensionsForPath, themeExtensionsForScheme } from './filePreviewCodeMirror'
import { Icon } from './icons'
import { ProjectFileTree } from './ProjectFileTree'
import {
  CodingPreviewView,
  classifyCodingPreviewView,
  codingPreviewShowsEditor,
  codingPreviewShowsImage,
} from './codingPreviewLifecycle'
import {
  EditorAction,
  classifyEditorAction,
  editorActionBlocksRun,
  editorActionBlocksSave,
} from './editorActionLifecycle'

const RUNNABLE_RUNTIME = {
  '.py': 'Python',
  '.pyw': 'Python',
  '.js': 'Node',
  '.mjs': 'Node',
  '.cjs': 'Node',
  '.ts': 'TypeScript',
  '.mts': 'TypeScript',
  '.cts': 'TypeScript',
  '.ps1': 'PowerShell',
  '.sh': 'Bash',
  '.bash': 'Bash',
  '.rb': 'Ruby',
  '.go': 'Go',
  '.php': 'PHP',
  '.pl': 'Perl',
  '.lua': 'Lua',
  '.r': 'R',
  '.bat': 'Batch',
  '.cmd': 'Batch',
}

function runnableRuntimeForPath(relPath) {
  const name = String(relPath || '').replace(/\\/g, '/').split('/').pop() || ''
  const dot = name.lastIndexOf('.')
  if (dot < 0) return null
  return RUNNABLE_RUNTIME[name.slice(dot).toLowerCase()] || null
}

/**
 * Editable CodeMirror editor for one file (extracted from App.jsx `ChatFilePreview`).
 *
 * `tab` is a CodingTab or any preview-shaped `{ relPath, title, body, kind, loading, error, source, imageUrl }`.
 * When `tab.draft` is a string the editor follows it (so the owner can push hunk results in);
 * otherwise the buffer is seeded from `tab.body`.
 *
 * Mount with `key={tab.relPath}` so scroll/undo history does not leak between files.
 */
export function CodingEditor({
  tab,
  onClose,
  onSave,
  onRun,
  colorScheme,
  onDraftChange,
  onSelectionChange,
  extensionsExtra,
  showTab = true,
}) {
  const preview = tab
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)
  const [running, setRunning] = useState(false)
  const [saveError, setSaveError] = useState(null)
  const [saveFlash, setSaveFlash] = useState(null)
  const editorViewRef = useRef(null)
  const reportSelectionRef = useRef(() => {})
  const scrollCleanupRef = useRef(null)
  const saveHotkeyRef = useRef(() => {})
  const runHotkeyRef = useRef(() => {})
  const editorInflightRef = useRef(null)
  const lineGutterRef = useRef(null)
  const flashTimerRef = useRef(null)

  const lineCount = useMemo(() => Math.max(1, draft.split('\n').length), [draft])

  const syncLineGutterScroll = useCallback(() => {
    const view = editorViewRef.current
    const gh = lineGutterRef.current
    if (!view || !gh) return
    gh.scrollTop = view.scrollDOM.scrollTop
  }, [])

  useEffect(() => {
    syncLineGutterScroll()
  }, [draft, syncLineGutterScroll])

  useEffect(() => {
    setSaveError(null)
    setSaveFlash(null)
    setRunning(false)
  }, [preview?.relPath, preview?.loading, preview?.error, preview?.kind])

  useEffect(
    () => () => {
      if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current)
    },
    [],
  )

  const flash = useCallback((msg) => {
    setSaveFlash(msg)
    if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current)
    flashTimerRef.current = window.setTimeout(() => setSaveFlash(null), 4000)
  }, [])

  const externalDraft = typeof preview?.draft === 'string' ? preview.draft : null

  const previewView = classifyCodingPreviewView(preview)

  useEffect(() => {
    if (!codingPreviewShowsEditor(previewView)) {
      setDraft('')
      return
    }
    setDraft(externalDraft ?? preview.body ?? '')
  }, [
    preview?.relPath,
    preview?.loading,
    preview?.error,
    preview?.body,
    preview?.kind,
    previewView,
    externalDraft,
  ])

  const title = preview?.title ?? ''
  const error = preview?.error ?? null
  const source = preview?.source ?? null
  const body = preview?.body ?? ''
  const isImage = codingPreviewShowsImage(previewView)
  const showEditor = codingPreviewShowsEditor(previewView)
  const dirty = showEditor && draft !== body
  const editorAction = classifyEditorAction({ saving, running })

  const handleChange = useCallback(
    (v) => {
      setDraft(v)
      if (preview?.relPath) onDraftChange?.(preview.relPath, v)
    },
    [onDraftChange, preview?.relPath],
  )

  const handleSave = useCallback(async (opts) => {
    const nested = opts?.nested === true
    const held =
      editorInflightRef.current != null ||
      editorActionBlocksSave(classifyEditorAction({ saving, running }))
    if (!nested && (!onSave || !preview?.relPath || held || !dirty)) {
      return { ok: true, skipped: true }
    }
    if (!onSave || !preview?.relPath || !dirty) return { ok: true, skipped: true }
    const owned = nested ? null : {}
    if (owned) editorInflightRef.current = owned
    setSaving(true)
    setSaveError(null)
    setSaveFlash(null)
    try {
      const r = await onSave(preview.relPath, draft)
      if (!r?.ok) {
        setSaveError(r?.error || 'Save failed.')
        return r || { ok: false, error: 'Save failed.' }
      }
      flash(r.cacheOnly ? 'Saved to browser cache (re-link folder to write disk)' : 'Saved to disk')
      return r
    } catch (e) {
      const msg = e?.message || 'Save failed.'
      setSaveError(msg)
      return { ok: false, error: msg }
    } finally {
      const stillOurs = owned != null && editorInflightRef.current === owned
      if (stillOurs) editorInflightRef.current = null
      if (nested || stillOurs) setSaving(false)
    }
  }, [onSave, preview?.relPath, saving, running, dirty, draft, flash])

  const runtimeLabel = runnableRuntimeForPath(preview?.relPath)
  const canRun = !!onRun && !!preview?.relPath && !!runtimeLabel && showEditor

  const handleRun = useCallback(async () => {
    if (
      !onRun ||
      !preview?.relPath ||
      editorActionBlocksRun(classifyEditorAction({ saving, running })) ||
      editorInflightRef.current
    ) {
      return
    }
    if (!runnableRuntimeForPath(preview.relPath)) {
      setSaveError('No Run command for this file type.')
      return
    }
    const owned = {}
    editorInflightRef.current = owned
    setSaveError(null)
    setSaveFlash(null)
    try {
      if (dirty) {
        if (!onSave) {
          setSaveError('Save the file first, then Run.')
          return
        }
        const saved = await handleSave({ nested: true })
        if (!saved?.ok || saved.skipped) return
        if (saved.cacheOnly) {
          setSaveError('This file is only in the browser cache. Link the folder so Run can execute it on disk.')
          return
        }
      }
      setRunning(true)
      const r = await onRun(preview.relPath)
      if (!r?.ok) {
        setSaveError(r?.error || 'Run failed.')
        return
      }
      flash(`Finished (exit ${r.returncode ?? 0})`)
    } catch (e) {
      setSaveError(e?.message || 'Run failed.')
    } finally {
      if (editorInflightRef.current === owned) {
        editorInflightRef.current = null
        setRunning(false)
      }
    }
  }, [onRun, preview?.relPath, running, saving, dirty, onSave, handleSave, flash])

  useLayoutEffect(() => {
    saveHotkeyRef.current = () => {
      void handleSave()
    }
    runHotkeyRef.current = () => {
      void handleRun()
    }
  }, [handleSave, handleRun])

  useEffect(() => {
    if (!canRun) return undefined
    const onKey = (e) => {
      if (e.key !== 'F5' || e.defaultPrevented) return
      e.preventDefault()
      runHotkeyRef.current()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [canRun])

  const scheme = colorScheme === 'light' ? 'light' : 'dark'
  const cmExtensions = useMemo(
    () => [
      ...themeExtensionsForScheme(scheme),
      ...languageExtensionsForPath(preview?.relPath ?? ''),
      ...(Array.isArray(extensionsExtra) ? extensionsExtra : []),
      Prec.highest(
        keymap.of([
          {
            key: 'Mod-s',
            run: () => {
              saveHotkeyRef.current()
              return true
            },
          },
          {
            key: 'F5',
            run: () => {
              runHotkeyRef.current()
              return true
            },
          },
          {
            key: 'Mod-F5',
            run: () => {
              runHotkeyRef.current()
              return true
            },
          },
        ]),
      ),
    ],
    [scheme, preview?.relPath, extensionsExtra],
  )

  reportSelectionRef.current = (view) => {
    if (!onSelectionChange || !preview?.relPath || !view) return
    const sel = view.state.selection.main
    const start = view.state.doc.lineAt(sel.from)
    const end = view.state.doc.lineAt(sel.to)
    const raw = sel.empty ? '' : view.state.sliceDoc(sel.from, sel.to)
    onSelectionChange({
      path: preview.relPath,
      startLine: start.number,
      endLine: end.number,
      text: raw.length > 4000 ? raw.slice(0, 4000) : raw,
      empty: sel.empty,
    })
  }

  const selectionExt = useMemo(
    () =>
      EditorView.updateListener.of((update) => {
        if (!update.selectionSet && !update.docChanged) return
        reportSelectionRef.current(update.view)
      }),
    [],
  )

  const onCreateEditor = useCallback((view) => {
    editorViewRef.current = view
    reportSelectionRef.current(view)
    scrollCleanupRef.current?.()
    const el = view.scrollDOM
    const sync = () => {
      const gh = lineGutterRef.current
      if (gh) gh.scrollTop = el.scrollTop
    }
    el.addEventListener('scroll', sync, { passive: true })
    sync()
    scrollCleanupRef.current = () => el.removeEventListener('scroll', sync)
  }, [])

  useEffect(() => {
    return () => {
      scrollCleanupRef.current?.()
      scrollCleanupRef.current = null
      editorViewRef.current = null
    }
  }, [preview?.relPath])

  if (!preview) return null

  const fileName = String(preview.relPath || title).split(/[\\/]/).pop() || title
  const crumbs = (title || preview.relPath || '').split('/').filter(Boolean)
  const showActions = showEditor && (onSave || canRun)
  const flashTone = /exit (?!0\))|cache/i.test(saveFlash || '') ? 'warning' : 'success'
  const hintIcon = <Icon name="info" />

  return (
    <div className="chat-file-preview coding-editor" role="region" aria-label="Open file">
      {showTab || showActions ? (
        <div className="chat-file-preview__toolbar">
          {showTab ? (
            <div className="chat-file-preview__tab" title={title}>
              <ProjectFileTree.FileIcon name={fileName} />
              <span className="chat-file-preview__name">{fileName}</span>
              {dirty ? (
                <span className="chat-file-preview__dirty" title="Unsaved changes">
                  <span className="sr-only">Unsaved changes</span>
                </span>
              ) : null}
              {onClose ? (
                <button
                  type="button"
                  className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm chat-file-preview__close"
                  onClick={onClose}
                  aria-label="Close file"
                  title="Close file"
                >
                  <Icon name="x" />
                </button>
              ) : null}
            </div>
          ) : null}
          {showActions ? (
            <div className="chat-file-preview__actions">
              {onSave ? (
                <button
                  type="button"
                  className={`ui-btn ui-btn--sm${dirty ? ' ui-btn--primary' : ''} chat-file-preview__save`}
                  onClick={() => handleSave()}
                  disabled={!dirty || editorActionBlocksSave(editorAction)}
                  title="Save (Ctrl+S)"
                >
                  {editorAction === EditorAction.SAVING ? 'Saving…' : 'Save'}
                </button>
              ) : null}
              {canRun ? (
                <button
                  type="button"
                  className="ui-btn ui-btn--sm chat-file-preview__run"
                  onClick={() => handleRun()}
                  disabled={editorActionBlocksRun(editorAction)}
                  title={`Run ${runtimeLabel} File (F5)`}
                >
                  <Icon name="play" weight="fill" />
                  {editorAction === EditorAction.RUNNING ? 'Running…' : 'Run'}
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      <div className="chat-file-preview__crumbs">
        <span className="sr-only">{title}</span>
        <span className="chat-file-preview__path" aria-hidden>
          {crumbs.map((part, i) => (
            <span key={`${i}-${part}`} className="chat-file-preview__crumb">
              {i > 0 ? <Icon name="chevronRight" className="chat-file-preview__crumb-sep" /> : null}
              <span className="chat-file-preview__crumb-text">{part}</span>
            </span>
          ))}
        </span>
        {showActions ? (
          <span className="chat-file-preview__status" role="status">
            {saveError ? (
              <span className="ui-chip ui-chip--danger chat-file-preview__chip" title={saveError}>
                {saveError}
              </span>
            ) : null}
            {saveFlash && !saveError ? (
              <span className={`ui-chip ui-chip--${flashTone} chat-file-preview__chip`} title={saveFlash}>
                {saveFlash}
              </span>
            ) : null}
          </span>
        ) : null}
      </div>
      {source === 'snapshot' && !isImage ? (
        <p className="chat-file-preview__hint">
          {hintIcon}
          <span>
            Showing text from your project index, so it may be cut short. Reopen the folder with the system folder
            picker for full file access.
          </span>
        </p>
      ) : null}
      {source === 'cache' ? (
        <p className="chat-file-preview__hint">
          {hintIcon}
          <span>
            {isImage
              ? 'This image comes from the browser cache. Open the folder again to load the latest version from disk.'
              : 'Edits save to the browser cache only. Open the folder again to save to disk.'}
          </span>
        </p>
      ) : null}
      {previewView === CodingPreviewView.LOADING ? (
        <div className="chat-file-preview__state chat-file-preview__loading" role="status">
          <span className="chat-file-preview__spinner" aria-hidden />
          <span>Loading file…</span>
        </div>
      ) : null}
      {previewView === CodingPreviewView.ERROR ? (
        <div className="chat-file-preview__state chat-file-preview__error" role="alert">
          <Icon name="warning" className="chat-file-preview__state-icon" />
          <span className="chat-file-preview__state-title">Couldn’t open this file</span>
          <span className="chat-file-preview__state-text">{error}</span>
        </div>
      ) : null}
      {showEditor ? (
        <div className="chat-file-preview__body">
          <div className="chat-file-preview__editor-wrap">
            <CodeMirror
              className="chat-file-preview__codemirror"
              value={draft}
              height="100%"
              minHeight="10rem"
              theme="none"
              indentWithTab
              basicSetup={{ lineNumbers: false, foldGutter: false }}
              extensions={[...cmExtensions, selectionExt]}
              onCreateEditor={onCreateEditor}
              onChange={handleChange}
              aria-label="File contents"
            />
            <div
              className="chat-file-preview__line-gutter"
              style={{ width: `${Math.max(2, String(lineCount).length) + 2}ch` }}
              aria-hidden
            >
              <div ref={lineGutterRef} className="chat-file-preview__line-gutter-scroll">
                {Array.from({ length: lineCount }, (_, i) => (
                  <div key={i + 1} className="chat-file-preview__line-num">
                    {i + 1}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      ) : null}
      {isImage && preview.imageUrl ? (
        <div className="chat-file-preview__body chat-file-preview__body--media">
          <img src={preview.imageUrl} alt={fileName} className="chat-file-preview__image" />
        </div>
      ) : null}
    </div>
  )
}

export default CodingEditor
