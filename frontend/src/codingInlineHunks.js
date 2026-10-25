/**
 * Inline agent-proposal hunks for the Coding editor (CodeMirror 6).
 *
 * The editor document is `baseText` (what is on screen). Each hunk of base ? proposed is drawn in place:
 * removed lines get a red line background, added lines appear as a ghost block under them, and a small
 * toolbar above each hunk offers Reject / Accept. The editor document is never edited by this extension;
 * callers apply the result (see `acceptHunkText` / `rejectHunkText`) and rebuild the extensions.
 *
 *   const ext = buildInlineHunkExtensions({ baseText, proposedText, onAcceptHunk, onRejectHunk })
 *   <CodeMirror extensions={[...languageExtensionsForPath(path), ext]} />
 *
 * Hunk indices are the indices of `getOrBuildPatch(base, proposed).hunks`, the same as WorkspaceFileReview.
 */

import { applyPatch } from 'diff'
import { EditorView, Decoration, WidgetType } from '@codemirror/view'
import { Facet, StateField } from '@codemirror/state'
import { getOrBuildPatch } from './workspaceReviewData'

const EMPTY_SET = new Set()

// --- Hunk model (pure, no CodeMirror) ---------------------------------------------------------------

/**
 * @typedef {{ oldFrom: number, oldCount: number, adds: string[] }} HunkBlock
 *   `oldFrom` is the 1-based base line of the first removed line, or (when nothing is removed) the base
 *   line the added text is inserted before. A hunk can hold several blocks split by context lines.
 * @typedef {{
 *   index: number, oldStart: number, oldLines: number, newStart: number, newLines: number,
 *   add: number, del: number, label: string, blocks: HunkBlock[],
 * }} InlineHunk
 */

function hunkLabel(hunk) {
  const useNew = hunk.newLines > 0
  const start = useNew ? hunk.newStart : hunk.oldStart
  const count = useNew ? hunk.newLines : hunk.oldLines
  return count > 1 ? `Lines ${start}–${start + count - 1}` : `Line ${Math.max(1, start)}`
}

function buildBlocks(hunk) {
  const blocks = []
  let oldNo = hunk.oldLines === 0 ? hunk.oldStart + 1 : hunk.oldStart
  let cur = null
  for (const line of hunk.lines || []) {
    const c = line[0]
    if (c === '\\') continue
    if (c === '-' || c === '+') {
      if (!cur) {
        cur = { oldFrom: oldNo, oldCount: 0, adds: [] }
        blocks.push(cur)
      }
      if (c === '-') {
        cur.oldCount += 1
        oldNo += 1
      } else cur.adds.push(line.slice(1))
    } else {
      cur = null
      oldNo += 1
    }
  }
  return blocks
}

/** Hunks of base ? proposed with line ranges and change blocks (cached through getOrBuildPatch). */
export function computeInlineHunks(baseText, proposedText) {
  const patch = getOrBuildPatch(baseText ?? '', proposedText ?? '')
  return (patch.hunks || []).map((h, index) => {
    let add = 0
    let del = 0
    for (const line of h.lines || []) {
      if (line[0] === '+') add += 1
      else if (line[0] === '-') del += 1
    }
    return {
      index,
      oldStart: h.oldStart,
      oldLines: h.oldLines,
      newStart: h.newStart,
      newLines: h.newLines,
      add,
      del,
      label: hunkLabel(h),
      blocks: buildBlocks(h),
    }
  })
}

/**
 * Apply only the listed hunks of base ? proposed to base. Same rules as WorkspaceFileReview:
 * none ? base, all ? proposed, otherwise a filtered patch; null when the hunks conflict.
 */
export function mergeWithAcceptedHunks(base, proposed, acceptedHunkIndices) {
  const patch = getOrBuildPatch(base, proposed)
  const all = patch.hunks || []
  if (all.length === 0) return (proposed ?? '') === (base ?? '') ? base : proposed
  const set = new Set(acceptedHunkIndices)
  const picked = all.filter((_, i) => set.has(i))
  if (picked.length === 0) return base ?? ''
  if (picked.length === all.length) return proposed ?? ''
  try {
    const out = applyPatch(base ?? '', { ...patch, hunks: picked })
    return typeof out === 'string' ? out : null
  } catch {
    return null
  }
}

