// Display-only number formatting. Never used for calculation.
// Values arrive from the API as strings (Decimal) or numbers; we keep the
// API's decimal places and only add thousands separators and an optional sign.

const EMPTY = '—'

const NUMERIC = /^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i

// A usable number: finite number, or a trimmed numeric string. Everything else is "missing".
function toNumericString(v) {
  if (typeof v === 'number') return Number.isFinite(v) ? String(v) : null
  if (typeof v === 'string') {
    const s = v.trim()
    return NUMERIC.test(s) && Number.isFinite(Number(s)) ? s : null
  }
  return null
}

function group(s) {
  const m = s.match(/^([+-]?)(\d+)(\.\d+)?$/)
  if (!m) return s
  return m[1] + m[2].replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (m[3] || '')
}

/** Any value to text; missing or object -> dash. */
export function show(v) {
  if (v === null || v === undefined || v === '' || typeof v === 'object') return EMPTY
  if (typeof v === 'number' && !Number.isFinite(v)) return EMPTY
  return String(v)
}

/** 127717.41 -> "127,717.41"; missing or non-numeric -> dash. */
export function num(v) {
  const s = toNumericString(v)
  return s === null ? EMPTY : group(s)
}

/** Signed: keeps API decimals; positive gets "+", zero omits leading "+" (and "-0" -> "0"). */
export function signed(v) {
  const s = toNumericString(v)
  if (s === null) return EMPTY
  const n = Number(s)
  if (n === 0) {
    if (s.startsWith('+')) return group(s.slice(1))
    if (s === '-0') return '0'
    return group(s)
  }
  const g = group(s)
  return n > 0 && !s.startsWith('+') ? `+${g}` : g
}

/** Percent with optional sign and optional up / down arrow. */
export function pct(v, { sign = false, arrow = false } = {}) {
  const s = toNumericString(v)
  if (s === null) return EMPTY
  const n = Number(s)
  const prefix = arrow ? (n > 0 ? '▲ ' : n < 0 ? '▼ ' : '') : ''
  return `${prefix}${sign ? signed(s) : group(s)}%`
}

/** CSS class for up / down colouring. */
export function tone(v) {
  const s = toNumericString(v)
  if (s === null) return ''
  const n = Number(s)
  if (n === 0) return ''
  return n > 0 ? 'up' : 'down'
}

/** Fraction -> percent text: 0.125 -> "12.5%" with digits 1. */
export function asPercent(v, { digits = 0 } = {}) {
  const s = toNumericString(v)
  if (s === null) return EMPTY
  const out = new Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: digits }).format(Number(s))
  return /^[-−]0(?:\.0+)?%$/.test(out) ? out.slice(1) : out
}

const WALL = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/
const ISO_DATE = /^\d{4}-(\d{2}-\d{2})$/
const HAS_ZONE = /(Z|[+-]\d{2}:?\d{2})$/i
const UNKNOWN_ZONE = '(時區不明)'

/** "YYYY-MM-DD" -> "MM-DD"; null for missing or non-ISO-date inputs. */
export function formatMonthDay(isoDate) {
  if (typeof isoDate !== 'string') return null
  const m = isoDate.trim().match(ISO_DATE)
  return m ? m[1] : null
}

const zoneFmtCache = new Map()
function zoneFormatter(zone) {
  let f = zoneFmtCache.get(zone)
  if (!f) {
    f = new Intl.DateTimeFormat('en-US', {
      timeZone: zone,
      year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
    })
    zoneFmtCache.set(zone, f)
  }
  return f
}

function partsIn(zone, ms) {
  const p = {}
  for (const x of zoneFormatter(zone).formatToParts(new Date(ms))) p[x.type] = x.value
  return p
}

// Zone offset (ms, wall minus UTC) at instant `ms`.
function offsetAt(zone, ms) {
  const p = partsIn(zone, ms)
  const asUtc = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second)
  return asUtc - Math.floor(ms / 1000) * 1000
}

