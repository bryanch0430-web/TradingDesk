import { useMemo, useState } from 'react'
import useFetch from '../useFetch.js'
import { num, pct, tone, show, formatTaipei, formatTaipeiTime, formatBarTime } from '../format.js'
import { placeMarkers, focusIndex } from '../chartLogic.js'
import SyncStatus from '../components/SyncStatus.jsx'
import StateBlock from '../components/StateBlock.jsx'

const MARKER_META = {
  NEWS_ARRIVAL: { label: '新聞抵達', color: 'var(--mk-news)', glyph: '●' },
  KLINE_ALERT: { label: '形態警示', color: 'var(--warn)', glyph: '◆' },
  MTF_SETUP: { label: '多週期共振', color: 'var(--mk-setup)', glyph: '◈' },
  AI_DECISION: { label: 'AI 決策', color: 'var(--mk-ai)', glyph: '■' },
  ORDER_SUBMITTED: { label: '送出委託', color: 'var(--mk-order)', glyph: '▲' },
  FILL_PARTIAL: { label: '部分成交', color: 'var(--warn)', glyph: '◐' },
  FILL_FULL: { label: '完全成交', color: 'var(--ok)', glyph: '★' },
}

const ALIGNMENT_BADGE = {
  PULLBACK_LONG: ['回踩共振買點', 'cl-done'],
  VWAP_CONFLUENCE: ['VWAP ＋ 20MA 共振', 'cl-done'],
  ORB_BREAKOUT: ['開盤 30m 帶量突破', 'cl-done'],
  SQUEEZE_BREAKOUT: ['波動壓縮突破', 'cl-done'],
  RSI_DIVERGENCE: ['RSI 底背離確認', 'cl-done'],
  ALIGNED_BULL: ['三週期多頭排列', 'cl-done'],
  ALIGNED_BEAR: ['三週期空頭趨勢', 'cl-blocked'],
  OVEREXTENDED: ['5m 乖離過高', 'caution'],
  COUNTER_TREND: ['逆大週期小心假訊號', 'caution'],
  CHOPPY: ['多空分歧盤整', 'cl-locked'],
  INSUFFICIENT_DATA: ['多週期資料不足', 'cl-locked'],
}

const PB_STATE_LABEL = {
  PULLBACK_RECLAIM_LONG: '回踩 20MA 站穩',
  PULLBACK_REJECT_SHORT: '反彈遇壓受阻',
  OVEREXTENDED_UP: '正乖離過大',
  OVEREXTENDED_DOWN: '負乖離過大',
  NEUTRAL: '常態波動',
  INSUFFICIENT_DATA: 'K 棒不足',
}

const BIAS_CLASS = {
  BULL: 'cl-done',
  BEAR: 'cl-blocked',
  NEUTRAL: 'cl-locked',
  UNKNOWN: 'cl-locked',
}

function MtfPanel({ mtf, timeframe, onSelectTimeframe }) {
  if (!mtf) return null
  const [alignLabel, alignCls] = ALIGNMENT_BADGE[mtf.alignment] || [mtf.alignment, 'cl-locked']
  const tfs = mtf.timeframes || {}
  const setups = (mtf.active_setups && mtf.active_setups.length > 0)
    ? mtf.active_setups
    : (mtf.setup_code ? [mtf.setup_code] : [])
  const cards = [
    { key: '1d', title: '1D 戰略方向' },
    { key: '1h', title: '1H 波段結構' },
    { key: '5m', title: '5m 戰術切入' },
  ]
  return (
    <div className="mtf-panel">
      <div className="mtf-head">
        <div className="mtf-title-row">
          <b>MTF 多週期 20MA 共振</b>
          <span className={`chip ${alignCls}`}>{alignLabel}</span>
          {setups.map((sc) => <span key={sc} className="chip cl-done">{sc}</span>)}
        </div>
        <span className="muted">{mtf.summary_zh}</span>
      </div>
      <div className="mtf-grid">
        {cards.map(({ key, title }) => {
          const info = tfs[key] || {}
          const bias = info.bias || 'UNKNOWN'
          const pbLabel = PB_STATE_LABEL[info.pullback_state] || info.pullback_state
          const orb = info.orb_30m
          return (
            <button
              key={key}
              type="button"
              className={`mtf-card ${timeframe === key ? 'mtf-card-active' : ''}`}
              aria-pressed={timeframe === key}
              onClick={() => onSelectTimeframe(key)}
            >
              <div className="mtf-card-top">
                <span><b>{title}</b></span>
                <span className={`chip ${BIAS_CLASS[bias] || 'cl-locked'}`}>{bias}</span>
              </div>
              <div className="mtf-card-metrics">
                <span>現價 {num(info.close)}</span>
                <span>20MA {num(info.sma20)}</span>
                <span>乖離 {pct(info.dist_sma20_pct)}</span>
                {key === '5m' && info.vwap != null && <span>VWAP {num(info.vwap)}</span>}
              </div>
              <div className="mtf-card-sub">
                {key === '5m' && pbLabel && <span className="chip">{pbLabel}</span>}
                {info.squeeze_breakout && <span className="chip cl-done">Squeeze 突破</span>}
                {!info.squeeze_breakout && info.squeeze_on && <span className="chip caution">波動壓縮中</span>}
                {info.rsi_divergence && <span className="chip caution">{info.rsi_divergence}</span>}
                {orb?.available && (
                  <span className={`chip ${orb.breakout ? 'cl-done' : 'cl-locked'}`}>
                    ORB30 {num(orb.orh)}/{num(orb.orl)}
                  </span>
                )}
              </div>
            </button>
          )
        })}
      </div>
    </div>
  )
}