/** New editor text after accepting one hunk (base + that hunk). null when it cannot be applied. */
export function acceptHunkText(base, proposed, index) {
  return mergeWithAcceptedHunks(base, proposed, [index])
}

/**
 * New proposed text after rejecting one hunk (base + every other hunk). The editor text does not change.
 * null when the remaining hunks cannot be applied; equals base when no other hunk is left.
 */
export function rejectHunkText(base, proposed, index) {
  const n = getOrBuildPatch(base, proposed).hunks?.length ?? 0
  const rest = []
  for (let i = 0; i < n; i += 1) if (i !== index) rest.push(i)
  return mergeWithAcceptedHunks(base, proposed, rest)
}

// --- CodeMirror extension ----------------------------------------------------------------------------

const inlineHunkConfig = Facet.define({
  combine: (values) => (values.length ? values[values.length - 1] : null),
})

class HunkToolbarWidget extends WidgetType {
  constructor(hunk, total, kept) {
    super()
    this.hunk = hunk
    this.total = total
    this.kept = kept
  }

  eq(other) {
    return (
      other.hunk.index === this.hunk.index &&
      other.hunk.label === this.hunk.label &&
      other.hunk.add === this.hunk.add &&
      other.hunk.del === this.hunk.del &&
      other.total === this.total &&
      other.kept === this.kept
    )
  }

  toDOM(view) {
    const { hunk, total, kept } = this
    const root = document.createElement('div')
    root.className = `cm-inline-hunk-toolbar${kept ? ' cm-inline-hunk-toolbar--kept' : ''}`
    root.setAttribute('role', 'group')
    root.setAttribute('aria-label', `Proposed change ${hunk.index + 1} of ${total}`)

    const meta = document.createElement('span')
    meta.className = 'cm-inline-hunk-toolbar__meta'
    meta.textContent = total > 1 ? `Change ${hunk.index + 1} of ${total} · ${hunk.label}` : hunk.label
    root.appendChild(meta)

    const stats = document.createElement('span')
    stats.className = 'cm-inline-hunk-toolbar__stats'
    if (hunk.add) {
      const a = document.createElement('span')
      a.className = 'cm-inline-hunk-toolbar__add'
      a.textContent = `+${hunk.add}`
      stats.appendChild(a)
    }
    if (hunk.del) {
      const d = document.createElement('span')
      d.className = 'cm-inline-hunk-toolbar__del'
      d.textContent = `-${hunk.del}`
      stats.appendChild(d)
    }
    root.appendChild(stats)

    const actions = document.createElement('span')
    actions.className = 'cm-inline-hunk-toolbar__actions'
    const mk = (label, cls, title, run) => {
      const b = document.createElement('button')
      b.type = 'button'
      b.className = `cm-inline-hunk-btn ${cls}`
      b.textContent = label
      b.title = title
      // Keep editor focus and selection while clicking.
      b.addEventListener('mousedown', (e) => e.preventDefault())
      b.addEventListener('click', (e) => {
        e.preventDefault()
        e.stopPropagation()
        const cfg = view.state.facet(inlineHunkConfig)
        run(cfg, hunk.index)
      })
      return b
    }
    actions.appendChild(
      mk('Reject', 'cm-inline-hunk-btn--reject', 'Drop this proposed change', (cfg, i) => cfg?.onRejectHunk?.(i)),
    )
    actions.appendChild(
      mk('Accept', 'cm-inline-hunk-btn--accept', 'Apply this proposed change', (cfg, i) => cfg?.onAcceptHunk?.(i)),
    )
    root.appendChild(actions)
    return root
  }

  ignoreEvent() {
    return true
  }
}

class HunkAddedWidget extends WidgetType {
  constructor(lines, kept) {
    super()
    this.lines = lines
    this.kept = kept
  }

  eq(other) {
    return (
      other.kept === this.kept &&
      other.lines.length === this.lines.length &&
      other.lines.every((l, i) => l === this.lines[i])
    )
  }

  toDOM() {
    const root = document.createElement('div')
    root.className = `cm-inline-hunk-added${this.kept ? ' cm-inline-hunk-added--kept' : ''}`
    root.setAttribute('aria-label', 'Proposed addition')
    for (const text of this.lines) {
      const row = document.createElement('div')
      row.className = 'cm-inline-hunk-added__line'
      const mark = document.createElement('span')
      mark.className = 'cm-inline-hunk-added__mark'
      mark.setAttribute('aria-hidden', 'true')
      mark.textContent = '+'
      const code = document.createElement('span')
      code.className = 'cm-inline-hunk-added__code'
      // Empty lines still need height.
      code.textContent = text === '' ? '\u200b' : text
      row.append(mark, code)
      root.appendChild(row)
    }
    return root
  }

