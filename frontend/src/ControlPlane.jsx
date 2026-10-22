import { memo, useEffect, useMemo, useRef, useState } from 'react'
import { finishedCostRows } from './taskCosts'

const ICON_ASK = (
  <svg className="mode-menu__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z" />
  </svg>
)

const ICON_AGENT = (
  <svg className="mode-menu__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="M12 12c-2-2.67-4-4-6-4a4 4 0 1 0 0 8c2 0 4-1.33 6-4Zm0 0c2 2.67 4 4 6 4a4 4 0 0 0 0-8c-2 0-4 1.33-6 4Z" />
  </svg>
)

const ICON_PLAN = (
  <svg className="mode-menu__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="m3 7 2 2 4-4" />
    <path d="m3 17 2 2 4-4" />
    <path d="M13 6h8" />
    <path d="M13 12h8" />
    <path d="M13 18h8" />
  </svg>
)

const ICON_ARCHITECT = (
  <svg className="mode-menu__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <circle cx="12" cy="5" r="2" />
    <path d="m12.99 6.74 1.93 3.44" />
    <path d="M19.14 12a10 10 0 0 1-14.28 0" />
    <path d="m21 21-2.16-3.84" />
    <path d="m3 21 8.02-14.26" />
  </svg>
)

const ICON_DRAFT = (
  <svg className="mode-menu__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="M12 20h9" />
    <path d="M16.38 3.62a1 1 0 0 1 3 3L7.37 18.64a2 2 0 0 1-.86.5l-2.87.84a.5.5 0 0 1-.62-.62l.84-2.87a2 2 0 0 1 .5-.85z" />
  </svg>
)

const ICON_CHECK = (
  <svg className="mode-menu__check" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="M20 6 9 17l-5-5" />
  </svg>
)

const ICON_CHEVRON = (
  <svg className="mode-menu__chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="m6 9 6 6 6-6" />
  </svg>
)

const ICON_STEER = (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="m15 10 5 5-5 5" />
    <path d="M4 4v7a4 4 0 0 0 4 4h12" />
  </svg>
)

const ICON_STOP = (
  <svg viewBox="0 0 24 24" aria-hidden>
    <rect x="6.5" y="6.5" width="11" height="11" rx="2" fill="currentColor" />
  </svg>
)

const ICON_RESUME = (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="M7 4.5v15a1 1 0 0 0 1.5.86l12-7.5a1 1 0 0 0 0-1.72l-12-7.5A1 1 0 0 0 7 4.5z" />
  </svg>
)

const MODES = [
  { id: 'ask', label: 'Ask', hint: 'Answers without changing files. New chats open here', icon: ICON_ASK },
  { id: 'agent', label: 'Agent', hint: 'Follows the autonomy setting in Settings', icon: ICON_AGENT },
  { id: 'plan', label: 'Plan', hint: 'Looks and explains, and does not change anything', icon: ICON_PLAN },
  { id: 'architect', label: 'Architect', hint: 'Writes a proposal and stops before editing the project', icon: ICON_ARCHITECT },
  { id: 'draft', label: 'Draft', hint: 'Asks before it changes files, mail, or the screen', icon: ICON_DRAFT },
]

