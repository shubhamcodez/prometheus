/**
 * Theme registry. Colors live in theme.css under [data-theme="<id>"]; this file only names the
 * themes, records whether each is light or dark (CodeMirror and native controls need that), and
 * persists the choice. index.html repeats the resolve step inline so the first paint is already themed.
 */

export const THEME_STORAGE_KEY = 'prometheus-theme'
export const DEFAULT_THEME_ID = 'dawn'
export const SYSTEM_THEME_ID = 'system'

export const THEMES = [
  { id: 'dawn', name: 'Dawn', scheme: 'light', tagline: 'Warm and bright, like first light.' },
  { id: 'daylight', name: 'Daylight', scheme: 'light', tagline: 'Crisp, clean, and calm.' },
  { id: 'olympus', name: 'Olympus', scheme: 'light', tagline: 'Marble white with a touch of gold.' },
  { id: 'ember', name: 'Ember', scheme: 'dark', tagline: 'A warm glow for late nights.' },
  { id: 'midnight', name: 'Midnight', scheme: 'dark', tagline: 'Deep indigo under the stars.' },
  { id: 'graphite', name: 'Graphite', scheme: 'dark', tagline: 'Quiet, neutral, and focused.' },
]

export const SYSTEM_THEME = {
  id: SYSTEM_THEME_ID,
  name: 'Match system',
  tagline: 'Dawn by day, Ember at night.',
  light: 'dawn',
  dark: 'ember',
}

const THEME_IDS = new Set(THEMES.map((t) => t.id))

export function isThemeChoice(id) {
  return id === SYSTEM_THEME_ID || THEME_IDS.has(id)
}

export function systemPrefersDark() {
  try {
    return window.matchMedia('(prefers-color-scheme: dark)').matches
  } catch {
    return false
  }
}

/** Concrete theme id for a stored choice ("system" becomes Dawn or Ember). */
export function resolveThemeId(choice, prefersDark = systemPrefersDark()) {
  if (choice === SYSTEM_THEME_ID) return prefersDark ? SYSTEM_THEME.dark : SYSTEM_THEME.light
  return THEME_IDS.has(choice) ? choice : DEFAULT_THEME_ID
}

/** 'light' | 'dark' for a concrete theme id. */
export function themeScheme(themeId) {
  return THEMES.find((t) => t.id === themeId)?.scheme || 'light'
}

export function readStoredThemeChoice() {
  try {
    const v = localStorage.getItem(THEME_STORAGE_KEY)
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
