import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  deleteCanvas,
  exportCanvasBlob,
  getCanvas,
  listCanvases,
  revokeCanvasShare,
  shareCanvas,
  updateCanvas,
} from './api'
import { mermaidFlowSvg } from './mermaidFlow'
import { Icon } from './icons'
import { PreviewTab, parsePreviewTab, setPreviewTab } from './previewTabLifecycle'

function srcDocFor(kind, body) {
  const text = String(body ?? '')
  const k = (kind || 'html').toLowerCase()
  if (k === 'mermaid') {
    const svg = mermaidFlowSvg(text)
    const inner =
      svg ||
      `<pre style="padding:12px;font:13px/1.4 sans-serif">Could not render this diagram.\n\n${text.replace(/</g, '&lt;')}</pre>`
    return `<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;background:#fff}</style></head><body>${inner}</body></html>`
  }
  if (k === 'svg' || text.trim().startsWith('<svg')) {
    return `<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;background:#fff}</style></head><body>${text}</body></html>`
  }
  if (k === 'markdown' || k === 'md' || k === 'text' || k === 'json') {
    const esc = text.replace(/&/g, '&amp;').replace(/</g, '&lt;')
    return `<!doctype html><html><head><meta charset="utf-8"><style>body{margin:16px;font:14px/1.45 system-ui;white-space:pre-wrap}</style></head><body><pre>${esc}</pre></body></html>`
  }
  if (/<html[\s>]/i.test(text) || /<!doctype/i.test(text)) return text
  return `<!doctype html><html><head><meta charset="utf-8"><style>body{margin:12px;font-family:sans-serif}</style></head><body>${text}</body></html>`
}

function shareAbsoluteUrl(path) {
  if (!path) return ''
  try {
    return new URL(path, window.location.origin).href
  } catch {
    return path
  }
}

