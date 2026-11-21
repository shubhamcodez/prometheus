/**
 * Strongest automated F09 mid-frame reconnect proof without a live browser
 * EventSource (this client uses fetch + ReadableStream SSE; Playwright is not
 * a frontend dep). Proves:
 * 1. reconcile calls after_seq
 * 2. assistant turns are not duplicated
 * 3. a mid-frame stream close (no done) + durable commit → UI merge recovers once
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { closedStreamError } from './streamClose.js'
import {
  maxKnownSeq,
  mergeMessagesAfterReplay,
  reconcileAfterMidFrameDrop,
  shouldReconcileOnStreamError,
} from './sseReplayReconcile.js'

test('STREAM_CLOSED mid-frame errors are reconcile candidates; abort is not', () => {
  const closed = closedStreamError(null)
  assert.equal(shouldReconcileOnStreamError(closed), true)
  assert.equal(shouldReconcileOnStreamError(closed, { aborted: true }), false)
  assert.equal(shouldReconcileOnStreamError(new DOMException('Aborted', 'AbortError')), false)
})

test('merge upgrades an optimistic assistant instead of duplicating', () => {
  const local = [
    { id: 'u1', role: 'user', content: 'ping', seq: 3 },
    { id: 'local-asst', role: 'assistant', content: 'pong durable' }, // no seq yet
  ]
  const replay = [{ id: 'a1', role: 'assistant', content: 'pong durable', seq: 4 }]
  const { messages, added } = mergeMessagesAfterReplay(local, replay)
  assert.equal(added.length, 0)
  assert.equal(messages.length, 2)
  assert.equal(messages[1].seq, 4)
  assert.equal(messages[1].id, 'a1')
  assert.equal(messages.filter((m) => m.role === 'assistant').length, 1)
})

test('merge skips replay rows already present by seq/id', () => {
  const local = [
    { id: 'u1', role: 'user', content: 'ping', seq: 1 },
    { id: 'a1', role: 'assistant', content: 'pong', seq: 2 },
  ]
  const { messages, added } = mergeMessagesAfterReplay(local, [
    { id: 'a1', role: 'assistant', content: 'pong', seq: 2 },
  ])
  assert.equal(added.length, 0)
  assert.equal(messages.length, 2)
})

test('reconcileAfterMidFrameDrop uses after_seq and does not duplicate assistants', async () => {
  const calls = []
  const local = [
    { id: 'u1', role: 'user', content: 'ping', seq: 7 },
    // Partial live paint before the stream body closed mid-frame:
    { role: 'assistant', content: 'hello from durable commit' },
  ]
  const result = await reconcileAfterMidFrameDrop({
    chatId: 'chat-mid-frame',
    afterSeq: 7,
    localMessages: local,
    fetchAfterSeq: async (chatId, afterSeq) => {
      calls.push({ chatId, afterSeq })
      assert.equal(chatId, 'chat-mid-frame')
      assert.equal(afterSeq, 7)
      return {
        chat_id: chatId,
        after_seq: afterSeq,
        messages: [
          {
            id: 'asst-server',
            role: 'assistant',
            content: 'hello from durable commit',
            seq: 8,
          },
        ],
      }
    },
  })
  assert.deepEqual(calls, [{ chatId: 'chat-mid-frame', afterSeq: 7 }])
  assert.equal(result.requestedAfterSeq, 7)
  assert.equal(result.recoveredAssistant, true) // upgraded optimistic assistant in place
  assert.equal(result.upgraded, 1)
  assert.equal(result.messages.filter((m) => m.role === 'assistant').length, 1)
  assert.equal(result.messages[1].seq, 8)
  assert.equal(result.messages[1].id, 'asst-server')
})

test('mid-frame drop with empty local assistant recovers exactly one assistant via after_seq', async () => {
  const afterSeq = maxKnownSeq([{ role: 'user', content: 'ping', seq: 10 }])
  assert.equal(afterSeq, 10)
  let seenAfter = null
  const result = await reconcileAfterMidFrameDrop({
    chatId: 'c2',
    afterSeq,
    localMessages: [{ role: 'user', content: 'ping', seq: 10 }],
    fetchAfterSeq: async (_id, floor) => {
      seenAfter = floor
      return {
        chat_id: 'c2',
        after_seq: floor,
        messages: [{ id: 'a', role: 'assistant', content: 'only once', seq: 11 }],
      }
    },
  })
  assert.equal(seenAfter, 10)
  assert.equal(result.recoveredAssistant, true)
  assert.deepEqual(result.assistantContents, ['only once'])
  assert.equal(result.messages.filter((m) => m.role === 'assistant').length, 1)

  // Second reconnect with the same after_seq must still not duplicate once merged.
  const again = await reconcileAfterMidFrameDrop({
    chatId: 'c2',
    afterSeq: 10,
    localMessages: result.messages,
    fetchAfterSeq: async () => ({
      chat_id: 'c2',
      after_seq: 10,
      messages: [{ id: 'a', role: 'assistant', content: 'only once', seq: 11 }],
    }),
  })
  assert.equal(again.messages.filter((m) => m.role === 'assistant').length, 1)
  assert.equal(again.added.length, 0)
})

test('simulated fetch SSE mid-frame close then after_seq reconcile (no EventSource)', async () => {
  // Mimic sendMessageStream body: run + deltas, then TCP/body end without done.
  const frames = [
    'data: {"type":"run","run_id":"run-mid"}\n\n',
    'data: {"type":"accepted","run_id":"run-mid","chat_id":"chat-x","after_seq":3,"user_message":{"id":"u","seq":3,"role":"user"}}\n\n',
    'data: {"delta":"Hel"}\n\n',
    'data: {"delta":"lo"}\n\n',
    // intentional: no done frame — mid-frame residual
  ]
  const encoder = new TextEncoder()
  let i = 0
  const stream = new ReadableStream({
    pull(controller) {
      if (i < frames.length) {
        controller.enqueue(encoder.encode(frames[i++]))
        return
      }
      controller.close()
    },
  })

  let afterSeqFromAccepted = 0
  let partial = ''
  const decoder = new TextDecoder()
  const reader = stream.getReader()
  let buffer = ''
  let sawDone = false
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() || ''
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue
      const data = JSON.parse(line.slice(6))
      if (data.type === 'accepted' && data.after_seq != null) {
        afterSeqFromAccepted = Number(data.after_seq)
      }
      if (data.delta) partial += data.delta
      if (data.done) sawDone = true
    }
  }
  assert.equal(sawDone, false)
  assert.equal(partial, 'Hello')
  assert.equal(afterSeqFromAccepted, 3)
  const midErr = closedStreamError(null)
  assert.equal(shouldReconcileOnStreamError(midErr), true)

  // Server finished the durable assistant after the client hung up.
  const ui = await reconcileAfterMidFrameDrop({
    chatId: 'chat-x',
    afterSeq: afterSeqFromAccepted,
    localMessages: [
      { id: 'u', role: 'user', content: 'hi', seq: 3 },
      // liveReply was never committed to messages; empty local assistants
    ],
    fetchAfterSeq: async (chatId, afterSeq) => {
      assert.equal(afterSeq, 3)
      assert.match(String(afterSeq), /^3$/)
      return {
        chat_id: chatId,
        after_seq: afterSeq,
        messages: [{ id: 'a', role: 'assistant', content: 'Hello world (durable)', seq: 4 }],
      }
    },
  })
  assert.equal(ui.requestedAfterSeq, 3)
  assert.equal(ui.recoveredAssistant, true)
  assert.equal(ui.messages.filter((m) => m.role === 'assistant').length, 1)
  assert.equal(ui.messages[1].content, 'Hello world (durable)')
})
