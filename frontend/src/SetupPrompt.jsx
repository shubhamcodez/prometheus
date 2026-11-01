import { useEffect, useId, useRef, useState } from 'react'
import { Icon } from './icons'

const FOCUSABLE = 'button:not(:disabled), input:not(:disabled), [href]'

export function SetupPrompt({
  open,
  suggestedName,
  suggestedDetail,
  busy,
  error,
  onSaveKey,
  onDownload,
  onDismiss,
}) {
  if (!open) return null
  return (
    <SetupPromptDialog
      suggestedName={suggestedName}
      suggestedDetail={suggestedDetail}
      busy={busy}
      error={error}
      onSaveKey={onSaveKey}
      onDownload={onDownload}
      onDismiss={onDismiss}
    />
  )
}

function SetupPromptDialog({ suggestedName, suggestedDetail, busy, error, onSaveKey, onDownload, onDismiss }) {
  const [openaiKey, setOpenaiKey] = useState('')
  const [xaiKey, setXaiKey] = useState('')
  const dialogRef = useRef(null)
  const firstFieldRef = useRef(null)
  const titleId = useId()
  const leadId = useId()
  const errorId = useId()
  const canSave = Boolean(openaiKey.trim() || xaiKey.trim())

  useEffect(() => {
    const opener = document.activeElement
    const timer = window.setTimeout(() => firstFieldRef.current?.focus(), 40)
    return () => {
      window.clearTimeout(timer)
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true })
    }
  }, [])

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape' && !busy) {
        e.preventDefault()
        onDismiss()
        return
      }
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
  }, [busy, onDismiss])

  const save = (e) => {
    e?.preventDefault?.()
    if (!canSave || busy) return
    onSaveKey({
      openaiApiKey: openaiKey.trim(),
      xaiApiKey: xaiKey.trim(),
    })
  }

  return (
    <div
      className="agent-modal-overlay"
      role="presentation"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) onDismiss()
      }}
    >
      <div
        ref={dialogRef}
        className="agent-modal setup-prompt"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={error ? `${leadId} ${errorId}` : leadId}
        aria-busy={busy || undefined}
      >
        <div className="agent-modal__head">
          <span className="agent-modal__badge" aria-hidden="true">
            <Icon name="key" size={20} />
          </span>
          <div className="agent-modal__titles">
            <h2 className="agent-modal__title" id={titleId}>
              Add a model to start
            </h2>
            <p className="agent-modal__lead" id={leadId}>
              Prometheus needs an OpenAI key, an xAI key, or one model downloaded on this computer. One of those is enough.
            </p>
          </div>
        </div>
        <form className="agent-modal__form" onSubmit={save}>
          <div className="agent-modal__body setup-prompt__body">
            <div className="setup-prompt__fields">
              <div className="setup-prompt__field">
                <label className="setup-prompt__label" htmlFor={`${titleId}-openai`}>
                  OpenAI
                </label>
                <input
                  ref={firstFieldRef}
                  id={`${titleId}-openai`}
                  type="password"
                  className="ui-input"
                  autoComplete="off"
                  spellCheck={false}
                  placeholder="Paste an OpenAI API key"
                  value={openaiKey}
                  disabled={busy}
                  aria-invalid={error ? true : undefined}
                  onChange={(e) => setOpenaiKey(e.target.value)}
                />
              </div>
              <div className="setup-prompt__field">
                <label className="setup-prompt__label" htmlFor={`${titleId}-xai`}>
                  xAI
                </label>
                <input
                  id={`${titleId}-xai`}
                  type="password"
                  className="ui-input"
                  autoComplete="off"
                  spellCheck={false}
                  placeholder="Paste an xAI API key"
                  value={xaiKey}
                  disabled={busy}
                  onChange={(e) => setXaiKey(e.target.value)}
                />
                <p className="setup-prompt__hint">Voice uses the xAI key.</p>
              </div>
            </div>
            <p className="setup-prompt__or">or download a model — or connect Ollama / LM Studio in Settings</p>
            <div className="setup-prompt__local">
              <div className="setup-prompt__local-copy">
                <p className="setup-prompt__local-name">{suggestedName || 'Local model'}</p>
                <p className="setup-prompt__hint">{suggestedDetail || 'Runs on this computer. Nothing is sent to a cloud model.'}</p>
              </div>
              <button
                type="button"
                className="ui-btn"
                disabled={busy || !suggestedName}
                onClick={onDownload}
              >
                <Icon name="download" />
                Download
              </button>
            </div>
            {error ? (
              <p className="agent-modal__error" id={errorId} role="alert">
                <Icon name="warning" />
                <span>{error}</span>
              </p>
            ) : null}
            <p className="agent-modal__note">
              <Icon name="shield" size={14} />
              Keys stay on this computer. They are not inside the installer.
            </p>
          </div>
          <div className="agent-modal__foot">
            <button type="button" className="ui-btn ui-btn--ghost" onClick={onDismiss} disabled={busy}>
              Not now
            </button>
            <div className="agent-modal__actions">
              <button type="submit" className="ui-btn ui-btn--primary" disabled={busy || !canSave}>
                {busy ? 'Saving…' : 'Save key'}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  )
}
