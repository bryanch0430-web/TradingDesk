import { num, signed, pct, tone, show, formatTaipei, formatDuration, formatMonthDay } from '../../format.js'
import { reasonText, tradeStatusView } from '../../labels.js'
import { simulatedRowLabel } from './ledgerView.js'
import Chip from '../../components/Chip.jsx'
import TableScroll from '../../components/TableScroll.jsx'

function formatQty(t) {
  if (t.status === 'OPEN') {
    if (t.open_qty > 0 && t.sold_qty > 0 && t.bought_qty > 0) {
      return `${num(t.open_qty)} / ${num(t.bought_qty)}`
    }
    return num(t.open_qty)
  }
  if (t.status === 'INCOMPLETE') {
    if (t.bought_qty > 0) return num(t.bought_qty)
    if (t.sold_qty > 0) return num(t.sold_qty)
    return '—'
  }
  return num(t.bought_qty)
}

export default function TradesTable({ items, onOpenTrade, onLocateChart }) {
  if (!Array.isArray(items) || items.length === 0) return null

  return (
    <TableScroll>
      <table className="wl">
        <thead>
          <tr>
            <th>ETF</th>
            <th>開倉 (台北)</th>
            <th>狀態</th>
            <th className="num">股數</th>
            <th className="num">進場均價</th>
            <th>平倉 (台北)</th>
            <th className="num">出場均價</th>
            <th>持有</th>
            <th className="num">損益 (USD)</th>
            <th className="num">損益 %</th>
          </tr>
        </thead>
        <tbody>
          {items.map((t, idx) => {
            const reasons = Array.isArray(t.reasons) ? t.reasons.filter(Boolean) : []
            const reasonSummary = reasons.map((code) => reasonText(code)).join('；')
            const showOpenSplit = t.status === 'OPEN'
              && t.sold_qty > 0
              && (t.realized_pnl_usd != null || t.unrealized_pnl_usd != null)
            const markMmDd = t.status === 'OPEN' && t.mark_source === 'daily_close'
              ? formatMonthDay(t.mark_date)
              : null
            return (
              <tr
                key={t.trade_id || `${t.symbol || 'trade'}-${t.opened_utc || idx}`}
                className={t.trade_id ? 'row-clickable' : undefined}
                tabIndex={t.trade_id ? 0 : undefined}
                title={t.trade_id ? '開啟交易詳情' : undefined}
                onClick={() => t.trade_id && onOpenTrade?.(t.trade_id)}
                onKeyDown={(e) => {
                  if (e.target !== e.currentTarget || !t.trade_id) return
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    onOpenTrade?.(t.trade_id)
                  }
                }}
              >
                <td>
                  {onLocateChart && t.symbol ? (
                    <button
                      type="button"
                      className="link-btn"
                      title="在 K 線圖查看"
                      onClick={(e) => {
                        e.stopPropagation()
                        onLocateChart({ symbol: t.symbol })
                      }}
                    >
                      <b>{t.symbol}</b>
                    </button>
                  ) : (
                    <b>{show(t.symbol)}</b>
                  )}
                </td>
                <td className="nowrap">{formatTaipei(t.opened_utc)}</td>
                <td>
                  <Chip tone={tradeStatusView(t).tone} role={tradeStatusView(t).running ? 'status' : undefined}>
                    {tradeStatusView(t).label}
                  </Chip>
                  {simulatedRowLabel(t) && <Chip tone="caution">{simulatedRowLabel(t)}</Chip>}
                  {reasonSummary && <div className="muted">{reasonSummary}</div>}
                </td>
                <td className="num">{formatQty(t)}</td>
                <td className="num">{num(t.avg_entry)}</td>
                <td className="nowrap">{t.closed_utc ? formatTaipei(t.closed_utc) : '—'}</td>
                <td className="num">{num(t.avg_exit)}</td>
                <td className="nowrap">{formatDuration(t.opened_utc, t.closed_utc)}</td>
                <td
                  className={`num ${tone(t.pnl_usd)}`}
                  title={t.pnl_usd == null && reasonSummary ? reasonSummary : undefined}
                >
                  {signed(t.pnl_usd)}
                  {showOpenSplit && (
                    <>
                      <br />
                      <small className="muted">
                        已實現 {signed(t.realized_pnl_usd)} / 未實現 {signed(t.unrealized_pnl_usd)}
                      </small>
                    </>
                  )}
                  {markMmDd && (
                    <>
                      <br />
                      <small className="muted">收盤 {markMmDd}</small>
                    </>
                  )}
                </td>
                <td
                  className={`num ${tone(t.pnl_pct)}`}
                  title={t.pnl_pct == null && reasonSummary ? reasonSummary : undefined}
                >
                  {pct(t.pnl_pct, { sign: true, arrow: true })}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </TableScroll>
  )
}
