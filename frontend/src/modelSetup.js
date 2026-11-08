import { LocalModelJobStatus } from './localModelJobLifecycle'

/** Compact context-window label. 1050000 → "1.05M", 500000 → "500k", 4096 → "4k". */

export function formatContextTokens(tokens) {
  const n = Number(tokens)
  if (!Number.isFinite(n) || n <= 0) return ''
  if (n >= 1_000_000) {
    const scaled = Math.round((n / 1_000_000) * 100) / 100
    return `${scaled}M`
  }
  if (n >= 1000 && n % 1000 === 0) return `${n / 1000}k`
  if (n >= 1024 && n % 1024 === 0 && n < 100_000) return `${n / 1024}k`
  if (n >= 1000) return `${Math.round((n / 1000) * 10) / 10}k`
  return String(Math.round(n))
}

/** Menu hint: context size, then an optional status such as "Needs key". */

export function contextHint(tokens, status) {
  return [formatContextTokens(tokens), status].filter(Boolean).join(' · ')
}

/** Option label with the window after the name: "xAI (Grok) · 500k". */

export function labelWithContext(label, tokens) {
  const ctx = formatContextTokens(tokens)
  return ctx ? `${label} · ${ctx}` : label
}

export function contextWindowTitle(tokens) {
  const n = Number(tokens)
  if (!Number.isFinite(n) || n <= 0) return ''
  const grouped = Math.round(n)
    .toString()
    .replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return `${grouped}-token context window`
}

function titleRest(rest) {
  return rest
    .split('-')
    .filter(Boolean)
    .map((word) => {
      if (/^\d/.test(word)) return word
      if (/^v\d/i.test(word)) return word.toUpperCase()
      if (/^k\d/i.test(word)) return word.charAt(0).toUpperCase() + word.slice(1)
      return word.charAt(0).toUpperCase() + word.slice(1)
    })
    .join(' ')
}

/** "grok-4.7" → "Grok 4.7", "gpt-5.4" → "GPT-5.4". Empty when the id is unknown. */

export function modelShortName(modelId) {
  return prettyModelId(modelId, '')
}

function prettyModelId(modelId, fallback) {
  const raw = String(modelId || '').trim()
  if (raw.startsWith('grok-')) return `Grok ${raw.slice('grok-'.length)}`
  if (raw.startsWith('gpt-')) return `GPT-${raw.slice('gpt-'.length)}`
  if (raw.startsWith('claude-')) {
    const words = raw.slice('claude-'.length).split('-').filter(Boolean)
    const titled = []
    for (let i = 0; i < words.length; i += 1) {
      const word = words[i]
      const next = words[i + 1]
      if (/^\d+$/.test(word) && next && /^\d+$/.test(next)) {
        titled.push(`${word}.${next}`)
        i += 1
        continue
      }
      titled.push(word.charAt(0).toUpperCase() + word.slice(1))
    }
    return titled.length ? `Claude ${titled.join(' ')}` : fallback
  }
  if (raw.startsWith('deepseek-')) return `DeepSeek ${titleRest(raw.slice('deepseek-'.length))}`
  if (raw.startsWith('glm-')) return `GLM ${titleRest(raw.slice('glm-'.length))}`
  if (raw.startsWith('kimi-')) return `Kimi ${titleRest(raw.slice('kimi-'.length))}`
  return fallback
}

export const cloudProviders = [
  { id: 'openai', vendor: 'OpenAI', fallback: 'GPT', keyField: 'openai_set' },
  { id: 'xai', vendor: 'xAI', fallback: 'Grok', keyField: 'xai_set' },
  { id: 'anthropic', vendor: 'Anthropic', fallback: 'Claude', keyField: 'anthropic_set' },
  { id: 'deepseek', vendor: 'DeepSeek', fallback: 'DeepSeek', keyField: 'deepseek_set' },
  { id: 'glm', vendor: 'GLM', fallback: 'GLM', keyField: 'glm_set' },
  { id: 'kimi', vendor: 'Kimi', fallback: 'Kimi', keyField: 'kimi_set' },
]

export function cloudMenuLabel(provider, modelId) {
  const short = modelShortName(modelId)
  const name = short || provider.fallback
  if (name.toLowerCase().startsWith(provider.vendor.toLowerCase())) return name
  return `${provider.vendor} (${name})`
}

export function providerVendor(providerId) {
  return cloudProviders.find((row) => row.id === providerId)?.vendor || 'OpenAI'
}

export function providerFallbackName(providerId) {
  return cloudProviders.find((row) => row.id === providerId)?.fallback || 'GPT'
}

export const apiKeyFields = [
  { id: 'openai', apiName: 'openaiApiKey', label: 'OpenAI', description: 'For GPT models.', placeholder: 'Paste your OpenAI API key' },
  { id: 'xai', apiName: 'xaiApiKey', label: 'xAI', description: 'For Grok models. Voice needs an xAI key.', placeholder: 'Paste your xAI API key', hint: 'Voice uses the xAI key.' },
  { id: 'anthropic', apiName: 'anthropicApiKey', label: 'Anthropic', description: 'For Claude models.', placeholder: 'Paste your Anthropic API key', hint: 'Claude uses the Anthropic key.' },
  { id: 'deepseek', apiName: 'deepseekApiKey', label: 'DeepSeek', description: 'For DeepSeek models.', placeholder: 'Paste your DeepSeek API key' },
  { id: 'glm', apiName: 'glmApiKey', label: 'GLM', description: 'For GLM models.', placeholder: 'Paste your Z.ai API key' },
  { id: 'kimi', apiName: 'kimiApiKey', label: 'Kimi', description: 'For Kimi models.', placeholder: 'Paste your Moonshot API key' },
]

/** One settings sentence listing each known window. */

export function contextWindowSummary(caps) {
  if (!caps) return ''
  const named = (cap, fallback) => {
    const label = formatContextTokens(cap?.context_tokens)
    if (!label) return ''
    return `${prettyModelId(cap?.model, fallback)} ${label}`
  }
  const parts = [
    named(caps.openai, 'OpenAI'),
    named(caps.xai, 'xAI'),
    named(caps.anthropic, 'Claude'),
    named(caps.deepseek, 'DeepSeek'),
    named(caps.glm, 'GLM'),
    named(caps.kimi, 'Kimi'),
    named(caps.local, 'downloaded models'),
  ].filter(Boolean)
  if (!parts.length) return ''
  return `Context windows: ${parts.join(', ')}.`
}

/** True when this computer has no cloud API key and no downloaded local model. */

export function needsModelSetup(keys, models, job) {
  if (!keys || !models) return false
  if (cloudProviders.some((row) => keys[row.keyField])) return false
  if (models.loaded_model_id) return false
  if (models.endpoint?.base_url || models.endpoint?.ready || models.endpoint?.raw) return false
  const status = job?.status || models.job?.status
  if (
    status === LocalModelJobStatus.DOWNLOADING ||
    status === LocalModelJobStatus.LOADING ||
    status === LocalModelJobStatus.READY
  ) {
    return false
  }
  const catalog = Array.isArray(models.catalog) ? models.catalog : []
  if (catalog.some((row) => row && (row.installed || row.loaded))) return false
  return true
}