/** Durable canvas beside chat: preview, edit, local share link, export. */
export default function ShareableCanvas({ canvasId, chatId, onClose, onCanvasId }) {
  const [canvas, setCanvas] = useState(null)
  const [list, setList] = useState([])
  const [tab, setTabState] = useState(() => parsePreviewTab(PreviewTab.PREVIEW))
  const setTab = (next) => setTabState((cur) => setPreviewTab(cur, next))
  const [draft, setDraft] = useState('')
  const [title, setTitle] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)

  const refreshList = useCallback(async () => {
    try {
      const data = await listCanvases(chatId || '')
      setList(Array.isArray(data?.canvases) ? data.canvases : [])
    } catch {
      /* ignore */
    }
  }, [chatId])

  const load = useCallback(
    async (id) => {
      if (!id) {
        setCanvas(null)
        setDraft('')
        setTitle('')
        return
      }
      setBusy(true)
      setError('')
      try {
        const data = await getCanvas(id)
        const row = data?.canvas
        setCanvas(row || null)
        setDraft(row?.body || '')
        setTitle(row?.title || 'Canvas')
        onCanvasId?.(row?.id || id)
      } catch (err) {
        setError(err?.message || 'Could not load canvas.')
        setCanvas(null)
      } finally {
        setBusy(false)
      }
    },
    [onCanvasId],
  )

  useEffect(() => {
    refreshList()
  }, [refreshList])

  useEffect(() => {
    load(canvasId)
  }, [canvasId, load])

  const doc = useMemo(() => srcDocFor(canvas?.kind || 'html', draft), [canvas?.kind, draft])

  const save = async () => {
    if (!canvas?.id) return
    setBusy(true)
    setError('')
    try {
      const data = await updateCanvas(canvas.id, { title, body: draft })
      setCanvas(data.canvas)
      setNotice('Saved.')
      refreshList()
    } catch (err) {
      setError(err?.message || 'Save failed.')
    } finally {
      setBusy(false)
    }
  }

  const share = async () => {
    if (!canvas?.id) return
    setBusy(true)
    setError('')
    try {
      const data = await shareCanvas(canvas.id)
      const url = shareAbsoluteUrl(data.path)
      try {
        await navigator.clipboard.writeText(url)
        setNotice(`Share link copied: ${url}`)
      } catch {
        setNotice(`Share link: ${url}`)
      }
      setCanvas((prev) => (prev ? { ...prev, shared: true, share_path: data.path } : prev))
      refreshList()
    } catch (err) {
      setError(err?.message || 'Share failed.')
    } finally {
      setBusy(false)
    }
  }

  const revoke = async () => {
    if (!canvas?.id) return
    await revokeCanvasShare(canvas.id)
    setCanvas((prev) => (prev ? { ...prev, shared: false, share_path: '' } : prev))
    setNotice('Share link revoked.')
    refreshList()
  }

  const download = () => {
    if (!canvas) return
    const blob = exportCanvasBlob(canvas.kind, draft, title)
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${(title || 'canvas').replace(/[^\w.-]+/g, '_')}.html`
    a.click()
    URL.revokeObjectURL(a.href)
    setNotice('Exported HTML.')
  }

  const remove = async () => {
    if (!canvas?.id) return
    await deleteCanvas(canvas.id)
    setCanvas(null)
    setDraft('')
    onCanvasId?.('')
    refreshList()
    setNotice('Canvas deleted.')
  }

  return (
    <aside className="shareable-canvas" aria-label="Shareable canvas">
      <header className="shareable-canvas__head">
        <span className="shareable-canvas__title">
          <Icon name="files" />
          Canvas
        </span>
        <button type="button" className="ui-btn ui-btn--ghost ui-btn--sm" onClick={onClose} aria-label="Close canvas">
          Close
        </button>
      </header>
      <div className="shareable-canvas__list" role="list">
        {list.length === 0 ? <p className="shareable-canvas__empty">No canvases yet.</p> : null}
        {list.map((row) => (
          <button
            key={row.id}
            type="button"
            role="listitem"
            className={`shareable-canvas__item${row.id === canvas?.id ? ' is-active' : ''}`}
            onClick={() => load(row.id)}
          >
            <span className="shareable-canvas__item-title">{row.title}</span>
            <span className="shareable-canvas__item-meta">
              {row.kind}
              {row.shared ? ' · shared' : ''}
            </span>
          </button>
        ))}
      </div>
      {canvas ? (
        <>
          <div className="shareable-canvas__toolbar">
            <input
              className="shareable-canvas__name"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              aria-label="Canvas title"
            />
            <div className="shareable-canvas__tabs" role="group" aria-label="Canvas view">
              <button
                type="button"
                className={tab === PreviewTab.PREVIEW ? 'is-active' : ''}
                onClick={() => setTab(PreviewTab.PREVIEW)}
              >
                Preview
              </button>
              <button
                type="button"
                className={tab === PreviewTab.SOURCE ? 'is-active' : ''}
                onClick={() => setTab(PreviewTab.SOURCE)}
              >
                Source
              </button>
            </div>
          </div>
          {tab === PreviewTab.SOURCE ? (
            <textarea
              className="shareable-canvas__editor"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              spellCheck={false}
              aria-label="Canvas source"
            />
          ) : (
            <iframe className="shareable-canvas__frame" title={title || 'Canvas preview'} sandbox="" srcDoc={doc} />
          )}
          <div className="shareable-canvas__actions">
            <button type="button" className="ui-btn ui-btn--primary ui-btn--sm" disabled={busy} onClick={save}>
              Save
            </button>
            <button type="button" className="ui-btn ui-btn--ghost ui-btn--sm" disabled={busy} onClick={share}>
              Share link
            </button>
            {canvas.shared ? (
              <button type="button" className="ui-btn ui-btn--ghost ui-btn--sm" onClick={revoke}>
                Revoke
              </button>
            ) : null}
            <button type="button" className="ui-btn ui-btn--ghost ui-btn--sm" onClick={download}>
              Export
            </button>
            <button type="button" className="ui-btn ui-btn--ghost ui-btn--sm" onClick={remove}>
              Delete
            </button>
          </div>
        </>
      ) : (
        <p className="shareable-canvas__hint">
          Pin a preview from chat, run <kbd>/canvas new</kbd>, or ask the agent to write a canvas.
        </p>
      )}
      {error ? (
        <p className="shareable-canvas__error" role="alert">
          {error}
        </p>
      ) : null}
      {notice ? <p className="shareable-canvas__notice">{notice}</p> : null}
    </aside>
  )
}
