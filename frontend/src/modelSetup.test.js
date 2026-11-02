import test from 'node:test'
import assert from 'node:assert/strict'
import {
  contextHint,
  contextWindowSummary,
  contextWindowTitle,
  formatContextTokens,
  labelWithContext,
  modelShortName,
} from './modelSetup.js'

test('modelShortName reads the configured model id', () => {
  assert.equal(modelShortName('grok-4.7'), 'Grok 4.7')
  assert.equal(modelShortName('gpt-5.4'), 'GPT-5.4')
  assert.equal(modelShortName('claude-opus-5-5'), 'Claude Opus 5.5')
  assert.equal(modelShortName('deepseek-flash'), 'DeepSeek Flash')
  assert.equal(modelShortName('glm-5.3'), 'GLM 5.3')
  assert.equal(modelShortName('kimi-k3.1-pro'), 'Kimi K3.1 Pro')
  assert.equal(modelShortName('local'), '')
})

test('formatContextTokens uses the provider window sizes', () => {
  assert.equal(formatContextTokens(1_050_000), '1.05M')
  assert.equal(formatContextTokens(1_048_576), '1.05M')
  assert.equal(formatContextTokens(1_000_000), '1M')
  assert.equal(formatContextTokens(500_000), '500k')
  assert.equal(formatContextTokens(4096), '4k')
  assert.equal(formatContextTokens(0), '')
  assert.equal(formatContextTokens(null), '')
})

test('context hints keep status beside the window', () => {
  assert.equal(contextHint(500_000, 'Needs key'), '500k · Needs key')
  assert.equal(contextHint(1_050_000, ''), '1.05M')
  assert.equal(labelWithContext('xAI (Grok)', 500_000), 'xAI (Grok) · 500k')
  assert.equal(contextWindowTitle(500_000), '500,000-token context window')
})

test('contextWindowSummary names each configured model', () => {
  const line = contextWindowSummary({
    openai: { model: 'gpt-5.4', context_tokens: 1_050_000 },
    xai: { model: 'grok-4.7', context_tokens: 500_000 },
    local: { model: 'local', context_tokens: 4096 },
  })
  assert.equal(line, 'Context windows: GPT-5.4 1.05M, Grok 4.7 500k, downloaded models 4k.')
  const withClaude = contextWindowSummary({
    openai: { model: 'gpt-5.4', context_tokens: 1_050_000 },
    xai: { model: 'grok-4.7', context_tokens: 500_000 },
    anthropic: { model: 'claude-opus-5-5', context_tokens: 1_000_000 },
    local: { model: 'local', context_tokens: 4096 },
  })
  assert.equal(
    withClaude,
    'Context windows: GPT-5.4 1.05M, Grok 4.7 500k, Claude Opus 5.5 1M, downloaded models 4k.',
  )
  const withCompat = contextWindowSummary({
    deepseek: { model: 'deepseek-flash', context_tokens: 1_048_576 },
    glm: { model: 'glm-5.3', context_tokens: 1_000_000 },
    kimi: { model: 'kimi-k3.1-pro', context_tokens: 1_048_576 },
  })
  assert.equal(withCompat, 'Context windows: DeepSeek Flash 1.05M, GLM 5.3 1M, Kimi K3.1 Pro 1.05M.')
  assert.equal(contextWindowSummary(null), '')
})