const MARKER_KINDS = Object.keys(MARKER_META)
const EMPTY_ARRAY = []

function buildMarkerKeys(markers) {
  const seen = new Map()
  return markers.map((m) => {
    const base = `${m?.kind ?? ''}|${m?.time_utc ?? ''}|${m?.research_id ?? ''}|${m?.label ?? ''}`
    const n = seen.get(base) || 0
    seen.set(base, n + 1)
    return `${base}#${n}`
  })
}

function focusTimeLabel(isoUtc) {
  const t = formatTaipeiTime(isoUtc)
  if (/^\d{2}:\d{2}:\d{2}$/.test(t)) return t.slice(0, 5)
  return t
}

function xTickIndices(count, maxTicks = 5) {
  if (count <= 0) return []
  if (count <= maxTicks) return Array.from({ length: count }, (_, i) => i)
  const out = []
  for (let k = 0; k < maxTicks; k += 1) {
    out.push(Math.round((k * (count - 1)) / (maxTicks - 1)))
  }
  return out
}

// Held position and the exit monitor's levels (event_desk/exits.position_plan), drawn as horizontal lines.
function positionLines(p) {
  if (!p) return []
  return [
    { key: 'cost', price: p.avg_cost, label: '持倉成本', color: 'var(--text)', dash: '' },
    {
      key: 'stop',
      price: p.stop_level,
      label: p.stop_pct != null ? `停損 -${num(p.stop_pct)}%` : '停損',
      color: 'var(--lvl-stop)',
      dash: '6,3',
    },
    { key: 'trail', price: p.trailing_stop_level, label: '移動停損', color: 'var(--lvl-trail)', dash: '2,3' },
    {
      key: 'tp',
      price: p.take_profit_level,
      label: p.take_profit_pct != null ? `停利 +${num(p.take_profit_pct)}%` : '停利',
      color: 'var(--lvl-target)',
      dash: '6,3',
    },
  ].filter((ln) => ln.price != null)
}