/** Zone-less "YYYY-MM-DDTHH:mm[:ss]" read as wall time in IANA `zone` -> UTC ms (NaN if invalid). */
export function zonedToUtcMs(wall, zone) {
  if (typeof zone !== 'string' || zone.trim() === '') return NaN
  const m = typeof wall === 'string' ? wall.trim().match(WALL) : null
  if (!m) return NaN
  const guess = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0))
  try {
    let ms = guess - offsetAt(zone, guess)
    ms = guess - offsetAt(zone, ms) // re-check once: the offset can differ near a DST change
    return ms
  } catch {
    return NaN
  }
}

function taipeiParts(ms) {
  return partsIn('Asia/Taipei', ms)
}

const hasZone = (s) => HAS_ZONE.test(s.trim())

// Parse a time input. Returns { ms } when it has a zone (or is a finite number / valid Date),
// { naive: string } for a parseable zone-less string, or null for anything unusable.
function parseTime(v) {
  if (v instanceof Date) return Number.isNaN(v.getTime()) ? null : { ms: v.getTime() }
  if (typeof v === 'number') return Number.isFinite(v) ? { ms: v } : null
  if (typeof v !== 'string' || v.trim() === '') return null
  if (hasZone(v)) {
    const ms = new Date(v).getTime()
    return Number.isNaN(ms) ? null : { ms }
  }
  return Number.isNaN(new Date(v).getTime()) ? null : { naive: v }
}

/** UTC ISO string -> "YYYY-MM-DD HH:mm" in Asia/Taipei. */
export function formatTaipei(iso) {
  const t = parseTime(iso)
  if (!t) return EMPTY
  if (t.naive !== undefined) return `${t.naive} ${UNKNOWN_ZONE}`
  const p = taipeiParts(t.ms)
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`
}

/** UTC ISO string -> "HH:mm:ss" in Asia/Taipei. */
export function formatTaipeiTime(iso) {
  const t = parseTime(iso)
  if (!t) return EMPTY
  if (t.naive !== undefined) return `${t.naive} ${UNKNOWN_ZONE}`
  const p = taipeiParts(t.ms)
  return `${p.hour}:${p.minute}:${p.second}`
}

/** Chart bar time label. Daily bars are New York dates and shown as-is; intraday shows Taipei. */
export function formatBarTime(time, { timeframe, zone } = {}) {
  if (typeof time !== 'string' || time.trim() === '') return EMPTY
  if (timeframe === '1d') return time
  const t = parseTime(time)
  if (!t) return EMPTY
  let ms
  if (t.ms !== undefined) ms = t.ms
  else if (zone) ms = zonedToUtcMs(time, zone)
  else return `${time} ${UNKNOWN_ZONE}`
  if (Number.isNaN(ms)) return time
  const p = taipeiParts(ms)
  return `${p.month}-${p.day} ${p.hour}:${p.minute}`
}

/** Elapsed duration between two zoned UTC ISO instants (or fromIso to nowMs when toIso is null). */
export function formatDuration(fromIso, toIso, nowMs = Date.now()) {
  const from = parseTime(fromIso)
  if (!from || from.ms === undefined) return EMPTY
  let toMs
  if (toIso === null || toIso === undefined || toIso === '') {
    if (typeof nowMs !== 'number' || !Number.isFinite(nowMs)) return EMPTY
    toMs = nowMs
  } else {
    const to = parseTime(toIso)
    if (!to || to.ms === undefined) return EMPTY
    toMs = to.ms
  }
  const diffMs = toMs - from.ms
  if (!Number.isFinite(diffMs) || diffMs < 0) return EMPTY
  const mins = Math.floor(diffMs / 60000)
  if (mins < 60) return `${mins} 分`
  const hours = Math.floor(diffMs / 3600000)
  if (hours < 48) return `${hours} 小時`
  const days = Math.floor(diffMs / 86400000)
  return `${days} 天`
}
