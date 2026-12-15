import { useMemo, useState } from 'react'
import useFetch from '../useFetch.js'
import { VALID_RANGES, VALID_TIMEFRAMES } from '../route.js'
import { num, show, formatTaipei, formatTaipeiTime } from '../format.js'
import { MARKER_META, watchTargetText } from '../labels.js'
import { placeMarkers, focusIndex } from '../chartLogic.js'
import SyncStatus from '../components/SyncStatus.jsx'
import StateBlock from '../components/StateBlock.jsx'
import Chip from '../components/Chip.jsx'
import InfoTip from '../components/InfoTip.jsx'
import MtfPanel from './chart/MtfPanel.jsx'
import KlineChart from './chart/KlineChart.jsx'
import { positionLines } from './chart/positionLines.js'
import MarkerTable from './chart/MarkerTable.jsx'

const MARKER_KINDS = Object.keys(MARKER_META)
const EMPTY_ARRAY = []
const RANGE_OPTIONS = ['30', '90', '180', '500']
const VALID_SYMBOL = /^[A-Z0-9.-]{1,10}$/

const TIMEFRAME_BUTTONS = [
  ['1d', '日 K (1D)'],
  ['1h', '1 小時 (1H)'],
  ['5m', '5 分 K (5m)'],
  ['1m', '1 分 K (1m)'],
]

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
  return /^\d{2}:\d{2}:\d{2}$/.test(t) ? t.slice(0, 5) : t
}

