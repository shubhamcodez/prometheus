/**
 * Coding / chat file-preview exclusive view
 * (none | loading | error | image | editor).
 */

export const CodingPreviewView = Object.freeze({
  NONE: 'none',
  LOADING: 'loading',
  ERROR: 'error',
  IMAGE: 'image',
  EDITOR: 'editor',
})

export function classifyCodingPreviewView(preview) {
  if (!preview) return CodingPreviewView.NONE
  if (preview.loading) return CodingPreviewView.LOADING
  if (preview.error) return CodingPreviewView.ERROR
  if (preview.kind === 'image') return CodingPreviewView.IMAGE
  return CodingPreviewView.EDITOR
}

export function codingPreviewShowsEditor(view) {
  return view === CodingPreviewView.EDITOR
}

export function codingPreviewShowsImage(view) {
  return view === CodingPreviewView.IMAGE
}

export function codingPreviewIsBusy(view) {
  return view === CodingPreviewView.LOADING || view === CodingPreviewView.ERROR
}