function SvgKlineChart({
  symbol,
  bars,
  placed,
  watches = [],
  position = null,
  timeframe,
  zone,
  crosshairIdx,
  onCrosshairChange,
  highlightedKeys,
  onSelectMarker,
}) {
  const W = 980
  const H = 392
  const VOL_H = 70
  const PAD_L = 56
  const PAD_R = 20
  const PAD_T = 22
  const PAD_B = 40
  const GAP = 12
  const PRICE_H = H - PAD_T - VOL_H - PAD_B - GAP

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

  if (!bars.length || !stats) return null

  const plotW = W - PAD_L - PAD_R
  const step = plotW / bars.length
  const bodyW = Math.max(2, Math.min(12, step * 0.62))
  const yPrice = (p) => PAD_T + ((stats.hi - p) / (stats.hi - stats.lo)) * PRICE_H
  const xCenter = (i) => PAD_L + (i + 0.5) * step
  const volTop = PAD_T + PRICE_H + GAP
  const volBottom = volTop + VOL_H

  const handlePointer = (e) => {
    const rect = e.currentTarget.getBoundingClientRect()
    if (!rect.width) return
    const xSvg = ((e.clientX - rect.left) / rect.width) * W
    if (xSvg < PAD_L || xSvg > W - PAD_R) {
      onCrosshairChange(null)
      return
    }
    const idx = Math.min(bars.length - 1, Math.max(0, Math.floor((xSvg - PAD_L) / step)))
    onCrosshairChange(idx)
  }

  const smaPath = (key) => {
    const pts = []
    bars.forEach((b, i) => {
      const v = Number(b[key])
      if (b[key] != null && Number.isFinite(v)) {
        pts.push(`${pts.length ? 'L' : 'M'}${xCenter(i).toFixed(1)},${yPrice(v).toFixed(1)}`)
      }
    })
    return pts.join(' ')
  }

  const activeIdx = crosshairIdx != null && crosshairIdx >= 0 && crosshairIdx < bars.length ? crosshairIdx : null
  const hovered = activeIdx != null ? bars[activeIdx] : null
  const hoveredChg = hovered ? Number(hovered.close) - Number(hovered.open) : null
  const hoveredMarkers = activeIdx != null ? (markerSlots.get(activeIdx) || []) : []
  const ticks = xTickIndices(bars.length)

  return (
    <div className="kline-wrap">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="kline-svg"
        role="img"
        aria-label={`${symbol} ${timeframe} K 線，${bars.length} 根`}
        onPointerEnter={handlePointer}
        onPointerMove={handlePointer}
        onPointerLeave={() => onCrosshairChange(null)}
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

        {(watches || []).map((w) => {
          if (w.target_price == null) return null
          const px = Number(w.target_price)
          if (!Number.isFinite(px) || px < stats.lo || px > stats.hi) return null
          const y = yPrice(px)
          return (
            <g key={w.watch_id}>
              <line x1={PAD_L} x2={W - PAD_R} y1={y} y2={y} style={{ stroke: 'var(--warn)' }} strokeWidth="1.3" strokeDasharray="6,4" />
              <text x={W - PAD_R - 4} y={Math.max(PAD_T + 10, y - 4)} textAnchor="end" fontSize="11" style={{ fill: 'var(--warn)' }}>
                AI追蹤 [{w.timeframe}] {w.condition} {num(w.target_price)}
              </text>
            </g>
          )
        })}

        {positionLines(position).map((ln) => {
          const px = Number(ln.price)
          if (!Number.isFinite(px) || px < stats.lo || px > stats.hi) return null
          const y = yPrice(px)
          return (
            <g key={`pos-${ln.key}`}>
              <line x1={PAD_L} x2={W - PAD_R} y1={y} y2={y} style={{ stroke: ln.color }} strokeWidth="1.2" strokeDasharray={ln.dash} />
              <text x={PAD_L + 4} y={Math.max(PAD_T + 10, y - 4)} textAnchor="start" fontSize="11" style={{ fill: ln.color }}>
                {ln.label} {num(ln.price)}
              </text>
            </g>
          )
        })}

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
            <g key={`${b.time ?? ''}-${i}`} style={{ cursor: 'crosshair' }}>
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
          const anchor = ticks.length === 1
            ? 'middle'
            : k === 0
              ? 'start'
              : k === ticks.length - 1
                ? 'end'
                : 'middle'
          const tx = ticks.length === 1
            ? xCenter(i)
            : k === 0
              ? PAD_L
              : k === ticks.length - 1
                ? W - PAD_R
                : xCenter(i)
          return (
            <text
              key={`tick-${i}`}
              x={tx}
              y={volBottom + 16}
              textAnchor={anchor}
              fontSize="10.5"
              fontFamily="var(--mono)"
              style={{ fill: 'var(--text-dim)' }}
            >
              {formatBarTime(bars[i].time, { timeframe, zone })}
            </text>
          )
        })}
        <text
          x={W - PAD_R}
          y={H - 5}
          textAnchor="end"
          fontSize="10.5"
          style={{ fill: 'var(--text-dim)' }}
        >
          {timeframe === '1d' ? '美東交易日' : '台北時間'}
        </text>

        {[...markerSlots.entries()].map(([idx, list]) => {
          const b = bars[idx]
          const x = xCenter(idx)
          const highNum = Number(b.high)
          const baseY = Number.isFinite(highNum) ? Math.max(14, yPrice(highNum) - 12) : 14
          // One glyph per marker kind per bar, with a count, instead of one glyph per marker.
          const byKind = new Map()
          for (const item of list) {
            const g = byKind.get(item.marker.kind) || []
            g.push(item)
            byKind.set(item.marker.kind, g)
          }
          return [...byKind.entries()].map(([kind, group], stackIdx) => {
            const meta = MARKER_META[kind] || { color: 'var(--text-dim)', glyph: '●' }
            const y = Math.max(12, baseY - stackIdx * 15)
            const highlightedItem = group.find(({ key }) => highlightedKeys.has(key))
            const pick = highlightedItem || group[group.length - 1]
            return (
              <g
                key={`${kind}-${idx}`}
                style={{ cursor: 'pointer' }}
                onClick={() => onSelectMarker(pick.marker)}
              >
                <title>{`${meta.label || kind} × ${group.length}`}</title>
                {highlightedItem && (
                  <circle
                    cx={x}
                    cy={y}
                    r="9"
                    fill="none"
                    style={{ stroke: 'var(--accent)' }}
                    strokeWidth="2"
                  />
                )}
                <text x={x} y={y + 4} textAnchor="middle" fontSize="13" style={{ fill: meta.color }}>
                  {meta.glyph}
                </text>
                {group.length > 1 && (
                  <text x={x - 9} y={y + 4} textAnchor="end" fontSize="10" fontFamily="var(--mono)" style={{ fill: 'var(--text-dim)' }}>
                    {group.length}
                  </text>
                )}
              </g>
            )
          })
        })}

        {activeIdx != null && (
          <line
            x1={xCenter(activeIdx)}
            x2={xCenter(activeIdx)}
            y1={PAD_T}
            y2={volBottom}
            style={{ stroke: 'var(--text-faint)' }}
            strokeDasharray="2,2"
            pointerEvents="none"
          />
        )}
      </svg>

      {hovered && (
        <div className="kline-tooltip">
          <span><b>{formatBarTime(hovered.time, { timeframe, zone })}</b></span>
          <span>O {num(hovered.open)}</span>
          <span>H {num(hovered.high)}</span>
          <span>L {num(hovered.low)}</span>
          <span className={tone(hoveredChg)}>C {num(hovered.close)}</span>
          {hovered.sma20 != null && <span>MA20 {num(hovered.sma20)}</span>}
          {hovered.vwap != null && <span>VWAP {num(hovered.vwap)}</span>}
          <span>Vol {num(hovered.volume)}</span>
          {hoveredMarkers.map(({ marker, key }) => (
            <span key={key} className="chip">
              {marker.time_utc ? `${formatTaipei(marker.time_utc)} · ` : ''}
              {show(marker.label)}
              {marker.decision_ref_price != null ? ` · 參考價 ${num(marker.decision_ref_price)}` : ''}
              {marker.fill_price != null ? ` · 成交價 ${num(marker.fill_price)}` : ''}
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

export default function ChartView({ target, onChangeSymbol, onOpenDecision, autoRefresh = true, universe }) {
  const universeEtfs = universe?.data?.etfs
  const etfs = useMemo(
    () => (Array.isArray(universeEtfs) ? universeEtfs.map((e) => e.symbol) : []),
    [universeEtfs],
  )
  const symbol = target?.symbol || etfs[0] || ''
  const targetTimeframe = target?.timeframe
  const focusTimeUtc = target?.focusTimeUtc
  const researchId = target?.researchId
  const [timeframe, setTimeframe] = useState(targetTimeframe || '1d')
  const [prevTargetTimeframe, setPrevTargetTimeframe] = useState(targetTimeframe)
  const [limit, setLimit] = useState('90')
  const [hiddenKinds, setHiddenKinds] = useState({})
  const [crosshairIdx, setCrosshairIdx] = useState(null)
  const [selectedMarkerKey, setSelectedMarkerKey] = useState(null)

  const viewKey = `${symbol}|${timeframe}|${limit}|${focusTimeUtc || ''}|${researchId || ''}`
  const [prevViewKey, setPrevViewKey] = useState(viewKey)
  const [appliedFocusSpec, setAppliedFocusSpec] = useState(null)

  const chartPollMs = timeframe === '1m' || timeframe === '5m' ? 10000 : timeframe === '1h' ? 20000 : 60000
  const chart = useFetch(
    symbol ? `/api/desk/chart?symbol=${encodeURIComponent(symbol)}&timeframe=${timeframe}&limit=${limit}` : null,
    { pollMs: chartPollMs, enabled: autoRefresh },
  )
  const d = chart.data
  const bars = Array.isArray(d?.bars) ? d.bars : EMPTY_ARRAY
  const allMarkers = Array.isArray(d?.markers) ? d.markers : EMPTY_ARRAY
  const zone = d?.timezone

  const visibleMarkers = useMemo(
    () => allMarkers.filter((m) => !hiddenKinds[m.kind]),
    [allMarkers, hiddenKinds],
  )

  const { placed, outside } = useMemo(
    () => placeMarkers(bars, visibleMarkers, timeframe, zone),
    [bars, visibleMarkers, timeframe, zone],
  )

  const focusedBarIdx = useMemo(
    () => (focusTimeUtc ? focusIndex(bars, focusTimeUtc, timeframe, zone) : -1),
    [bars, focusTimeUtc, timeframe, zone],
  )

  const markerItems = useMemo(() => {
    const keys = buildMarkerKeys(visibleMarkers)
    const indexByMarker = new Map()
    for (const { marker, index } of placed) {
      indexByMarker.set(marker, index)
    }
    return visibleMarkers.map((marker, i) => ({
      marker,
      key: keys[i],
      barIndex: indexByMarker.has(marker) ? indexByMarker.get(marker) : -1,
    }))
  }, [visibleMarkers, placed])

  const placedWithKeys = useMemo(
    () => markerItems
      .filter((item) => item.barIndex >= 0)
      .map((item) => ({ marker: item.marker, index: item.barIndex, key: item.key })),
    [markerItems],
  )

  const highlightedKeys = useMemo(() => {
    if (selectedMarkerKey != null) {
      return new Set([selectedMarkerKey])
    }
    if (focusedBarIdx >= 0) {
      if (researchId) {
        const onBar = markerItems.filter(
          (item) => item.barIndex === focusedBarIdx && item.marker.research_id === researchId,
        )
        if (onBar.length > 0) return new Set(onBar.map((item) => item.key))
        const byId = markerItems.filter((item) => item.marker.research_id === researchId)
        if (byId.length > 0) return new Set(byId.map((item) => item.key))
      }
      const onBar = markerItems.filter((item) => item.barIndex === focusedBarIdx)
      if (onBar.length > 0) return new Set(onBar.map((item) => item.key))
      return new Set()
    }
    if (!focusTimeUtc && researchId) {
      const byId = markerItems.filter((item) => item.marker.research_id === researchId)
      return new Set(byId.map((item) => item.key))
    }
    return new Set()
  }, [selectedMarkerKey, focusedBarIdx, focusTimeUtc, researchId, markerItems])

  if (targetTimeframe !== prevTargetTimeframe) {
    setPrevTargetTimeframe(targetTimeframe)
    if (targetTimeframe) setTimeframe(targetTimeframe)
  }

  const focusSpec = d?.available && bars.length > 0 && focusTimeUtc ? viewKey : null
  if (viewKey !== prevViewKey) {
    setPrevViewKey(viewKey)
    setSelectedMarkerKey(null)
    setAppliedFocusSpec(focusSpec)
    setCrosshairIdx(focusSpec && focusedBarIdx >= 0 ? focusedBarIdx : null)
  } else if (focusSpec !== appliedFocusSpec) {
    setAppliedFocusSpec(focusSpec)
    if (focusSpec) {
      setCrosshairIdx(focusedBarIdx >= 0 ? focusedBarIdx : null)
    }
  }

  const allKindsHidden = MARKER_KINDS.every((k) => Boolean(hiddenKinds[k]))
  const toggleKind = (kind) => setHiddenKinds((prev) => ({ ...prev, [kind]: !prev[kind] }))
  const showFocusOutside = Boolean(d?.available && focusTimeUtc && focusedBarIdx < 0)

  return (
    <section className="card">
      <div className="card-head">
        <h2>K 線圖與事件時間軸：{symbol || '—'}</h2>
        <div className="controls">
          <label>
            ETF{' '}
            <select
              value={symbol}
              disabled={!etfs.length && !symbol}
              onChange={(e) => onChangeSymbol(e.target.value)}
            >
              {symbol && !etfs.includes(symbol) && <option value={symbol}>{symbol}</option>}
              {etfs.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <button
            type="button"
            className={timeframe === '1d' ? 'active-btn' : ''}
            aria-pressed={timeframe === '1d'}
            onClick={() => setTimeframe('1d')}
          >
            日 K (1D)
          </button>
          <button
            type="button"
            className={timeframe === '1h' ? 'active-btn' : ''}
            aria-pressed={timeframe === '1h'}
            onClick={() => setTimeframe('1h')}
          >
            1 小時 (1H)
          </button>
          <button
            type="button"
            className={timeframe === '5m' ? 'active-btn' : ''}
            aria-pressed={timeframe === '5m'}
            onClick={() => setTimeframe('5m')}
          >
            5 分 K (5m)
          </button>
          <button
            type="button"
            className={timeframe === '1m' ? 'active-btn' : ''}
            aria-pressed={timeframe === '1m'}
            onClick={() => setTimeframe('1m')}
          >
            1 分 K (1m)
          </button>
          <label>
            區間{' '}
            <select value={limit} onChange={(e) => setLimit(e.target.value)}>
              <option value="30">30 根</option>
              <option value="90">90 根</option>
              <option value="180">180 根</option>
              <option value="500">全部</option>
            </select>
          </label>
          <SyncStatus res={chart} />
          <button type="button" onClick={() => chart.reload()} disabled={chart.loading || chart.manual}>
            重新整理
          </button>
        </div>
      </div>

      {!symbol ? (
        <StateBlock
          res={universe}
          isEmpty={universe?.data != null && etfs.length === 0}
          emptyText="目前沒有可顯示的 ETF。"
          errorText="無法載入觀察池"
        />
      ) : (
        <StateBlock res={chart} errorText={`無法載入 ${symbol} K 線`}>
          {d && (
            <>
              <p className="muted">
                {show(d.theme)} · {show(d.leverage)}x {show(d.side)} · 時區：{show(d.timezone)} ·
                來源：{show(d.source)} · {d.delayed ? '延遲行情' : '即時/收盤口徑'} ·
                更新時間：{formatTaipei(d.updated_utc)}
              </p>

              <MtfPanel mtf={d.mtf} timeframe={timeframe} onSelectTimeframe={setTimeframe} />

              {Array.isArray(d.watches) && d.watches.length > 0 && (
                <div className="desk-status-row" style={{ marginBottom: 8 }}>
                  <span className="muted">AI K線追蹤：</span>
                  {d.watches.map((w) => (
                    <span key={w.watch_id} className="chip waiting" title={w.note || ''}>
                      [{w.timeframe}] {w.condition}
                      {w.target_price != null ? ` ${num(w.target_price)}` : w.target_pct != null ? ` ${pct(w.target_pct)}` : ''}
                      {w.note ? ` · ${w.note}` : ''}
                    </span>
                  ))}
                </div>
              )}

              {d.position && (
                <div className="desk-status-row" style={{ marginBottom: 8 }}>
                  <span className="muted">持倉：</span>
                  <span className="chip cl-done">
                    {num(d.position.quantity)} 股 · 成本 {num(d.position.avg_cost)}
                    {d.position.entry_playbook ? ` · ${d.position.entry_playbook}` : ''}
                  </span>
                  {positionLines(d.position)
                    .filter((ln) => ln.key !== 'cost')
                    .map((ln) => (
                      <span key={ln.key} className="chip" style={{ color: ln.color }}>
                        {ln.label} {num(ln.price)}
                      </span>
                    ))}
                  {d.position.holding_days != null && (
                    <span className={`chip ${d.position.time_stop_due ? 'waiting' : 'cl-locked'}`}>
                      持有第 {num(d.position.trading_days_held)} / {num(d.position.holding_days)} 個交易日
                      {d.position.time_stop_due ? ' · 時間停損已到' : ''}
                    </span>
                  )}
                  {d.position.exit_by_utc && (
                    <span className="chip waiting" title="計畫持有的最後一個交易日，收盤前由程式提醒 AI 出場；若仍持有，下一個交易日開盤再觸發時間停損">
                      收盤前出場 {formatTaipei(d.position.exit_by_utc)} 起
                    </span>
                  )}
                  <span className="muted" title="出場由程式每 20 秒檢查；觸發後由 AI 決定是否賣出。圖上只畫落在目前價格範圍內的線。">
                    (程式每 20 秒檢查)
                  </span>
                </div>
              )}

              {!d.available && (
                <div className="notice strong">
                  {d.unavailable_reason || `${timeframe} 資料不可用。`}
                  {timeframe !== '1d' && (
                    <>
                      {' '}
                      <button type="button" className="link-btn" onClick={() => setTimeframe('1d')}>切回日 K</button>
                    </>
                  )}
                </div>
              )}

              {d.available && (
                <>
                  <div className="desk-legend">
                    {Object.entries(MARKER_META).map(([k, meta]) => (
                      <label key={k} className="legend-item">
                        <input
                          type="checkbox"
                          checked={!hiddenKinds[k]}
                          onChange={() => toggleKind(k)}
                        />
                        <span style={{ color: meta.color }}>{meta.glyph}</span> {meta.label}
                      </label>
                    ))}
                    {bars.length > 0 && outside > 0 && (
                      <span className="muted">{outside} 個標記在範圍外</span>
                    )}
                  </div>

                  {showFocusOutside && (
                    <div className="notice" role="status">
                      指定時間 {focusTimeLabel(focusTimeUtc)} 不在目前範圍內
                    </div>
                  )}

                  {bars.length === 0 ? (
                    <p className="muted state-empty">這個區間沒有 K 線資料</p>
                  ) : (
                    <SvgKlineChart
                      symbol={symbol}
                      bars={bars}
                      placed={placedWithKeys}
                      watches={d.watches || []}
                      position={d.position || null}
                      timeframe={timeframe}
                      zone={zone}
                      crosshairIdx={crosshairIdx}
                      onCrosshairChange={setCrosshairIdx}
                      highlightedKeys={highlightedKeys}
                      onSelectMarker={(m) => m.research_id && onOpenDecision(m.research_id)}
                    />
                  )}
                </>
              )}

              <h3>標記事件列表 (點擊列可標示圖上標記；點擊追蹤可開啟決策詳情)</h3>
              {allKindsHidden ? (
                <p className="muted state-empty">已隱藏全部標記</p>
              ) : markerItems.length === 0 ? (
                <p className="muted state-empty">
                  {allMarkers.length === 0 ? '此 ETF 尚無標記事件。' : '目前顯示的分類沒有標記事件。'}
                </p>
              ) : (
                <div className="scroll">
                  <table className="wl">
                    <thead>
                      <tr>
                        <th className="nowrap">類型</th>
                        <th className="nowrap">時間 (台北)</th>
                        <th>事件說明</th>
                        <th className="num">決策參考價</th>
                        <th className="num">保護限價</th>
                        <th className="num">實際成交價</th>
                        <th style={{ textAlign: 'left' }}>追蹤</th>
                      </tr>
                    </thead>
                    <tbody>
                      {[...markerItems].reverse().map((item) => {
                        const { marker: m, key, barIndex } = item
                        const meta = MARKER_META[m.kind] || { label: show(m.kind), color: 'var(--text-dim)', glyph: '●' }
                        const isSelected = highlightedKeys.has(key)
                        const selectRow = () => {
                          setSelectedMarkerKey(key)
                          if (barIndex >= 0) setCrosshairIdx(barIndex)
                        }
                        return (
                          <tr
                            key={key}
                            className={isSelected ? 'desk-row-selected' : undefined}
                            tabIndex={0}
                            style={{ cursor: 'pointer' }}
                            onClick={selectRow}
                            onKeyDown={(e) => {
                              if (e.target !== e.currentTarget) return
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault()
                                selectRow()
                              }
                            }}
                          >
                            <td className="nowrap">
                              <span style={{ color: meta.color }}>{meta.glyph}</span> {meta.label}
                            </td>
                            <td className="nowrap">{formatTaipei(m.time_utc)}</td>
                            <td className="clip" title={show(m.label)}>{show(m.label)}</td>
                            <td className="num">{num(m.decision_ref_price)}</td>
                            <td className="num">{num(m.limit_price)}</td>
                            <td className="num">{num(m.fill_price)}</td>
                            <td style={{ textAlign: 'left' }}>
                              {m.research_id ? (
                                <button
                                  type="button"
                                  className="link-btn"
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    onOpenDecision(m.research_id)
                                  }}
                                >
                                  開啟決策詳情
                                </button>
                              ) : '—'}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </StateBlock>
      )}
    </section>
  )
}
