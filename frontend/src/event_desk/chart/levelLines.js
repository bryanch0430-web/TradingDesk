// A trade's stop, take-profit and exit price levels (the API's `levels` object) as horizontal chart lines.
// Shared by the trade popup and the K-line tab. Pure: every price comes from the API, nothing is computed here.
import { focusIndex, nyTradingDate } from '../../chartLogic.js'
import { BACKFILL_LABEL, conditionLabel } from '../../labels.js'
import { positivePct } from './positionLines.js'

export const LEVEL_KIND_META = {
  stop: { label: '停損', color: 'var(--lvl-stop)', dash: '6,3', chipClass: 'chip-lvl-stop' },
  tp: { label: '停利', color: 'var(--lvl-target)', dash: '6,3', chipClass: 'chip-lvl-target' },
  exit: { label: '賣出價', color: 'var(--lvl-exit)', dash: '10,3', chipClass: 'chip-lvl-exit' },
  exit_sim: { label: `賣出價（${BACKFILL_LABEL}）`, color: 'var(--text-faint)', dash: '2,4', chipClass: 'chip-lvl-sim' },
}

function hasPrice(v) {
  if (v == null || v === '') return false
  return Number.isFinite(Number(v))
}

function planLine(kind, level, sign, keyPrefix) {
  if (!level || typeof level !== 'object' || !hasPrice(level.price)) return null
  const meta = LEVEL_KIND_META[kind]
  const p = positivePct(level.pct)
  return {
    key: `${keyPrefix}${kind}`,
    kind,
    price: level.price,
    label: p != null ? `${meta.label} ${sign}${p}%` : meta.label,
    color: meta.color,
    dash: meta.dash,
    chipClass: meta.chipClass,
    simulated: false,
  }
}

/**
 * levels: { stop: {price, pct}, take_profit: {price, pct}, exits: [{price, simulated}] } from the API.
 * A level without a usable price yields no line. `plan: false` leaves out stop / take-profit (the K-line tab
 * already draws them for a held position).
 */
export function tradeLevelLines(levels, { plan = true, exits = true, keyPrefix = '' } = {}) {
  if (!levels || typeof levels !== 'object') return []
  const out = []
  if (plan) {
    out.push(planLine('stop', levels.stop, '-', keyPrefix), planLine('tp', levels.take_profit, '+', keyPrefix))
  }
  if (exits && Array.isArray(levels.exits)) {
    levels.exits.forEach((e, i) => {
      if (!e || typeof e !== 'object' || !hasPrice(e.price)) return
      const kind = e.simulated === true ? 'exit_sim' : 'exit'
      const meta = LEVEL_KIND_META[kind]
      out.push({
        key: `${keyPrefix}exit-${i}`,
        kind,
        price: e.price,
        label: meta.label,
        color: meta.color,
        dash: meta.dash,
        chipClass: meta.chipClass,
        simulated: kind === 'exit_sim',
      })
    })
  }
  return out.filter(Boolean)
}

// Bar index at or before a time. Daily bars: a day with no bar (weekend) falls back to the last earlier bar.
function spanIndex(bars, utc, timeframe, zone) {
  const i = focusIndex(bars, utc, timeframe, zone)
  if (i >= 0 || timeframe !== '1d') return i
  const day = nyTradingDate(utc)
  if (!day) return -1
  let best = -1
  bars.forEach((b, k) => {
    if (typeof b?.time === 'string' && b.time <= day) best = k
  })
  return best
}

/**
 * Limit lines to the bars between a trade's open and close: adds fromIdx / toIdx. A trade that opened before
 * the first bar starts at bar 0; one still open runs to the last bar; one that closed before the first bar
 * (or with no bars at all) yields no lines.
 */
export function placeLevelLines(lines, bars, timeframe, zone, fromUtc, toUtc) {
  if (!Array.isArray(lines) || lines.length === 0 || !Array.isArray(bars) || bars.length === 0) return []
  const last = bars.length - 1
  const toIdx = toUtc ? spanIndex(bars, toUtc, timeframe, zone) : last
  if (toIdx < 0) return []
  const fromIdx = Math.min(Math.max(0, fromUtc ? spanIndex(bars, fromUtc, timeframe, zone) : 0), toIdx)
  return lines.map((ln) => ({ ...ln, fromIdx, toIdx }))
}

