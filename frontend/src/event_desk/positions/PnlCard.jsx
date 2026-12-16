import { useRef } from 'react'
import { num, signed, pct, tone, show, formatTaipei, formatTaipeiTime, formatMonthDay } from '../../format.js'
import { BACKFILL_NOTE, reasonText } from '../../labels.js'
import useElementWidth from '../../useElementWidth.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import KpiTile from '../../components/KpiTile.jsx'
import TableScroll from '../../components/TableScroll.jsx'
import { mergeDailyRows, buildDailyChartBars } from './dailyRows.js'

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

function chartBarTitle(r) {
  const dateText = show(r.date)
  const usdText = signed(r.tradePnlUsd)
  if (usdText === '—') {
    const reason = formatReasons(r.reasons)
    return reason ? `${dateText}: — (${reason})` : `${dateText}: —`
  }
  const pctText = pct(r.tradePnlPct, { sign: true })
  return pctText === '—' ? `${dateText}: USD ${usdText}` : `${dateText}: USD ${usdText} (${pctText})`
}

function DailyPnlChartInner({ items }) {
  const measureRef = useRef(null)
  const W = useElementWidth(measureRef)
  const { count, maxAbs, bars } = buildDailyChartBars(items)
  const H = 120
  const PAD_X = 8
  const midY = H / 2
  const plotW = Math.max(1, W - PAD_X * 2)
  const step = plotW / count
  const barW = Math.max(1, step * 0.7)

  return (
    <div className="pnl-chart-wrap">
      <div ref={measureRef} className="chart-measure pnl-measure">
        {W > 0 && (
          <svg
            width={W}
            height={H}
            viewBox={`0 0 ${W} ${H}`}
            className="pnl-svg"
            role="img"
            aria-label={`每日交易損益，最近 ${count} 天`}
          >
            <line x1={PAD_X} x2={W - PAD_X} y1={midY} y2={midY} style={{ stroke: 'var(--grid)' }} strokeDasharray="3,3" />
            {bars.map(({ index, value, row }) => {
              const barH = Math.max(2, (Math.abs(value) / maxAbs) * (midY - 14))
              const x = PAD_X + index * step + (step - barW) / 2
              const y = value >= 0 ? midY - barH : midY
              const col = value > 0 ? 'var(--up)' : value < 0 ? 'var(--down)' : 'var(--text-faint)'
              return (
                <g key={row.date}>
                  <title>{chartBarTitle(row)}</title>
                  <rect x={x} y={y} width={barW} height={barH} rx="1" style={{ fill: col }} />
                </g>
              )
            })}
          </svg>
        )}
      </div>
    </div>
  )
}

function DailyPnlChart({ items }) {
  if (!Array.isArray(items) || items.length === 0) return null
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