export function ModeMenu({ runMode, onRunMode, showAllModes = false }) {
  const [open, setOpen] = useState(false)
  const [revealed, setRevealed] = useState(false)
  const wrapRef = useRef(null)
  const triggerRef = useRef(null)
  const listRef = useRef(null)
  const current = MODES.find((m) => m.id === runMode) || MODES[0]
  const expanded = showAllModes || revealed || current.id !== 'ask'

  useEffect(() => {
    if (!open) return undefined
    const onDoc = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false)
    }
    document.addEventListener('mousedown', onDoc)
    return () => document.removeEventListener('mousedown', onDoc)
  }, [open])

  const onMenuKeyDown = (e) => {
    if (!open) return
    if (e.key === 'Escape') {
      e.preventDefault()
      setOpen(false)
      triggerRef.current?.focus()
      return
    }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
    const options = [...(listRef.current?.querySelectorAll('[role="option"]') || [])]
    if (!options.length) return
    e.preventDefault()
    const at = options.indexOf(document.activeElement)
    const step = e.key === 'ArrowDown' ? 1 : -1
    const next = at < 0 ? (step > 0 ? 0 : options.length - 1) : (at + step + options.length) % options.length
    options[next].focus()
  }

  if (!expanded) {
    return (
      <div className="mode-menu mode-menu--quiet">
        <button
          type="button"
          className="mode-menu__trigger mode-menu__more"
          aria-haspopup="listbox"
          aria-expanded={false}
          aria-label={`Run mode: ${current.label}. More run modes`}
          title={`${current.label}: ${current.hint}`}
          onClick={() => {
            setRevealed(true)
            setOpen(true)
            requestAnimationFrame(() => triggerRef.current?.focus())
          }}
        >
          {current.icon}
          <span className="mode-menu__label">{current.label}</span>
          {ICON_CHEVRON}
        </button>
      </div>
    )
  }

  return (
    <div className="mode-menu" ref={wrapRef} onKeyDown={onMenuKeyDown}>
      <button
        ref={triggerRef}
        type="button"
        className={`mode-menu__trigger${current.id !== 'ask' ? ' mode-menu__trigger--active' : ''}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`Run mode: ${current.label}. ${current.hint}`}
        title={`${current.label}: ${current.hint}`}
        onClick={() => setOpen((v) => !v)}
      >
        {current.icon}
        <span className="mode-menu__label">{current.label}</span>
        {ICON_CHEVRON}
      </button>
      {open ? (
        <div className="mode-menu__pop">
          <div className="mode-menu__pop-head" aria-hidden="true">
            Run mode
          </div>
          <div ref={listRef} role="listbox" aria-label="Run mode">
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
                  <span className="mode-menu__item-icon">{m.icon}</span>
                  <span className="mode-menu__item-text">
                    <span className="mode-menu__item-label">{m.label}</span>
                    <span className="mode-menu__hint">{m.hint}</span>
                  </span>
                  {on ? ICON_CHECK : <span className="mode-menu__check" aria-hidden="true" />}
                </button>
              )
            })}
          </div>
        </div>
      ) : null}
    </div>
  )
}

const OPEN_TASK_STATUSES = ['pending', 'active', 'blocked', 'waiting_approval', 'paused', 'error']

const TASK_STATUS = {
  pending: { label: 'Pending', chip: '' },
  active: { label: 'Running', chip: ' ui-chip--accent' },
  blocked: { label: 'Blocked', chip: ' ui-chip--warning' },
  waiting_approval: { label: 'Needs approval', chip: ' ui-chip--warning' },
  paused: { label: 'Paused', chip: ' ui-chip--warning' },
  error: { label: 'Error', chip: ' ui-chip--danger' },
}

const formatCount = (n) => Number(n || 0).toLocaleString()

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
  const [steerFor, setSteerFor] = useState('')
  const [steerText, setSteerText] = useState('')
  const showMeter = liveRuns.length > 0 || used > 0
  const meterTone = pct >= 90 ? ' control-plane__meter--danger' : pct >= 75 ? ' control-plane__meter--warning' : ''

  return (
    <div className="control-plane" role="region" aria-label="Run control">
      {showMeter || costRows.length > 0 ? (
        <div className="control-plane__row">
          {showMeter ? (
            <div className={`control-plane__meter${meterTone}`} title={`${used} / ${cap} tokens this run`}>
              <span className="control-plane__meter-name">This run</span>
              <span className="control-plane__meter-bar" aria-hidden="true">
                <span style={{ width: `${Math.max(pct, used > 0 ? 2 : 0)}%` }} />
              </span>
              <span className="control-plane__meter-label">
                {formatCount(used)} / {formatCount(cap)} tokens
                {liveUsage?.usd ? ` · $${Number(liveUsage.usd).toFixed(4)}` : ''}
              </span>
            </div>
          ) : null}
          {costRows.map((row) => (
            <span key={row.key} className="control-plane__cost">
              {row.label} ${Number(row.usd || 0).toFixed(4)}
              {' · '}
              {formatCount(row.tokens)} tokens
            </span>
          ))}
        </div>
      ) : null}
      {liveRuns.length > 0 ? (
        <ul className="control-plane__runs">
          {liveRuns.map((r) => {
            const children = (r.children || []).slice(-8)
            return (
              <li key={r.run_id} className="control-plane__run">
                <div className="control-plane__run-head">
                  <span className="control-plane__dot" aria-hidden="true" />
                  <span className="control-plane__run-title">{r.live_status || r.status}</span>
                  <span className="control-plane__task-btns">
                    <button
                      type="button"
                      className="ui-btn ui-btn--sm ui-btn--ghost"
                      onClick={() => {
                        setSteerFor(r.run_id)
                        setSteerText('')
                      }}
                    >
                      {ICON_STEER}
                      Steer
                    </button>
                    <button type="button" className="ui-btn ui-btn--sm ui-btn--danger" onClick={() => onStopRun?.(r.run_id)}>
                      {ICON_STOP}
                      Stop
                    </button>
                  </span>
                </div>
                {children.length > 0 ? (
                  <ul className="control-plane__panes">
                    {children.map((c, index) => (
                      <li key={`${r.run_id}-${c.id || c.agent || index}`} className="control-plane__pane">
                        <span className="control-plane__pane-agent">{c.agent || 'agent'}</span>
                        {c.line ? (
                          <span className="control-plane__pane-line" title={c.line}>
                            {c.line}
                          </span>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </li>
            )
          })}
        </ul>
      ) : null}
      {steerFor ? (
        <form
          className="control-plane__steer"
          onSubmit={(e) => {
            e.preventDefault()
            const note = steerText.trim()
            if (!note) return
            onSteer?.(steerFor, note)
            setSteerFor('')
            setSteerText('')
          }}
        >
          <input
            className="ui-input"
            value={steerText}
            onChange={(e) => setSteerText(e.target.value)}
            placeholder="What should it do next?"
            aria-label="Instruction for this run"
            autoFocus
          />
          <button type="submit" className="ui-btn ui-btn--sm ui-btn--primary" disabled={!steerText.trim()}>
            Send
          </button>
          <button type="button" className="ui-btn ui-btn--sm ui-btn--ghost" onClick={() => setSteerFor('')}>
            Cancel
          </button>
        </form>
      ) : null}
      {openTasks.length > 0 ? (
        <div className="control-plane__section">
          <ul className="control-plane__tasks">
            {openTasks.map((t) => {
              const status = TASK_STATUS[t.status] || { label: t.status, chip: '' }
              return (
                <li key={t.id} className="control-plane__task">
                  <span className={`ui-chip${status.chip} control-plane__status`}>{status.label}</span>
                  <div className="control-plane__task-text">
                    <span className="control-plane__task-title">{t.title || t.goal}</span>
                    {t.next_action ? <em className="control-plane__task-next">Next: {t.next_action}</em> : null}
                  </div>
                  <div className="control-plane__task-btns">
                    {t.resumable && ['paused', 'error', 'blocked', 'waiting_approval'].includes(t.status) ? (
                      <button type="button" className="ui-btn ui-btn--sm ui-btn--soft" onClick={() => onResumeTask?.(t)}>
                        {ICON_RESUME}
                        Resume
                      </button>
                    ) : null}
                    <button type="button" className="ui-btn ui-btn--sm ui-btn--ghost" onClick={() => onCancelTask?.(t.id)}>
                      Cancel
                    </button>
                  </div>
                </li>
              )
            })}
          </ul>
        </div>
      ) : null}
    </div>
  )
})
