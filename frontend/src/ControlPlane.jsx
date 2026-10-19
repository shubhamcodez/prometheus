import { memo, useEffect, useMemo, useRef, useState } from 'react'
import { finishedCostRows } from './taskCosts'

const ICON_AGENT = (
  <svg className="mode-menu__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden>
    <path d="M8 8a4 4 0 1 1 0 8H5a3 3 0 0 1 0-6h10a3 3 0 1 0 0-6H8" strokeLinecap="round" />
  </svg>
)

const ICON_PLAN = (
  <svg className="mode-menu__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden>
    <path d="M8 6h12M8 12h12M8 18h12" strokeLinecap="round" />
    <circle cx="4" cy="6" r="1.2" fill="currentColor" stroke="none" />
    <circle cx="4" cy="12" r="1.2" fill="currentColor" stroke="none" />
    <circle cx="4" cy="18" r="1.2" fill="currentColor" stroke="none" />
  </svg>
)

const ICON_DRAFT = (
  <svg className="mode-menu__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden>
    <path d="M14 4H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9z" />
    <path d="M14 4v5h5" />
  </svg>
)

const ICON_CHECK = (
  <svg className="mode-menu__check" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden>
    <path d="M5 12.5l4.2 4.2L19 7.5" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

const ICON_CHEVRON = (
  <svg className="mode-menu__chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
    <path d="M6 9l6 6 6-6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

const MODES = [
  { id: 'ask', label: 'Ask', hint: 'Answers without editing. New chats open here', icon: ICON_PLAN },
  { id: 'agent', label: 'Agent', hint: 'Uses Settings → Autonomy', icon: ICON_AGENT },
  { id: 'plan', label: 'Plan', hint: 'Blocks shell, file writes, email, and GUI', icon: ICON_PLAN },
  { id: 'architect', label: 'Architect', hint: 'Proposes a plan and stops before the editor model writes', icon: ICON_PLAN },
  { id: 'draft', label: 'Draft', hint: 'Asks before those actions', icon: ICON_DRAFT },
]

export function ModeMenu({ runMode, onRunMode }) {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef(null)
  const current = MODES.find((m) => m.id === runMode) || MODES[0]

  useEffect(() => {
    if (!open) return undefined
    const onDoc = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false)
    }
    document.addEventListener('mousedown', onDoc)
    return () => document.removeEventListener('mousedown', onDoc)
  }, [open])

  return (
    <div className="mode-menu" ref={wrapRef}>
      <button
        type="button"
        className="mode-menu__trigger"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`Run mode: ${current.label}. ${current.hint}`}
        title={`${current.label}: ${current.hint}`}
        onClick={() => setOpen((v) => !v)}
      >
        {current.icon}
        <span>{current.label}</span>
        {ICON_CHEVRON}
      </button>
      {open ? (
        <div className="mode-menu__pop" role="listbox" aria-label="Run mode">
          {MODES.map((m) => {
            const on = m.id === current.id
            return (
              <button
                key={m.id}
                type="button"
                role="option"
                aria-selected={on}
                className={`mode-menu__item${on ? ' mode-menu__item--on' : ''}`}
                onClick={() => {
                  onRunMode?.(m.id)
                  setOpen(false)
                }}
              >
                {m.icon}
                <span className="mode-menu__item-text">
                  <span className="mode-menu__item-label">{m.label}</span>
                  <span className="mode-menu__hint">{m.hint}</span>
                </span>
                {on ? ICON_CHECK : null}
              </button>
            )
          })}
        </div>
      ) : null}
    </div>
  )
}

const OPEN_TASK_STATUSES = ['pending', 'active', 'blocked', 'waiting_approval', 'paused', 'error']

export const ControlPlane = memo(function ControlPlane({
  liveUsage,
  tasks,
  runs,
  finishedCosts,
  onResumeTask,
  onCancelTask,
  onStopRun,
  onSteer,
}) {
  const used = liveUsage?.tokens_used || 0
  const cap = liveUsage?.max_tokens ?? 80000
  const pct = cap ? Math.min(100, Math.round((used / cap) * 100)) : 0
  const openTasks = useMemo(
    () => (tasks || []).filter((t) => OPEN_TASK_STATUSES.includes(t.status)),
    [tasks],
  )
  const liveRuns = useMemo(() => runs || [], [runs])
  const costRows = finishedCostRows(finishedCosts, tasks)

  return (
    <div className="control-plane" role="region" aria-label="Run control">
      <div className="control-plane__row">
        <div className="control-plane__meter" title={`${used} / ${cap} tokens this run`}>
          <span className="control-plane__meter-label">
            {used} / {cap} tok{liveUsage?.usd ? ` · $${Number(liveUsage.usd).toFixed(4)}` : ''}
          </span>
          <span className="control-plane__meter-bar" aria-hidden="true">
            <span style={{ width: `${Math.max(pct, used > 0 ? 2 : 0)}%` }} />
          </span>
        </div>
        {costRows.map((row) => (
          <span key={row.key} className="control-plane__meter-label">
            {row.label} ${Number(row.usd || 0).toFixed(4)}
            {' · '}
            {row.tokens || 0} tok
          </span>
        ))}
      </div>
      {liveRuns.length > 0 ? (
        <ul className="control-plane__runs control-plane__runs--panes">
          {liveRuns.flatMap((r) => {
            const children = (r.children || []).slice(-8)
            const panes = [
              { key: r.run_id, title: r.live_status || r.status, line: '', stop: true },
              ...children.map((c, index) => ({
                key: `${r.run_id}-${c.id || c.agent || index}`,
                title: c.agent || 'agent',
                line: c.line || '',
                stop: false,
              })),
            ]
            return panes.map((pane) => (
              <li key={pane.key} className="control-plane__run">
                <span>
                  {pane.title}
                  {pane.line ? <em className="control-plane__pane-line">{pane.line}</em> : null}
                </span>
                {pane.stop ? (
                  <span className="control-plane__task-btns">
                    <button type="button" className="control-plane__mini" onClick={() => onStopRun?.(r.run_id)}>
                      Stop
                    </button>
                    <button
                      type="button"
                      className="control-plane__mini"
                      onClick={() => {
                        const note = window.prompt('Steer this run (one instruction):')
                        if (note) onSteer?.(r.run_id, note)
                      }}
                    >
                      Steer
                    </button>
                  </span>
                ) : null}
              </li>
            ))
          })}
        </ul>
      ) : null}
      {openTasks.length > 0 ? (
        <ul className="control-plane__tasks">
          {openTasks.map((t) => (
            <li key={t.id} className="control-plane__task">
              <div>
                <strong>{t.status}</strong> {t.title || t.goal}
                {t.next_action ? <em> · next: {t.next_action}</em> : null}
              </div>
              <div className="control-plane__task-btns">
                {t.resumable && ['paused', 'error', 'blocked', 'waiting_approval'].includes(t.status) ? (
                  <button type="button" className="control-plane__mini" onClick={() => onResumeTask?.(t)}>
                    Resume
                  </button>
                ) : null}
                <button type="button" className="control-plane__mini" onClick={() => onCancelTask?.(t.id)}>
                  Cancel
                </button>
              </div>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
})
