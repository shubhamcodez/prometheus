/**
 * CodeMirror 6 language + theme helpers for the project file preview editor.
 * @see https://codemirror.net/
 * @see https://github.com/uiwjs/react-codemirror
 */

import { html } from '@codemirror/lang-html'
import { css } from '@codemirror/lang-css'
import { javascript } from '@codemirror/lang-javascript'
import { python } from '@codemirror/lang-python'
import { HighlightStyle, syntaxHighlighting } from '@codemirror/language'
import { EditorView } from '@codemirror/view'
import { tags as t } from '@lezer/highlight'

const LANG_HTML = [html()]
const LANG_CSS = [css()]
const LANG_TSX = [javascript({ jsx: true, typescript: true })]
const LANG_TS = [javascript({ typescript: true })]
const LANG_JSX = [javascript({ jsx: true })]
const LANG_JS = [javascript()]
const LANG_PY = [python()]
const LANG_NONE = []

/** Lezer-based highlighting for paths we recognize; empty → plain text (no highlighting). */
export function languageExtensionsForPath(relPath) {
  const base = (String(relPath).split(/[/\\]/).pop() || '').toLowerCase()
  if (base.endsWith('.html') || base.endsWith('.htm')) return LANG_HTML
  if (base.endsWith('.css')) return LANG_CSS
  if (base.endsWith('.tsx')) return LANG_TSX
  if (base.endsWith('.ts')) return LANG_TS
  if (base.endsWith('.jsx')) return LANG_JSX
  if (base.endsWith('.js') || base.endsWith('.mjs') || base.endsWith('.cjs')) return LANG_JS
  if (base.endsWith('.py') || base.endsWith('.pyw')) return LANG_PY
  return LANG_NONE
}

const mix = (color, pct) => `color-mix(in srgb, ${color} ${pct}%, transparent)`

/*
 * Editor chrome from theme.css tokens, so every app theme (and live theme switches) restyle the editor.
 * App.jsx draws its own line-number column beside the editor: font size and line height come from the
 * same --editor-* variables (coding.css), and .cm-content keeps CodeMirror's default 4px vertical padding,
 * which that column's top padding matches.
 */
const chromeSpec = {
  '&': {
    backgroundColor: 'var(--code-bg)',
    color: 'var(--code-text)',
  },
  '&.cm-focused': {
    outline: 'none',
  },
  '.cm-scroller': {
    fontFamily: 'var(--font-mono)',
    fontSize: 'var(--editor-font-size, 0.75rem)',
    lineHeight: 'var(--editor-line-height, 1.5)',
  },
  '.cm-content': {
    caretColor: 'var(--accent)',
  },
  '.cm-line': {
    padding: '0 0.75rem',
  },
  '.cm-cursor, .cm-dropCursor': {
    borderLeftColor: 'var(--accent)',
    borderLeftWidth: '2px',
  },
  '&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection':
    {
      backgroundColor: 'var(--selection-bg)',
    },
  '.cm-activeLine': {
    backgroundColor: 'var(--bg-hover)',
  },
  '.cm-gutters': {
    backgroundColor: 'var(--code-bg)',
    color: 'var(--text-muted)',
    border: 'none',
  },
  '.cm-activeLineGutter': {
    backgroundColor: 'var(--bg-hover)',
    color: 'var(--text-secondary)',
  },
  '.cm-selectionMatch': {
    backgroundColor: mix('var(--accent)', 14),
  },
  '&.cm-focused .cm-matchingBracket': {
    backgroundColor: mix('var(--accent)', 18),
    outline: `1px solid ${mix('var(--accent)', 45)}`,
  },
  '&.cm-focused .cm-nonmatchingBracket': {
    backgroundColor: 'var(--danger-soft)',
    color: 'var(--danger-text)',
  },
  '.cm-searchMatch': {
    backgroundColor: mix('var(--warning)', 26),
    outline: `1px solid ${mix('var(--warning)', 55)}`,
  },
  '.cm-searchMatch.cm-searchMatch-selected': {
    backgroundColor: mix('var(--warning)', 45),
  },
  '.cm-foldPlaceholder': {
    backgroundColor: 'var(--bg-surface-2)',
    border: '1px solid var(--border)',
    color: 'var(--text-muted)',
  },
  '.cm-panels': {
    backgroundColor: 'var(--bg-surface)',
    color: 'var(--text-primary)',
    fontFamily: 'var(--font-sans)',
  },
  '.cm-panels.cm-panels-top': {
    borderBottom: '1px solid var(--border-subtle)',
  },
  '.cm-panels.cm-panels-bottom': {
    borderTop: '1px solid var(--border-subtle)',
  },
  '.cm-textfield': {
    backgroundColor: 'var(--bg-input)',
    border: '1px solid var(--border)',
    borderRadius: 'var(--radius-sm)',
    color: 'var(--text-primary)',
  },
  '.cm-textfield:focus': {
    outline: 'none',
    borderColor: 'var(--accent)',
    boxShadow: 'var(--focus-ring)',
  },
  '.cm-button': {
    backgroundColor: 'var(--bg-surface)',
    backgroundImage: 'none',
    border: '1px solid var(--border)',
    borderRadius: 'var(--radius-sm)',
    color: 'var(--text-primary)',
  },
  '.cm-button:hover': {
    backgroundColor: 'var(--bg-hover)',
  },
  '.cm-button:active': {
    backgroundColor: 'var(--bg-active)',
    backgroundImage: 'none',
  },
  '.cm-tooltip': {
    backgroundColor: 'var(--bg-surface)',
    color: 'var(--text-primary)',
    border: '1px solid var(--border)',
    borderRadius: 'var(--radius-md)',
    boxShadow: 'var(--shadow-md)',
    overflow: 'hidden',
  },
  '.cm-tooltip .cm-tooltip-arrow:before': {
    borderTopColor: 'var(--border)',
    borderBottomColor: 'var(--border)',
  },
  '.cm-tooltip .cm-tooltip-arrow:after': {
    borderTopColor: 'var(--bg-surface)',
    borderBottomColor: 'var(--bg-surface)',
  },
  '.cm-tooltip-autocomplete > ul': {
    fontFamily: 'var(--font-mono)',
  },
  '.cm-tooltip-autocomplete > ul > li[aria-selected]': {
    backgroundColor: 'var(--accent-soft)',
    color: 'var(--accent-text)',
  },
  '.cm-completionMatchedText': {
    color: 'var(--accent-strong)',
    textDecoration: 'none',
    fontWeight: 'var(--weight-semibold)',
  },
  '.cm-completionDetail': {
    color: 'var(--text-muted)',
  },
}

