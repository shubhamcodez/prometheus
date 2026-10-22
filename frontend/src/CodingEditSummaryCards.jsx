import { useMemo } from 'react'
import { countPatchLines, getOrBuildPatch, useLoadedWorkspaceFiles } from './workspaceReviewData'

const MINI_PREVIEW_LINES = 3

function leadingWhitespace(text) {
  return text.match(/^[ \t]*/)[0].length
}

/** Strip the indentation the preview lines share, so the narrow rail shows code instead of whitespace. */
function dedent(lines) {
  let min = Infinity
  for (const l of lines) {
    if (l.t.trim()) min = Math.min(min, leadingWhitespace(l.t))
  }
  if (!Number.isFinite(min) || min === 0) return lines
  return lines.map((l) => ({ ...l, t: l.t.slice(Math.min(min, leadingWhitespace(l.t))) }))
}

function miniDiffPreview(base, proposed, maxLines = MINI_PREVIEW_LINES) {
  const patch = getOrBuildPatch(base, proposed)
  const lines = []
  for (const h of patch.hunks || []) {
    for (const line of h.lines || []) {
      if (lines.length >= maxLines) return dedent(lines)
      const c = line[0]
      if (c !== '+' && c !== '-') continue
      lines.push({ c, t: line.slice(1) })
    }
  }
  return dedent(lines)
}

function splitPath(path) {
  const p = String(path || '').replace(/\\/g, '/')
  const i = p.lastIndexOf('/')
  return i < 0 ? { name: p, dir: '' } : { name: p.slice(i + 1), dir: p.slice(0, i) }
}

function FileIcon() {
  return (
    <svg
      className="coding-edit-card__icon"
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
      <path d="M9.25 2.25H4.5a1.25 1.25 0 0 0-1.25 1.25v9a1.25 1.25 0 0 0 1.25 1.25h7a1.25 1.25 0 0 0 1.25-1.25V5.75Z" />
      <path d="M9.25 2.25v3.5h3.5" />
    </svg>
  )
}

function statsLabel(row) {
  if (row.add === 0 && row.del === 0) return 'no line changes'
  return `${row.add} ${row.add === 1 ? 'line' : 'lines'} added, ${row.del} removed`
}

export function CodingEditSummaryCards({ session, resolveBaseContent, activePath, onSelectPath }) {
  const filesState = useLoadedWorkspaceFiles(session, resolveBaseContent)

  const rows = useMemo(() => {
    return filesState.map((f) => ({
      path: f.path,
      ...splitPath(f.path),
      ...countPatchLines(f.base, f.proposed),
      mini: miniDiffPreview(f.base, f.proposed),
    }))
  }, [filesState])

  if (!session?.files?.length) return null

  return (
    <div className="coding-edit-cards" role="group" aria-label="Proposed file changes">
      {rows.length === 0 ? (
        <div className="coding-edit-cards__loading" role="status">
          <span className="sr-only">Loading change summary…</span>
          {Array.from({ length: Math.min(3, session.files.length) }, (_, i) => (
            <span key={i} className="coding-edit-card coding-edit-card--skeleton" aria-hidden="true">
              <span className="coding-edit-card__skeleton-line" />
              <span className="coding-edit-card__skeleton-block" />
            </span>
          ))}
        </div>
      ) : (
        <ul className="coding-edit-cards__list">
          {rows.map((row) => {
            const isActive = row.path === activePath
            return (
              <li key={row.path} className="coding-edit-cards__item">
                <button
                  type="button"
                  className={`coding-edit-card${isActive ? ' coding-edit-card--active' : ''}`}
                  aria-current={isActive ? 'true' : undefined}
                  aria-label={`${row.path}: ${statsLabel(row)}`}
                  title={row.path}
                  onClick={() => onSelectPath?.(row.path)}
                >
                  <span className="coding-edit-card__head">
                    <FileIcon />
                    <span className="coding-edit-card__path">
                      <span className="coding-edit-card__name">{row.name}</span>
                      {row.dir ? <span className="coding-edit-card__dir">{row.dir}</span> : null}
                    </span>
                    <span className="coding-edit-card__stats" aria-hidden="true">
                      {row.add > 0 ? <span className="coding-edit-card__add">+{row.add}</span> : null}
                      {row.del > 0 ? <span className="coding-edit-card__del">−{row.del}</span> : null}
                      {row.add === 0 && row.del === 0 ? (
                        <span className="coding-edit-card__same">No changes</span>
                      ) : null}
                    </span>
                  </span>
                  {row.mini.length > 0 ? (
                    <span className="coding-edit-card__mini" aria-hidden="true">
                      {row.mini.map((l, i) => (
                        <span
                          key={i}
                          className={`coding-edit-card__ln ${l.c === '+' ? 'coding-edit-card__ln--add' : 'coding-edit-card__ln--del'}`}
                        >
                          <span className="coding-edit-card__mark">{l.c === '+' ? '+' : '−'}</span>
                          <span className="coding-edit-card__code">
                            {l.t.length > 120 ? `${l.t.slice(0, 117)}…` : l.t}
                          </span>
                        </span>
                      ))}
                    </span>
                  ) : null}
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