  ignoreEvent() {
    return true
  }

  get estimatedHeight() {
    return this.lines.length * 18
  }
}

const delLine = Decoration.line({ class: 'cm-inline-hunk-del' })
const delLineKept = Decoration.line({ class: 'cm-inline-hunk-del cm-inline-hunk-del--kept' })

/** Build decorations + a hunk-index ? document-position table for the focus helper. */
function buildModel(state, cfg) {
  const doc = state.doc
  const n = doc.lines
  const rejected = cfg.rejectedIndices || EMPTY_SET
  const accepted = cfg.acceptedIndices || EMPTY_SET
  const total = cfg.hunks.length
  /** @type {{ from: number, side: number, deco: Decoration }[]} */
  const items = []
  const anchors = new Map()
  const lineAt = (no) => doc.line(Math.min(Math.max(1, no), n))

  for (const hunk of cfg.hunks) {
    if (rejected.has(hunk.index)) continue
    const kept = accepted.has(hunk.index)
    hunk.blocks.forEach((block, bi) => {
      let toolbarPos
      let toolbarSide
      let addPos
      let addSide
      if (block.oldCount > 0) {
        const first = lineAt(block.oldFrom)
        const last = lineAt(block.oldFrom + block.oldCount - 1)
        for (let no = first.number; no <= last.number; no += 1) {
          items.push({ from: doc.line(no).from, side: -10, deco: kept ? delLineKept : delLine })
        }
        toolbarPos = first.from
        toolbarSide = -2
        addPos = last.to
        addSide = 1
      } else if (block.oldFrom <= n) {
        const at = lineAt(block.oldFrom)
        toolbarPos = at.from
        toolbarSide = -2
        addPos = at.from
        addSide = -1
      } else {
        toolbarPos = doc.length
        toolbarSide = 1
        addPos = doc.length
        addSide = 2
      }
      if (bi === 0) {
        items.push({
          from: toolbarPos,
          side: toolbarSide,
          deco: Decoration.widget({ widget: new HunkToolbarWidget(hunk, total, kept), block: true, side: toolbarSide }),
        })
        anchors.set(hunk.index, toolbarPos)
      }
      if (block.adds.length) {
        items.push({
          from: addPos,
          side: addSide,
          deco: Decoration.widget({ widget: new HunkAddedWidget(block.adds, kept), block: true, side: addSide }),
        })
      }
    })
  }

  // Decoration.set sorts by position and start side (block-before < line < block-after).
  return { decorations: Decoration.set(items.map((it) => it.deco.range(it.from)), true), anchors }
}

const inlineHunkField = StateField.define({
  create(state) {
    const cfg = state.facet(inlineHunkConfig)
    return cfg ? { cfg, ...buildModel(state, cfg) } : { cfg: null, decorations: Decoration.none, anchors: new Map() }
  },
  update(value, tr) {
    const cfg = tr.state.facet(inlineHunkConfig)
    if (cfg !== value.cfg) {
      return cfg ? { cfg, ...buildModel(tr.state, cfg) } : { cfg: null, decorations: Decoration.none, anchors: new Map() }
    }
    if (!tr.docChanged) return value
    const anchors = new Map()
    for (const [i, pos] of value.anchors) anchors.set(i, tr.changes.mapPos(pos, 1))
    return { cfg, decorations: value.decorations.map(tr.changes), anchors }
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.decorations),
})

