export const THEMES = ['system', 'light', 'dark']
export const THEME_STORAGE_KEY = 'desk-theme'

/**
 * Resolve a stored theme preference into a concrete theme ('light' | 'dark').
 * Any value other than 'light' or 'dark' (including 'system', null, or invalid values)
 * falls back to the system preference.
 */
export function resolveTheme(stored, prefersDark) {
  if (stored === 'light' || stored === 'dark') return stored
  return prefersDark ? 'dark' : 'light'
}

/**
 * Read the persisted theme choice from storage, returning 'system' if missing,
 * invalid, or if storage throws.
 */
export function readStoredTheme(storage) {
  try {
    const s = storage === undefined ? window.localStorage : storage
    const t = s?.getItem(THEME_STORAGE_KEY)
    return THEMES.includes(t) ? t : 'system'
  } catch {
    return 'system'
  }
}
