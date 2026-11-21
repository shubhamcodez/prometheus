/**
 * F09 mid-frame reconnect: reconcile UI from GET /chat/messages?after_seq=.
 *
 * The chat stream is fetch + ReadableStream SSE (not window.EventSource).
 * When the body closes before a done frame, the server may already own the
 * assistant turn; the client replays seq > after_seq and merges without dupes.
 */

export function maxKnownSeq(messages) {
  let max = 0
  for (const m of messages || []) {
    const s = Number(m?.seq || 0)
    if (Number.isFinite(s) && s > max) max = s
  }
  return max
}

/** Prefer server id, then monotonic seq. */
export function messageIdentity(msg) {
  const id = msg?.id != null ? String(msg.id).trim() : ''
  if (id) return `id:${id}`
  const seq = Number(msg?.seq || 0)
  if (Number.isFinite(seq) && seq > 0) return `seq:${seq}`
  return null
}

/**
 * Merge durable replay rows into the open transcript.
 * Skips rows already present by id/seq; upgrades optimistic (no-seq) assistants
 * that match content so a reconnect does not paint a second assistant turn.
 */
export function mergeMessagesAfterReplay(localMessages, replayMessages) {
  const out = Array.isArray(localMessages) ? localMessages.map((m) => ({ ...m })) : []
  const seen = new Set()
  for (const m of out) {
    const k = messageIdentity(m)
    if (k) seen.add(k)
  }
  const added = []
  let upgraded = 0
  for (const raw of replayMessages || []) {
    if (!raw || typeof raw !== 'object') continue
    const m = { ...raw }
    const k = messageIdentity(m)
    if (k && seen.has(k)) continue
    if (m.role === 'assistant' && String(m.content || '').trim()) {
      const content = String(m.content || '')
      const dupIdx = out.findIndex(
        (x) =>
          x?.role === 'assistant' &&
          !(Number(x?.seq) > 0) &&
          String(x?.content || '') === content,
      )
      if (dupIdx >= 0) {
        out[dupIdx] = { ...out[dupIdx], ...m }
        if (k) seen.add(k)
        upgraded += 1
        continue
      }
    }
    if (k) seen.add(k)
    out.push(m)
    added.push(m)
  }
  return { messages: out, added, upgraded }
}

export function shouldReconcileOnStreamError(err, { aborted = false } = {}) {
  if (aborted) return false
  if (err?.name === 'AbortError') return false
  if (err?.code === 'STREAM_CLOSED') return true
  return /stopped before it finished/i.test(String(err?.message || ''))
}

/**
 * Reconnect proof surface: always calls fetchAfterSeq(chatId, afterSeq).
 * Returns merged transcript + whether an assistant row was recovered.
 */
export async function reconcileAfterMidFrameDrop({
  chatId,
  afterSeq = 0,
  localMessages = [],
  fetchAfterSeq,
} = {}) {
  if (typeof fetchAfterSeq !== 'function') {
    throw new Error('fetchAfterSeq is required')
  }
  const cid = String(chatId || '').trim()
  const floor = Number(afterSeq || 0)
  const body = (await fetchAfterSeq(cid, floor)) || {}
  const replay = Array.isArray(body.messages) ? body.messages : []
  const { messages, added, upgraded } = mergeMessagesAfterReplay(localMessages, replay)
  const assistants = added.filter((m) => m?.role === 'assistant')
  return {
    chatId: body.chat_id || cid,
    afterSeq: floor,
    requestedAfterSeq: floor,
    replayCount: replay.length,
    messages,
    added,
    upgraded: upgraded || 0,
    recoveredAssistant: assistants.length > 0 || (upgraded || 0) > 0,
    assistantContents: assistants.map((m) => String(m.content || '')),
  }
}
