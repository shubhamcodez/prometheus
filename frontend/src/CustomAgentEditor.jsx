import { cloneElement, useEffect, useId, useMemo, useRef, useState } from 'react'
import {
  deleteCustomAgent,
  deleteCustomAgentKnowledge,
  deleteCustomAgentRoutine,
  deleteCustomAgentSkill,
  duplicateCustomAgent,
  getCustomAgent,
  getCustomAgentToolCatalog,
  patchCustomAgent,
  saveCustomAgentMemory,
  saveCustomAgentRoutine,
  saveCustomAgentSkill,
  testCustomAgentRoutine,
  uploadCustomAgentKnowledge,
} from './api'

const TABS = [
  { id: 'profile', label: 'Profile' },
  { id: 'memory', label: 'Memory' },
  { id: 'skills', label: 'Skills' },
  { id: 'tools', label: 'Tools' },
  { id: 'knowledge', label: 'Knowledge' },
  { id: 'schedule', label: 'Routines' },
]

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

const RUN_STATUS = {
  ok: { label: 'Succeeded', tone: 'success' },
  error: { label: 'Failed', tone: 'danger' },
  quiet_hours: { label: 'Held for quiet hours', tone: 'warning' },
}

const EMPTY_SKILL = {
  name: '',
  description: '',
  body: `# Instructions\n\n1. When to use this skill\n2. Required inputs\n3. Sequence of work\n4. How to validate the result\n5. What to return\n6. What requires approval\n`,
}

function localTz() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'local'
  } catch {
    return 'local'
  }
}

function formatBytes(n) {
  const x = Number(n) || 0
  if (x < 1024) return `${x} B`
  if (x < 1024 * 1024) return `${Math.round(x / 1024)} KB`
  return `${(x / (1024 * 1024)).toFixed(1)} MB`
}

function formatWhen(iso) {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
  } catch {
    return iso
  }
}

function formatClock(hhmm) {
  const m = /^(\d{1,2}):(\d{2})/.exec(String(hhmm || ''))
  if (!m) return hhmm || ''
  try {
    return new Date(2000, 0, 1, Number(m[1]), Number(m[2])).toLocaleTimeString([], {
      hour: 'numeric',
      minute: '2-digit',
    })
  } catch {
    return hhmm
  }
}

/** Plain-language summary of a routine schedule; mirrors the backend's defaults (empty weekdays = every day). */
function describeSchedule(schedule) {
  const sch = schedule || {}
  if (sch.kind === 'interval') {
    const minutes = Math.max(5, Number(sch.interval_minutes) || 60)
    if (minutes % 60 === 0) return minutes === 60 ? 'Every hour' : `Every ${minutes / 60} hours`
    return `Every ${minutes} minutes`
  }
  if (sch.kind === 'once') return sch.at ? `Once, ${formatWhen(sch.at)}` : 'Once'
  const days = [...new Set((sch.weekdays || []).map(Number))].filter((d) => d >= 0 && d < 7).sort((a, b) => a - b)
  let when = 'Every day'
  if (days.length && days.length < 7) {
    if (days.join() === '0,1,2,3,4') when = 'Weekdays'
    else if (days.join() === '5,6') when = 'Weekends'
    else when = days.map((d) => WEEKDAYS[d]).join(', ')
  }
  return `${when} at ${formatClock(sch.time || '08:00')}`
}

function runStatus(status) {
  return RUN_STATUS[status] || { label: status ? String(status).replace(/_/g, ' ') : 'Not run yet', tone: 'neutral' }
}

function toolLabel(name) {
  const text = String(name || '').replace(/[_-]+/g, ' ').trim()
  return text ? text[0].toUpperCase() + text.slice(1) : 'Tool'
}

