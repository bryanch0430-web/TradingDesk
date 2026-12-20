import { num, show, formatTaipei } from '../../format.js'
import { ORDER_STATUS_LABELS } from '../../labels.js'
import StateBlock from '../../components/StateBlock.jsx'
import Chip from '../../components/Chip.jsx'
import TableScroll from '../../components/TableScroll.jsx'

function missingFieldRes(res) {
  return { ...(res || {}), data: null, loading: false, error: '資料缺少此欄位' }
}

export default function OrdersTable({ overview, onOpenDecision, onLocateChart }) {
  const d = overview.data
  if (!d) return null

  const ordersMissing = !Array.isArray(d.recent_orders)
  const ordersList = Array.isArray(d.recent_orders) ? d.recent_orders : []

  return (
    <>
      <h3>待成交與最近訂單 (明確區分「已送出」與「已成交」)</h3>
      <StateBlock
        res={ordersMissing ? missingFieldRes(overview) : overview}
        isEmpty={!ordersMissing && ordersList.length === 0}
        emptyText="目前沒有訂單紀錄"
        errorText={ordersMissing ? '' : '無法載入訂單'}
      >
        <TableScroll>
          <table className="wl">
            <thead>
              <tr>
                <th>代號</th>
                <th>建立時間 (台北)</th>
                <th>方向</th>
                <th>單別</th>
                <th className="num">數量</th>
                <th className="num">已成/剩餘</th>
                <th className="num">參考價 / 限價</th>
                <th className="num">成交均價</th>
                <th>狀態</th>
                <th>追蹤</th>
              </tr>
            </thead>
            <tbody>
              {ordersList.map((o) => {
                const st = ORDER_STATUS_LABELS[o.status] || { label: show(o.status), tone: 'neutral' }
                return (
                  <tr key={o.order_ref}>
                    <td>
                      <button
                        type="button"
                        className="link-btn"
                        onClick={() => onLocateChart({ symbol: o.symbol, focusTimeUtc: o.sent_utc || o.created_utc, researchId: o.research_id })}
                      >
                        <b>{o.symbol}</b>
                      </button>
                    </td>
                    <td className="nowrap">{formatTaipei(o.created_utc)}</td>
                    <td>{o.action}</td>
                    <td>{o.order_type}/{o.tif}</td>
                    <td className="num">{num(o.quantity)}</td>
                    <td className="num">{num(o.filled_qty)} / {num(o.remaining_qty)}</td>
                    <td className="num">
                      {num(o.decision_ref_price)}
                      {o.limit_price ? ` / LMT ${num(o.limit_price)}` : ''}
                    </td>
                    <td className="num">{num(o.avg_fill_price)}</td>
                    <td><Chip tone={st.tone}>{st.label}</Chip></td>
                    <td>
                      <button type="button" className="link-btn" onClick={() => onOpenDecision(o.research_id)}>
                        決策詳情
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </TableScroll>
      </StateBlock>
    </>
  )
}
