/**
 * Grok speech-to-speech on the open Prometheus chat.
 * Mic audio in, spoken audio out, transcripts written back into the same log.
 */
import { authHeaders, getApiBase } from './api'
import { beginTurnSave, createVoiceLogger, finishTurnSave, newVoiceSessionId, releaseTurnSave } from './voiceLog'
import { VoicePhase, setVoicePhase, voiceSocketMayAttach } from './voiceLifecycle'
import {
  VoiceReady,
  classifyVoiceReady,
  setVoiceReady,
  voiceCanFlushAudio,
} from './voiceReadiness'

const TARGET_RATE = 24000
const LEAD_SEC = 0.15
const PREOPEN_CAP = 100

const WORKLET = `
class PrometheusCapture extends AudioWorkletProcessor {
  constructor() {
    super()
    this._chunks = []
    this._count = 0
    this._target = Math.max(1, Math.round(sampleRate * 0.1))
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0]
    if (ch && ch.length) {
      this._chunks.push(new Float32Array(ch))
      this._count += ch.length
      if (this._count >= this._target) {
        const merged = new Float32Array(this._count)
        let offset = 0
        for (const piece of this._chunks) {
          merged.set(piece, offset)
          offset += piece.length
        }
        this.port.postMessage({ samples: merged, frames: this._chunks.length }, [merged.buffer])
        this._chunks = []
        this._count = 0
      }
    }
    return true
  }
}
registerProcessor('prometheus-capture', PrometheusCapture)
`

function rmsOf(samples) {
  if (!samples?.length) return 0
  let sum = 0
  for (let i = 0; i < samples.length; i += 1) sum += samples[i] * samples[i]
  return Math.sqrt(sum / samples.length)
}

function resampleLinear(input, fromRate, toRate) {
  if (!input?.length || !fromRate || fromRate === toRate) return input
  const ratio = fromRate / toRate
  const outLen = Math.max(1, Math.round(input.length / ratio))
  const out = new Float32Array(outLen)
  for (let i = 0; i < outLen; i += 1) {
    const x = i * ratio
    const i0 = Math.floor(x)
    const i1 = Math.min(i0 + 1, input.length - 1)
    const t = x - i0
    out[i] = input[i0] * (1 - t) + input[i1] * t
  }
  return out
}

function floatToPcm16Base64(samples) {
  const pcm = new Int16Array(samples.length)
  for (let i = 0; i < samples.length; i += 1) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff
  }
  const bytes = new Uint8Array(pcm.buffer)
  let bin = ''
  const step = 8192
  for (let i = 0; i < bytes.length; i += step) {
    bin += String.fromCharCode(...bytes.subarray(i, i + step))
  }
  return btoa(bin)
}

function pcm16Base64ToFloat(b64) {
  const bin = atob(b64 || '')
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i) & 0xff
  const n = bytes.length - (bytes.length % 2)
  const aligned = new Uint8Array(n)
  aligned.set(bytes.subarray(0, n))
  const pcm = new Int16Array(aligned.buffer)
  const out = new Float32Array(pcm.length)
  for (let i = 0; i < pcm.length; i += 1) out[i] = pcm[i] / 32768
  return out
}

function isAudioDelta(type) {
  return type === 'response.output_audio.delta' || type === 'response.audio.delta'
}

async function postJson(path, body) {
  const res = await fetch(`${getApiBase()}${path}`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(text || `HTTP ${res.status}`)
  }
  if (res.status === 204) return null
  return res.json()
}

