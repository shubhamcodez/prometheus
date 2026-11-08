import { useCallback, useEffect, useRef, useState } from 'react'
import { getDebugOutput, startShellSession, writeShellSession } from './api'
import { Icon } from './icons'
import {
  classifyShellSession,
  shellSessionAcceptsInput,
  shellSessionBusyLabel,
} from './shellSessionLifecycle'

/** Bottom terminal shown while Settings → Debugging is on. */
export default function DebugTerminal() {
  const [lines, setLines] = useState([])
  const [cmd, setCmd] = useState('')
  const [busy, setBusy] = useState(false)
  const afterRef = useRef(0)
  const sessionRef = useRef('')
  const outRef = useRef(null)

  useEffect(() => {
    let cancelled = false
    const pull = async () => {
      try {
        const data = await getDebugOutput(afterRef.current)
        if (cancelled || !data?.enabled) return
        const rows = Array.isArray(data.lines) ? data.lines : []
        if (!rows.length) return
        afterRef.current = rows[rows.length - 1].id
        setLines((prev) =>
          [
            ...prev,
            ...rows.map((row) => ({
              kind: String(row.level || '').toUpperCase() === 'ERROR' ? 'err' : 'out',
              text: row.text || '',
            })),
          ].slice(-400),
        )
      } catch {
        /* the API may still be starting */
      }
    }
    pull()
    const timer = window.setInterval(pull, 1000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [])

  useEffect(() => {
    const el = outRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [lines])

  const run = useCallback(async () => {
    const c = cmd.trim()
    const phase = classifyShellSession({ id: sessionRef.current, busy })
    if (!c || !shellSessionAcceptsInput(phase)) return
    setCmd('')
    setLines((prev) => [...prev, { kind: 'in', text: c }].slice(-400))
    setBusy(true)
    try {
      if (!sessionRef.current) {
        const started = await startShellSession()
        sessionRef.current = started.id
      }
      const result = await writeShellSession(sessionRef.current, c)
      if (!result?.ok) {
        if ((result?.error || '').toLowerCase().includes('unknown shell session')) sessionRef.current = ''
        setLines((prev) => [...prev, { kind: 'err', text: result?.error || 'The shell rejected that line.' }].slice(-400))
      } else {
        setLines((prev) => [...prev, { kind: 'out', text: result.output || '(no output)' }].slice(-400))
      }
    } catch (err) {
      sessionRef.current = ''
      setLines((prev) => [...prev, { kind: 'err', text: err?.message || String(err) }].slice(-400))
    } finally {
      setBusy(false)
    }
  }, [busy, cmd])

  const shellPhase = classifyShellSession({ id: sessionRef.current, busy })
  const shellBusy = !shellSessionAcceptsInput(shellPhase)

  return (
    <section className="debug-terminal" aria-label="Debug terminal">
      <div className="debug-terminal__head">
        <span className="debug-terminal__title">
          <Icon name="terminal" />
          Terminal
        </span>
        <span className="debug-terminal__meta">
          {shellSessionBusyLabel(shellPhase, 'Backend output')}
        </span>
        <button type="button" className="ui-btn ui-btn--ghost ui-btn--sm" onClick={() => setLines([])}>
          Clear
        </button>
      </div>
      <div className="debug-terminal__out" ref={outRef}>
        {lines.length ? (
          lines.map((line, index) => (
            <pre key={`${index}-${line.kind}`} className={`debug-terminal__line debug-terminal__line--${line.kind}`}>
              {line.kind === 'in' ? `$ ${line.text}` : line.text}
            </pre>
          ))
        ) : (
          <p className="debug-terminal__empty">
            Waiting for output. API requests, status codes, and backend logs show up here.
          </p>
        )}
      </div>
      <form
        className="debug-terminal__form"
        onSubmit={(event) => {
          event.preventDefault()
          run()
        }}
      >
        <span className="debug-terminal__prompt" aria-hidden>
          $
        </span>
        <input
          className="debug-terminal__input"
          value={cmd}
          onChange={(event) => setCmd(event.target.value)}
          placeholder={shellSessionBusyLabel(shellPhase, 'Type a command')}
          aria-label="Terminal command"
          aria-busy={shellBusy}
          spellCheck={false}
          disabled={shellBusy}
        />
      </form>
    </section>
  )
}
