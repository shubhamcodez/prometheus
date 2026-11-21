import { Annotation, Prec, StateEffect, StateField } from '@codemirror/state'
import { Decoration, EditorView, ViewPlugin, WidgetType, keymap } from '@codemirror/view'

export const GHOST_COMPLETE_STORAGE_KEY = 'prometheus-ghost-complete'
export const GHOST_COMPLETE_DEBOUNCE_MS = 300
const MAX_PREFIX_CHARS = 6000
const MAX_SUFFIX_CHARS = 2000

/**
 * A completion may be inserted only for the same generation, cursor, and document
 * that were current when the request was sent.
 */
export function acceptGhostCompletion({
  sentVersion,
  currentVersion,
  sentHead,
  currentHead,
  sentDocLength,
  currentDocLength,
  text,
}) {
  if (!text) return false
  if (sentVersion !== currentVersion) return false
  if (sentHead !== currentHead) return false
  if (sentDocLength !== currentDocLength) return false
  return true
}

/** Ghost completion is on unless the stored value is exactly '0'. */
export function readGhostCompleteEnabled() {
  try {
    return localStorage.getItem(GHOST_COMPLETE_STORAGE_KEY) !== '0'
  } catch {
    return true
  }
}

export function setGhostCompleteEnabled(on) {
  try {
    localStorage.setItem(GHOST_COMPLETE_STORAGE_KEY, on ? '1' : '0')
  } catch {
    /* ignore */
  }
  try {
    window.dispatchEvent(new CustomEvent('prometheus-ghost-complete', { detail: Boolean(on) }))
  } catch {
    /* ignore */
  }
}

const setGhost = StateEffect.define()
const acceptAnnotation = Annotation.define()

class GhostWidget extends WidgetType {
  constructor(text) {
    super()
    this.text = text
  }

  eq(other) {
    return other.text === this.text
  }

  toDOM() {
    const el = document.createElement('span')
    el.className = 'cm-ghost-complete'
    el.textContent = this.text
    el.setAttribute('aria-hidden', 'true')
    return el
  }

  ignoreEvent() {
    return true
  }
}

/** { pos, text } | null. Cleared on any doc or selection change unless the same transaction sets it. */
const ghostField = StateField.define({
  create: () => null,
  update(value, tr) {
    for (const e of tr.effects) {
      if (e.is(setGhost)) return e.value
    }
    if (value && (tr.docChanged || tr.selection)) return null
    return value
  },
  provide: (f) =>
    EditorView.decorations.from(f, (g) =>
      g && g.text
        ? Decoration.set([Decoration.widget({ widget: new GhostWidget(g.text), side: 1 }).range(g.pos)])
        : Decoration.none,
    ),
})

const ghostTheme = EditorView.baseTheme({
  '.cm-ghost-complete': {
    color: 'rgba(128, 128, 128, 0.65)',
    whiteSpace: 'pre',
    pointerEvents: 'none',
    userSelect: 'none',
  },
})

function isEnabled(enabled) {
  try {
    return typeof enabled === 'function' ? Boolean(enabled()) : enabled !== false
  } catch {
    return false
  }
}

/**
 * CodeMirror ghost completion.
 * @param {{
 *   enabled?: boolean | (() => boolean),
 *   getContext?: () => ({ path?: string, language?: string } | null | undefined),
 *   fetchComplete: (prefix: string, suffix: string, opts: { signal: AbortSignal, path?: string, language?: string }) => Promise<string | { ok?: boolean, completion?: string } | null | undefined>,
 * }} options
 */
export function createGhostCompleteExtension({ enabled = true, getContext, fetchComplete } = {}) {
  const plugin = ViewPlugin.fromClass(
    class {
      constructor(view) {
        this.view = view
        this.timer = null
        this.controller = null
        this.version = 0
      }

      cancel() {
        this.version += 1
        if (this.timer) {
          clearTimeout(this.timer)
          this.timer = null
        }
        if (this.controller) {
          this.controller.abort()
          this.controller = null
        }
      }

      update(update) {
        if (!update.docChanged) return
        // New keystroke: drop the pending timer and any in-flight request.
        this.cancel()
        if (update.transactions.some((tr) => tr.annotation(acceptAnnotation))) return
        if (!isEnabled(enabled) || typeof fetchComplete !== 'function') return
        if (update.state.readOnly) return
        const myVersion = this.version
        this.timer = setTimeout(() => {
          this.timer = null
          this.run(myVersion)
        }, GHOST_COMPLETE_DEBOUNCE_MS)
      }

      async run(myVersion) {
        const view = this.view
        const sel = view.state.selection.main
        if (!sel.empty) return
        const doc = view.state.doc
        const head = sel.head
        const prefix = doc.sliceString(Math.max(0, head - MAX_PREFIX_CHARS), head)
        if (!prefix.trim()) return
        const suffix = doc.sliceString(head, Math.min(doc.length, head + MAX_SUFFIX_CHARS))
        const sentDocLength = doc.length
        let ctx = {}
        try {
          ctx = (getContext && getContext()) || {}
        } catch {
          ctx = {}
        }
        const controller = new AbortController()
        this.controller = controller
        try {
          const res = await fetchComplete(prefix, suffix, {
            signal: controller.signal,
            path: ctx.path,
            language: ctx.language,
          })
          const text = typeof res === 'string' ? res : res && res.ok !== false ? res.completion : ''
          const current = view.state
          if (
            controller.signal.aborted ||
            !acceptGhostCompletion({
              sentVersion: myVersion,
              currentVersion: this.version,
              sentHead: head,
              currentHead: current.selection.main.head,
              sentDocLength,
              currentDocLength: current.doc.length,
              text,
            })
          ) {
            return
          }
          view.dispatch({ effects: setGhost.of({ pos: head, text }) })
        } catch {
          /* aborted or network error: no ghost */
        } finally {
          if (this.controller === controller) this.controller = null
        }
      }

      destroy() {
        this.cancel()
      }
    },
  )

  const accept = (view) => {
    const g = view.state.field(ghostField, false)
    if (!g || !g.text) return false
    view.dispatch({
      changes: { from: g.pos, insert: g.text },
      selection: { anchor: g.pos + g.text.length },
      annotations: acceptAnnotation.of(true),
      userEvent: 'input.complete',
    })
    return true
  }

  const dismiss = (view) => {
    const g = view.state.field(ghostField, false)
    if (!g || !g.text) return false
    view.dispatch({ effects: setGhost.of(null) })
    return true
  }

  return [
    ghostField,
    ghostTheme,
    plugin,
    Prec.highest(
      keymap.of([
        { key: 'Tab', run: accept },
        { key: 'Escape', run: dismiss },
      ]),
    ),
  ]
}