/** Syntax colors from the --syn-* tokens. */
const appHighlightStyle = HighlightStyle.define([
  {
    tag: [t.keyword, t.controlKeyword, t.moduleKeyword, t.operatorKeyword, t.definitionKeyword, t.modifier, t.self],
    color: 'var(--syn-keyword)',
  },
  { tag: [t.string, t.special(t.string), t.docString, t.character, t.attributeValue], color: 'var(--syn-string)' },
  { tag: [t.regexp, t.escape], color: 'var(--syn-operator)' },
  {
    tag: [t.number, t.integer, t.float, t.bool, t.null, t.atom, t.unit, t.color, t.constant(t.name)],
    color: 'var(--syn-number)',
  },
  { tag: [t.comment, t.lineComment, t.blockComment, t.docComment], color: 'var(--syn-comment)', fontStyle: 'italic' },
  {
    tag: [
      t.function(t.variableName),
      t.function(t.propertyName),
      t.function(t.definition(t.variableName)),
      t.macroName,
    ],
    color: 'var(--syn-function)',
  },
  { tag: [t.typeName, t.className, t.namespace, t.definition(t.typeName)], color: 'var(--syn-type)' },
  { tag: [t.variableName, t.definition(t.variableName), t.labelName], color: 'var(--syn-variable)' },
  { tag: [t.special(t.variableName), t.standard(t.variableName)], color: 'var(--syn-keyword)' },
  { tag: [t.propertyName, t.definition(t.propertyName)], color: 'var(--syn-property)' },
  {
    tag: [
      t.operator,
      t.derefOperator,
      t.arithmeticOperator,
      t.logicOperator,
      t.bitwiseOperator,
      t.compareOperator,
      t.updateOperator,
      t.definitionOperator,
      t.typeOperator,
      t.controlOperator,
    ],
    color: 'var(--syn-operator)',
  },
  { tag: [t.tagName, t.special(t.tagName)], color: 'var(--syn-tag)' },
  { tag: t.attributeName, color: 'var(--syn-attr)' },
  {
    tag: [t.punctuation, t.separator, t.bracket, t.angleBracket, t.paren, t.brace, t.squareBracket],
    color: 'var(--syn-punct)',
  },
  { tag: [t.meta, t.annotation, t.processingInstruction, t.documentMeta], color: 'var(--syn-comment)' },
  { tag: [t.link, t.url], color: 'var(--accent-strong)', textDecoration: 'underline' },
  { tag: t.heading, color: 'var(--syn-keyword)', fontWeight: 'var(--weight-semibold)' },
  { tag: t.emphasis, fontStyle: 'italic' },
  { tag: t.strong, fontWeight: 'var(--weight-semibold)' },
  { tag: t.strikethrough, textDecoration: 'line-through' },
  { tag: t.inserted, color: 'var(--diff-add-text)' },
  { tag: t.deleted, color: 'var(--diff-del-text)' },
  { tag: t.invalid, color: 'var(--danger-text)' },
])

const appHighlighting = syntaxHighlighting(appHighlightStyle)

const LIGHT_EXTENSIONS = [EditorView.theme(chromeSpec, { dark: false }), appHighlighting]
const DARK_EXTENSIONS = [EditorView.theme(chromeSpec, { dark: true }), appHighlighting]

/** Theme-token chrome + syntax colors; `dark` only tells CodeMirror's base theme which defaults to use. */
export function themeExtensionsForScheme(colorScheme) {
  return colorScheme === 'dark' ? DARK_EXTENSIONS : LIGHT_EXTENSIONS
}
