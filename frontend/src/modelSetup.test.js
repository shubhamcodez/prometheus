import test from 'node:test'
import assert from 'node:assert/strict'
import {
  catalogFitLabel,
  contextHint,
  contextWindowSummary,
  contextWindowTitle,
  formatContextTokens,
  inferenceBudgetLine,
  labelWithContext,
  localContextForDisplay,
  modelShortName,
  suggestedContextSuffix,
  withLocalContext,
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

test('inferenceBudgetLine states the cpu plan without a gpu or a speed', () => {
  const cpu = inferenceBudgetLine({
    device: 'cpu',
    runtime: 'llama.cpp-cpu',
    context_tokens: 8192,
    max_concurrent_local_slots: 1,
    headroom_mb: 4096,
    notes: 'Profile cpu_only. Context cap: 8192. Sequences: 1.',
    reliable: true,
  })
  assert.equal(cpu, 'cpu · context cap 8192 · 1 slot · Profile cpu_only. Context cap: 8192. Sequences: 1.')
  assert.doesNotMatch(cpu, /gpu is active|gpu in use|using the gpu|tokens\/sec|tok\/s/i)
  assert.equal(/^gpu\b/i.test(cpu), false)

  const failed = inferenceBudgetLine({
    device: 'cpu',
    runtime: 'llama.cpp-cpu',
    context_tokens: 2048,
    max_concurrent_local_slots: 1,
    headroom_mb: 4096,
    notes: 'Probe failed. One CPU sequence, 2048-token cap, no GPU offload.',
    reliable: false,
  })
  assert.equal(
    failed,
    'cpu · context cap 2048 · 1 slot · Probe failed. One CPU sequence, 2048-token cap, no GPU offload.',
  )
  assert.doesNotMatch(failed, /gpu is active|gpu in use|using the gpu|tokens\/sec|tok\/s/i)
  assert.match(failed, /no GPU offload/)

  assert.equal(
    inferenceBudgetLine({
      device: 'cuda',
      context_tokens: 16384,
      max_concurrent_local_slots: 2,
      notes: 'Sequences: 2.',
    }),
    'cuda · context cap 16384 · 2 slots · Sequences: 2.',
  )
  assert.equal(inferenceBudgetLine(null), '')
  assert.equal(inferenceBudgetLine({ device: 'cpu', reliable: false }), '')
})

test('catalogFitLabel keeps an oversized model and names the miss', () => {
  assert.equal(catalogFitLabel({ fits: true, name: 'Phi-3.5 Mini Instruct (Q4)' }), '')
  assert.equal(catalogFitLabel(null), '')
  assert.equal(
    catalogFitLabel({ fits: false, fit_note: 'does not fit this machine', name: 'Qwen2.5 32B Instruct (Q4)' }),
    'does not fit this machine',
  )
  assert.equal(catalogFitLabel({ fits: false, name: 'Qwen2.5 72B Instruct (Q3)' }), 'does not fit this machine')
})

test('localContextForDisplay stays inside a reliable plan and ignores the probe window', () => {
  const gpu = { reliable: true, context_tokens: 8192, device: 'cuda' }
  const cpu = { reliable: true, context_tokens: 4096, device: 'cpu' }
  const wide = { reliable: true, context_tokens: 16384, device: 'cuda' }
  const failed = { reliable: false, context_tokens: 2048, device: 'cpu' }
  assert.equal(localContextForDisplay(16384, gpu), 8192)
  assert.equal(localContextForDisplay(16384, gpu, 8192), 8192)
  assert.equal(localContextForDisplay(4096, gpu), 4096)
  assert.equal(localContextForDisplay(16384, cpu), 4096)
  assert.equal(localContextForDisplay(32768, wide), 16384)
  assert.equal(localContextForDisplay(16384, failed), 16384)
  assert.notEqual(localContextForDisplay(16384, failed), 2048)
  assert.equal(localContextForDisplay(16384, null), 16384)
  assert.equal(suggestedContextSuffix(8192), 'context cap 8192')
  assert.equal(suggestedContextSuffix(2048), 'context cap 2048')
  assert.equal(suggestedContextSuffix(undefined), '')

  const caps = withLocalContext(
    {
      openai: { model: 'gpt-5.4', context_tokens: 1_050_000 },
      xai: { model: 'grok-4.7', context_tokens: 500_000 },
      local: { model: 'local', context_tokens: 16384 },
    },
    localContextForDisplay(16384, gpu),
  )
  assert.equal(caps.openai.context_tokens, 1_050_000)
  assert.equal(caps.xai.context_tokens, 500_000)
  assert.equal(caps.local.context_tokens, 8192)
  assert.equal(
    contextWindowSummary(caps),
    'Context windows: GPT-5.4 1.05M, Grok 4.7 500k, downloaded models 8k.',
  )
  const untouched = {
    openai: { model: 'gpt-5.4', context_tokens: 1_050_000 },
    local: { model: 'local', context_tokens: 16384 },
  }
  assert.equal(withLocalContext(untouched, 8192).local.context_tokens, 8192)
  assert.equal(untouched.local.context_tokens, 16384)
})

test('localContextForDisplay uses the suggestion when it is tighter than the plan', () => {
  const gpu = { reliable: true, context_tokens: 8192, device: 'cuda' }
  const wide = { reliable: true, context_tokens: 16384, device: 'cuda' }
  const failed = { reliable: false, context_tokens: 2048, device: 'cpu' }
  assert.equal(localContextForDisplay(16384, gpu, 4096), 4096)
  assert.notEqual(localContextForDisplay(16384, gpu, 4096), 8192)
  assert.equal(localContextForDisplay(8192, gpu, 4096), 4096)
  assert.equal(suggestedContextSuffix(4096), 'context cap 4096')
  assert.equal(localContextForDisplay(32768, wide, 16384), 16384)
  assert.notEqual(localContextForDisplay(32768, wide, 16384), 32768)
  assert.equal(localContextForDisplay(16384, failed), 16384)
  assert.equal(localContextForDisplay(16384, failed, undefined), 16384)
  assert.notEqual(localContextForDisplay(16384, failed), 2048)
  const caps = withLocalContext(
    {
      openai: { model: 'gpt-5.4', context_tokens: 1_050_000 },
      xai: { model: 'grok-4.7', context_tokens: 500_000 },
      local: { model: 'local', context_tokens: 16384 },
    },
    localContextForDisplay(16384, gpu, 4096),
  )
  assert.equal(caps.local.context_tokens, 4096)
  assert.equal(caps.openai.context_tokens, 1_050_000)
  assert.equal(caps.xai.context_tokens, 500_000)
  assert.equal(
    contextWindowSummary(caps),
    'Context windows: GPT-5.4 1.05M, Grok 4.7 500k, downloaded models 4k.',
  )
})
