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
