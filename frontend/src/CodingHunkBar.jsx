import { useMemo, useState } from 'react'
import { computeInlineHunks } from './codingInlineHunks'
import { Icon } from './icons'

function baseName(path) {
  const p = String(path || '').replace(/\\/g, '/')
  return p.slice(p.lastIndexOf('/') + 1)
}

/**
 * Compact per-hunk Accept / Reject for the ACTIVE file's pending agent edit.
 * Sits above or below the editor. The same hunk indices are drawn inline by `buildInlineHunkExtensions`.
 *
 * Props: path, baseText, proposedText, onAcceptHunk(index), onRejectHunk(index), onAcceptFile(), onRejectFile().
 * Optional: busy, focusIndex + onFocusIndexChange (controlled current hunk; lets the host scroll the editor
 * with `focusInlineHunk(view, index)`), className.
 */
export function CodingHunkBar({
  path,
  baseText,
  proposedText,
  onAcceptHunk,
  onRejectHunk,
  onAcceptFile,
  onRejectFile,
  busy = false,
  focusIndex,
  onFocusIndexChange,
  className = '',
}) {
  const hunks = useMemo(() => computeInlineHunks(baseText, proposedText), [baseText, proposedText])
  // Uncontrolled index is remembered per path, so switching files starts at the first change.
  const [internal, setInternal] = useState({ path: null, index: 0 })
  const controlled = focusIndex !== undefined
  const raw = controlled ? focusIndex : internal.path === path ? internal.index : 0
  const current = Math.min(Math.max(0, raw), Math.max(0, hunks.length - 1))

  const setCurrent = (next) => {
    const n = Math.min(Math.max(0, next), Math.max(0, hunks.length - 1))
    if (!controlled) setInternal({ path, index: n })
    onFocusIndexChange?.(n)
  }

  if (!path) return null
  const hunk = hunks[current]
  const adds = hunks.reduce((s, h) => s + h.add, 0)
  const dels = hunks.reduce((s, h) => s + h.del, 0)
  const word = hunks.length === 1 ? 'change' : 'changes'

  return (
    <div
      className={`coding-hunk-bar${className ? ` ${className}` : ''}`}
      role="group"
      aria-label={`Proposed changes to ${baseName(path)}`}
    >
      <span className="coding-hunk-bar__file" title={path}>
        <Icon name="file" className="coding-hunk-bar__icon" />
        <span className="coding-hunk-bar__name">{baseName(path)}</span>
      </span>
      <span className="coding-hunk-bar__stats" aria-hidden="true">
        {adds > 0 ? <span className="coding-hunk-bar__add">+{adds}</span> : null}
        {dels > 0 ? <span className="coding-hunk-bar__del">−{dels}</span> : null}
      </span>

      {hunk ? (
        <div className="coding-hunk-bar__hunk" role="group" aria-label="Current change">
          <button
            type="button"
            className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
            disabled={current <= 0}
            onClick={() => setCurrent(current - 1)}
            aria-label="Previous change"
            title="Previous change"
          >
            <Icon name="chevronUp" />
          </button>
          <span className="coding-hunk-bar__count" title={hunk.label}>
            {current + 1} of {hunks.length} {word}
          </span>
          <button
            type="button"
            className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
            disabled={current >= hunks.length - 1}
            onClick={() => setCurrent(current + 1)}
            aria-label="Next change"
            title="Next change"
          >
            <Icon name="chevronDown" />
          </button>
          <button
            type="button"
            className="ui-btn ui-btn--ghost ui-btn--sm"
            disabled={busy}
            onClick={() => onRejectHunk?.(hunk.index)}
            title={`Drop this change (${hunk.label})`}
          >
            <Icon name="undo" />
            Reject
          </button>
          <button
            type="button"
            className="ui-btn ui-btn--soft ui-btn--sm"
            disabled={busy}
            onClick={() => onAcceptHunk?.(hunk.index)}
            title={`Apply this change (${hunk.label})`}
          >
            <Icon name="check" />
            Accept
          </button>
        </div>
      ) : (
        <span className="coding-hunk-bar__count">No line changes</span>
      )}

      <div className="coding-hunk-bar__file-actions">
        <button
          type="button"
          className="ui-btn ui-btn--sm"
          disabled={busy}
          onClick={() => onRejectFile?.()}
          title="Drop every proposed change to this file"
        >
          Reject file
        </button>
        <button
          type="button"
          className="ui-btn ui-btn--sm ui-btn--primary"
          disabled={busy}
          onClick={() => onAcceptFile?.()}
          title="Apply every proposed change to this file"
        >
          <Icon name="check" />
          Accept file
        </button>
      </div>
    </div>
  )
}
