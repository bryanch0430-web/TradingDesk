// Pure chart logic: place event markers on candlestick bars and find the bar for a time.
// No React, no DOM. Invalid input counts as "outside"; nothing here throws.
import { zonedToUtcMs } from './format.js'

const NY = 'America/New_York'
const HAS_ZONE = /(Z|[+-]\d{2}:?\d{2})$/i

const nyDateFmt = new Intl.DateTimeFormat('en-CA', {
  timeZone: NY,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
})

// Parse a UTC-ish API time to ms. A zone-less string is read as UTC.
function utcMs(v) {
  if (typeof v !== 'string' || v.trim() === '') return NaN
  const s = v.trim()
  return HAS_ZONE.test(s) ? Date.parse(s) : zonedToUtcMs(s, 'UTC')
}

// UTC instant (ISO string) -> 'YYYY-MM-DD' in America/New_York, or null when unusable.
export function nyTradingDate(isoUtc) {
  const ms = utcMs(isoUtc)
  if (!Number.isFinite(ms)) return null
  try {
    return nyDateFmt.format(new Date(ms))
  } catch {
    return null
  }
}

// A bar's start instant: offset/Z times are absolute, zone-less times are wall clock in `zone`.
function barMs(time, zone) {
  if (typeof time !== 'string' || time.trim() === '') return NaN
  const s = time.trim()
  return HAS_ZONE.test(s) ? Date.parse(s) : zonedToUtcMs(s, zone)
}

function indexFor(bars, markerTime, bar_date, timeframe, zone) {
  if (!Array.isArray(bars) || !bars.length) return -1
  if (timeframe === '1d') {
    const rawDate = typeof bar_date === 'string' ? bar_date.trim() : ''
    const day = rawDate || nyTradingDate(markerTime)
    if (typeof day !== 'string' || !day) return -1
    return bars.findIndex((b) => b && b.time === day)
  }
  const t = utcMs(markerTime)
  if (!Number.isFinite(t)) return -1
  let best = -1
  let bestMs = -Infinity
  for (let i = 0; i < bars.length; i += 1) {
    const ms = barMs(bars[i]?.time, zone)
    // Last bar starting at or before the marker (ties and unsorted input keep the latest start).
    if (Number.isFinite(ms) && ms <= t && ms >= bestMs) {
      best = i
      bestMs = ms
    }
  }
  return best
}

export function placeMarkers(bars, markers, timeframe, zone) {
  const placed = []
  let outside = 0
  for (const marker of Array.isArray(markers) ? markers : []) {
    const index = marker
      ? indexFor(bars, marker.time_utc, marker.bar_date, timeframe, zone)
      : -1
    if (index < 0) outside += 1
    else placed.push({ marker, index })
  }
  return { placed, outside }
}

export function focusIndex(bars, atUtc, timeframe, zone) {
  return indexFor(bars, atUtc, undefined, timeframe, zone)
}

// ---------- K-line SVG geometry (pixels only; no prices are computed here) ----------

/**
 * SVG path for a line series. `points`: one entry per bar, [x, y] or null for a missing value. The path restarts
 * with M after a gap, so a missing value breaks the line instead of bridging it.
 */
export function linePath(points) {
  const parts = []
  let pen = false
  for (const p of Array.isArray(points) ? points : []) {
    if (!Array.isArray(p) || !Number.isFinite(p[0]) || !Number.isFinite(p[1])) {
      pen = false
      continue
    }
    parts.push(`${pen ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`)
    pen = true
  }
  return parts.join(' ')
}

/**
 * x of each badge in a cluster of `count` side-by-side badges for one bar at `x`, `spacing` apart. A cluster that
 * would run past `maxX` starts further left so the whole cluster fits; it never starts left of `minX`.
 */
export function badgeClusterXs(x, count, { spacing = 17, minX = -Infinity, maxX = Infinity } = {}) {
  const n = Math.max(0, Math.floor(count))
  if (n === 0) return []
  const width = (n - 1) * spacing
  let start = Math.min(x, maxX - width)
  start = Math.max(start, minX)
  return Array.from({ length: n }, (_, k) => start + k * spacing)
}

/**
 * y of each glyph in a marker stack of `count` above a bar: the first at `baseY`, each next `rowH` higher. A stack
 * whose top would rise above `bandTop` (into the event badge row) moves down as a whole, keeping its spacing.
 */
export function markerStackYs(baseY, count, { bandTop = 0, rowH = 15 } = {}) {
  const n = Math.max(0, Math.floor(count))
  if (n === 0) return []
  const topY = baseY - (n - 1) * rowH
  const shift = topY < bandTop ? bandTop - topY : 0
  return Array.from({ length: n }, (_, k) => baseY - k * rowH + shift)
}
