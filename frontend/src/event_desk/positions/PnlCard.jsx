import { useRef, useState } from 'react'
import { num, signed, pct, tone, show, formatTaipei, formatTaipeiTime, formatMonthDay } from '../../format.js'
import { BACKFILL_NOTE, reasonText } from '../../labels.js'
import useElementWidth from '../../useElementWidth.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import KpiTile from '../../components/KpiTile.jsx'
import TableScroll from '../../components/TableScroll.jsx'
import {
  mergeDailyRows,
  buildDailyChartBars,
  chartExtremes,
  chartSlots,
  hasAnyTradePnl,
  stepSlot,
  xTickIndices,
} from './dailyRows.js'

const TRADE_SUBTITLE = '僅計交易・不含利息・未扣佣金'

function formatTaipeiHHMM(iso) {
  const t = formatTaipeiTime(iso)
  return /^\d{2}:\d{2}:\d{2}$/.test(t) ? t.slice(0, 5) : null
}

function formatNlv(usd) {
  const n = num(usd)
  return n === '—' ? '—' : `USD ${n}`
}

function formatMoneyWithPct(usd, pctVal) {
  const s = signed(usd)
  if (s === '—') return '—'
  const p = pct(pctVal, { sign: true, arrow: true })
  return p === '—' ? `USD ${s}` : `USD ${s} (${p})`
}

function formatReasons(reasons) {
  if (!Array.isArray(reasons) || reasons.length === 0) return ''
  return reasons.filter(Boolean).map((code) => reasonText(code)).join('；')
}

function numToneClass(v) {
  const t = tone(v)
  return t ? `num ${t}` : 'num'
}

function readoutParts(r) {
  if (!r) return null
  const usdText = signed(r.tradePnlUsd)
  if (usdText === '—') return { date: show(r.date), value: '—', tone: '', note: formatReasons(r.reasons) }
  const pctText = pct(r.tradePnlPct, { sign: true })
  return {
    date: show(r.date),
    value: pctText === '—' ? `USD ${usdText}` : `USD ${usdText} (${pctText})`,
    tone: tone(r.tradePnlUsd),
    note: '',
  }
}

const CHART_H = 150
const PAD_L = 84
const PAD_R = 8
const PAD_T = 10
const PAD_B = 22
const LABEL_GAP = 13

