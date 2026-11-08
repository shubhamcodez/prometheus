import assert from 'node:assert/strict'
import test from 'node:test'
import {
  CodingPreviewView,
  classifyCodingPreviewView,
  codingPreviewIsBusy,
  codingPreviewShowsEditor,
  codingPreviewShowsImage,
} from './codingPreviewLifecycle.js'
import {
  CustomAgentLoadView,
  classifyCustomAgentLoadView,
} from './customAgentEditorLifecycle.js'

test('coding preview exclusive views', () => {
  assert.equal(classifyCodingPreviewView(null), CodingPreviewView.NONE)
  assert.equal(classifyCodingPreviewView({ loading: true }), CodingPreviewView.LOADING)
  assert.equal(
    classifyCodingPreviewView({ loading: false, error: 'missing' }),
    CodingPreviewView.ERROR,
  )
  assert.equal(
    classifyCodingPreviewView({ kind: 'image', imageUrl: 'data:…' }),
    CodingPreviewView.IMAGE,
  )
  assert.equal(classifyCodingPreviewView({ kind: 'text', body: 'hi' }), CodingPreviewView.EDITOR)
  assert.equal(codingPreviewShowsEditor(CodingPreviewView.EDITOR), true)
  assert.equal(codingPreviewShowsImage(CodingPreviewView.IMAGE), true)
  assert.equal(codingPreviewIsBusy(CodingPreviewView.LOADING), true)
})

test('custom agent load exclusive views', () => {
  assert.equal(classifyCustomAgentLoadView({ agent: null, error: '' }), CustomAgentLoadView.LOADING)
  assert.equal(
    classifyCustomAgentLoadView({ agent: null, error: 'boom' }),
    CustomAgentLoadView.ERROR,
  )
  assert.equal(
    classifyCustomAgentLoadView({ agent: { name: 'A' }, error: 'stale' }),
    CustomAgentLoadView.READY,
  )
})
