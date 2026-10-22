import { useRef } from 'react'
import { DEFAULT_THEME_ID, SYSTEM_THEME, THEMES } from './themes'
import './styles/theme-picker.css'

const CHOICES = [...THEMES, SYSTEM_THEME]

/** The app in miniature, painted by whichever theme its container carries: sidebar, sheet, a reply, the composer. */
function MiniApp() {
  return (
    <span className="theme-mini" aria-hidden>
      <span className="theme-mini__side">
        <span className="theme-mini__logo" />
        <span className="theme-mini__row theme-mini__row--w70" />
        <span className="theme-mini__row theme-mini__row--active" />
        <span className="theme-mini__row theme-mini__row--w58" />
        <span className="theme-mini__row theme-mini__row--w76" />
        <span className="theme-mini__row theme-mini__row--w50" />
      </span>
      <span className="theme-mini__sheet">
        <span className="theme-mini__bubble" />
        <span className="theme-mini__title" />
        <span className="theme-mini__line" />
        <span className="theme-mini__line theme-mini__line--w82" />
        <span className="theme-mini__line theme-mini__line--w64" />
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
  const selectedIndex = CHOICES.findIndex((c) => c.id === value)
  const focusIndex = Math.max(0, selectedIndex)

  const onKeyDown = (e) => {
    const keys = ['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp', 'Home', 'End']
    if (!keys.includes(e.key)) return
    e.preventDefault()
    const i = focusIndex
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
      <div className="theme-picker__grid">
        {CHOICES.map((choice, i) => {
          const selected = i === selectedIndex
          return (
            <button
              key={choice.id}
              type="button"
              role="radio"
              aria-checked={selected}
              tabIndex={i === focusIndex ? 0 : -1}
              className={`theme-card${selected ? ' theme-card--selected' : ''}`}
              onClick={() => onChange(choice.id)}
            >
              <Preview choice={choice} />
              <span className="theme-card__meta">
                <span className="theme-card__name">{choice.name}</span>
                <span className="theme-card__tagline">
                  {choice.id === DEFAULT_THEME_ID ? <span className="theme-card__badge">Default</span> : null}
                  {choice.tagline}
                </span>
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
    </div>
  )
}