export default function ChartView({
  target,
  onChangeSymbol,
  onChangeTimeframe,
  onChangeRange,
  onChangeHidden,
  onOpenDecision,
  autoRefresh = true,
  universe,
}) {
  const universeEtfs = universe?.data?.etfs
  const etfs = useMemo(
    () => (Array.isArray(universeEtfs) ? universeEtfs.map((e) => e.symbol) : []),
    [universeEtfs],
  )
  const symbol = target?.symbol || etfs[0] || ''
  const symbolValid = Boolean(symbol && VALID_SYMBOL.test(symbol))
  const timeframe = VALID_TIMEFRAMES.has(target?.timeframe) ? target.timeframe : '1d'
  const limit = VALID_RANGES.has(target?.range) ? target.range : '90'
  const focusTimeUtc = target?.focusTimeUtc || null
  const researchId = target?.researchId || null
  const hiddenList = Array.isArray(target?.hidden) ? target.hidden : EMPTY_ARRAY
  const hiddenSet = useMemo(() => new Set(hiddenList), [hiddenList])
  const [crosshairIdx, setCrosshairIdx] = useState(null)
  const [selectedMarkerKey, setSelectedMarkerKey] = useState(null)

  const viewKey = `${symbol}|${timeframe}|${limit}|${focusTimeUtc || ''}|${researchId || ''}`
  const [prevViewKey, setPrevViewKey] = useState(viewKey)
  const [appliedFocusSpec, setAppliedFocusSpec] = useState(null)

  const chartPollMs = timeframe === '1m' || timeframe === '5m' ? 10000 : timeframe === '1h' ? 20000 : 60000
  const chartUrl = symbolValid
    ? `/api/desk/chart?${new URLSearchParams({ symbol, timeframe, limit }).toString()}`
    : null
  const chart = useFetch(
    chartUrl,
    { pollMs: chartPollMs, enabled: autoRefresh },
  )
  const d = chart.data
  const barsMissing = Boolean(d?.available && !Array.isArray(d.bars))
  const chartRes = barsMissing
    ? { ...chart, data: null, loading: false, error: '資料缺少此欄位' }
    : chart
  const bars = Array.isArray(d?.bars) ? d.bars : EMPTY_ARRAY
  const allMarkers = Array.isArray(d?.markers) ? d.markers : EMPTY_ARRAY
  const zone = d?.timezone

  const visibleMarkers = useMemo(
    () => allMarkers.filter((m) => !hiddenSet.has(m.kind)),
    [allMarkers, hiddenSet],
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
    for (const { marker, index } of placed) indexByMarker.set(marker, index)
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
    if (selectedMarkerKey != null) return new Set([selectedMarkerKey])
    if (focusedBarIdx >= 0) {
      if (researchId) {
        const onBar = markerItems.filter((it) => it.barIndex === focusedBarIdx && it.marker.research_id === researchId)
        if (onBar.length > 0) return new Set(onBar.map((it) => it.key))
        const byId = markerItems.filter((it) => it.marker.research_id === researchId)
        if (byId.length > 0) return new Set(byId.map((it) => it.key))
      }
      const onBar = markerItems.filter((it) => it.barIndex === focusedBarIdx)
      return onBar.length > 0 ? new Set(onBar.map((it) => it.key)) : new Set()
    }
    if (!focusTimeUtc && researchId) {
      return new Set(markerItems.filter((it) => it.marker.research_id === researchId).map((it) => it.key))
    }
    return new Set()
  }, [selectedMarkerKey, focusedBarIdx, focusTimeUtc, researchId, markerItems])

  const focusSpec = d?.available && bars.length > 0 && focusTimeUtc ? viewKey : null
  if (viewKey !== prevViewKey) {
    setPrevViewKey(viewKey)
    setSelectedMarkerKey(null)
    setAppliedFocusSpec(focusSpec)
    setCrosshairIdx(focusSpec && focusedBarIdx >= 0 ? focusedBarIdx : null)
  } else if (focusSpec !== appliedFocusSpec) {
    setAppliedFocusSpec(focusSpec)
    if (focusSpec) setCrosshairIdx(focusedBarIdx >= 0 ? focusedBarIdx : null)
  }

  const allKindsHidden = MARKER_KINDS.every((k) => hiddenSet.has(k))
  const toggleKind = (kind) => {
    const next = new Set(hiddenSet)
    if (next.has(kind)) next.delete(kind)
    else next.add(kind)
    const ordered = MARKER_KINDS.filter((k) => next.has(k))
    for (const k of next) {
      if (!MARKER_KINDS.includes(k)) ordered.push(k)
    }
    onChangeHidden?.(ordered)
  }
  const setTimeframe = (tf) => onChangeTimeframe?.(tf)
  const setLimit = (r) => onChangeRange?.(r)
  const showFocusOutside = Boolean(d?.available && focusTimeUtc && focusedBarIdx < 0)
  const handleSelectRow = (key, barIndex) => {
    setSelectedMarkerKey(key)
    if (barIndex >= 0) setCrosshairIdx(barIndex)
  }

  return (
    <section className="card">
      <div className="card-head">
        <h2>K 線圖與事件時間軸：{symbolValid ? symbol : '—'}</h2>
        <div className="controls">
          <label>
            ETF{' '}
            <select
              value={symbolValid ? symbol : ''}
              disabled={!etfs.length && !symbolValid}
              onChange={(e) => onChangeSymbol(e.target.value)}
            >
              {!symbolValid && <option value="" disabled>選擇 ETF</option>}
              {symbolValid && !etfs.includes(symbol) && <option value={symbol}>{symbol}</option>}
              {etfs.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          {TIMEFRAME_BUTTONS.map(([tf, label]) => (
            <button
              key={tf}
              type="button"
              className={timeframe === tf ? 'active-btn' : ''}
              aria-pressed={timeframe === tf}
              onClick={() => setTimeframe(tf)}
            >
              {label}
            </button>
          ))}
          <label>
            區間{' '}
            <select value={limit} onChange={(e) => setLimit(e.target.value)}>
              {!RANGE_OPTIONS.includes(limit) && <option value={limit}>{limit} 根</option>}
              <option value="30">30 根</option>
              <option value="90">90 根</option>
              <option value="180">180 根</option>
              <option value="500">全部</option>
            </select>
          </label>
          <SyncStatus res={chart} />
          <button type="button" onClick={() => chart.reload()} disabled={!symbolValid || chart.loading || chart.manual}>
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
      ) : !symbolValid ? (
        <StateBlock
          res={{ data: null, loading: false, error: '無效的標的代號' }}
          errorText=""
        />
      ) : (
        <StateBlock res={chartRes} errorText={barsMissing ? '' : `無法載入 ${symbol} K 線`}>
          {d && (
            <>
              <p className="muted">
                {show(d.theme)} · {show(d.leverage)}x {show(d.side)} · 時區：{show(d.timezone)} ·
                來源：{show(d.source)} · {d.delayed ? '延遲行情' : '即時/收盤口徑'} ·
                更新時間：{formatTaipei(d.updated_utc)}
              </p>

              <MtfPanel mtf={d.mtf} timeframe={timeframe} onSelectTimeframe={setTimeframe} />

              {Array.isArray(d.watches) && d.watches.length > 0 && (
                <div className="desk-status-row compact">
                  <span className="muted">AI K線追蹤：</span>
                  {d.watches.map((w) => (
                    <span key={w.watch_id} className="inline-tip-wrap">
                      <Chip tone="waiting">
                        {watchTargetText({ timeframe: w.timeframe, condition: w.condition, target_price: w.target_price, target_pct: w.target_pct })}
                        {w.note ? ` · ${w.note}` : ''}
                      </Chip>
                      {w.note && <InfoTip text={w.note} label="AI 追蹤備註" />}
                    </span>
                  ))}
                </div>
              )}

              {d.position && (
                <div className="desk-status-row compact">
                  <span className="muted">持倉：</span>
                  <Chip tone="ok">
                    {num(d.position.quantity)} 股 · 成本 {num(d.position.avg_cost)}
                    {d.position.entry_playbook ? ` · ${d.position.entry_playbook}` : ''}
                  </Chip>
                  {positionLines(d.position)
                    .filter((ln) => ln.key !== 'cost')
                    .map((ln) => (
                      <Chip key={ln.key} className={ln.chipClass}>
                        {ln.label} {num(ln.price)}
                      </Chip>
                    ))}
                  {d.position.holding_days != null && (
                    <Chip tone={d.position.time_stop_due ? 'waiting' : 'neutral'}>
                      持有第 {num(d.position.trading_days_held)} / {num(d.position.holding_days)} 個交易日
                      {d.position.time_stop_due ? ' · 時間停損已到' : ''}
                    </Chip>
                  )}
                  {d.position.exit_by_utc && (
                    <span className="inline-tip-wrap">
                      <Chip tone="waiting">
                        收盤前出場 {formatTaipei(d.position.exit_by_utc)} 起
                      </Chip>
                      <InfoTip
                        text="計畫持有的最後一個交易日，收盤前由程式提醒 AI 出場；若仍持有，下一個交易日開盤再觸發時間停損"
                        label="收盤前出場說明"
                      />
                    </span>
                  )}
                  <span className="muted inline-tip-wrap">
                    (程式每 20 秒檢查)
                    <InfoTip
                      text="出場由程式每 20 秒檢查；觸發後由 AI 決定是否賣出。圖上只畫落在目前價格範圍內的線。"
                      label="出場檢查與價格線說明"
                    />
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
                        <input type="checkbox" checked={!hiddenSet.has(k)} onChange={() => toggleKind(k)} />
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
                    <KlineChart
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

              <MarkerTable
                allKindsHidden={allKindsHidden}
                allMarkersCount={allMarkers.length}
                markerItems={markerItems}
                highlightedKeys={highlightedKeys}
                onSelectRow={handleSelectRow}
                onOpenDecision={onOpenDecision}
              />
            </>
          )}
        </StateBlock>
      )}
    </section>
  )
}
