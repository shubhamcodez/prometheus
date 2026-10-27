/**
 * Theme registry. Colors live in theme.css under [data-theme="<id>"]; this file only names the
 * themes, records whether each is light or dark (CodeMirror and native controls need that), and
 * persists the choice. index.html repeats the resolve step inline so the first paint is already themed.
 */

export const THEME_STORAGE_KEY = 'prometheus-theme'
export const DEFAULT_THEME_ID = 'sage'
export const SYSTEM_THEME_ID = 'system'

export const THEMES = [
  { id: 'sage', name: 'Sage Daylight', scheme: 'light', tagline: 'Bright, airy, and calm.' },
  { id: 'obsidian', name: 'Obsidian Flame', scheme: 'dark', tagline: 'Green-black, lit by the flame.' },
  { id: 'aurora', name: 'Aurora', scheme: 'dark', tagline: 'Frosted glass under the northern lights.' },
  { id: 'amethyst', name: 'Amethyst', scheme: 'light', tagline: 'White page, violet ink, and serif.' },
  { id: 'parchment', name: 'Parchment', scheme: 'light', tagline: 'Warm paper, walnut ink, and copper.' },
  { id: 'harbor', name: 'Harbor', scheme: 'dark', tagline: 'Deep water under a pale light.' },
  { id: 'cinder', name: 'Cinder', scheme: 'dark', tagline: 'Charcoal, lit by the hearth.' },
]

/** Old stored ids that still resolve to a live theme. */
const RETIRED_THEME_IDS = { qsilabs: 'amethyst' }

export const SYSTEM_THEME = {
  id: SYSTEM_THEME_ID,
  name: 'Match system',
  tagline: 'Sage by day, Obsidian at night.',
  light: 'sage',
  dark: 'obsidian',
}

const THEME_IDS = new Set(THEMES.map((t) => t.id))

export function isThemeChoice(id) {
  return id === SYSTEM_THEME_ID || THEME_IDS.has(id) || id in RETIRED_THEME_IDS
}

export function systemPrefersDark() {
  try {
    return window.matchMedia('(prefers-color-scheme: dark)').matches
  } catch {
    return false
  }
}

/** Concrete theme id for a stored choice ("system" becomes Sage or Obsidian; unknown ids become the default). */
export function resolveThemeId(choice, prefersDark = systemPrefersDark()) {
  if (choice === SYSTEM_THEME_ID) return prefersDark ? SYSTEM_THEME.dark : SYSTEM_THEME.light
  if (THEME_IDS.has(choice)) return choice
  if (choice in RETIRED_THEME_IDS) return RETIRED_THEME_IDS[choice]
  return DEFAULT_THEME_ID
}

/** 'light' | 'dark' for a concrete theme id. */
export function themeScheme(themeId) {
  return THEMES.find((t) => t.id === themeId)?.scheme || 'light'
}

/** The stored choice, or the default when nothing (or a retired theme id) is stored. */
export function readStoredThemeChoice() {
  try {
    const v = localStorage.getItem(THEME_STORAGE_KEY)
    if (v in RETIRED_THEME_IDS) {
      const next = RETIRED_THEME_IDS[v]
      storeThemeChoice(next)
      return next
    }
    if (isThemeChoice(v)) return v
  } catch {
    /* ignore */
  }
  return DEFAULT_THEME_ID
}

export function storeThemeChoice(choice) {
  try {
    localStorage.setItem(THEME_STORAGE_KEY, choice)
  } catch {
    /* ignore */
  }
}

export function applyThemeToDocument(themeId) {
  const root = document.documentElement
  root.setAttribute('data-theme', themeId)
  root.style.colorScheme = themeScheme(themeId)
}
