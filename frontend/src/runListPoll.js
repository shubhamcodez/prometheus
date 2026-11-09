/** How often the run strip reads the active-run list. */

/** Idle poll. Unchanged when no IDE file run is in flight. */
export const RUN_LIST_POLL_IDLE_MS = 5000

/**
 * While POST /workspace/run is in flight, look again on this interval.
 * The idle poll is 5s. Stop needs the id before that.
 */
export const RUN_LIST_POLL_FILE_RUN_MS = 200

export function runListPollMs(workspaceFileRun) {
  return workspaceFileRun ? RUN_LIST_POLL_FILE_RUN_MS : RUN_LIST_POLL_IDLE_MS
}

/**
 * Arm the run-list poll.
 * A file run ticks once as it arms, then on the short interval, so the
 * existing Stop control can see the id without waiting out the idle poll.
 * An idle poll does not add that first tick.
 */
export function attachRunListPoll({
  workspaceFileRun = false,
  tick,
  setInterval: schedule = setInterval,
  clearInterval: cancel = clearInterval,
} = {}) {
  if (typeof tick !== 'function') throw new TypeError('tick')
  const ms = runListPollMs(Boolean(workspaceFileRun))
  if (workspaceFileRun) tick()
  const id = schedule(tick, ms)
  return () => cancel(id)
}
