/** Dev voice log. Audio becomes a byte count. Tokens never enter the buffer. */

const AUDIO_TYPES = new Set([
  'response.output_audio.delta',
  'response.audio.delta',
  'input_audio_buffer.append',
])

const SECRET_KEYS = /token|secret|authorization|api[_-]?key|password/i

export function redactVoiceValue(value, depth = 0) {
  if (value == null || typeof value === 'number' || typeof value === 'boolean') return value
  if (typeof value === 'string') {
    if (value.length > 400) return `${value.slice(0, 400)}…[${value.length} chars]`
    return value
  }
  if (depth >= 4) return '[depth]'
  if (Array.isArray(value)) {
    const cut = value.slice(0, 50).map((item) => redactVoiceValue(item, depth + 1))
    if (value.length > 50) cut.push(`…[${value.length} items]`)
    return cut
  }
  if (typeof value === 'object') {
    const out = {}
    for (const [key, item] of Object.entries(value)) {
      if (SECRET_KEYS.test(key)) continue
      out[key] = redactVoiceValue(item, depth + 1)
    }
    return out
  }
  return String(value).slice(0, 400)
}

function base64Bytes(raw) {
  if (typeof raw !== 'string' || !raw) return 0
  const pad = raw.endsWith('==') ? 2 : raw.endsWith('=') ? 1 : 0
  return Math.max(0, Math.floor((raw.length * 3) / 4) - pad)
}

export function redactVoiceEvent(event) {
  if (!event || typeof event !== 'object') return redactVoiceValue(event)
  if (AUDIO_TYPES.has(event.type)) {
    const raw = event.delta || event.audio || ''
    const bytes = typeof raw === 'string' ? base64Bytes(raw) : raw?.byteLength || 0
    return { type: event.type, bytes }
  }
  return redactVoiceValue(event)
}

export function createVoiceLogger(sessionId, { sink, dev = false, now = () => Date.now() } = {}) {
  const started = now()
  let buffer = []
  let timer = 0
  let closed = false

  function flush(final = false) {
    if (timer) {
      clearTimeout(timer)
      timer = 0
    }
    if (!buffer.length || typeof sink !== 'function') return
    const entries = buffer
    buffer = []
    try {
      const pending = sink({ sessionId, entries }, { keepalive: !!final })
      if (pending && typeof pending.catch === 'function') pending.catch(() => {})
    } catch {
      /* logging never throws into the voice path */
    }
  }

  function schedule() {
    if (timer || closed) return
    timer = setTimeout(() => {
      timer = 0
      flush(false)
    }, 1000)
  }

  function log(kind, data) {
    if (closed) return
    let safe = {}
    try {
      safe = redactVoiceValue(data || {})
    } catch {
      safe = {}
    }
    const entry = { ...(safe && typeof safe === 'object' && !Array.isArray(safe) ? safe : { data: safe }), t: now() - started, ts: now(), kind }
    buffer.push(entry)
    if (dev) {
      try {
        console.debug('[voice]', entry)
      } catch {
        /* ignore */
      }
    }
    if (buffer.length >= 200) flush(false)
    else schedule()
  }

  return {
    log,
    server(event, extra) {
      try {
        log('server', { ...redactVoiceEvent(event), ...(extra || {}) })
      } catch {
        /* ignore */
      }
    },
    client(event) {
      try {
        log('client', redactVoiceEvent(event))
      } catch {
        /* ignore */
      }
    },
    error(where, err, extra) {
      log('error', {
        where,
        name: err?.name || 'Error',
        message: String(err?.message || err || ''),
        ...(extra || {}),
      })
    },
    flush,
    close() {
      closed = true
      flush(true)
    },
  }
}

/** One in-flight save per holder. An older reply must not clear a newer one. */
export function beginTurnSave(holder, signature) {
  if (!holder || !signature) return 0
  if (holder.savedSignature === signature || holder.pendingSignature === signature) return 0
  holder.pendingSignature = signature
  holder.saveGeneration = (holder.saveGeneration || 0) + 1
  return holder.saveGeneration
}

export function finishTurnSave(holder, signature, generation) {
  if (!holder || holder.saveGeneration !== generation) return false
  holder.savedSignature = signature
  holder.pendingSignature = ''
  return true
}

export function releaseTurnSave(holder, signature, generation) {
  if (!holder || holder.saveGeneration !== generation) return false
  if (holder.pendingSignature === signature) holder.pendingSignature = ''
  return true
}

export function newVoiceSessionId() {
  const bytes = new Uint8Array(4)
  if (globalThis.crypto?.getRandomValues) globalThis.crypto.getRandomValues(bytes)
  else for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256)
  return [...bytes].map((b) => b.toString(16).padStart(2, '0')).join('')
}
