/** Stop ends the open composer only when that composer is the run being stopped. */
export function shouldAbortComposer(stoppedRunId, composerRunId) {
  return Boolean(stoppedRunId) && String(stoppedRunId) === String(composerRunId || '')
}

/** Resume posts into the task's own chat. */
export function resumeChatId(task, openChatId) {
  const owned = String(task?.chat_id || '').trim()
  return owned || String(openChatId || '')
}