export function createVoiceSession({
  chatId = '',
  customAgentId = '',
  webSearch = false,
  onPhase,
  onSession,
  onChatId,
  onUserOpen,
  onUserText,
  onAssistantText,
  onError,
  onClose,
  onPersisted,
} = {}) {
  const sessionId = newVoiceSessionId()
  const dev = typeof import.meta !== 'undefined' && !!import.meta.env?.DEV
  const logger = createVoiceLogger(sessionId, {
    dev,
    sink: (body, opts) =>
      fetch(`${getApiBase()}/voice/log`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify(body),
        keepalive: !!opts?.keepalive,
      }),
  })

  let ctx = null
  let stream = null
  let ws = null
  let closed = false
  let phase = VoicePhase.IDLE
  let ready = VoiceReady.CLOSED
  let captureRate = TARGET_RATE
  let captureFrames = 0
  let preopen = []
  let socketOpen = false
  let sessionReady = false
  let pendingText = ''
  let userItem = null
  let assistantItem = null
  let flushTimer = 0
  let assistantClosed = false
  let playNext = 0
  let playNodes = []
  let speechStoppedAt = 0
  let responseCreatedAt = 0
  let responseId = ''
  let outDeltas = 0
  let outBytes = 0
  let outSamples = 0
  let outFirst = false
  let lastDeltaAt = 0
  let maxGapMs = 0
  let underruns = 0
  let drainMax = 0
  let fnWait = 0
  let fnOutputs = []
  let fnNeedContinue = false
  let audioIn = { chunks: 0, bytes: 0, rmsMax: 0, rmsSum: 0 }
  let audioTimer = 0
  const boundChatId = { current: chatId || '' }

  function setPhase(next) {
    const resolved = setVoicePhase(phase, next)
    if (resolved === phase) return
    phase = resolved
    logger.log('phase', { phase: resolved })
    try {
      onPhase?.(resolved)
    } catch {
      /* ignore */
    }
  }

  function syncReady() {
    const next = classifyVoiceReady({ closed, socketOpen, sessionReady })
    ready = setVoiceReady(ready, next)
    return ready
  }

  function canFlush() {
    return voiceCanFlushAudio(syncReady())
  }

  function fail(where, err) {
    const message = `${err?.message || err || 'Voice failed'} (voice session ${sessionId})`
    logger.error(where, err, { sessionId })
    try {
      onError?.(message)
    } catch {
      /* ignore */
    }
  }

  function send(event) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return
    if (event?.type !== 'input_audio_buffer.append') logger.client(event)
    ws.send(JSON.stringify(event))
  }

  function playbackPending() {
    return !!(ctx && playNext > ctx.currentTime + 0.05)
  }

  function clearPlayback(reason) {
    const now = ctx ? ctx.currentTime : 0
    let dropped = 0
    for (const node of playNodes) {
      try {
        node.source.stop()
      } catch {
        /* already ended */
      }
      if (node.end > now) dropped += (node.end - now) * 1000
    }
    playNodes = []
    playNext = 0
    if (dropped > 0) logger.log('play.stop', { reason, dropped_ms: Math.round(dropped) })
  }

  function playFloat(samples) {
    if (!ctx || !samples?.length || closed) return
    const buffer = ctx.createBuffer(1, samples.length, TARGET_RATE)
    buffer.copyToChannel(samples, 0)
    const source = ctx.createBufferSource()
    source.buffer = buffer
    source.connect(ctx.destination)
    const now = ctx.currentTime
    if (playNext < now) {
      if (outDeltas > 1) {
        underruns += 1
        const gap = (now - playNext) * 1000
        if (gap > drainMax) drainMax = gap
      }
      playNext = now + LEAD_SEC
    }
    source.start(playNext)
    const dur = samples.length / TARGET_RATE
    const end = playNext + dur
    playNext = end
    const node = { source, end }
    playNodes.push(node)
    source.onended = () => {
      playNodes = playNodes.filter((item) => item !== node)
      maybeContinue()
    }
  }

  function writeTurn(user, assistant) {
    if (!user && !assistant) return
    const userText = (user?.text || '').trim()
    const assistantText = (assistant?.text || '').trim()
    if (!userText && !assistantText) return
    const signature = `${userText}\n${assistantText}`
    const holder = user || assistant
    const generation = beginTurnSave(holder, signature)
    if (!generation) return
    postJson('/voice/turn', {
      chat_id: boundChatId.current || undefined,
      user_text: userText,
      assistant_text: assistantText,
    })
      .then((data) => {
        if (!finishTurnSave(holder, signature, generation)) return
        if (user) user.saved = true
        if (data?.chat_id && data.chat_id !== boundChatId.current) {
          boundChatId.current = data.chat_id
          onChatId?.(data.chat_id)
        }
        onPersisted?.()
      })
      .catch((err) => {
        releaseTurnSave(holder, signature, generation)
        fail('turn', err)
      })
  }

  function scheduleFlush(user = userItem, assistant = assistantItem) {
    if (flushTimer) clearTimeout(flushTimer)
    const wait = user?.text ? 300 : 2200
    const timer = setTimeout(() => {
      if (flushTimer === timer) flushTimer = 0
      writeTurn(user, assistant)
    }, wait)
    flushTimer = timer
  }

  function persistTurn() {
    writeTurn(userItem, assistantItem)
  }

  function maybeContinue() {
    if (!fnNeedContinue || fnWait > 0 || closed) return
    if (playbackPending()) {
      const wait = Math.max(40, (playNext - ctx.currentTime) * 1000 + 30)
      setTimeout(maybeContinue, wait)
      return
    }
    fnNeedContinue = false
    const outputs = fnOutputs
    fnOutputs = []
    for (const item of outputs) {
      send({
        type: 'conversation.item.create',
        item: {
          type: 'function_call_output',
          call_id: item.call_id,
          output: item.output,
        },
      })
    }
    if (outputs.length) send({ type: 'response.create' })
  }

  async function runTool(name, args) {
    if (name === 'recall_memory') {
      const data = await postJson('/voice/recall', {
        chat_id: boundChatId.current || undefined,
        query: args?.query || '',
      })
      return data?.text || 'Nothing saved matches that.'
    }
    if (name === 'remember_this') {
      const data = await postJson('/voice/remember', { fact: args?.fact || '' })
      return data?.text || 'Saved.'
    }
    return JSON.stringify({ error: `Unknown function ${name}` })
  }

  function onFunction(event) {
    fnNeedContinue = true
    fnWait += 1
    setPhase(VoicePhase.THINKING)
    let args = {}
    try {
      args = JSON.parse(event.arguments || '{}')
    } catch {
      args = {}
    }
    runTool(event.name, args)
      .then((output) => {
        fnOutputs.push({ call_id: event.call_id, output: String(output || '') })
      })
      .catch((err) => {
        fnOutputs.push({ call_id: event.call_id, output: JSON.stringify({ error: String(err?.message || err) }) })
      })
      .finally(() => {
        fnWait -= 1
        maybeContinue()
      })
  }

  function resetOutputStats() {
    outDeltas = 0
    outBytes = 0
    outSamples = 0
    outFirst = false
    lastDeltaAt = 0
    maxGapMs = 0
    underruns = 0
    drainMax = 0
  }

  function onAudioDelta(event) {
    const b64 = event.delta || event.audio || ''
    const samples = pcm16Base64ToFloat(b64)
    const bytes = samples.length * 2
    const now = Date.now()
    if (lastDeltaAt) maxGapMs = Math.max(maxGapMs, now - lastDeltaAt)
    lastDeltaAt = now
    outDeltas += 1
    outBytes += bytes
    outSamples += samples.length
    if (!outFirst) {
      outFirst = true
      logger.log('audio.out.first', {
        response_id: event.response_id || responseId,
        bytes,
        since_response_created_ms: responseCreatedAt ? now - responseCreatedAt : null,
        since_speech_stopped_ms: speechStoppedAt ? now - speechStoppedAt : null,
        play_state: ctx?.state || '',
      })
      setPhase(VoicePhase.SPEAKING)
    }
    playFloat(samples)
  }

  function finishOutput(event) {
    if (!outDeltas && !responseId) return
    logger.log('audio.out', {
      response_id: event.response_id || responseId,
      status: event.response?.status || event.status || 'completed',
      deltas: outDeltas,
      bytes: outBytes,
      audio_ms: Math.round((outSamples / TARGET_RATE) * 1000),
      wall_ms: responseCreatedAt ? Date.now() - responseCreatedAt : 0,
      max_gap_ms: maxGapMs,
      queued_ms: ctx ? Math.max(0, Math.round((playNext - ctx.currentTime) * 1000)) : 0,
      underruns,
      drain_ms_max: Math.round(drainMax),
    })
  }

  function onEvent(event) {
    const type = event?.type
    if (type === 'session.updated' || type === 'session.created') {
      if (type === 'session.updated') markReady()
      return
    }
    if (type === 'input_audio_buffer.speech_started') {
      clearPlayback('speech_started')
      setPhase(VoicePhase.LISTENING)
      return
    }
    if (type === 'input_audio_buffer.speech_stopped') {
      speechStoppedAt = Date.now()
      setPhase(VoicePhase.THINKING)
      return
    }
    if (type === 'input_audio_buffer.committed') {
      const id = event.item_id || `local-${Date.now()}`
      if (userItem && !userItem.saved) scheduleFlush(userItem, assistantItem)
      userItem = { id, text: '', saved: false }
      assistantItem = null
      onUserOpen?.(id)
      return
    }
    if (type === 'conversation.item.input_audio_transcription.updated') {
      const text = String(event.transcript || event.text || '')
      const id = event.item_id || userItem?.id
      if (userItem && (!event.item_id || userItem.id === event.item_id)) userItem.text = text
      if (id) onUserText?.(id, text)
      if (assistantItem && assistantClosed) scheduleFlush(userItem, assistantItem)
      return
    }
    if (type === 'response.created') {
      responseId = event.response?.id || event.response_id || `resp-${Date.now()}`
      responseCreatedAt = Date.now()
      resetOutputStats()
      assistantClosed = false
      assistantItem = { id: responseId, text: '' }
      onAssistantText?.(responseId, '')
      setPhase(VoicePhase.THINKING)
      return
    }
    if (type === 'response.output_audio_transcript.delta') {
      if (assistantItem) {
        assistantItem.text += event.delta || ''
        onAssistantText?.(assistantItem.id, assistantItem.text)
      }
      return
    }
    if (type === 'response.output_audio_transcript.done') {
      if (assistantItem) {
        if (typeof event.transcript === 'string' && event.transcript) assistantItem.text = event.transcript
        onAssistantText?.(assistantItem.id, assistantItem.text)
      }
      return
    }
    if (type === 'response.function_call_arguments.done') {
      onFunction(event)
      return
    }
    if (type === 'response.done') {
      finishOutput(event)
      if (assistantItem && typeof event.response?.output_text === 'string' && !assistantItem.text) {
        assistantItem.text = event.response.output_text
        onAssistantText?.(assistantItem.id, assistantItem.text)
      }
      assistantClosed = true
      scheduleFlush()
      if (fnNeedContinue) {
        setPhase(VoicePhase.THINKING)
        maybeContinue()
      } else if (!playbackPending()) {
        setPhase(VoicePhase.LISTENING)
      } else {
        const wait = Math.max(40, (playNext - (ctx?.currentTime || 0)) * 1000 + 20)
        setTimeout(() => {
          if (!closed && phase === VoicePhase.SPEAKING) setPhase(VoicePhase.LISTENING)
        }, wait)
      }
      return
    }
    if (type === 'error') {
      const message = event.error?.message || event.message || 'Voice session error'
      fail('server', new Error(message))
    }
  }

  function seedHistory() {
    const turns = Array.isArray(briefHistory) ? briefHistory : []
    for (const turn of turns) {
      const role = turn.role === 'assistant' ? 'assistant' : 'user'
      const text = String(turn.content || '').trim()
      if (!text) continue
      send({
        type: 'conversation.item.create',
        item: {
          type: 'message',
          role,
          content: [{ type: role === 'assistant' ? 'output_text' : 'input_text', text }],
        },
      })
    }
  }

  let briefHistory = []

  function markReady() {
    if (sessionReady || closed) return
    sessionReady = true
    syncReady()
    seedHistory()
    flushPreopen()
    setPhase(VoicePhase.LISTENING)
    if (pendingText) {
      const text = pendingText
      pendingText = ''
      injectText(text)
    }
  }

  function flushPreopen() {
    if (!preopen.length || !canFlush()) return
    const chunks = preopen
    preopen = []
    logger.log('audio.flush', { chunks: chunks.length, ready })
    for (const audio of chunks) {
      send({ type: 'input_audio_buffer.append', audio })
    }
  }

  function onCapture(payload) {
    const samples = payload?.samples
    if (!samples?.length || closed) return
    captureFrames += payload.frames || 1
    const atRate = resampleLinear(samples, captureRate, TARGET_RATE)
    const level = rmsOf(atRate)
    const audio = floatToPcm16Base64(atRate)
    audioIn.chunks += 1
    audioIn.bytes += atRate.length * 2
    audioIn.rmsMax = Math.max(audioIn.rmsMax, level)
    audioIn.rmsSum += level
    if (!canFlush()) {
      preopen.push(audio)
      if (preopen.length > PREOPEN_CAP) preopen.shift()
      return
    }
    send({ type: 'input_audio_buffer.append', audio })
  }

  function flushAudioWindow() {
    if (!audioIn.chunks) return
    logger.log('audio.in', {
      chunks: audioIn.chunks,
      bytes: audioIn.bytes,
      rms_max: Number(audioIn.rmsMax.toFixed(4)),
      rms_avg: Number((audioIn.rmsSum / audioIn.chunks).toFixed(4)),
      pending: preopen.length,
      mic_state: stream?.getAudioTracks?.()[0]?.readyState || '',
      phase,
    })
    audioIn = { chunks: 0, bytes: 0, rmsMax: 0, rmsSum: 0 }
  }

  function configure(brief) {
    briefHistory = brief.history || []
    send({
      type: 'session.update',
      session: {
        voice: brief.voice || 'eve',
        instructions: brief.instructions || 'You are Prometheus, speaking with the user.',
        reasoning: { effort: 'none' },
        turn_detection: { type: 'server_vad' },
        tools: brief.tools || [],
        audio: {
          input: {
            format: { type: 'audio/pcm', rate: TARGET_RATE },
            transcription: { model: 'grok-transcribe', keyterms: ['Prometheus'] },
          },
          output: {
            format: { type: 'audio/pcm', rate: TARGET_RATE },
          },
        },
      },
    })
  }

  function injectText(text) {
    const id = `typed-${Date.now()}`
    if (userItem && !userItem.saved) scheduleFlush(userItem, assistantItem)
    userItem = { id, text, saved: false }
    assistantItem = null
    onUserOpen?.(id)
    onUserText?.(id, text)
    send({
      type: 'conversation.item.create',
      item: {
        type: 'message',
        role: 'user',
        content: [{ type: 'input_text', text }],
      },
    })
    send({ type: 'response.create' })
    setPhase(VoicePhase.THINKING)
  }

  async function attachMic(media) {
    stream = media
    const track = media.getAudioTracks?.()[0]
    captureRate = ctx.sampleRate || TARGET_RATE
    logger.log('mic.ok', {
      ms: Date.now() - micStarted,
      label: track?.label || '',
      settings: track?.getSettings?.() || {},
    })
    const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }))
    try {
      await ctx.audioWorklet.addModule(url)
    } finally {
      URL.revokeObjectURL(url)
    }
    if (closed) return
    const source = ctx.createMediaStreamSource(media)
    const node = new AudioWorkletNode(ctx, 'prometheus-capture')
    node.port.onmessage = (ev) => onCapture(ev.data)
    const mute = ctx.createGain()
    mute.gain.value = 0
    source.connect(node)
    node.connect(mute)
    mute.connect(ctx.destination)
    logger.log('env', {
      ua: navigator.userAgent,
      mic_rate: captureRate,
      mic_state: track?.readyState || '',
      play_rate: ctx.sampleRate,
      play_state: ctx.state,
      capture_frames: captureFrames,
      target_rate: TARGET_RATE,
    })
  }

  let micStarted = 0
  const api = {
    sessionId,
    get chatId() {
      return boundChatId.current
    },
    set chatId(value) {
      boundChatId.current = value || ''
    },
    beginAudio() {
      if (ctx) return ctx
      const AC = window.AudioContext || window.webkitAudioContext
      ctx = new AC({ sampleRate: TARGET_RATE })
      ctx.resume?.()
      return ctx
    },
    async start() {
      const openedChatId = boundChatId.current
      const releasePendingMic = (pending) => {
        pending
          .then((media) => {
            try {
              media.getTracks().forEach((track) => track.stop())
            } catch {
              /* ignore */
            }
          })
          .catch(() => {})
      }
      const releaseLiveMic = () => {
        try {
          stream?.getTracks?.().forEach((track) => track.stop())
        } catch {
          /* ignore */
        }
      }
      onSession?.(sessionId)
      logger.log('start', { url: 'wss://api.x.ai/v1/realtime?model=grok-voice-latest', target_rate: TARGET_RATE })
      closed = false
      socketOpen = false
      sessionReady = false
      ready = setVoiceReady(VoiceReady.CLOSED, VoiceReady.OPENING)
      setPhase(VoicePhase.CONNECTING)
      this.beginAudio()
      micStarted = Date.now()
      const micPromise = navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      })
      const tokenStarted = Date.now()
      const sessionPromise = postJson('/voice/session', {
        chat_id: boundChatId.current || undefined,
        custom_agent_id: customAgentId || undefined,
        web_search: !!webSearch,
        session_id: sessionId,
      })
      let brief
      try {
        brief = await sessionPromise
        logger.log('token.ok', { ms: Date.now() - tokenStarted })
      } catch (err) {
        logger.error('token', err, { ms: Date.now() - tokenStarted })
        fail('token', err)
        this.stop('error')
        return
      }
      if (!voiceSocketMayAttach(openedChatId, boundChatId.current, closed)) {
        releasePendingMic(micPromise)
        if (!closed) this.stop('chat-change')
        return
      }
      let ownedChatId = openedChatId
      if (brief?.chat_id) {
        ownedChatId = brief.chat_id
        boundChatId.current = brief.chat_id
        onChatId?.(brief.chat_id)
      }
      try {
        const media = await micPromise
        if (!voiceSocketMayAttach(ownedChatId, boundChatId.current, closed)) {
          media.getTracks().forEach((track) => track.stop())
          if (!closed) this.stop('chat-change')
          return
        }
        await attachMic(media)
      } catch (err) {
        logger.error('mic', err, { ms: Date.now() - micStarted })
        fail('mic', err)
        this.stop('error')
        return
      }
      if (!voiceSocketMayAttach(ownedChatId, boundChatId.current, closed)) {
        releaseLiveMic()
        if (!closed) this.stop('chat-change')
        return
      }
      const url = brief.url || 'wss://api.x.ai/v1/realtime?model=grok-voice-latest'
      logger.log('ws.connecting', { url })
      const openedAt = Date.now()
      ws = new WebSocket(url, [`xai-client-secret.${brief.token}`])
      ws.addEventListener('open', () => {
        if (!voiceSocketMayAttach(ownedChatId, boundChatId.current, closed)) {
          releaseLiveMic()
          if (!closed) this.stop('chat-change')
          return
        }
        socketOpen = true
        syncReady()
        logger.log('ws.open', { ms: Date.now() - openedAt, ready })
        configure(brief)
        setTimeout(() => {
          if (!sessionReady && !closed) {
            fail('session', new Error('Voice session did not become ready'))
            this.stop('error')
          }
        }, 8000)
      })
      ws.addEventListener('message', (ev) => {
        if (typeof ev.data !== 'string') {
          return
        }
        let event
        try {
          event = JSON.parse(ev.data)
        } catch {
          return
        }
        if (isAudioDelta(event.type)) {
          onAudioDelta(event)
          return
        }
        logger.server(event, { phase })
        onEvent(event)
      })
      ws.addEventListener('error', () => {
        logger.log('ws.error', {})
      })
      ws.addEventListener('close', (ev) => {
        socketOpen = false
        syncReady()
        logger.log('ws.close', {
          code: ev.code,
          reason: ev.reason || '',
          wasClean: ev.wasClean,
          by: closed ? 'client' : 'server',
          ready,
        })
        if (!closed) {
          fail('ws', new Error(ev.reason || `Voice connection closed (${ev.code})`))
          this.stop('server')
        }
      })
      audioTimer = setInterval(flushAudioWindow, 2000)
    },
    sendText(text) {
      const said = String(text || '').trim()
      if (!said || closed) return
      if (!sessionReady) {
        pendingText = said
        onUserOpen?.(`typed-pending`)
        onUserText?.('typed-pending', said)
        return
      }
      injectText(said)
    },
    stop(by = 'client') {
      if (closed) return
      closed = true
      syncReady()
      logger.log('stop', { by, phase, ready })
      if (flushTimer) {
        clearTimeout(flushTimer)
        flushTimer = 0
      }
      persistTurn()
      flushAudioWindow()
      if (audioTimer) {
        clearInterval(audioTimer)
        audioTimer = 0
      }
      clearPlayback('stop')
      try {
        ws?.close()
      } catch {
        /* ignore */
      }
      ws = null
      try {
        stream?.getTracks?.().forEach((track) => track.stop())
      } catch {
        /* ignore */
      }
      stream = null
      try {
        ctx?.close?.()
      } catch {
        /* ignore */
      }
      logger.close()
      setPhase(VoicePhase.IDLE)
      try {
        onClose?.()
      } catch {
        /* ignore */
      }
    },
  }
  return api
}
