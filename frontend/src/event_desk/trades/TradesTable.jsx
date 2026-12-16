import { num, signed, pct, tone, show, formatTaipei, formatDuration, formatMonthDay } from '../../format.js'
import { TRADE_STATUS, BACKFILL_LABEL, reasonText } from '../../labels.js'
import Chip from '../../components/Chip.jsx'
import TableScroll from '../../components/TableScroll.jsx'

const STATUS_TONE = {
  OPEN: 'waiting',
  CLOSED: 'neutral',
  INCOMPLETE: 'caution',
}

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

export default function TradesTable({ items, onOpenTrade }) {
  if (!Array.isArray(items) || items.length === 0) return null

  return (
    <TableScroll>
      <table className="wl">
        <thead>
          <tr>
            <th>開倉 (台北)</th>
            <th>標的</th>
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
              <tr key={t.trade_id || `${t.symbol || 'trade'}-${t.opened_utc || idx}`}>
                <td className="nowrap">
                  <button
                    type="button"
                    className="link-btn"
                    onClick={() => t.trade_id && onOpenTrade?.(t.trade_id)}
                  >
                    {formatTaipei(t.opened_utc)}
                  </button>
                </td>
                <td><b>{show(t.symbol)}</b></td>
                <td>
                  <Chip tone={STATUS_TONE[t.status] || 'neutral'}>
                    {TRADE_STATUS[t.status] || show(t.status)}
                  </Chip>
                  {t.backfill && <Chip tone="caution">{BACKFILL_LABEL}</Chip>}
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
