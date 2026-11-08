/**
 * Durable task status labels mirrored from backend agents.lifecycles.task.
 */

export const TaskStatus = Object.freeze({
  PENDING: 'pending',
  ACTIVE: 'active',
  BLOCKED: 'blocked',
  WAITING_APPROVAL: 'waiting_approval',
  PAUSED: 'paused',
  COMPLETE: 'complete',
  COMPLETED: 'completed',
  ERROR: 'error',
  CANCELLED: 'cancelled',
  CANCELED: 'canceled',
  SKIPPED: 'skipped',
})

export const OPEN_TASK_STATUSES = Object.freeze([
  TaskStatus.PENDING,
  TaskStatus.ACTIVE,
  TaskStatus.BLOCKED,
  TaskStatus.WAITING_APPROVAL,
  TaskStatus.PAUSED,
  TaskStatus.ERROR,
])

export function isOpenTaskStatus(status) {
  const text = String(status ?? '').trim().toLowerCase()
  return OPEN_TASK_STATUSES.includes(text)
}
