/**
 * File editor action. Save and Run are exclusive: a hotkey cannot start one
 * while the other is in flight. Matches the disabled Save / Run buttons.
 */

export const EditorAction = Object.freeze({
  IDLE: 'idle',
  SAVING: 'saving',
  RUNNING: 'running',
})

export function classifyEditorAction({ saving = false, running = false } = {}) {
  if (running) return EditorAction.RUNNING
  if (saving) return EditorAction.SAVING
  return EditorAction.IDLE
}

export function editorActionBlocksSave(action) {
  return action === EditorAction.SAVING || action === EditorAction.RUNNING
}

export function editorActionBlocksRun(action) {
  return action === EditorAction.SAVING || action === EditorAction.RUNNING
}
