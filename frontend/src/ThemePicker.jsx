import { useRef } from 'react'
import { THEMES, SYSTEM_THEME } from './themes'
import './styles/theme-picker.css'

const CHOICES = [...THEMES, SYSTEM_THEME]

function MiniApp() {
  return (
    <span className="theme-mini" aria-hidden>
      <span className="theme-mini__nav">
        <span className="theme-mini__brand" />
        <span className="theme-mini__tabs">
          <span className="theme-mini__tab theme-mini__tab--on" />
          <span className="theme-mini__tab" />
          <span className="theme-mini__tab" />
        </span>
      </span>
      <span className="theme-mini__body">
        <span className="theme-mini__bubble" />
        <span className="theme-mini__line" />
        <span className="theme-mini__line theme-mini__line--short" />
        <span className="theme-mini__composer">
          <span className="theme-mini__send" />
        </span>
      </span>
    </span>
  )
}

function Preview({ choice }) {
  if (choice.id === SYSTEM_THEME.id) {
    return (
      <span className="theme-card__preview theme-card__preview--split">
        <span className="theme-card__half" data-theme={SYSTEM_THEME.light}>
          <MiniApp />
        </span>
        <span className="theme-card__half theme-card__half--second" data-theme={SYSTEM_THEME.dark}>
          <MiniApp />
        </span>
      </span>
    )
  }
  return (
    <span className="theme-card__preview" data-theme={choice.id}>
      <MiniApp />
    </span>
  )
}

/** Settings → Appearance. `value` is a theme id or "system". */
export function ThemePicker({ value, onChange }) {
  const listRef = useRef(null)

  const onKeyDown = (e) => {
    const keys = ['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp', 'Home', 'End']
    if (!keys.includes(e.key)) return
    e.preventDefault()
    const i = Math.max(0, CHOICES.findIndex((c) => c.id === value))
    let next = i
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (i + 1) % CHOICES.length
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (i - 1 + CHOICES.length) % CHOICES.length
    else if (e.key === 'Home') next = 0
    else if (e.key === 'End') next = CHOICES.length - 1
    onChange(CHOICES[next].id)
    listRef.current?.querySelectorAll('[role="radio"]')[next]?.focus()
  }

  return (
    <div className="theme-picker" role="radiogroup" aria-label="Theme" ref={listRef} onKeyDown={onKeyDown}>
      {CHOICES.map((choice) => {
        const selected = choice.id === value
        return (
          <button
            key={choice.id}
            type="button"
            role="radio"
            aria-checked={selected}
            tabIndex={selected ? 0 : -1}
            className={`theme-card${selected ? ' theme-card--selected' : ''}`}
            onClick={() => onChange(choice.id)}
          >
            <Preview choice={choice} />
            <span className="theme-card__meta">
              <span className="theme-card__name">
                {choice.name}
                {choice.id === 'dawn' ? <span className="theme-card__badge">Default</span> : null}
              </span>
              <span className="theme-card__tagline">{choice.tagline}</span>
            </span>
            {selected ? (
              <span className="theme-card__check" aria-hidden>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M5 12.5l4.5 4.5L19 7.5" />
                </svg>
              </span>
            ) : null}
          </button>
        )
      })}
    </div>
  )
}
