import { num, pct, tone, show } from '../../format.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import Chip from '../../components/Chip.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import TableScroll from '../../components/TableScroll.jsx'

function missingFieldRes(res) {
  return { ...(res || {}), data: null, loading: false, error: '資料缺少此欄位' }
}

export default function UniverseCard({ universe, onLocateChart }) {
  const u = universe?.data
  const etfsMissing = u != null && !Array.isArray(u.etfs)
  const etfsList = Array.isArray(u?.etfs) ? u.etfs : []

  return (
    <section className="card">
      <div className="card-head">
        <h2>{Array.isArray(u?.etfs) ? `${u.etfs.length} 檔 ETF 觀察池` : 'ETF 觀察池'}</h2>
        <div className="controls">
          <SyncStatus res={universe} />
        </div>
      </div>
      <StateBlock
        res={etfsMissing ? missingFieldRes(universe) : universe}
        isEmpty={u != null && !etfsMissing && etfsList.length === 0}
        emptyText="目前沒有觀察池 ETF"
        errorText={etfsMissing ? '' : '無法載入觀察池'}
      >
        <TableScroll>
          <table className="wl">
            <thead>
              <tr>
                <th>ETF</th>
                <th className="center">槓桿</th>
                <th>主題</th>
                <th>日線日期</th>
                <th className="num">收盤價</th>
                <th className="num">日漲跌 %</th>
                <th className="num">年化波動 / 週耗損</th>
                <th className="num">波動建議上限</th>
                <th className="center">趨勢</th>
                <th>最新形態警示</th>
                <th className="center">盤中 1 分 K</th>
              </tr>
            </thead>
            <tbody>
              {etfsList.map((e) => (
                <tr key={e.symbol}>
                  <td>
                    <button type="button" className="link-btn" onClick={() => onLocateChart({ symbol: e.symbol })}>
                      <b>{e.symbol}</b>
                    </button>
                  </td>
                  <td className="center">{e.leverage}x {e.side}</td>
                  <td>{e.theme}</td>
                  <td>{show(e.asof)}</td>
                  <td className="num">{num(e.close)}</td>
                  <td className={`num ${tone(e.chg_1d_pct)}`}>
                    {pct(e.chg_1d_pct, { sign: true, arrow: true })}
                  </td>
                  <td className="num">
                    {e.ann_vol_pct != null ? `${pct(e.ann_vol_pct)} / ~${pct(e.est_weekly_decay_pct)}` : '—'}
                  </td>
                  <td className="num">
                    {e.vol_suggested_pct != null ? <b>{pct(e.vol_suggested_pct)}</b> : '—'}
                  </td>
                  <td className="center">{show(e.trend)}</td>
                  <td className="wrap-cell">
                    {Array.isArray(e.alerts) && e.alerts.length > 0
                      ? e.alerts.map((c) => <Chip key={c}>{c}</Chip>)
                      : '—'}
                  </td>
                  <td className="center">
                    {e.intraday_1m_available
                      ? <Chip tone="ok">可用</Chip>
                      : e.intraday_1m_checked
                        ? (
                          <span className="inline-tip-wrap">
                            <Chip tone="bad">不可用 (僅日K)</Chip>
                            <InfoTip text={e.intraday_reason} label="盤中 1 分 K 不可用原因" />
                          </span>
                        )
                        : (
                          <span className="inline-tip-wrap">
                            <Chip tone="neutral">尚未查詢</Chip>
                            <InfoTip text={e.intraday_reason} label="盤中 1 分 K 狀態說明" />
                          </span>
                        )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableScroll>
      </StateBlock>
    </section>
  )
}