function DailyPnlChartInner({ items }) {
  const measureRef = useRef(null)
  const W = useElementWidth(measureRef)
  const [selected, setSelected] = useState(null)
  const [hovered, setHovered] = useState(null)
  const { count, maxAbs, bars } = buildDailyChartBars(items)
  const slots = chartSlots(items)
  const { maxBar, minBar } = chartExtremes(bars)
  const H = CHART_H
  const plotBottom = H - PAD_B
  const midY = (PAD_T + plotBottom) / 2
  const half = midY - PAD_T
  const plotW = Math.max(1, W - PAD_L - PAD_R)
  const step = plotW / count
  const barW = Math.max(1, step * 0.7)
  // pixel scaling only: a bar's height is its share of the largest absolute value
  const barGeom = (value) => {
    const barH = Math.max(2, (Math.abs(value) / maxAbs) * half)
    return { barH, y: value >= 0 ? midY - barH : midY }
  }
  const slotX = (i) => PAD_L + i * step
  const sel = selected != null && selected < count ? selected : null
  const shownIdx = hovered != null && hovered < count ? hovered : sel != null ? sel : count - 1
  const readout = readoutParts(slots[shownIdx])

  const yTicks = [{ key: 'zero', y: midY, text: '0' }]
  if (maxBar) {
    const top = barGeom(maxBar.value).y
    yTicks.push({ key: 'max', y: Math.min(top, midY - LABEL_GAP), lineY: top, text: signed(maxBar.row.tradePnlUsd) })
  }
  if (minBar) {
    const g = barGeom(minBar.value)
    const bottom = g.y + g.barH
    yTicks.push({ key: 'min', y: Math.max(bottom, midY + LABEL_GAP), lineY: bottom, text: signed(minBar.row.tradePnlUsd) })
  }

  const onKeyDown = (e) => {
    const next = stepSlot(sel, e.key, count)
    if (next === null) return
    e.preventDefault()
    setHovered(null)
    setSelected(next)
  }

  return (
    <div className="pnl-chart-wrap">
      <div ref={measureRef} className="chart-measure pnl-measure">
        {W > 0 && (
          <svg
            width={W}
            height={H}
            viewBox={`0 0 ${W} ${H}`}
            className="pnl-svg pnl-chart-interactive"
            tabIndex={0}
            aria-label={`每日交易損益，最近 ${count} 天；以左右鍵選擇日期`}
            onKeyDown={onKeyDown}
            onFocus={() => { if (sel === null) setSelected(count - 1) }}
            onMouseLeave={() => setHovered(null)}
          >
            <line x1={PAD_L} x2={W - PAD_R} y1={midY} y2={midY} style={{ stroke: 'var(--grid)' }} strokeDasharray="3,3" />
            {yTicks.map((t) => (
              <g key={t.key}>
                {t.lineY != null && (
                  <line x1={PAD_L - 4} x2={W - PAD_R} y1={t.lineY} y2={t.lineY} style={{ stroke: 'var(--grid)' }} strokeDasharray="1,4" />
                )}
                <text x={PAD_L - 6} y={t.y} dy="0.35em" textAnchor="end" className="pnl-axis-label">{t.text}</text>
              </g>
            ))}
            {xTickIndices(count).map((i, k, arr) => {
              const anchor = arr.length > 1 && k === 0 ? 'start' : k === arr.length - 1 && arr.length > 1 ? 'end' : 'middle'
              const x = anchor === 'start' ? slotX(i) : anchor === 'end' ? slotX(i) + step : slotX(i) + step / 2
              return (
                <text key={`x-${i}`} x={x} y={H - 6} textAnchor={anchor} className="pnl-axis-label">
                  {show(slots[i]?.date)}
                </text>
              )
            })}
            {sel != null && (
              <rect
                x={slotX(sel)}
                y={PAD_T}
                width={step}
                height={plotBottom - PAD_T}
                className="pnl-slot-selected"
              />
            )}
            {bars.map(({ index, value, row }) => {
              const { barH, y } = barGeom(value)
              const x = slotX(index) + (step - barW) / 2
              const col = value > 0 ? 'var(--up)' : value < 0 ? 'var(--down)' : 'var(--text-faint)'
              return <rect key={row.date} x={x} y={y} width={barW} height={barH} rx="1" style={{ fill: col }} />
            })}
            {slots.map((r, i) => (
              <rect
                key={`hit-${r?.date ?? i}`}
                x={slotX(i)}
                y={PAD_T}
                width={step}
                height={plotBottom - PAD_T}
                fill="transparent"
                onMouseEnter={() => setHovered(i)}
                onClick={() => setSelected(i)}
              />
            ))}
          </svg>
        )}
      </div>
      {readout && (
        <div className="kline-tooltip pnl-readout" aria-live="polite">
          <span>{readout.date}</span>
          <span className={readout.tone || undefined}>交易損益 {readout.value}</span>
          {readout.note && <span className="muted">{readout.note}</span>}
        </div>
      )}
    </div>
  )
}

function DailyPnlChart({ items }) {
  if (!Array.isArray(items) || items.length === 0) return null
  if (!hasAnyTradePnl(items)) return <p className="muted">無每日盈虧資料</p>
  return <DailyPnlChartInner items={items} />
}

