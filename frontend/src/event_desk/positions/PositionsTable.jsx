import { num, signed, pct, tone, show, formatTaipeiTime } from '../../format.js'
import StateBlock from '../../components/StateBlock.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import TableScroll from '../../components/TableScroll.jsx'

function missingFieldRes(res) {
  return { ...(res || {}), data: null, loading: false, error: '資料缺少此欄位' }
}

export default function PositionsTable({ overview, onLocateChart }) {
  const d = overview.data
  if (!d) return null

  const positionsMissing = !Array.isArray(d.positions)
  const positionsList = Array.isArray(d.positions) ? d.positions : []

  return (
    <>
      <h3>持倉明細 (點擊代號查看 K 線圖)</h3>
      <StateBlock
        res={positionsMissing ? missingFieldRes(overview) : overview}
        isEmpty={!positionsMissing && positionsList.length === 0}
        emptyText="目前沒有持倉"
        errorText={positionsMissing ? '' : '無法載入持倉'}
      >
        <TableScroll>
          <table className="wl">
            <thead>
              <tr>
                <th>ETF</th>
                <th className="num">報酬率 %</th>
                <th className="num">未實現損益</th>
                <th className="num">
                  現價{' '}
                  <InfoTip
                    text="開盤時間為出場監控每 20 秒取得的即時買價；其他時間為最新日線收盤"
                    label="現價資料來源說明"
                  />
                </th>
                <th className="num">數量</th>
                <th className="num">平均成本</th>
                <th className="num">市值 (USD)</th>
                <th className="num">權重 %</th>
                <th>主題</th>
              </tr>
            </thead>
            <tbody>
              {positionsList.map((p) => {
                const pnlNum = Number(p.unrealized_pnl || 0)
                return (
                  <tr key={p.symbol}>
                    <td>
                      <button type="button" className="link-btn" onClick={() => onLocateChart({ symbol: p.symbol })}>
                        <b>{p.symbol}</b>
                      </button>
                      <small className="muted"> {p.leverage}x {p.side}</small>
                    </td>
                    <td className={`num ${tone(pnlNum)}`}>
                      {pct(p.unrealized_pnl_pct, { sign: true, arrow: true })}
                    </td>
                    <td className={`num ${tone(pnlNum)}`}>
                      {signed(p.unrealized_pnl)}
                    </td>
                    <td className="num">
                      {num(p.market_price)}
                      <br />
                      <small className="muted">
                        {p.price_source === 'live_bid'
                          ? `即時 ${formatTaipeiTime(p.price_utc)}`
                          : p.price_date
                            ? `收盤 ${p.price_date}`
                            : ''}
                      </small>
                    </td>
                    <td className="num">{num(p.quantity)}</td>
                    <td className="num">{num(p.avg_cost)}</td>
                    <td className="num">{num(p.market_value)}</td>
                    <td className="num">{pct(p.weight_pct)}</td>
                    <td>{show(p.theme)}</td>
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
