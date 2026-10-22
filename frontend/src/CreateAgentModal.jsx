import { useEffect, useId, useRef, useState } from 'react'

const EXAMPLES = [
  {
    label: 'Morning briefing',
    brief:
      'Every weekday at 8am, summarize my meetings for the day, flag urgent email, and list three headlines I care about. Never send mail without asking.',
  },
  {
    label: 'Inbox triage',
    brief:
      'Sort new email into needs a reply, FYI, and newsletters, and draft short replies for me to review. Never send anything without my approval.',
  },
  {
    label: 'Market watch',
    brief:
      'Each market day, check my watch list (VTI, VOO, AAPL), call out big moves, and explain them in plain language.',
  },
  {
    label: 'Release checks',
    brief:
      'Before a release, run the tests in my linked project, summarize anything that fails, and suggest a fix. Ask before editing files.',
  },
]

const FOCUSABLE = 'button:not(:disabled), textarea:not(:disabled), input:not(:disabled), select:not(:disabled), [href]'

const MOD_KEY = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.userAgent || '') ? '⌘' : 'Ctrl'

export function CreateAgentModal({ open, busy, error, onClose, onSubmit }) {
  if (!open) return null
  return <CreateAgentDialog busy={busy} error={error} onClose={onClose} onSubmit={onSubmit} />
}

function CreateAgentDialog({ busy, error, onClose, onSubmit }) {
  const [brief, setBrief] = useState('')
  const inputRef = useRef(null)
  const dialogRef = useRef(null)
  const wasBusy = useRef(busy)
  const titleId = useId()
  const leadId = useId()
  const errorId = useId()

  useEffect(() => {
    const opener = document.activeElement
    const t = window.setTimeout(() => inputRef.current?.focus(), 40)
    return () => {
      window.clearTimeout(t)
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true })
    }
  }, [])

  useEffect(() => {
    if (wasBusy.current && !busy) inputRef.current?.focus()
    wasBusy.current = busy
  }, [busy])

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape' && !busy) onClose()
      if (e.key !== 'Tab' || !dialogRef.current) return
      const nodes = [...dialogRef.current.querySelectorAll(FOCUSABLE)]
      if (!nodes.length) return
      const first = nodes[0]
      const last = nodes[nodes.length - 1]
      const inside = dialogRef.current.contains(document.activeElement)
      if (!inside || (e.shiftKey && document.activeElement === first)) {
        e.preventDefault()
        ;(e.shiftKey ? last : first).focus()
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [busy, onClose])

  const submit = (e) => {
    e?.preventDefault?.()
    const text = brief.trim()
    if (!text || busy) return
    onSubmit(text)
  }

  return (
    <div
      className="agent-modal-overlay"
      role="presentation"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) onClose()
      }}
    >
      <div
        ref={dialogRef}
        className="agent-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={leadId}
        aria-busy={busy || undefined}
      >
        <div className="agent-modal__head">
          <span className="agent-modal__badge" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 3.5 13.8 9l5.7 1.8-5.7 1.9L12 18.5l-1.8-5.8-5.7-1.9L10.2 9 12 3.5Z" />
              <path d="M19 16v4M17 18h4" />
            </svg>
          </span>
          <div className="agent-modal__titles">
            <h2 className="agent-modal__title" id={titleId}>
              New agent
            </h2>
            <p className="agent-modal__lead" id={leadId}>
              Describe a job, and Prometheus drafts an agent you can fine-tune.
            </p>
          </div>
        </div>
        <form className="agent-modal__form" onSubmit={submit}>
          <div className="agent-modal__body">
            <label className="sr-only" htmlFor={`${titleId}-brief`}>
              What should this agent do?
            </label>
            <textarea
              ref={inputRef}
              id={`${titleId}-brief`}
              className="ui-input agent-modal__input"
              rows={6}
              value={brief}
              disabled={busy}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? errorId : undefined}
              placeholder="What should it do, when should it run, and what must it ask you first?"
              onChange={(e) => setBrief(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault()
                  submit(e)
                }
              }}
            />
            <div className="agent-modal__examples">
              <span className="agent-modal__examples-label">Try an example</span>
              <div className="agent-modal__chips">
                {EXAMPLES.map((ex) => (
                  <button
                    key={ex.label}
                    type="button"
                    className={`agent-example${brief === ex.brief ? ' agent-example--active' : ''}`}
                    disabled={busy}
                    onClick={() => {
                      setBrief(ex.brief)
                      inputRef.current?.focus()
                    }}
                  >
                    {ex.label}
                  </button>
                ))}
              </div>
            </div>
            {error ? (
              <p className="agent-modal__error" id={errorId} role="alert">
                <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="8.5" />
                  <path d="M12 8v4.5M12 16h.01" />
                </svg>
                <span>{error}</span>
              </p>
            ) : null}
            <p className="agent-modal__note">
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M12 3.5 5 6.5v5c0 4.3 2.9 7.9 7 9 4.1-1.1 7-4.7 7-9v-5l-7-3Z" />
              </svg>
              It stays on this computer, and still asks before sending mail, deleting, or clicking the screen.
            </p>
          </div>
          <div className="agent-modal__foot">
            <span className="agent-modal__hint">
              <kbd className="ui-kbd">{MOD_KEY}</kbd>
              <kbd className="ui-kbd">Enter</kbd>
              to create
            </span>
            <div className="agent-modal__actions">
              <button type="button" className="ui-btn ui-btn--ghost" onClick={onClose} disabled={busy}>
                Cancel
              </button>
              <button type="submit" className="ui-btn ui-btn--primary" disabled={busy || !brief.trim()}>
                {busy ? <span className="agent-spinner" aria-hidden="true" /> : null}
                {busy ? 'Creating…' : 'Create agent'}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  )
}