export default function PnlCard({ dailyPnl, trades }) {
  const pnl = dailyPnl?.data
  const pnlItems = Array.isArray(pnl?.items) ? pnl.items : []
  const tradesData = trades?.data
  const summary = tradesData?.summary
    && typeof tradesData.summary === 'object'
    && !Array.isArray(tradesData.summary)
    ? tradesData.summary
    : null
  const tradeDays = Array.isArray(tradesData?.days) ? tradesData.days : []
  const rows = mergeDailyRows(tradeDays, pnlItems)
  const pnlEmpty = pnl != null && !pnl.latest && !summary && rows.length === 0

  const tradesLoading = !tradesData && Boolean(trades?.loading)
  const tradesError = !tradesData && Boolean(trades?.error)
  const tradesStale = Boolean(tradesData && (trades?.stale || trades?.error))
  const staleHhMm = tradesStale ? formatTaipeiHHMM(trades?.lastUpdated) : null
  const tradesStaleText = staleHhMm ? `⚠ 交易資料 ${staleHhMm} 之後未更新` : '⚠ 交易資料更新失敗'
  const todayMmDd = formatMonthDay(summary?.today_date)
  const todayLabel = todayMmDd ? `當日損益 (${todayMmDd} 美東)` : '當日損益'
  const tradeSub = tradesLoading
    ? `${TRADE_SUBTITLE}（載入中…）`
    : tradesError
      ? `${TRADE_SUBTITLE}（載入失敗）`
      : TRADE_SUBTITLE
  const summaryReasons = formatReasons(summary?.reasons)

  const handleReload = () => {
    dailyPnl?.reload?.()
    trades?.reload?.()
  }

  return (
    <section className="card">
      <div className="card-head">
        <h2>每日損益更新 (Daily P&amp;L)</h2>
        <div className="controls">
          <SyncStatus res={dailyPnl} />
          <button
            type="button"
            onClick={handleReload}
            disabled={Boolean(dailyPnl?.manual) || Boolean(trades?.manual)}
          >
            更新每日損益
          </button>
        </div>
      </div>
      <StateBlock
        res={dailyPnl}
        isEmpty={pnlEmpty}
        emptyText="目前沒有每日損益紀錄"
        errorText="無法載入每日損益"
      >
        {pnl && (
          <>
            {(pnl.latest || summary) && (
              <div className="desk-kpi-grid">
                <KpiTile
                  label={pnl.latest ? `最新交易日 (${show(pnl.latest.trade_date)} 美東)` : '最新交易日 NLV'}
                  value={pnl.latest ? formatNlv(pnl.latest.nlv_usd) : '—'}
                />
                <KpiTile
                  label={todayLabel}
                  value={summary ? formatMoneyWithPct(summary.today_usd, summary.today_pct) : '—'}
                  sub={tradeSub}
                  tone={summary ? tone(summary.today_usd) : ''}
                  className={tradesStale ? 'is-stale' : ''}
                />
                <KpiTile
                  label="累計損益"
                  value={summary ? formatMoneyWithPct(summary.cumulative_usd, summary.cumulative_pct) : '—'}
                  sub={tradeSub}
                  tone={summary ? tone(summary.cumulative_usd) : ''}
                  className={tradesStale ? 'is-stale' : ''}
                />
                <KpiTile
                  label="已記錄交易日數"
                  value={pnl.count != null ? `${num(pnl.count)} 天` : '—'}
                />
              </div>
            )}
            {tradesStale && (
              <p
                className="pnl-stale-note"
                aria-live="polite"
                title={trades?.error || undefined}
              >
                {tradesStaleText}
              </p>
            )}
            {tradesError && (
              <div className="error state-error" style={{ marginBottom: 12 }} aria-live="polite">
                <span>無法載入交易損益：{trades.error}</span>
                {typeof trades?.reload === 'function' && (
                  <button type="button" onClick={() => trades.reload()}>重試</button>
                )}
              </div>
            )}
            {summary?.includes_backfill === true && (
              <p className="muted">{BACKFILL_NOTE}</p>
            )}
            {summaryReasons && (
              <p className="muted">備註：{summaryReasons}</p>
            )}
            {tradeDays.length > 0 && <DailyPnlChart items={rows} />}
            {rows.length > 0 && (
              <>
                <TableScroll>
                  <table className="wl">
                    <thead>
                      <tr>
                        <th>日期 (美東)</th>
                        <th className="num">淨清算價值</th>
                        <th className="num">交易損益</th>
                        <th className="num">交易 %</th>
                        <th className="num">累計交易損益</th>
                        <th className="num">累計 %</th>
                        <th className="num">淨值變化（含利息、佣金）</th>
                        <th className="num">成交筆數</th>
                        <th>更新時間 (台北)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((r) => {
                        const reasonTip = formatReasons(r.reasons)
                        return (
                          <tr key={r.date}>
                            <td className="nowrap"><b>{show(r.date)}</b></td>
                            <td className="num">{num(r.nlvUsd)}</td>
                            <td
                              className={numToneClass(r.tradePnlUsd)}
                              title={r.tradePnlUsd == null && reasonTip ? reasonTip : undefined}
                            >
                              {signed(r.tradePnlUsd)}
                            </td>
                            <td
                              className={numToneClass(r.tradePnlPct)}
                              title={r.tradePnlPct == null && reasonTip ? reasonTip : undefined}
                            >
                              {pct(r.tradePnlPct, { sign: true, arrow: true })}
                            </td>
                            <td
                              className={numToneClass(r.tradeCumUsd)}
                              title={r.tradeCumUsd == null && reasonTip ? reasonTip : undefined}
                            >
                              {signed(r.tradeCumUsd)}
                            </td>
                            <td
                              className={numToneClass(r.tradeCumPct)}
                              title={r.tradeCumPct == null && reasonTip ? reasonTip : undefined}
                            >
                              {pct(r.tradeCumPct, { sign: true, arrow: true })}
                            </td>
                            <td className={numToneClass(r.nlvChangeUsd)}>
                              {signed(r.nlvChangeUsd)}
                            </td>
                            <td className="num">{num(r.fillsCount)}</td>
                            <td className="nowrap">{formatTaipei(r.updatedUtc)}</td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </TableScroll>
                <p className="muted">每日損益以還原權息後收盤價估算，可能與淨值變化略有差異</p>
              </>
            )}
          </>
        )}
      </StateBlock>
    </section>
  )
}