function Icon({ children }) {
  return (
    <svg
      className="agent-icon"
      viewBox="0 0 24 24"
      width="16"
      height="16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  )
}

const IconClose = () => (
  <Icon>
    <path d="M18 6 6 18M6 6l12 12" />
  </Icon>
)
const IconTrash = () => (
  <Icon>
    <path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3" />
  </Icon>
)
const IconPencil = () => (
  <Icon>
    <path d="M4 20h4L19 9a2.83 2.83 0 0 0-4-4L4 16v4Z" />
    <path d="m13.5 6.5 4 4" />
  </Icon>
)
const IconPlay = () => (
  <Icon>
    <path d="M8 5.5v13l10.5-6.5L8 5.5Z" />
  </Icon>
)
const IconUpload = () => (
  <Icon>
    <path d="M12 15V4M7.5 8.5 12 4l4.5 4.5M5 15v3a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-3" />
  </Icon>
)
const IconFile = () => (
  <Icon>
    <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z" />
    <path d="M14 3v5h5M9 13h6M9 17h4" />
  </Icon>
)
const IconSpark = () => (
  <Icon>
    <path d="M12 3.5 13.8 9l5.7 1.8-5.7 1.9L12 18.5l-1.8-5.8-5.7-1.9L10.2 9 12 3.5Z" />
    <path d="M19 16v4M17 18h4" />
  </Icon>
)
const IconClock = () => (
  <Icon>
    <circle cx="12" cy="12" r="8.5" />
    <path d="M12 7.5V12l3 2" />
  </Icon>
)
const IconCheck = () => (
  <Icon>
    <path d="m5 12.5 4.5 4.5L19 7.5" />
  </Icon>
)
const IconAlert = () => (
  <Icon>
    <circle cx="12" cy="12" r="8.5" />
    <path d="M12 8v4.5M12 16h.01" />
  </Icon>
)
const IconCopy = () => (
  <Icon>
    <rect x="8" y="8" width="12" height="12" rx="2" />
    <path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" />
  </Icon>
)
const IconShield = () => (
  <Icon>
    <path d="M12 3.5 5 6.5v5c0 4.3 2.9 7.9 7 9 4.1-1.1 7-4.7 7-9v-5l-7-3Z" />
  </Icon>
)

function Field({ label, help, className = '', children }) {
  const id = useId()
  const helpId = help ? `${id}-help` : undefined
  return (
    <div className={`agent-field${className ? ` ${className}` : ''}`}>
      <label className="agent-field__label" htmlFor={id}>
        {label}
      </label>
      {cloneElement(children, { id, 'aria-describedby': helpId })}
      {help ? (
        <p className="agent-field__help" id={helpId}>
          {help}
        </p>
      ) : null}
    </div>
  )
}

function Toggle({ label, help, checked, onChange }) {
  const id = useId()
  return (
    <label className="agent-toggle">
      <span className="agent-toggle__text">
        <span className="agent-toggle__label" id={`${id}-label`}>
          {label}
        </span>
        {help ? (
          <span className="agent-toggle__help" id={`${id}-help`}>
            {help}
          </span>
        ) : null}
      </span>
      <input
        type="checkbox"
        className="agent-switch"
        checked={checked}
        onChange={onChange}
        aria-labelledby={`${id}-label`}
        aria-describedby={help ? `${id}-help` : undefined}
      />
    </label>
  )
}

function EmptyState({ icon, title, children }) {
  return (
    <li className="agent-empty">
      <span className="agent-empty__icon" aria-hidden="true">
        {icon}
      </span>
      <p className="agent-empty__title">{title}</p>
      <p className="agent-empty__text">{children}</p>
    </li>
  )
}

export function CustomAgentEditor({ agentId, onClose, onChanged, onDeleted }) {
  const [tab, setTab] = useState('profile')
  const [agent, setAgent] = useState(null)
  const [toolsCatalog, setToolsCatalog] = useState({ tools: [], groups: [] })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [flash, setFlash] = useState('')
  const [skillDraft, setSkillDraft] = useState(EMPTY_SKILL)
  const [editingSkillId, setEditingSkillId] = useState(null)
  const [routineDraft, setRoutineDraft] = useState({
    name: 'Daily run',
    prompt: '',
    enabled: true,
    skill_id: '',
    kind: 'daily',
    time: '08:00',
    timezone: localTz(),
    weekdays: [0, 1, 2, 3, 4],
    at: '',
    interval_minutes: 60,
    run_mode: 'isolated',
    respect_quiet_hours: true,
  })
  const [editingRoutineId, setEditingRoutineId] = useState(null)
  const drawerRef = useRef(null)
  const uid = useId()

  const load = async () => {
    if (!agentId) return
    setError('')
    try {
      const data = await getCustomAgent(agentId)
      setAgent(data)
    } catch (e) {
      setError(e?.message || 'Could not load agent.')
    }
  }

  useEffect(() => {
    load()
    getCustomAgentToolCatalog()
      .then(setToolsCatalog)
      .catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentId])

  useEffect(() => {
    // preventScroll: the app root clips overflow, and a scrolling focus would shift the whole window sideways.
    drawerRef.current?.focus({ preventScroll: true })
  }, [agentId])

  const ping = (msg) => {
    setFlash(msg)
    window.setTimeout(() => setFlash(''), 2200)
    onChanged?.()
  }

  const saveProfile = async (patch) => {
    setBusy(true)
    setError('')
    try {
      const data = await patchCustomAgent(agentId, patch)
      setAgent(data)
      ping('Saved')
    } catch (e) {
      setError(e?.message || 'Save failed.')
    }
    setBusy(false)
  }

  const knownToolNames = useMemo(() => {
    const fromGroups = (toolsCatalog.groups || []).flatMap((g) => g.tools || [])
    const fromList = (toolsCatalog.tools || []).map((t) => t.name)
    return [...new Set([...fromGroups, ...fromList])]
  }, [toolsCatalog])

  // Blur first so a field that saves on blur still saves, the same as clicking Close.
  const dismiss = () => {
    const active = document.activeElement
    if (active instanceof HTMLElement && drawerRef.current?.contains(active)) active.blur()
    onClose()
  }

  const onDrawerKeyDown = (e) => {
    if (e.key !== 'Escape' || e.defaultPrevented || e.nativeEvent.isComposing) return
    e.preventDefault()
    dismiss()
  }

  const onTabsKeyDown = (e) => {
    const i = TABS.findIndex((t) => t.id === tab)
    let next
    if (e.key === 'ArrowRight') next = (i + 1) % TABS.length
    else if (e.key === 'ArrowLeft') next = (i - 1 + TABS.length) % TABS.length
    else if (e.key === 'Home') next = 0
    else if (e.key === 'End') next = TABS.length - 1
    else return
    e.preventDefault()
    setTab(TABS[next].id)
    e.currentTarget.querySelectorAll('[role="tab"]')[next]?.focus()
  }

  const tabDomId = (id) => `${uid}-tab-${id}`
  const panelDomId = (id) => `${uid}-panel-${id}`
  const initial = (agent?.name || '').trim().charAt(0).toUpperCase()

  return (
    <>
      <div className="agent-drawer-scrim" aria-hidden="true" onClick={dismiss} />
      <aside
        ref={drawerRef}
        className="agent-drawer"
        aria-label={agent ? `${agent.name} settings` : 'Agent settings'}
        tabIndex={-1}
        onKeyDown={onDrawerKeyDown}
      >
        <header className="agent-drawer__head">
          <span className={`agent-avatar${agent ? '' : ' agent-avatar--loading'}`} aria-hidden="true">
            {agent ? agent.emoji || initial || <IconSpark /> : null}
          </span>
          <div className="agent-drawer__titles">
            <h2 className="agent-drawer__name">{agent ? agent.name || 'Untitled agent' : 'Agent'}</h2>
            <p className="agent-drawer__sub">
              {agent ? agent.title || 'Custom agent' : error ? 'Something went wrong' : 'Loading…'}
            </p>
          </div>
          <button
            type="button"
            className="ui-btn ui-btn--ghost ui-btn--icon agent-drawer__close"
            onClick={onClose}
            aria-label="Close agent settings"
            title="Close (Esc)"
          >
            <IconClose />
          </button>
        </header>

        {!agent ? (
          <div className="agent-drawer__state">
            {error ? (
              <>
                <span className="agent-empty__icon agent-empty__icon--danger" aria-hidden="true">
                  <IconAlert />
                </span>
                <p className="agent-empty__title">Couldn’t open this agent</p>
                <p className="agent-empty__text" role="alert">
                  {error}
                </p>
              </>
            ) : (
              <>
                <span className="agent-spinner agent-spinner--lg" aria-hidden="true" />
                <p className="agent-empty__text" role="status">
                  Loading agent…
                </p>
              </>
            )}
          </div>
        ) : (
          <>
            <div
              className="agent-drawer__tabs"
              role="tablist"
              aria-label="Agent settings sections"
              onKeyDown={onTabsKeyDown}
            >
              {TABS.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  id={tabDomId(t.id)}
                  aria-selected={tab === t.id}
                  aria-controls={tab === t.id ? panelDomId(t.id) : undefined}
                  tabIndex={tab === t.id ? 0 : -1}
                  className={`agent-drawer__tab${tab === t.id ? ' agent-drawer__tab--active' : ''}`}
                  onClick={() => setTab(t.id)}
                >
                  {t.label}
                </button>
              ))}
            </div>
            {error ? (
              <div className="agent-alert" role="alert">
                <IconAlert />
                <span>{error}</span>
              </div>
            ) : null}

            <div
              key={tab}
              className="agent-drawer__body"
              role="tabpanel"
              id={panelDomId(tab)}
              aria-labelledby={tabDomId(tab)}
            >
              {tab === 'profile' ? (
                <div className="agent-form">
                  <section className="agent-section" aria-labelledby={`${uid}-identity`}>
                    <h3 className="ui-label" id={`${uid}-identity`}>
                      Identity
                    </h3>
                    <div className="agent-field-row agent-field-row--identity">
                      <Field label="Emoji">
                        <input
                          className="ui-input agent-emoji-input"
                          value={agent.emoji || ''}
                          maxLength={8}
                          onChange={(e) => setAgent({ ...agent, emoji: e.target.value })}
                          onBlur={(e) => saveProfile({ emoji: e.target.value })}
                        />
                      </Field>
                      <Field label="Name">
                        <input
                          className="ui-input"
                          value={agent.name || ''}
                          onChange={(e) => setAgent({ ...agent, name: e.target.value })}
                          onBlur={(e) => saveProfile({ name: e.target.value })}
                        />
                      </Field>
                    </div>
                    <Field label="Title" help="A short job title, shown under the name.">
                      <input
                        className="ui-input"
                        value={agent.title || ''}
                        placeholder="e.g. Expense manager"
                        onChange={(e) => setAgent({ ...agent, title: e.target.value })}
                        onBlur={(e) => saveProfile({ title: e.target.value })}
                      />
                    </Field>
                  </section>

                  <section className="agent-section" aria-labelledby={`${uid}-instructions`}>
                    <h3 className="ui-label" id={`${uid}-instructions`}>
                      Instructions
                    </h3>
                    <Field
                      label="Job description"
                      help="Part of every prompt for this agent. Describe one job and how you like it done."
                    >
                      <textarea
                        className="ui-input"
                        rows={6}
                        value={agent.description || ''}
                        placeholder="One job, working style, and approval boundary."
                        onChange={(e) => setAgent({ ...agent, description: e.target.value })}
                        onBlur={(e) => saveProfile({ description: e.target.value })}
                      />
                    </Field>
                    <Field label="Approval boundary" help="What it must never do without asking you first.">
                      <textarea
                        className="ui-input"
                        rows={3}
                        value={agent.approval_boundary || ''}
                        onChange={(e) => setAgent({ ...agent, approval_boundary: e.target.value })}
                        onBlur={(e) => saveProfile({ approval_boundary: e.target.value })}
                      />
                    </Field>
                  </section>

                  <section className="agent-section" aria-labelledby={`${uid}-options`}>
                    <h3 className="ui-label" id={`${uid}-options`}>
                      Options
                    </h3>
                    <div className="agent-toggles">
                      <Toggle
                        label="Pin to top"
                        help="List it first in the Agents menu."
                        checked={!!agent.pinned}
                        onChange={(e) => saveProfile({ pinned: e.target.checked })}
                      />
                      <Toggle
                        label="Hide from the Agents menu"
                        help="It moves to the Hidden group at the bottom of the Agents menu. Its routines keep running."
                        checked={!!agent.hidden}
                        onChange={(e) => saveProfile({ hidden: e.target.checked })}
                      />
                      <Toggle
                        label="Memory"
                        help="Use the notes in the Memory tab, and let “remember …” add new ones."
                        checked={!!agent.memory_enabled}
                        onChange={(e) => saveProfile({ memory_enabled: e.target.checked })}
                      />
                    </div>
                  </section>

                  <section className="agent-action-card" aria-labelledby={`${uid}-duplicate`}>
                    <div className="agent-action-card__text">
                      <h3 className="agent-action-card__title" id={`${uid}-duplicate`}>
                        Duplicate
                      </h3>
                      <p className="agent-action-card__help">
                        Copies its instructions, skills, tools, memory, and files. Routines aren’t copied.
                      </p>
                    </div>
                    <button
                      type="button"
                      className="ui-btn"
                      disabled={busy}
                      onClick={async () => {
                        setBusy(true)
                        try {
                          const copy = await duplicateCustomAgent(agentId)
                          ping(`Duplicated as ${copy.name}`)
                          onChanged?.(copy)
                        } catch (e) {
                          setError(e?.message || 'Duplicate failed.')
                        }
                        setBusy(false)
                      }}
                    >
                      <IconCopy />
                      Duplicate
                    </button>
                  </section>

                  <section className="agent-action-card agent-action-card--danger" aria-labelledby={`${uid}-delete`}>
                    <div className="agent-action-card__text">
                      <h3 className="agent-action-card__title" id={`${uid}-delete`}>
                        Delete this agent
                      </h3>
                      <p className="agent-action-card__help">
                        Removes its chat, skills, knowledge, and routines. This can’t be undone.
                      </p>
                    </div>
                    <button
                      type="button"
                      className="ui-btn ui-btn--danger"
                      disabled={busy}
                      onClick={async () => {
                        if (!confirm(`Delete ${agent.name}? This removes its chat, skills, knowledge, and routines.`))
                          return
                        setBusy(true)
                        try {
                          await deleteCustomAgent(agentId)
                          onDeleted?.(agentId)
                        } catch (e) {
                          setError(e?.message || 'Delete failed.')
                          setBusy(false)
                        }
                      }}
                    >
                      <IconTrash />
                      Delete agent
                    </button>
                  </section>
                </div>
              ) : null}

              {tab === 'memory' ? (
                <div className="agent-form agent-form--tight">
                  <p className="agent-intro">
                    Long-term notes for this agent, kept in <code>MEMORY.md</code>. Saying <code>remember …</code> in
                    its chat adds a line. Don’t keep data that changes often here.
                  </p>
                  {!agent.memory_enabled ? (
                    <p className="agent-note">
                      <IconAlert />
                      <span>Memory is off, so these notes aren’t used. Turn it on in Profile.</span>
                    </p>
                  ) : null}
                  <Field label="MEMORY.md">
                    <textarea
                      className="ui-input agent-code"
                      rows={14}
                      value={agent.memory || ''}
                      onChange={(e) => setAgent({ ...agent, memory: e.target.value })}
                    />
                  </Field>
                  <div className="agent-form__actions">
                    <button
                      type="button"
                      className="ui-btn ui-btn--primary"
                      disabled={busy}
                      onClick={async () => {
                        setBusy(true)
                        try {
                          const data = await saveCustomAgentMemory(agentId, agent.memory || '')
                          setAgent({ ...agent, memory: data.content })
                          ping('Memory saved')
                        } catch (e) {
                          setError(e?.message || 'Could not save memory.')
                        }
                        setBusy(false)
                      }}
                    >
                      Save memory
                    </button>
                  </div>
                </div>
              ) : null}

              {tab === 'skills' ? (
                <div className="agent-form">
                  <p className="agent-intro">
                    Each skill is a <code>SKILL.md</code> with a description (when to use it) and step-by-step
                    instructions. Skills that match a request are loaded for that turn.
                  </p>
                  <ul className="agent-list" aria-label="Skills">
                    {(agent.skills || []).length === 0 ? (
                      <EmptyState icon={<IconSpark />} title="No skills yet">
                        Write one below to teach this agent a repeatable task.
                      </EmptyState>
                    ) : null}
                    {(agent.skills || []).map((s) => (
                      <li
                        key={s.id}
                        className={`agent-item agent-item--link${editingSkillId === s.id ? ' agent-item--active' : ''}`}
                      >
                        <span className="agent-item__icon" aria-hidden="true">
                          <IconSpark />
                        </span>
                        <button
                          type="button"
                          className="agent-item__main"
                          title="Edit skill"
                          onClick={() => {
                            setEditingSkillId(s.id)
                            setSkillDraft({
                              name: s.name,
                              description: s.description || '',
                              body: (s.content || '').replace(/^---[\s\S]*?---\s*/, ''),
                            })
                          }}
                        >
                          <span className="agent-item__title-row">
                            <strong className="agent-item__title">{s.name}</strong>
                            {s.id === 'role-playbook' ? (
                              <span className="ui-chip agent-chip" title="Used when no other skill matches">
                                Default
                              </span>
                            ) : null}
                            {editingSkillId === s.id ? (
                              <span className="ui-chip ui-chip--accent agent-chip">Editing</span>
                            ) : null}
                          </span>
                          {s.description ? <span className="agent-item__meta">{s.description}</span> : null}
                        </button>
                        {s.id !== 'role-playbook' ? (
                          <div className="agent-item__actions">
                            <button
                              type="button"
                              className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm agent-icon-btn agent-icon-btn--danger"
                              aria-label={`Delete skill ${s.name}`}
                              title="Delete skill"
                              onClick={async () => {
                                if (!confirm(`Delete skill ${s.name}?`)) return
                                await deleteCustomAgentSkill(agentId, s.id)
                                await load()
                                ping('Skill deleted')
                              }}
                            >
                              <IconTrash />
                            </button>
                          </div>
                        ) : null}
                      </li>
                    ))}
                  </ul>

                  <section className="agent-card" aria-labelledby={`${uid}-skill-form`}>
                    <div className="agent-card__head">
                      <h3 className="agent-card__title" id={`${uid}-skill-form`}>
                        {editingSkillId ? 'Edit skill' : 'New skill'}
                      </h3>
                    </div>
                    <Field label="Name" help="A short slug: lowercase words joined by dashes.">
                      <input
                        className="ui-input"
                        value={skillDraft.name}
                        placeholder="weekly-account-health"
                        onChange={(e) => setSkillDraft({ ...skillDraft, name: e.target.value })}
                      />
                    </Field>
                    <Field
                      label="Description"
                      help="What it does and when to use it. These words decide when the skill loads."
                    >
                      <textarea
                        className="ui-input"
                        rows={3}
                        value={skillDraft.description}
                        onChange={(e) => setSkillDraft({ ...skillDraft, description: e.target.value })}
                      />
                    </Field>
                    <Field label="Instructions" help="The SKILL.md body, in Markdown.">
                      <textarea
                        className="ui-input agent-code"
                        rows={12}
                        value={skillDraft.body}
                        onChange={(e) => setSkillDraft({ ...skillDraft, body: e.target.value })}
                      />
                    </Field>
                    <div className="agent-form__actions">
                      <button
                        type="button"
                        className="ui-btn ui-btn--primary"
                        disabled={busy}
                        onClick={async () => {
                          setBusy(true)
                          setError('')
                          try {
                            await saveCustomAgentSkill(agentId, {
                              name: skillDraft.name,
                              description: skillDraft.description,
                              body: skillDraft.body,
                              skillId: editingSkillId,
                            })
                            setSkillDraft(EMPTY_SKILL)
                            setEditingSkillId(null)
                            await load()
                            ping('Skill saved')
                          } catch (e) {
                            setError(e?.message || 'Could not save skill.')
                          }
                          setBusy(false)
                        }}
                      >
                        Save skill
                      </button>
                      {editingSkillId ? (
                        <button
                          type="button"
                          className="ui-btn ui-btn--ghost"
                          onClick={() => {
                            setEditingSkillId(null)
                            setSkillDraft(EMPTY_SKILL)
                          }}
                        >
                          Cancel edit
                        </button>
                      ) : null}
                    </div>
                  </section>
                </div>
              ) : null}

              {tab === 'tools' ? (
                <div className="agent-form">
                  <p className="agent-intro">
                    This agent can only use the tools turned on here. Leave desktop, shell, send, and delete off unless
                    the job needs them.
                  </p>
                  {(toolsCatalog.groups || []).map((g) => (
                    <fieldset key={g.id} className="agent-tool-group">
                      <legend className="ui-label agent-tool-group__title">
                        {g.id === 'high_impact' ? <IconShield /> : null}
                        {g.label}
                      </legend>
                      <div className="agent-tool-grid">
                        {(g.tools || []).map((name) => {
                          const info = (toolsCatalog.tools || []).find((t) => t.name === name)
                          const checked = (agent.tools || []).includes(name)
                          return (
                            <label key={name} className={`agent-tool${checked ? ' agent-tool--on' : ''}`}>
                              <input
                                type="checkbox"
                                className="agent-checkbox"
                                checked={checked}
                                onChange={(e) => {
                                  const next = new Set(agent.tools || [])
                                  if (e.target.checked) next.add(name)
                                  else next.delete(name)
                                  const tools = [...next]
                                  setAgent({ ...agent, tools })
                                  saveProfile({ tools })
                                }}
                              />
                              <span className="agent-tool__text">
                                <span className="agent-tool__name">{toolLabel(name)}</span>
                                {info?.description ? (
                                  <span className="agent-tool__desc">{info.description}</span>
                                ) : null}
                              </span>
                            </label>
                          )
                        })}
                      </div>
                    </fieldset>
                  ))}
                  {knownToolNames.length === 0 ? (
                    <ul className="agent-list">
                      <EmptyState icon={<IconAlert />} title="Tools didn’t load">
                        Prometheus couldn’t get the tool list. Close this panel and open the agent again.
                      </EmptyState>
                    </ul>
                  ) : null}
                </div>
              ) : null}

              {tab === 'knowledge' ? (
                <div className="agent-form">
                  <p className="agent-intro">
                    Reference files this agent can read. Small text files are included in full; larger ones are
                    searched by keyword.
                  </p>
                  <div className="agent-upload">
                    <label className="ui-btn ui-btn--soft agent-upload__btn">
                      <IconUpload />
                      Upload files
                      <input
                        type="file"
                        multiple
                        className="agent-upload__input"
                        onChange={async (e) => {
                          const files = Array.from(e.target.files || [])
                          e.target.value = ''
                          if (!files.length) return
                          setBusy(true)
                          try {
                            const data = await uploadCustomAgentKnowledge(agentId, files)
                            setAgent({ ...agent, knowledge: data.files })
                            ping(`Uploaded ${data.added?.length || files.length} file(s)`)
                          } catch (err) {
                            setError(err?.message || 'Upload failed.')
                          }
                          setBusy(false)
                        }}
                      />
                    </label>
                    <span className="agent-upload__hint">
                      Text, Markdown, CSV, JSON, and code work best. PDFs and images are stored but not read.
                    </span>
                  </div>
                  <ul className="agent-list" aria-label="Knowledge files">
                    {(agent.knowledge || []).length === 0 ? (
                      <EmptyState icon={<IconFile />} title="No files yet">
                        Upload notes or docs this agent should know about.
                      </EmptyState>
                    ) : (
                      (agent.knowledge || []).map((f) => (
                        <li key={f.name} className="agent-item">
                          <span className="agent-item__icon" aria-hidden="true">
                            <IconFile />
                          </span>
                          <div className="agent-item__text">
                            <span className="agent-item__title-row">
                              <strong className="agent-item__title" title={f.name}>
                                {f.name}
                              </strong>
                            </span>
                            <span className="agent-item__meta">
                              {formatBytes(f.size)}
                              {' · '}
                              {f.indexed ? (
                                'Indexed'
                              ) : (
                                <span className="agent-item__warn" title="Only text files are read.">
                                  Stored, not read
                                </span>
                              )}
                            </span>
                          </div>
                          <div className="agent-item__actions">
                            <button
                              type="button"
                              className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm agent-icon-btn agent-icon-btn--danger"
                              aria-label={`Remove ${f.name}`}
                              title="Remove file"
                              onClick={async () => {
                                await deleteCustomAgentKnowledge(agentId, f.name)
                                await load()
                              }}
                            >
                              <IconTrash />
                            </button>
                          </div>
                        </li>
                      ))
                    )}
                  </ul>
                </div>
              ) : null}

              {tab === 'schedule' ? (
                <div className="agent-form">
                  <p className="agent-intro">
                    A routine runs a prompt (and, if you like, a skill) on a schedule while Prometheus is running.
                    Scheduled runs never send mail, delete anything, or use the desktop.
                  </p>
                  <ul className="agent-list" aria-label="Routines">
                    {(agent.routines || []).length === 0 ? (
                      <EmptyState icon={<IconClock />} title="No routines yet">
                        Add one below to run this agent on a schedule.
                      </EmptyState>
                    ) : null}
                    {(agent.routines || []).map((r) => {
                      const last = runStatus(r.last_status)
                      return (
                        <li
                          key={r.id}
                          className={`agent-item agent-item--routine${editingRoutineId === r.id ? ' agent-item--active' : ''}`}
                        >
                          <span className="agent-item__icon" aria-hidden="true">
                            <IconClock />
                          </span>
                          <div className="agent-item__text">
                            <span className="agent-item__title-row">
                              <strong className="agent-item__title">{r.name}</strong>
                              <span className={`ui-chip agent-chip${r.enabled ? ' ui-chip--success' : ''}`}>
                                {r.enabled ? 'On' : 'Paused'}
                              </span>
                              {editingRoutineId === r.id ? (
                                <span className="ui-chip ui-chip--accent agent-chip">Editing</span>
                              ) : null}
                            </span>
                            <span className="agent-item__meta">{describeSchedule(r.schedule)}</span>
                            {r.prompt ? <p className="agent-item__quote">{r.prompt}</p> : null}
                            <span className="agent-item__meta">
                              {r.enabled && r.next_run_at ? `Next ${formatWhen(r.next_run_at)} · ` : ''}
                              {r.last_status ? `Last run ${last.label.toLowerCase()}` : 'Hasn’t run yet'}
                            </span>
                            {(r.runs || []).length ? (
                              <ul className="agent-runs" aria-label="Recent runs">
                                {(r.runs || []).slice(0, 3).map((run, i) => {
                                  const s = runStatus(run.status)
                                  return (
                                    <li key={i} className="agent-run">
                                      <span className={`agent-dot agent-dot--${s.tone}`} aria-hidden="true" />
                                      <span className="agent-run__when">{formatWhen(run.at)}</span>
                                      <span className="agent-run__status">
                                        {s.label}
                                        {run.error ? ` — ${run.error}` : ''}
                                      </span>
                                    </li>
                                  )
                                })}
                              </ul>
                            ) : null}
                          </div>
                          <div className="agent-item__actions">
                            <button
                              type="button"
                              className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm agent-icon-btn"
                              aria-label={`Edit routine ${r.name}`}
                              title="Edit"
                              onClick={() => {
                                const sch = r.schedule || {}
                                setEditingRoutineId(r.id)
                                setRoutineDraft({
                                  name: r.name,
                                  prompt: r.prompt,
                                  enabled: !!r.enabled,
                                  skill_id: r.skill_id || '',
                                  kind: sch.kind || 'daily',
                                  time: sch.time || '08:00',
                                  timezone: sch.timezone || localTz(),
                                  weekdays: sch.weekdays || [0, 1, 2, 3, 4],
                                  at: sch.at || '',
                                  interval_minutes: sch.interval_minutes || 60,
                                  run_mode: r.run_mode || 'isolated',
                                  respect_quiet_hours: r.respect_quiet_hours !== false,
                                })
                              }}
                            >
                              <IconPencil />
                            </button>
                            <button
                              type="button"
                              className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm agent-icon-btn"
                              aria-label={`Test routine ${r.name} now`}
                              title="Run a test now"
                              disabled={busy}
                              onClick={async () => {
                                setBusy(true)
                                try {
                                  const data = await testCustomAgentRoutine(agentId, r.id)
                                  ping('Test run finished — see the chat')
                                  onChanged?.({ ...agent, chat_id: data.chat_id })
                                  await load()
                                } catch (e) {
                                  setError(e?.message || 'Test run failed.')
                                }
                                setBusy(false)
                              }}
                            >
                              <IconPlay />
                            </button>
                            <button
                              type="button"
                              className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm agent-icon-btn agent-icon-btn--danger"
                              aria-label={`Delete routine ${r.name}`}
                              title="Delete routine"
                              onClick={async () => {
                                if (!confirm('Delete this routine?')) return
                                await deleteCustomAgentRoutine(agentId, r.id)
                                await load()
                              }}
                            >
                              <IconTrash />
                            </button>
                          </div>
                        </li>
                      )
                    })}
                  </ul>

                  <section className="agent-card" aria-labelledby={`${uid}-routine-form`}>
                    <div className="agent-card__head">
                      <h3 className="agent-card__title" id={`${uid}-routine-form`}>
                        {editingRoutineId ? 'Edit routine' : 'New routine'}
                      </h3>
                    </div>
                    <Field label="Name">
                      <input
                        className="ui-input"
                        value={routineDraft.name}
                        onChange={(e) => setRoutineDraft({ ...routineDraft, name: e.target.value })}
                      />
                    </Field>
                    <Field label="Prompt" help="What the agent should do each time it runs.">
                      <textarea
                        className="ui-input"
                        rows={4}
                        value={routineDraft.prompt}
                        placeholder="Every weekday, run the daily briefing skill and post a watch list here."
                        onChange={(e) => setRoutineDraft({ ...routineDraft, prompt: e.target.value })}
                      />
                    </Field>
                    <Field label="Skill" help="Optional. With none picked, the agent uses whichever skills match.">
                      <select
                        className="ui-input"
                        value={routineDraft.skill_id}
                        onChange={(e) => setRoutineDraft({ ...routineDraft, skill_id: e.target.value })}
                      >
                        <option value="">None — use matching skills</option>
                        {(agent.skills || []).map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.name}
                          </option>
                        ))}
                      </select>
                    </Field>

                    <div className="agent-card__divider" role="presentation" />

                    <Field label="Repeats">
                      <select
                        className="ui-input"
                        value={routineDraft.kind}
                        onChange={(e) => setRoutineDraft({ ...routineDraft, kind: e.target.value })}
                      >
                        <option value="daily">On chosen days, at a set time</option>
                        <option value="once">Once, at a date and time</option>
                        <option value="interval">Every few minutes</option>
                      </select>
                    </Field>
                    <div className="agent-field-row">
                      {routineDraft.kind === 'interval' ? (
                        <Field label="Every (minutes)" help="Between 5 and 1,440.">
                          <input
                            className="ui-input"
                            type="number"
                            min={5}
                            max={1440}
                            value={routineDraft.interval_minutes}
                            onChange={(e) =>
                              setRoutineDraft({ ...routineDraft, interval_minutes: Number(e.target.value) || 60 })
                            }
                          />
                        </Field>
                      ) : null}
                      {routineDraft.kind === 'once' ? (
                        <Field label="Run at">
                          <input
                            className="ui-input"
                            type="datetime-local"
                            value={routineDraft.at}
                            onChange={(e) => setRoutineDraft({ ...routineDraft, at: e.target.value })}
                          />
                        </Field>
                      ) : null}
                      {routineDraft.kind === 'daily' ? (
                        <Field label="Time">
                          <input
                            className="ui-input"
                            type="time"
                            value={routineDraft.time}
                            onChange={(e) => setRoutineDraft({ ...routineDraft, time: e.target.value })}
                          />
                        </Field>
                      ) : null}
                      <Field label="Time zone">
                        <input
                          className="ui-input"
                          value={routineDraft.timezone}
                          onChange={(e) => setRoutineDraft({ ...routineDraft, timezone: e.target.value })}
                        />
                      </Field>
                    </div>
                    {routineDraft.kind === 'daily' ? (
                      <fieldset className="agent-days">
                        <legend className="agent-field__label">Days</legend>
                        <div className="agent-days__list">
                          {WEEKDAYS.map((label, i) => (
                            <label key={label} className="agent-day">
                              <input
                                type="checkbox"
                                className="agent-day__input"
                                checked={(routineDraft.weekdays || []).includes(i)}
                                onChange={(e) => {
                                  const set = new Set(routineDraft.weekdays || [])
                                  if (e.target.checked) set.add(i)
                                  else set.delete(i)
                                  setRoutineDraft({ ...routineDraft, weekdays: [...set].sort() })
                                }}
                              />
                              <span>{label}</span>
                            </label>
                          ))}
                        </div>
                        {(routineDraft.weekdays || []).length === 0 ? (
                          <p className="agent-field__help">With no days picked, it runs every day.</p>
                        ) : null}
                      </fieldset>
                    ) : null}

                    <div className="agent-card__divider" role="presentation" />

                    <Field label="Run in">
                      <select
                        className="ui-input"
                        value={routineDraft.run_mode || 'isolated'}
                        onChange={(e) => setRoutineDraft({ ...routineDraft, run_mode: e.target.value })}
                      >
                        <option value="isolated">This agent’s own chat</option>
                        <option value="continue">The Prometheus chat that’s open</option>
                      </select>
                    </Field>
                    <div className="agent-toggles">
                      <Toggle
                        label="Enabled"
                        help="Paused routines don’t run."
                        checked={!!routineDraft.enabled}
                        onChange={(e) => setRoutineDraft({ ...routineDraft, enabled: e.target.checked })}
                      />
                      <Toggle
                        label="Respect quiet hours"
                        help="Wait for quiet hours to end before running."
                        checked={routineDraft.respect_quiet_hours !== false}
                        onChange={(e) => setRoutineDraft({ ...routineDraft, respect_quiet_hours: e.target.checked })}
                      />
                    </div>
                    <div className="agent-form__actions">
                      <button
                        type="button"
                        className="ui-btn ui-btn--primary"
                        disabled={busy}
                        onClick={async () => {
                          setBusy(true)
                          setError('')
                          try {
                            const atIso =
                              routineDraft.kind === 'once' && routineDraft.at
                                ? new Date(routineDraft.at).toISOString()
                                : routineDraft.at
                            await saveCustomAgentRoutine(
                              agentId,
                              {
                                name: routineDraft.name,
                                prompt: routineDraft.prompt,
                                enabled: routineDraft.enabled,
                                skill_id: routineDraft.skill_id || null,
                                run_mode: routineDraft.run_mode || 'isolated',
                                respect_quiet_hours: routineDraft.respect_quiet_hours !== false,
                                schedule: {
                                  kind: routineDraft.kind,
                                  time: routineDraft.time,
                                  timezone: routineDraft.timezone,
                                  weekdays: routineDraft.weekdays,
                                  at: atIso,
                                  interval_minutes: routineDraft.interval_minutes,
                                },
                              },
                              editingRoutineId,
                            )
                            setEditingRoutineId(null)
                            await load()
                            ping('Routine saved')
                          } catch (e) {
                            setError(e?.message || 'Could not save routine.')
                          }
                          setBusy(false)
                        }}
                      >
                        Save routine
                      </button>
                      {editingRoutineId ? (
                        <button
                          type="button"
                          className="ui-btn ui-btn--ghost"
                          onClick={() => setEditingRoutineId(null)}
                        >
                          Cancel edit
                        </button>
                      ) : null}
                    </div>
                  </section>
                </div>
              ) : null}
            </div>

            <div className="agent-drawer__toast" role="status">
              {busy ? (
                <span className="agent-toast">
                  <span className="agent-spinner" aria-hidden="true" />
                  Working…
                </span>
              ) : flash ? (
                <span className="agent-toast">
                  <IconCheck />
                  {flash}
                </span>
              ) : null}
            </div>
          </>
        )}
      </aside>
    </>
  )
}
