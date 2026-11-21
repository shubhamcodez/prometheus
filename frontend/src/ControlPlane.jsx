import { memo, useEffect, useMemo, useRef, useState } from 'react'
import { finishedCostRows } from './taskCosts'
import { Icon } from './icons'
import { TaskStatus, isOpenTaskStatus } from './taskLifecycle'
import { classifySpendPhase, spendMeterTone, spendPhaseLabel } from './spendLifecycle'

const ICON_CHECK = <Icon name="check" className="mode-menu__check" />
const ICON_CHEVRON = <Icon name="chevronDown" className="mode-menu__chevron" size={14} />
const ICON_STEER = <Icon name="reply" size={14} />
const ICON_STOP = <Icon name="stop" size={14} />
const ICON_RESUME = <Icon name="play" size={14} />

const MODES = [
  { id: 'ask', label: 'Ask', hint: 'Answers without changing files. New chats open here', icon: 'ask' },
  { id: 'agent', label: 'Agent', hint: 'Follows the autonomy setting in Settings', icon: 'agent' },
  { id: 'plan', label: 'Plan', hint: 'Looks and explains, and does not change anything', icon: 'plan' },
  { id: 'architect', label: 'Architect', hint: 'Writes a proposal and stops before editing the project', icon: 'architect' },
  { id: 'draft', label: 'Draft', hint: 'Asks before it changes files, mail, or the screen', icon: 'draft' },
]

/** Assistance preference — orthogonal to Ask/Agent security run modes (S4 / §15.1). */
const ASSISTANCE_MODES = [
  { id: 'do', label: 'Do', hint: 'Complete the task; does not mark your skill improved', icon: 'do' },
  {
    id: 'collaborate',
    label: 'Collaborate',
    hint: 'Assist on request; preserves your authorship where observable',
    icon: 'collaborate',
  },
  {
    id: 'coach',
    label: 'Coach',
    hint: 'Hints on request after learning opt-in; never forces a quiz',
    icon: 'coach',
  },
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
          <Icon name={current.icon} className="mode-menu__icon" />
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
        <Icon name={current.icon} className="mode-menu__icon" />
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
                  <span className="mode-menu__item-icon">
                    <Icon name={m.icon} className="mode-menu__icon" />
                  </span>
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

export function AssistanceModeMenu({
  assistanceMode = 'do',
  learningEnrolled = false,
  onAssistanceMode,
  onEnroll,
}) {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef(null)
  const triggerRef = useRef(null)
  const listRef = useRef(null)
  const current = ASSISTANCE_MODES.find((m) => m.id === assistanceMode) || ASSISTANCE_MODES[0]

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

  return (
    <div className="mode-menu mode-menu--assist" ref={wrapRef} onKeyDown={onMenuKeyDown}>
      <button
        ref={triggerRef}
        type="button"
        className={`mode-menu__trigger${current.id !== 'do' ? ' mode-menu__trigger--active' : ''}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`Assistance: ${current.label}. ${current.hint}. Orthogonal to run mode.`}
        title={`Assistance ${current.label}: ${current.hint}`}
        onClick={() => setOpen((v) => !v)}
      >
        <Icon name={current.icon} className="mode-menu__icon" />
        <span className="mode-menu__label">{current.label}</span>
        {ICON_CHEVRON}
      </button>
      {open ? (
        <div className="mode-menu__pop">
          <div className="mode-menu__pop-head" aria-hidden="true">
            Assistance
          </div>
          <div ref={listRef} role="listbox" aria-label="Assistance mode">
            {ASSISTANCE_MODES.map((m) => {
              const on = m.id === current.id
              const needsEnroll = m.id === 'coach' && !learningEnrolled
              return (
                <button
                  key={m.id}
                  type="button"
                  role="option"
                  aria-selected={on}
                  className={`mode-menu__item${on ? ' mode-menu__item--on' : ''}`}
                  onClick={async () => {
                    if (needsEnroll && onEnroll) {
                      const ok = await onEnroll()
                      if (!ok) {
                        setOpen(false)
                        return
                      }
                    }
                    onAssistanceMode?.(m.id)
                    setOpen(false)
                  }}
                >
                  <span className="mode-menu__item-icon">
                    <Icon name={m.icon} className="mode-menu__icon" />
                  </span>
                  <span className="mode-menu__item-text">
                    <span className="mode-menu__item-label">{m.label}</span>
                    <span className="mode-menu__hint">
                      {needsEnroll ? `${m.hint} (opt-in required)` : m.hint}
                    </span>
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

const TASK_STATUS = {
  [TaskStatus.PENDING]: { label: 'Pending', chip: '' },
  [TaskStatus.ACTIVE]: { label: 'Running', chip: ' ui-chip--accent' },
  [TaskStatus.BLOCKED]: { label: 'Blocked', chip: ' ui-chip--warning' },
  [TaskStatus.WAITING_APPROVAL]: { label: 'Needs approval', chip: ' ui-chip--warning' },
  [TaskStatus.PAUSED]: { label: 'Paused', chip: ' ui-chip--warning' },
  [TaskStatus.ERROR]: { label: 'Error', chip: ' ui-chip--danger' },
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
  const warn = liveUsage?.warn_tokens ?? Math.floor(cap / 2)
  const remaining = Math.max(0, cap - used)
  const pct = cap ? Math.min(100, Math.round((used / cap) * 100)) : 0
  const openTasks = useMemo(
    () => (tasks || []).filter((t) => isOpenTaskStatus(t.status)),
    [tasks],
  )
  const liveRuns = useMemo(() => runs || [], [runs])
  const costRows = finishedCostRows(finishedCosts, tasks)
  const [steerFor, setSteerFor] = useState('')
  const [steerText, setSteerText] = useState('')
  const showMeter = liveRuns.length > 0 || used > 0
  const spendPhase = classifySpendPhase({ used, cap, warn })
  const meterTone = spendMeterTone(spendPhase)

  return (
    <div className="control-plane" role="region" aria-label="Run control">
      {showMeter || costRows.length > 0 ? (
        <div className="control-plane__row">
          {showMeter ? (
            <div
              className={`control-plane__meter${meterTone}`}
              title={`Run allowance: ${used} used of ${cap} (warn at ${warn}). ${remaining} left.`}
            >
              <span className="control-plane__meter-name">Allowance</span>
              <span className="sr-only">{spendPhaseLabel(spendPhase)}</span>
              <span className="control-plane__meter-bar" aria-hidden="true">
                <span style={{ width: `${Math.max(pct, used > 0 ? 2 : 0)}%` }} />
              </span>
              <span className="control-plane__meter-label">
                {formatCount(used)} / {formatCount(cap)} · {formatCount(remaining)} left
                {liveUsage?.usd != null ? ` · $${Number(liveUsage.usd).toFixed(4)}` : ''}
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
                  <span className="control-plane__run-title" title={r.live_status || r.status}>
                    {r.live_status || r.status}
                  </span>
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
                    {t.resumable && isOpenTaskStatus(t.status) ? (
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