const inlineHunkTheme = EditorView.baseTheme({
  '.cm-inline-hunk-del': {
    backgroundColor: 'var(--diff-del-bg, rgba(240, 119, 106, 0.14))',
    boxShadow: 'inset 2px 0 0 var(--diff-del-text, var(--danger, #e5534b))',
  },
  '.cm-inline-hunk-del--kept': { opacity: 0.55 },
  '.cm-inline-hunk-added': {
    background: 'var(--diff-add-bg, rgba(92, 201, 142, 0.14))',
    boxShadow: 'inset 2px 0 0 var(--diff-add-text, var(--success, #3fb26b))',
    color: 'var(--diff-add-text, var(--code-text))',
    fontFamily: 'var(--font-mono)',
    opacity: 0.92,
  },
  '.cm-inline-hunk-added--kept': { opacity: 1 },
  '.cm-inline-hunk-added__line': {
    display: 'flex',
    minHeight: 'calc(var(--editor-font-size, 0.75rem) * var(--editor-line-height, 1.5))',
    lineHeight: 'var(--editor-line-height, 1.5)',
    whiteSpace: 'pre',
    fontStyle: 'italic',
  },
  '.cm-inline-hunk-added__mark': { flex: '0 0 1.6ch', paddingLeft: '4px', userSelect: 'none', opacity: 0.7 },
  '.cm-inline-hunk-added__code': { flex: '1 1 auto' },
  '.cm-inline-hunk-toolbar': {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    minHeight: '22px',
    padding: '1px 8px',
    fontFamily: 'var(--font-ui, system-ui, sans-serif)',
    fontSize: '0.6875rem',
    color: 'var(--text-secondary, inherit)',
    background: 'var(--bg-surface, transparent)',
    borderTop: '1px solid var(--border-subtle, transparent)',
    borderBottom: '1px solid var(--border-subtle, transparent)',
  },
  '.cm-inline-hunk-toolbar--kept': { opacity: 0.75 },
  '.cm-inline-hunk-toolbar__meta': { flex: '1 1 auto', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' },
  '.cm-inline-hunk-toolbar__stats': { display: 'inline-flex', gap: '6px', fontVariantNumeric: 'tabular-nums' },
  '.cm-inline-hunk-toolbar__add': { color: 'var(--success-text, var(--diff-add-text))' },
  '.cm-inline-hunk-toolbar__del': { color: 'var(--danger-text, var(--diff-del-text))' },
  '.cm-inline-hunk-toolbar__actions': { display: 'inline-flex', gap: '4px' },
  '.cm-inline-hunk-btn': {
    font: 'inherit',
    lineHeight: 1.4,
    padding: '1px 8px',
    borderRadius: 'var(--radius-sm, 4px)',
    border: '1px solid var(--border, currentColor)',
    background: 'transparent',
    color: 'var(--text-primary, inherit)',
    cursor: 'pointer',
  },
  '.cm-inline-hunk-btn:hover': { background: 'var(--bg-hover, rgba(128,128,128,0.15))' },
  '.cm-inline-hunk-btn--accept': {
    background: 'var(--success-soft, rgba(63,178,107,0.18))',
    color: 'var(--success-text, inherit)',
    borderColor: 'transparent',
  },
  '.cm-inline-hunk-btn--reject': { color: 'var(--danger-text, inherit)' },
})

/**
 * CodeMirror extension that draws the proposal as inline hunks over a document equal to `baseText`.
 * Rebuild (new array identity) when baseText, proposedText or the index sets change.
 *
 * @param {{
 *   baseText: string, proposedText: string,
 *   onAcceptHunk?: (index: number) => void, onRejectHunk?: (index: number) => void,
 *   acceptedIndices?: Iterable<number>,  // kept: shown solid, still pending apply
 *   rejectedIndices?: Iterable<number>,  // hidden
 * }} opts
 */
export function buildInlineHunkExtensions({
  baseText,
  proposedText,
  onAcceptHunk,
  onRejectHunk,
  acceptedIndices,
  rejectedIndices,
} = {}) {
  const hunks = computeInlineHunks(baseText, proposedText)
  if (hunks.length === 0) return []
  return [
    inlineHunkConfig.of({
      hunks,
      onAcceptHunk,
      onRejectHunk,
      acceptedIndices: acceptedIndices ? new Set(acceptedIndices) : EMPTY_SET,
      rejectedIndices: rejectedIndices ? new Set(rejectedIndices) : EMPTY_SET,
    }),
    inlineHunkField,
    inlineHunkTheme,
  ]
}

/** Scroll the editor to a hunk (e.g. from the hunk bar's previous/next). Returns false when not shown. */
export function focusInlineHunk(view, index) {
  const model = view?.state.field(inlineHunkField, false)
  const pos = model?.anchors.get(index)
  if (pos == null) return false
  view.dispatch({ effects: EditorView.scrollIntoView(pos, { y: 'center' }) })
  return true
}
