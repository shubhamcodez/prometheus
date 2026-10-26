import { LOGO_CORE, LOGO_EMBER, LOGO_FLAME } from './logoPaths.js'

/** Inline flame so each theme's --logo-* tokens can recolor it, including inside a theme preview. */
export function LogoMark() {
  return (
    <svg viewBox="0 0 64 64" aria-hidden="true" focusable="false">
      <circle cx="32" cy="32" r="32" fill="var(--logo-ground, #060807)" />
      <path fill="var(--logo-flame, #6FA486)" d={LOGO_FLAME} />
      <path fill="var(--logo-core, #DBF3E3)" d={LOGO_CORE} />
      <path fill="var(--logo-ember, #CFAE5D)" d={LOGO_EMBER} />
    </svg>
  )
}
