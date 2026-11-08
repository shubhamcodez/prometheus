/**
 * SSE stream timeline phases. Keep in sync with backend agents.lifecycles.stream.
 */

export const StreamPhase = Object.freeze({
  CONTEXT: 'context',
  SUPERVISOR: 'supervisor',
  SUPERVISOR_DONE: 'supervisor_done',
  AGENT_START: 'agent_start',
  STREAM: 'stream',
  FEEDBACK_ASSESS: 'feedback_assess',
  PLAN: 'plan',
  RUN: 'run',
  DONE: 'done',
})

const KNOWN = new Set(Object.values(StreamPhase))

export function parseStreamPhase(raw, fallback = StreamPhase.CONTEXT) {
  const text = String(raw || '').trim().toLowerCase()
  return KNOWN.has(text) ? text : fallback
}

export function setStreamPhase(current, next) {
  const nxt = parseStreamPhase(next, null)
  if (!nxt) return parseStreamPhase(current)
  if (parseStreamPhase(current) === StreamPhase.DONE && nxt !== StreamPhase.DONE) {
    return StreamPhase.DONE
  }
  return nxt
}

/** False once the trail is finished, so a late status cannot append another row. */
export function streamPhaseAccepts(current) {
  return !isTerminalStreamPhase(current)
}

/** Terminal rows from the final payload stop once the trail is finished or already painted. */
export function acceptTerminalRuns(phase, alreadyPainted = false) {
  return streamPhaseAccepts(phase) && !alreadyPainted
}

export function isTerminalStreamPhase(phase) {
  return parseStreamPhase(phase) === StreamPhase.DONE
}
