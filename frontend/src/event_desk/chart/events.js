// Generic chart events: one shape for every event type, plus a per-type registry that turns a raw API row into
// that shape. The chart and the event list only read the generic shape, so a new type needs a registry entry only.
//
// Event shape: { id, type, symbol, timeframe, label, detail, timeUtc, status, active, researchId, extras }
//   extras: [{ label, timeUtc }] or [{ label, text }] - secondary facts shown after the main line.
import { num, pct } from '../../format.js'
import { focusIndex } from '../../chartLogic.js'
import { conditionLabel, watchStatusMeta } from '../../labels.js'

const registry = new Map()

/** def: { label, color, toEvent(raw) -> event | null, statusMeta(status) -> { label, tone } } */
export function registerEventType(type, def) {
  registry.set(type, def)
}

export function eventTypeMeta(type) {
  return registry.get(type) || { label: String(type ?? '事件'), color: 'var(--ev-line)' }
}

export function eventStatusMeta(event) {
  const def = registry.get(event?.type)
  if (def?.statusMeta) return def.statusMeta(event.status)
  return { label: event?.status ? String(event.status) : (event?.active ? '進行中' : '已結束'), tone: 'neutral' }
}

function watchTarget(w) {
  if (w.target_price != null && w.target_price !== '') return num(w.target_price)
  if (w.target_pct != null && w.target_pct !== '') return pct(w.target_pct)
  return ''
}

// AI K-line watch (LLM tool set_kline_watch): placed at the time it was set.
registerEventType('KLINE_WATCH', {
  label: 'AI K 線追蹤',
  color: 'var(--ev-line)',
  statusMeta: watchStatusMeta,
  toEvent(w) {
    if (!w || typeof w !== 'object' || !w.watch_id) return null
    const status = String(w.effective_status || w.status || '')
    const extras = []
    if (w.triggered_utc) {
      extras.push({ label: '觸發', timeUtc: w.triggered_utc })
      if (w.trigger_price != null && w.trigger_price !== '') extras.push({ label: '觸發價', text: num(w.trigger_price) })
    }
    if (w.expires_utc) extras.push({ label: '到期', timeUtc: w.expires_utc })
    return {
      id: `KLINE_WATCH:${w.watch_id}`,
      type: 'KLINE_WATCH',
      symbol: w.symbol ?? null,
      timeframe: w.timeframe ?? null,
      label: [w.condition && conditionLabel(w.condition), watchTarget(w)].filter(Boolean).join(' '),
      detail: typeof w.note === 'string' ? w.note.trim() : '',
      timeUtc: w.created_utc ?? null,
      status,
      active: status === 'ACTIVE',
      researchId: w.source_research_id || null,
      extras,
    }
  },
})

function ms(iso) {
  const t = typeof iso === 'string' ? Date.parse(iso) : NaN
  return Number.isNaN(t) ? null : t
}

/**
 * sources: { TYPE: [raw rows] }. Returns generic events, oldest first (events without a time last), each with
 * a 1-based display number `n` that the chart line and the list entry share.
 */
export function buildEvents(sources) {
  const out = []
  for (const [type, rows] of Object.entries(sources || {})) {
    const def = registry.get(type)
    if (!def || !Array.isArray(rows)) continue
    for (const raw of rows) {
      const ev = def.toEvent(raw)
      if (ev) out.push(ev)
    }
  }
  return out
    .map((event, idx) => ({ event, idx, t: ms(event.timeUtc) }))
    .sort((a, b) => {
      if (a.t === null && b.t === null) return a.idx - b.idx
      if (a.t === null) return 1
      if (b.t === null) return -1
      return a.t - b.t || a.idx - b.idx
    })
    .map(({ event }, i) => ({ ...event, n: i + 1 }))
}

/** [{ event, index }]: index is the bar the event falls on, -1 when it is outside the bars shown. */
export function placeEvents(events, bars, timeframe, zone) {
  return (Array.isArray(events) ? events : []).map((event) => ({
    event,
    index: event?.timeUtc ? focusIndex(bars, event.timeUtc, timeframe, zone) : -1,
  }))
}

/** "[5m] RECLAIM_VWAP · RTH re-check: ..." */
export function eventText(event) {
  if (!event) return '—'
  const head = [event.timeframe ? `[${event.timeframe}]` : '', event.label || ''].filter(Boolean).join(' ')
  const parts = [head, event.detail || ''].filter(Boolean)
  return parts.length ? parts.join(' · ') : '—'
}

/**
 * List order: active first, then newest first. `shown` are active events and those on the chart; the rest
 * (ended and outside the bars) are `hidden` until the user asks for them.
 */
export function splitEventRows(placed) {
  const rows = [...(Array.isArray(placed) ? placed : [])].sort((a, b) => {
    if (a.event.active !== b.event.active) return a.event.active ? -1 : 1
    return (b.event.n || 0) - (a.event.n || 0)
  })
  return {
    shown: rows.filter((r) => r.event.active || r.index >= 0),
    hidden: rows.filter((r) => !r.event.active && r.index < 0),
  }
}
