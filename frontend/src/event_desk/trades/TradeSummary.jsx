import { num, signed, pct, tone, formatMonthDay } from '../../format.js'
import { BACKFILL_NOTE, reasonText } from '../../labels.js'
import KpiTile from '../../components/KpiTile.jsx'

function formatMoney(usd) {
  const s = signed(usd)
  return s === '—' ? '—' : `USD ${s}`
}

function formatMoneyWithPct(usd, pctVal) {
  const s = signed(usd)
  if (s === '—') return '—'
  const p = pct(pctVal, { sign: true, arrow: true })
  return p === '—' ? `USD ${s}` : `USD ${s} (${p})`
}

export default function TradeSummary({ summary, counterfactual = false, excludedLine = null }) {
  if (!summary || typeof summary !== 'object') return null

  const reasons = Array.isArray(summary.reasons) ? summary.reasons.filter(Boolean) : []
  const avgPct = pct(summary.avg_pnl_pct, { sign: true })
  const avgText = avgPct === '—' ? '' : `・平均每筆 ${avgPct}`
  const closedSub = summary.closed_count != null
    ? summary.win_count != null && summary.loss_count != null
      ? `已平倉 ${num(summary.closed_count)} 筆（勝 ${num(summary.win_count)} / 負 ${num(summary.loss_count)}）${avgText}`
      : `已平倉 ${num(summary.closed_count)} 筆${avgText}`
    : undefined
  const openSub = summary.open_count != null ? `持倉中 ${num(summary.open_count)} 筆` : undefined
  const todayMmDd = formatMonthDay(summary.today_date)
  const todayLabel = todayMmDd ? `當日交易損益 (${todayMmDd} 美東)` : '當日交易損益'

  return (
    <>
      <div className="desk-kpi-grid">
        <KpiTile
          label="已實現損益"
          value={formatMoney(summary.realized_usd)}
          sub={closedSub}
          tone={tone(summary.realized_usd)}
        />
        <KpiTile
          label="未實現損益"
          value={formatMoney(summary.unrealized_usd)}
          sub={openSub}
          tone={tone(summary.unrealized_usd)}
        />
        <KpiTile
          label="交易損益合計"
          value={formatMoneyWithPct(summary.cumulative_usd, summary.cumulative_pct)}
          tone={tone(summary.cumulative_usd)}
        />
        <KpiTile
          label={todayLabel}
          value={formatMoneyWithPct(summary.today_usd, summary.today_pct)}
          tone={tone(summary.today_usd)}
        />
      </div>
      <p className="muted">不含利息、股息・未扣佣金</p>
      {(counterfactual || summary.includes_backfill === true) && <p className="muted">{BACKFILL_NOTE}</p>}
      {excludedLine && <p className="muted">{excludedLine}</p>}
      {reasons.length > 0 && (
        <p className="muted">
          備註：{reasons.map((code) => reasonText(code)).join('；')}
        </p>
      )}
    </>
  )
}
