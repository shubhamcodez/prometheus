/** One visible cost line per finished task, including costs saved on the task itself. */
export function finishedCostRows(finished, tasks) {
  const done = Array.isArray(finished) ? finished : []
  const priced = (Array.isArray(tasks) ? tasks : []).filter(
    (task) => Number(task?.cost_usd) > 0 || Number(task?.tokens_used) > 0,
  )
  return [
    ...done.map((row, index) => ({
      key: String(row.run_id || `run-${index}`),
      label: row.task_id || 'Run',
      usd: Number(row.usd || 0),
      tokens: Number(row.tokens_used || 0),
    })),
    ...priced
      .filter((task) => !done.some((row) => row.task_id && row.task_id === task.id))
      .map((task) => ({
        key: String(task.id),
        label: task.title || task.goal || task.id,
        usd: Number(task.cost_usd || 0),
        tokens: Number(task.tokens_used || 0),
      })),
  ].slice(-4)
}