/** One legend entry per line kind, in first-seen order. */
export function levelLegend(lines) {
  const seen = new Set()
  const out = []
  for (const ln of Array.isArray(lines) ? lines : []) {
    if (!ln || seen.has(ln.kind ?? ln.key)) continue
    seen.add(ln.kind ?? ln.key)
    const meta = LEVEL_KIND_META[ln.kind]
    out.push({ key: ln.kind ?? ln.key, label: meta ? meta.label : ln.label, color: ln.color, dash: ln.dash })
  }
  return out
}

/**
 * Where to draw a level on the price axis: inside [lo, hi] at its own price; outside, pinned to the nearer
 * edge ('above' / 'below') when `pin` is set, else not drawn (null).
 */
export function levelPlacement(price, lo, hi, pin) {
  const px = Number(price)
  if (price == null || price === '' || !Number.isFinite(px)) return null
  if (px >= lo && px <= hi) return { at: px, off: null }
  if (!pin) return null
  return px > hi ? { at: hi, off: 'above' } : { at: lo, off: 'below' }
}

/** An active AI watch (chart API `watches`) as a horizontal line; null without a target price. */
export function watchLine(w) {
  if (!w || typeof w !== 'object' || w.target_price == null || w.target_price === '') return null
  return {
    key: `watch:${w.watch_id ?? ''}`,
    kind: 'watch',
    price: w.target_price,
    label: `AI追蹤 [${w.timeframe ?? ''}] ${w.condition ? conditionLabel(w.condition) : ''}`,
    color: 'var(--warn)',
    dash: '6,4',
    width: 1.3,
    labelSide: 'end',
  }
}

export const LABEL_ROW_H = 12
const OFF_SUFFIX = { above: ' ↑ 圖外', below: ' ↓ 圖外' }

/**
 * Pixel layout for every horizontal line of one chart (position lines, trade levels and watches together), so
 * labels of all of them avoid each other: a label that would print on an earlier one in the same lane moves a row
 * down (or up, for a line pinned at the bottom edge). Off-scale lines are pinned to the nearer edge when `pin`
 * (default) and get "↑ 圖外" / "↓ 圖外". Lines keep their input order; `labelSide` per line, else the option.
 *
 * geom: { yPrice(p), xCenter(i), lo, hi, xLeft, xRight, step, top, pin = true, labelSide = 'start' }.
 * Returns [{ key, line, x1, x2, y, off, suffix, showLabel, textX, textY, anchor }]. Pure; no DOM.
 */
export function layoutLevelLines(lines, geom) {
  const { yPrice, xCenter, lo, hi, xLeft, xRight, step, top, pin = true, labelSide = 'start' } = geom
  const usedY = []
  const out = []
  for (const ln of Array.isArray(lines) ? lines : []) {
    if (!ln) continue
    const place = levelPlacement(ln.price, lo, hi, pin)
    if (!place) continue
    const side = ln.labelSide || labelSide
    const y = yPrice(place.at)
    const x1 = ln.fromIdx != null ? Math.max(xLeft, xCenter(ln.fromIdx) - step / 2) : xLeft
    const x2 = ln.toIdx != null ? Math.min(xRight, xCenter(ln.toIdx) + step / 2) : xRight
    let textY = place.off === 'above' ? y + LABEL_ROW_H : Math.max(top + 10, y - 4)
    const lane = Math.round((side === 'end' ? x2 : x1) / 40)
    const stepY = place.off === 'below' ? -LABEL_ROW_H : LABEL_ROW_H
    while (usedY.some((u) => u.lane === lane && Math.abs(u.y - textY) < LABEL_ROW_H)) textY += stepY
    // A span narrower than its label (an intraday trade on daily bars) keeps the line and drops the label.
    const showLabel = ln.fromIdx == null || x2 - x1 >= 120
    if (showLabel) usedY.push({ lane, y: textY })
    out.push({
      key: ln.key,
      line: ln,
      x1,
      x2,
      y,
      off: place.off,
      suffix: OFF_SUFFIX[place.off] || '',
      showLabel,
      textX: side === 'end' ? x2 - 4 : Math.min(x1 + 4, xRight - 4),
      textY,
      anchor: side === 'end' ? 'end' : 'start',
    })
  }
  return out
}
