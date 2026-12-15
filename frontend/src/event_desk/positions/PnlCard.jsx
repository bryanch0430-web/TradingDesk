import { useRef } from 'react'
import { num, signed, pct, tone, show, formatTaipei } from '../../format.js'
import useElementWidth from '../../useElementWidth.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import KpiTile from '../../components/KpiTile.jsx'
import TableScroll from '../../components/TableScroll.jsx'

function finiteNum(v) {
  const n = Number(v)
  return Number.isFinite(n) ? n : 0
}

function DailyPnlChartInner({ items }) {
  const measureRef = useRef(null)
  const W = useElementWidth(measureRef)
  const ordered = [...items].reverse()
  const maxAbs = Math.max(1, ...ordered.map((r) => Math.abs(finiteNum(r.daily_pnl_usd))))
  const H = 120
  const PAD_X = 8
  const midY = H / 2
  const plotW = Math.max(1, W - PAD_X * 2)
  const step = plotW / ordered.length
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
            aria-label={`每日損益，最近 ${ordered.length} 天`}
          >
            <line x1={PAD_X} x2={W - PAD_X} y1={midY} y2={midY} style={{ stroke: 'var(--grid)' }} strokeDasharray="3,3" />
            {ordered.map((r, i) => {
              const v = finiteNum(r.daily_pnl_usd)
              const barH = Math.max(2, (Math.abs(v) / maxAbs) * (midY - 14))
              const x = PAD_X + i * step + (step - barW) / 2
              const y = v >= 0 ? midY - barH : midY
              const col = v > 0 ? 'var(--up)' : v < 0 ? 'var(--down)' : 'var(--text-faint)'
              return (
                <g key={r.trade_date}>
                  <title>{`${show(r.trade_date)}: USD ${signed(r.daily_pnl_usd)} (${pct(r.daily_pnl_pct, { sign: true })})`}</title>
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

export default function PnlCard({ dailyPnl }) {
  const pnl = dailyPnl.data
  const pnlItems = Array.isArray(pnl?.items) ? pnl.items : []
  const pnlEmpty = pnl != null && !pnl.latest && pnlItems.length === 0

  return (
    <section className="card">
      <div className="card-head">
        <h2>每日損益更新 (Daily P&amp;L)</h2>
        <div className="controls">
          <SyncStatus res={dailyPnl} />
          <button type="button" onClick={() => dailyPnl.reload()} disabled={dailyPnl.manual}>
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
            {pnl.latest && (
              <div className="desk-kpi-grid">
                <KpiTile
                  label={`最新交易日 (${show(pnl.latest.trade_date)} 美東)`}
                  value={`USD ${num(pnl.latest.nlv_usd)}`}
                />
                <KpiTile
                  label="當日損益"
                  value={`USD ${signed(pnl.latest.daily_pnl_usd)} (${pct(pnl.latest.daily_pnl_pct, { sign: true, arrow: true })})`}
                  tone={tone(pnl.latest.daily_pnl_usd)}
                />
                <KpiTile
                  label="累計損益 (相對首日)"
                  value={`USD ${signed(pnl.latest.cum_pnl_usd)} (${pct(pnl.latest.cum_pnl_pct, { sign: true, arrow: true })})`}
                  tone={tone(pnl.latest.cum_pnl_usd)}
                />
                <KpiTile
                  label="已記錄交易日數"
                  value={pnl.count != null ? `${num(pnl.count)} 天` : '—'}
                />
              </div>
            )}
            <DailyPnlChart items={pnlItems} />
            {pnlItems.length > 0 && (
              <TableScroll>
                <table className="wl">
                  <thead>
                    <tr>
                      <th>日期 (美東)</th>
                      <th className="num">淨清算價值 (USD)</th>
                      <th className="num">當日損益 (USD)</th>
                      <th className="num">當日 %</th>
                      <th className="num">累計損益 (USD)</th>
                      <th className="num">累計 %</th>
                      <th className="num">成交筆數</th>
                      <th className="num">原幣淨值</th>
                      <th>更新時間 (台北)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pnlItems.map((r) => {
                      const dNum = finiteNum(r.daily_pnl_usd)
                      const cNum = finiteNum(r.cum_pnl_usd)
                      return (
                        <tr key={r.trade_date}>
                          <td className="nowrap"><b>{show(r.trade_date)}</b></td>
                          <td className="num">{num(r.nlv_usd)}</td>
                          <td className={`num ${tone(dNum)}`}>{signed(r.daily_pnl_usd)}</td>
                          <td className={`num ${tone(dNum)}`}>
                            {pct(r.daily_pnl_pct, { sign: true, arrow: true })}
                          </td>
                          <td className={`num ${tone(cNum)}`}>{signed(r.cum_pnl_usd)}</td>
                          <td className={`num ${tone(cNum)}`}>
                            {pct(r.cum_pnl_pct, { sign: true, arrow: true })}
                          </td>
                          <td className="num">{num(r.fills_count)}</td>
                          <td className="num">
                            {r.native_nlv ? `${show(r.base_currency)} ${num(r.native_nlv)}` : '—'}
                          </td>
                          <td className="nowrap">{formatTaipei(r.updated_utc)}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </TableScroll>
            )}
          </>
        )}
      </StateBlock>
    </section>
  )
}
