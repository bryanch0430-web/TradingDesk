import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { num, tone, show, formatTaipei, formatBarTime } from '../../format.js'
import { markerMeta, markerVariant } from '../../labels.js'
import useElementWidth from '../../useElementWidth.js'
import Chip from '../../components/Chip.jsx'
import { positionLines } from './positionLines.js'
import { LevelLinesSvg } from './LevelLines.jsx'
import { watchLine } from './levelLines.js'
import { eventText, eventTypeMeta } from './events.js'
import { badgeClusterXs, linePath, markerStackYs } from '../../chartLogic.js'

// Top headroom, top to bottom: the event badge row, then a band for marker glyphs stacked above a high near the
// top, then the price area. A marker stack never rises into the badge row.
const BADGE_CY = 9
const BADGE_BAND = 20
const MARKER_ROW_H = 15
const MARKER_TOP_Y = BADGE_BAND + 9
const EVENT_LINE_TOP = 18
const BADGE_SPACING = 17
const MAX_MARKER_ROWS = 4

function xTickIndices(count, maxTicks = 5) {
  if (count <= 0) return []
  if (count <= maxTicks) return Array.from({ length: count }, (_, i) => i)
  const out = []
  for (let k = 0; k < maxTicks; k += 1) {
    out.push(Math.round((k * (count - 1)) / (maxTicks - 1)))
  }
  return out
}


