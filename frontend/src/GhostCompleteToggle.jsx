import { useEffect, useState } from 'react'
import { readGhostCompleteEnabled, setGhostCompleteEnabled } from './codingGhostComplete'

/** Small checkbox for Settings → Coding/Editor. State lives in localStorage `prometheus-ghost-complete`. */
export default function GhostCompleteToggle() {
  const [on, setOn] = useState(readGhostCompleteEnabled)

  useEffect(() => {
    const sync = () => setOn(readGhostCompleteEnabled())
    window.addEventListener('prometheus-ghost-complete', sync)
    return () => window.removeEventListener('prometheus-ghost-complete', sync)
  }, [])

  return (
    <label className="ghost-complete-toggle">
      <input
        type="checkbox"
        checked={on}
        onChange={(e) => {
          setOn(e.target.checked)
          setGhostCompleteEnabled(e.target.checked)
        }}
      />{' '}
      Ghost completions in the code editor (Tab accepts, Esc dismisses)
    </label>
  )
}
