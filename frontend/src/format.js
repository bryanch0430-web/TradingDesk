// Display-only number formatting. Never used for calculation.
// Values arrive from the API as strings (Decimal) or numbers; we keep the
// API's decimal places and only add thousands separators and an optional sign.

const EMPTY = '—'

const isBlank = (v) => v === null || v === undefined || v === ''

function group(str) {
  const s = String(str).trim()
  const m = s.match(/^([+-]?)(\d+)(\.\d+)?$/)
  if (!m) return s
  return m[1] + m[2].replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (m[3] || '')
}

/** 127717.41 -> "127,717.41"; non-numeric values are returned unchanged. */
export function num(v) {
  return isBlank(v) ? EMPTY : group(v)
}

/** Signed: 12.5 -> "+12.50"-style (keeps API decimals); 0 has no sign. */
export function signed(v) {
  if (isBlank(v)) return EMPTY
  const n = Number(v)
  const g = group(v)
  return n > 0 && !String(v).trim().startsWith('+') ? `+${g}` : g
}

/** Percent with optional sign. */
export function pct(v, { sign = false } = {}) {
  if (isBlank(v)) return EMPTY
  return `${sign ? signed(v) : group(v)}%`
}

/** CSS class for up / down colouring. */
export function tone(v) {
  if (isBlank(v)) return ''
  const n = Number(v)
  if (Number.isNaN(n) || n === 0) return ''
  return n > 0 ? 'up' : 'down'
}