function KlineChartCanvas({
  symbol,
  bars,
  placed,
  watches = [],
  position = null,
  levelLines = [],
  events = [],
  selectedEventId = null,
  onSelectEvent,
  timeframe,
  zone,
  crosshairIdx,
  onCrosshairChange,
  highlightedKeys,
  onSelectMarker,
  stats,
}) {
  const measureRef = useRef(null)
  const W = useElementWidth(measureRef)
  const compact = W > 0 && W < 768
  const markerSlots = useMemo(() => {
    const map = new Map()
    for (const item of placed) {
      if (item.index < 0 || item.index >= bars.length) continue
      const arr = map.get(item.index) || []
      arr.push(item)
      map.set(item.index, arr)
    }
    return map
  }, [placed, bars.length])

  // Most glyph rows stacked on one bar (one row per marker kind), capped: sizes the marker band.
  const markerRows = useMemo(() => {
    let rows = 1
    for (const list of markerSlots.values()) {
      rows = Math.max(rows, new Set(list.map((item) => markerVariant(item.marker))).size)
    }
    return Math.min(MAX_MARKER_ROWS, rows)
  }, [markerSlots])

  // Top headroom = badge row + marker band. The band grows with the tallest stack so a stack above the highest
  // high stays clear of the badges and of the candle; H grows by the same, so the price area keeps its height.
  const BASE_PAD_T = compact ? 40 : 44
  const PAD_T = Math.max(BASE_PAD_T, MARKER_TOP_Y + (markerRows - 1) * MARKER_ROW_H)
  const H = (compact ? 322 : 382) + (PAD_T - BASE_PAD_T)
  const VOL_H = compact ? 48 : 60
  const PAD_L = compact ? 48 : 56
  const PAD_R = compact ? 12 : 16
  const PAD_B = compact ? 34 : 36
  const GAP = compact ? 8 : 10
  const PRICE_H = H - PAD_T - VOL_H - PAD_B - GAP

  // Events grouped by bar, so several on one bar get side-by-side badges on the same line.
  const eventSlots = useMemo(() => {
    const map = new Map()
    for (const item of events) {
      if (!item || item.index < 0 || item.index >= bars.length) continue
      const arr = map.get(item.index) || []
      arr.push(item.event)
      map.set(item.index, arr)
    }
    return map
  }, [events, bars.length])

  const plotW = Math.max(1, W - PAD_L - PAD_R)
  const step = plotW / bars.length
  const bodyW = Math.max(1, Math.min(14, step * 0.7))
  const yPrice = (p) => PAD_T + ((stats.hi - p) / (stats.hi - stats.lo)) * PRICE_H
  const xCenter = (i) => PAD_L + (i + 0.5) * step
  const volTop = PAD_T + PRICE_H + GAP
  const volBottom = volTop + VOL_H

  // Bar index under a pointer / click, null outside the plot area, undefined when the svg has no size.
  const barAt = (e) => {
    const rect = e.currentTarget.getBoundingClientRect()
    if (!rect.width) return undefined
    const xSvg = ((e.clientX - rect.left) / rect.width) * W
    if (xSvg < PAD_L || xSvg > W - PAD_R) return null
    return Math.min(bars.length - 1, Math.max(0, Math.floor((xSvg - PAD_L) / step)))
  }

  const parentIdx = crosshairIdx != null && crosshairIdx >= 0 && crosshairIdx < bars.length ? crosshairIdx : null

  // A click / tap on a bar pins the readout: it then survives pointer moves and leaving the chart. Clicking the
  // pinned bar (or Escape) unpins; clicking another bar moves the pin there. The pin is local state, so callers
  // keep the same props. pin = { time, seenIdx }: it follows its bar's time when new bars shift the window;
  // the caller moving the crosshair (a table row, a focus link) moves the pin, and clearing it clears the pin.
  const [pin, setPin] = useState(null)
  let pinIdx = -1
  if (pin) {
    if (parentIdx == null) setPin(null)
    else if (parentIdx !== pin.seenIdx) setPin({ time: bars[parentIdx]?.time, seenIdx: parentIdx })
    else {
      pinIdx = bars.findIndex((b) => b?.time === pin.time)
      if (pinIdx < 0) setPin(null)
    }
  }
  const isPinned = pinIdx >= 0
  const activeIdx = isPinned ? pinIdx : parentIdx

  const unpin = useCallback((idx) => {
    setPin(null)
    // Hand the caller the bar the readout was showing, so unpinning does not jump to a stale index.
    onCrosshairChange(idx)
  }, [onCrosshairChange])

  useEffect(() => {
    if (!isPinned) return undefined
    const onKey = (e) => {
      if (e.key !== 'Escape') return
      // Escape closes the innermost thing first: the pin, not an enclosing dialog.
      e.stopPropagation()
      unpin(pinIdx)
    }
    document.addEventListener('keydown', onKey, true)
    return () => document.removeEventListener('keydown', onKey, true)
  }, [isPinned, pinIdx, unpin])

  const handlePointer = (e) => {
    if (isPinned) return
    const idx = barAt(e)
    if (idx === undefined) return
    onCrosshairChange(idx)
  }

  const handleClick = (e) => {
    const idx = barAt(e)
    if (idx == null) return
    if (isPinned && idx === pinIdx) {
      unpin(e.nativeEvent?.pointerType === 'touch' ? null : idx)
      return
    }
    setPin({ time: bars[idx]?.time, seenIdx: idx })
    onCrosshairChange(idx)
  }

  const smaPath = (key) => linePath(bars.map((b, i) => {
    const v = Number(b[key])
    return b[key] != null && Number.isFinite(v) ? [xCenter(i), yPrice(v)] : null
  }))

  const priceLines = [
    ...positionLines(position).map((ln) => ({ ...ln, key: `pos:${ln.key}`, labelSide: 'start' })),
    ...(levelLines || []).map((ln) => ({ ...ln, labelSide: ln.labelSide || 'end' })),
    ...(watches || []).map(watchLine).filter(Boolean),
  ]
  const hovered = activeIdx != null ? bars[activeIdx] : null
  const hoveredChg = hovered ? Number(hovered.close) - Number(hovered.open) : null
  const hoveredMarkers = activeIdx != null ? (markerSlots.get(activeIdx) || []) : []
  const maxTicks = plotW >= 700 ? 6 : plotW >= 460 ? 5 : Math.max(3, Math.floor(plotW / 85))
  const ticks = xTickIndices(bars.length, maxTicks)

  return (
    <div className="kline-wrap">
      <div ref={measureRef} className="chart-measure kline-measure">
        {W > 0 && (
          <svg
            width={W}
            height={H}
            viewBox={`0 0 ${W} ${H}`}
            className="kline-svg"
            role="img"
            aria-label={`${symbol} ${timeframe} K 線，${bars.length} 根`}
            onPointerEnter={handlePointer}
            onPointerMove={handlePointer}
            onPointerLeave={() => { if (!isPinned) onCrosshairChange(null) }}
            onClick={handleClick}
          >
            {[0, 0.25, 0.5, 0.75, 1].map((f) => {
              const val = stats.hi - f * (stats.hi - stats.lo)
              const y = PAD_T + f * PRICE_H
              return (
                <g key={f}>
                  <line x1={PAD_L} x2={W - PAD_R} y1={y} y2={y} style={{ stroke: 'var(--grid)' }} strokeDasharray="3,3" />
                  <text x={PAD_L - 6} y={y + 4} textAnchor="end" fontSize="11" style={{ fill: 'var(--text-dim)' }} fontFamily="var(--mono)">
                    {val.toFixed(2)}
                  </text>
                </g>
              )
            })}

            <path d={smaPath('sma20')} fill="none" style={{ stroke: 'var(--ma-fast)' }} strokeWidth="1.3" />
            {(timeframe === '5m' || timeframe === '1m') && (
              <path d={smaPath('vwap')} fill="none" style={{ stroke: 'var(--line-vwap)' }} strokeWidth="1.2" strokeDasharray="1,3" />
            )}
            {timeframe === '1d' && (
              <path d={smaPath('sma50')} fill="none" style={{ stroke: 'var(--ma-slow)' }} strokeWidth="1.2" strokeDasharray="4,3" />
            )}

            {/* Position lines, trade levels and active watches in one layout, so no two labels overlap. */}
            <LevelLinesSvg
              lines={priceLines}
              yPrice={yPrice} lo={stats.lo} hi={stats.hi}
              xLeft={PAD_L} xRight={W - PAD_R} xCenter={xCenter} step={step} top={PAD_T}
              pin
            />

            {bars.map((b, i) => {
              const x = xCenter(i)
              const o = Number(b.open)
              const h = Number(b.high)
              const l = Number(b.low)
              const c = Number(b.close)
              if (!Number.isFinite(o) || !Number.isFinite(h) || !Number.isFinite(l) || !Number.isFinite(c)) return null
              const up = c >= o
              const col = up ? 'var(--up)' : 'var(--down)'
              const top = yPrice(Math.max(o, c))
              const bot = yPrice(Math.min(o, c))
              const rectH = Math.max(1.5, bot - top)
              const v = Number(b.volume || 0)
              const vh = Number.isFinite(v) ? (v / stats.maxVol) * VOL_H : 0

              return (
                <g key={`${b.time ?? ''}-${i}`} className="kline-bar">
                  <rect x={x - step / 2} y={PAD_T} width={step} height={volBottom - PAD_T} fill="transparent" />
                  <line x1={x} x2={x} y1={yPrice(h)} y2={yPrice(l)} style={{ stroke: col }} strokeWidth="1.2" />
                  <rect
                    x={x - bodyW / 2}
                    y={top}
                    width={bodyW}
                    height={rectH}
                    style={up ? { fill: 'var(--surface)', stroke: 'var(--up)' } : { fill: 'var(--down)' }}
                    strokeWidth={up ? '1.2' : undefined}
                  />
                  <rect
                    x={x - bodyW / 2}
                    y={volTop + (VOL_H - vh)}
                    width={bodyW}
                    height={Math.max(1, vh)}
                    style={{ fill: col }}
                    opacity="0.35"
                  />
                </g>
              )
            })}

            <line x1={PAD_L} x2={W - PAD_R} y1={volBottom} y2={volBottom} style={{ stroke: 'var(--border)' }} />
            {ticks.map((i, k) => {
              const anchor = ticks.length === 1 ? 'middle' : k === 0 ? 'start' : k === ticks.length - 1 ? 'end' : 'middle'
              const tx = ticks.length === 1 ? xCenter(i) : k === 0 ? PAD_L : k === ticks.length - 1 ? W - PAD_R : xCenter(i)
              return (
                <text
                  key={`tick-${i}`}
                  x={tx}
                  y={volBottom + 14}
                  textAnchor={anchor}
                  fontSize="11"
                  fontFamily="var(--mono)"
                  style={{ fill: 'var(--text-dim)' }}
                >
                  {formatBarTime(bars[i].time, { timeframe, zone })}
                </text>
              )
            })}
            <text x={W - PAD_R} y={H - 4} textAnchor="end" fontSize="11" style={{ fill: 'var(--text-dim)' }}>
              {timeframe === '1d' ? '美東交易日' : '台北時間'}
            </text>

            {[...markerSlots.entries()].map(([idx, list]) => {
              const b = bars[idx]
              const x = xCenter(idx)
              const highNum = Number(b.high)
              const baseY = Number.isFinite(highNum) ? Math.max(MARKER_TOP_Y, yPrice(highNum) - 12) : MARKER_TOP_Y
              // One glyph per marker kind per bar, with a count, instead of one glyph per marker. Backfill AI
              // decisions and simulated / uncounted SELLs are their own display kinds (never drawn as live ones).
              const byKind = new Map()
              for (const item of list) {
                const v = markerVariant(item.marker)
                const g = byKind.get(v) || []
                g.push(item)
                byKind.set(v, g)
              }
              const stackYs = markerStackYs(baseY, byKind.size, { bandTop: MARKER_TOP_Y, rowH: MARKER_ROW_H })
              return [...byKind.entries()].map(([kind, group], stackIdx) => {
                const meta = markerMeta(group[0].marker)
                const y = stackYs[stackIdx]
                const highlightedItem = group.find(({ key }) => highlightedKeys.has(key))
                const pick = highlightedItem || group[group.length - 1]
                return (
                  <g
                    key={`${kind}-${idx}`}
                    className="kline-marker"
                    onClick={(e) => {
                      e.stopPropagation()
                      onSelectMarker(pick.marker)
                    }}
                  >
                    <title>{`${meta.label || kind} × ${group.length}`}</title>
                    {highlightedItem && (
                      <circle cx={x} cy={y} r="9" fill="none" style={{ stroke: 'var(--accent)' }} strokeWidth="2" />
                    )}
                    <text x={x} y={y + 4} textAnchor="middle" fontSize="13" style={{ fill: meta.color }}>
                      {meta.glyph}
                    </text>
                    {group.length > 1 && (
                      <text x={x - 9} y={y + 4} textAnchor="end" fontSize="11" fontFamily="var(--mono)" style={{ fill: 'var(--text-dim)' }}>
                        {group.length}
                      </text>
                    )}
                  </g>
                )
              })
            })}

            {[...eventSlots.entries()].map(([idx, list]) => {
              const x = xCenter(idx)
              const xs = badgeClusterXs(x, list.length, { spacing: BADGE_SPACING, minX: PAD_L + 8, maxX: W - PAD_R - 8 })
              const first = list[0]
              const anySelected = list.some((ev) => ev.id === selectedEventId)
              const anyActive = list.some((ev) => ev.active)
              // One line per bar: solid when any event on it is active or selected, else dashed and faded. With
              // several events a solid line is accent-coloured; otherwise it keeps the first event's colour.
              const lineSolid = anyActive || anySelected
              const lineColor = list.length > 1 && lineSolid ? 'var(--accent)' : eventTypeMeta(first.type).color
              return (
                <g key={`ev-${idx}`}>
                  <line
                    opacity={anyActive ? undefined : 0.5}
                    x1={x} x2={x} y1={EVENT_LINE_TOP} y2={volBottom}
                    style={{ stroke: lineColor }}
                    strokeWidth={anySelected ? 2.2 : 1.3}
                    strokeDasharray={lineSolid ? undefined : '3,3'}
                    pointerEvents="none"
                  />
                  {list.map((ev, k) => {
                    const selected = selectedEventId === ev.id
                    const color = eventTypeMeta(ev.type).color
                    const bx = xs[k]
                    return (
                      <g
                        key={ev.id}
                        className={`kline-event${ev.active ? '' : ' is-inactive'}`}
                        onClick={(e) => {
                          e.stopPropagation()
                          onSelectEvent?.(ev, idx)
                        }}
                      >
                        <title>{`#${ev.n} ${eventText(ev)}`}</title>
                        <circle cx={bx} cy={BADGE_CY} r={selected ? 8.5 : 7.5} style={{ fill: color, stroke: 'var(--surface)' }} strokeWidth="1" />
                        <text x={bx} y={BADGE_CY + 3.5} textAnchor="middle" fontSize="10" fontFamily="var(--mono)" fontWeight="600" style={{ fill: 'var(--surface)' }}>
                          {ev.n}
                        </text>
                      </g>
                    )
                  })}
                </g>
              )
            })}

            {activeIdx != null && (
              <line
                x1={xCenter(activeIdx)}
                x2={xCenter(activeIdx)}
                y1={PAD_T}
                y2={volBottom}
                style={{ stroke: isPinned ? 'var(--accent)' : 'var(--text-faint)' }}
                strokeDasharray={isPinned ? undefined : '2,2'}
                pointerEvents="none"
              />
            )}
          </svg>
        )}
      </div>

      {hovered && (
        <div className={`kline-tooltip${isPinned ? ' is-pinned' : ''}`}>
          {isPinned && (
            <button
              type="button"
              className="kline-pin-btn"
              aria-pressed="true"
              title="再按一次同一根 K 線或按 Esc 取消釘選"
              onClick={() => unpin(pinIdx)}
            >
              已釘選 ✕
            </button>
          )}
          <span><b>{formatBarTime(hovered.time, { timeframe, zone })}</b></span>
          <span>O {num(hovered.open)}</span>
          <span>H {num(hovered.high)}</span>
          <span>L {num(hovered.low)}</span>
          <span className={tone(hoveredChg)}>C {num(hovered.close)}</span>
          {hovered.sma20 != null && <span>MA20 {num(hovered.sma20)}</span>}
          {hovered.vwap != null && <span>VWAP {num(hovered.vwap)}</span>}
          <span>Vol {num(hovered.volume)}</span>
          {hoveredMarkers.map(({ marker, key }) => (
            <Chip key={key}>
              {marker.time_utc ? `${formatTaipei(marker.time_utc)} · ` : ''}
              {show(marker.label)}
              {marker.decision_ref_price != null ? ` · 參考價 ${num(marker.decision_ref_price)}` : ''}
              {marker.fill_price != null ? ` · 成交價 ${num(marker.fill_price)}` : ''}
            </Chip>
          ))}
        </div>
      )}
    </div>
  )
}

export default function KlineChart(props) {
  const { bars } = props
  const stats = useMemo(() => {
    if (!bars.length) return null
    let lo = Infinity
    let hi = -Infinity
    let maxVol = 0
    for (const b of bars) {
      const bh = Number(b.high)
      const bl = Number(b.low)
      if (Number.isFinite(bh) && bh > hi) hi = bh
      if (Number.isFinite(bl) && bl < lo) lo = bl
      const v = Number(b.volume || 0)
      if (Number.isFinite(v) && v > maxVol) maxVol = v
    }
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) return null
    const pad = Math.max((hi - lo) * 0.08, 0.05)
    return { lo: lo - pad, hi: hi + pad, maxVol: maxVol || 1 }
  }, [bars])

  if (!bars.length || !stats) return null
  return <KlineChartCanvas {...props} stats={stats} />
}
