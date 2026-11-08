import { memo, useMemo, useState } from 'react'
import { mermaidFlowSvg } from './mermaidFlow'
import { ChatGlyph } from './icons'
import { PreviewTab, parsePreviewTab, setPreviewTab } from './previewTabLifecycle'

function unwrapFence(raw) {
  const text = String(raw ?? '')
  return text.replace(/^\n/, '').replace(/\n$/, '')
}

function srcDocFor(lang, source) {
  const body = unwrapFence(source)
  const l = (lang || '').toLowerCase()
  if (l === 'mermaid') {
    const svg = mermaidFlowSvg(body)
    const inner = svg || `<pre style="padding:12px;font:13px/1.4 sans-serif">Could not render this diagram. Prometheus previews graph/flowchart fences locally.\n\n${body.replace(/</g, '&lt;')}</pre>`
    return `<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;background:#fff}</style></head><body>${inner}</body></html>`
  }
  if (l === 'svg' || body.trim().startsWith('<svg')) {
    return `<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;background:#fff}</style></head><body>${body}</body></html>`
  }
  if (/<html[\s>]/i.test(body) || /<!doctype/i.test(body)) {
    return body
  }
  return `<!doctype html><html><head><meta charset="utf-8"><style>body{margin:12px;font-family:sans-serif}</style></head><body>${body}</body></html>`
}

// eslint-disable-next-line react-refresh/only-export-components
export function isPreviewLanguage(lang) {
  const l = (lang || '').toLowerCase()
  return (
    l === 'html' ||
    l === 'svg' ||
    l === 'preview' ||
    l === 'prometheus-preview' ||
    l === 'mermaid'
  )
}

function LivePreview({ language, children, className, onOpenCanvas }) {
  const [tab, setTabState] = useState(() => parsePreviewTab(PreviewTab.PREVIEW))
  const setTab = (next) => setTabState((cur) => setPreviewTab(cur, next))
  const source = unwrapFence(children)
  const doc = useMemo(() => srcDocFor(language, source), [language, source])
  const kind = (language || 'html').toLowerCase()
  const label = kind === 'svg' ? 'SVG' : kind === 'mermaid' ? 'Mermaid' : 'HTML'
  const canvasKind = kind === 'prometheus-preview' || kind === 'preview' ? 'html' : kind

  return (
    <div className={`live-preview ${className || ''}`}>
      <div className="live-preview-bar">
        <span className="live-preview-label">
          <ChatGlyph name="eye" />
          {label} preview
        </span>
        <div className="live-preview-tabs" role="group" aria-label={`${label} preview view`}>
          <button
            type="button"
            className={tab === PreviewTab.PREVIEW ? 'is-active' : ''}
            aria-pressed={tab === PreviewTab.PREVIEW}
            onClick={() => setTab(PreviewTab.PREVIEW)}
          >
            Preview
          </button>
          <button
            type="button"
            className={tab === PreviewTab.SOURCE ? 'is-active' : ''}
            aria-pressed={tab === PreviewTab.SOURCE}
            onClick={() => setTab(PreviewTab.SOURCE)}
          >
            Source
          </button>
          {typeof onOpenCanvas === 'function' ? (
            <button
              type="button"
              className="live-preview-canvas"
              onClick={() => onOpenCanvas({ kind: canvasKind, body: source, title: `${label} canvas` })}
            >
              Open on canvas
            </button>
          ) : null}
        </div>
      </div>
      {tab === PreviewTab.SOURCE ? (
        <pre className="live-preview-source">
          <code>{source}</code>
        </pre>
      ) : (
        <div className="live-preview-viewport">
          <iframe
            className="live-preview-frame"
            title={`${label} live preview`}
            sandbox=""
            srcDoc={doc}
          />
        </div>
      )}
    </div>
  )
}

export default memo(LivePreview)
