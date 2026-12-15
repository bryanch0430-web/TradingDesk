import { useState } from 'react'
import useFetch from '../useFetch.js'
import { num, signed, pct, tone, show, formatTaipei, formatTaipeiTime } from '../format.js'
import SyncStatus from '../components/SyncStatus.jsx'
import StateBlock from '../components/StateBlock.jsx'
import { cancelWatch } from './watchActions.js'


const ORDER_STATUS_LABELS = {
  PENDING_SEND: ['待送出', 'waiting'],
  PRE_SUBMITTED: ['已送出 (PreSubmitted)', 'waiting'],
  SUBMITTED: ['已送出 (待成交)', 'waiting'],
  PARTIALLY_FILLED: ['部分成交', 'waiting'],
  FILLED: ['完全成交', 'cl-done'],
  PENDING_RECONCILE: ['待核對 (斷線不明)', 'cl-blocked'],
  RECONCILE_NOT_FOUND: ['對帳無委託', 'cl-locked'],
  CANCELLED: ['已撤單', 'cl-locked'],
  REJECTED: ['遭拒絕', 'cl-blocked'],
  BLOCKED: ['風控/開關攔截', 'cl-blocked'],
}

const CONN_LABELS = {
  CONNECTED: ['IBKR Paper 已連線', 'on'],
  CONNECTED_READONLY_ONLY: ['僅唯讀連線 (無法送單)', 'warn'],
  DISCONNECTED: ['未連線', 'off'],
  REPLAY: ['回放模式', 'off'],
}

function StatusBadge({ label, tone, stale = false }) {
  return <span className={`badge ${tone}${stale ? ' is-stale' : ''}`}>{label}</span>
}

function missingFieldRes(res) {
  return { ...(res || {}), data: null, loading: false, error: '資料缺少此欄位' }
}

function DailyPnlChart({ items }) {
  if (!Array.isArray(items) || items.length === 0) return null
  const ordered = [...items].reverse()
  const maxAbs = Math.max(1, ...ordered.map((r) => Math.abs(Number(r.daily_pnl_usd || 0))))
  const W = 680
  const H = 110
  const midY = H / 2
  const barW = Math.max(8, Math.min(36, (W - 24) / ordered.length - 6))
  const step = (W - 24) / ordered.length

  return (
    <div className="pnl-chart-wrap">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="pnl-svg"
        role="img"
        aria-label={`每日損益，最近 ${ordered.length} 天`}
      >
        <line x1="8" x2={W - 8} y1={midY} y2={midY} style={{ stroke: 'var(--grid)' }} strokeDasharray="3,3" />
        {ordered.map((r, i) => {
          const v = Number(r.daily_pnl_usd || 0)
          const barH = Math.max(2, (Math.abs(v) / maxAbs) * (midY - 14))
          const x = 12 + i * step + (step - barW) / 2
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
    </div>
  )
}

export default function PositionsView({ onOpenDecision, onLocateChart, autoRefresh = true, universe }) {
  const [showSignals, setShowSignals] = useState(false)
  const [cancelling, setCancelling] = useState({})
  const [cancelErrors, setCancelErrors] = useState({})
  const overview = useFetch('/api/desk/overview', { pollMs: 10000, enabled: autoRefresh })
  const dailyPnl = useFetch('/api/desk/daily-pnl?limit=90', { pollMs: 30000, enabled: autoRefresh })
  const regime = useFetch('/api/desk/regime', { pollMs: 30000, enabled: autoRefresh })
  const watches = useFetch('/api/desk/watches?status=ACTIVE', { pollMs: 10000, enabled: autoRefresh })
  const d = overview.data
  const u = universe?.data
  const pnl = dailyPnl.data
  const reg = regime.data

  const positionsMissing = d != null && !Array.isArray(d.positions)
  const positionsList = Array.isArray(d?.positions) ? d.positions : []
  const ordersMissing = d != null && !Array.isArray(d.recent_orders)
  const ordersList = Array.isArray(d?.recent_orders) ? d.recent_orders : []
  const watchesMissing = watches.data != null && !Array.isArray(watches.data.items)
  const activeWatches = Array.isArray(watches.data?.items) ? watches.data.items : []
  const etfsMissing = u != null && !Array.isArray(u.etfs)
  const etfsList = Array.isArray(u?.etfs) ? u.etfs : []
  const pnlItems = Array.isArray(pnl?.items) ? pnl.items : []
  const pnlEmpty = pnl != null && !pnl.latest && pnlItems.length === 0
  const regimeEmpty = reg != null && !reg.macro && !reg.calendar && !reg.sector_rs && !reg.cftc_cot && !reg.llm && !reg.data_sources

  const handleRefresh = () => {
    overview.reload('/api/desk/overview?refresh=1')
    universe?.reload()
    watches.reload()
    setTimeout(() => dailyPnl.reload(), 250)
  }

  const handleCancelWatch = async (w) => {
    const id = w.watch_id
    if (cancelling[id]) return
    if (!window.confirm(`取消追蹤 ${show(w.symbol)} ${show(w.condition)}？`)) return
    setCancelling((prev) => ({ ...prev, [id]: true }))
    setCancelErrors((prev) => {
      if (!(id in prev)) return prev
      const next = { ...prev }
      delete next[id]
      return next
    })
    const res = await cancelWatch(id)
    setCancelling((prev) => {
      const next = { ...prev }
      delete next[id]
      return next
    })
    if (res.ok) {
      watches.reload()
    } else {
      setCancelErrors((prev) => ({ ...prev, [id]: res.error }))
    }
  }

  const handleRefreshRegime = () => {
    regime.reload('/api/desk/regime?refresh=1')
  }

  const connInfo = d ? (CONN_LABELS[d.connection_status] || [show(d.connection_status), 'off']) : ['—', 'off']
  const statusStale = overview.stale || overview.slow
  const staleSuffix = statusStale && overview.lastUpdated
    ? `（${formatTaipeiTime(overview.lastUpdated).slice(0, 5)} 的狀態）`
    : ''

  return (
    <>
      <section className="card">
        <div className="card-head">
          <h2>IBKR Paper 持倉與帳戶總覽</h2>
          <div className="controls">
            <SyncStatus res={overview} />
            <button onClick={handleRefresh} disabled={overview.manual}>
              重新整理
            </button>
          </div>
        </div>

        <StateBlock res={overview} errorText="無法載入帳戶總覽">
          {d && (
            <>
              <div className="desk-status-row">
                <StatusBadge label={`${connInfo[0]}${staleSuffix}`} tone={connInfo[1]} stale={statusStale} />
                <StatusBadge
                  label={`${d.kill_switch ? '停止開關：已啟動 (STOP_ORDERS)' : '停止開關：關閉'}${staleSuffix}`}
                  tone={d.kill_switch ? 'danger' : 'on'}
                  stale={statusStale}
                />
                <StatusBadge
                  label={`執行模式：${d.execution_mode === 'paper_submit' ? 'Paper 自動送單' : '僅記錄'}`}
                  tone={d.execution_mode === 'paper_submit' ? 'on' : 'off'}
                />
                {d.drawdown?.stopped && <StatusBadge label="淨值回撤 30% 停單觸發" tone="danger" />}
                <span className="muted">
                  帳號：{show(d.account)} (Port {show(d.port)}) · 市場時段：{show(d.market_session?.session)} ·
                  快照時間：{formatTaipei(d.snapshot_taken_utc)} · 檢查：{formatTaipei(d.checked_utc)}
                </span>
              </div>

              {d.readonly_only && (
                <div className="notice strong">
                  缺少具送單權限的 paper 連線：{d.connection_note || '目前僅為唯讀連線，無法自動送出 paper 訂單。'}
                </div>
              )}
              {!d.readonly_only && d.connection_note && (
                <div className="notice">{d.connection_note}</div>
              )}
              {d.currency_info?.base_currency && d.currency_info.base_currency !== 'USD' && (
                <p className="muted">
                  帳戶基準幣別：<b>{d.currency_info.base_currency}</b>
                  （1 USD = {num(d.currency_info.fx_base_per_usd)} {d.currency_info.base_currency}），
                  下列金額已依 IBKR 匯率換算為 USD（原幣淨值：{d.currency_info.base_currency} {num(d.currency_info.native_values?.NetLiquidation)}）。
                </p>
              )}

              <div className="desk-kpi-grid">
                <div className="desk-kpi">
                  <span className="muted">淨清算價值 (NLV)</span>
                  <b>USD {num(d.account_values?.NetLiquidation)}</b>
                </div>
                <div className="desk-kpi">
                  <span className="muted">可用資金 (AvailableFunds)</span>
                  <b>USD {num(d.account_values?.AvailableFunds)}</b>
                </div>
                <div className="desk-kpi">
                  <span className="muted">在途預留資金 (Reserved)</span>
                  <b>USD {num(d.account_values?.ReservedBuyNotional)}</b>
                </div>
                <div className="desk-kpi">
                  <span className="muted">可分配餘額 (Effective)</span>
                  <b>USD {num(d.account_values?.EffectiveAvailableFunds)}</b>
                </div>
                <div className="desk-kpi">
                  <span className="muted">現金 (TotalCashValue)</span>
                  <b>USD {num(d.account_values?.TotalCashValue)}</b>
                </div>
                <div className="desk-kpi">
                  <span className="muted">回撤基準 / 幅度</span>
                  <b>
                    {d.drawdown?.baseline ? `${num(d.drawdown.baseline)} (${pct(d.drawdown.drawdown_pct)})` : '尚未建立'}
                  </b>
                </div>
              </div>
            </>
          )}
        </StateBlock>

        {d && (
          <>
            <h3>持倉明細 (點擊代號查看 K 線圖)</h3>
            <StateBlock
              res={positionsMissing ? missingFieldRes(overview) : overview}
              isEmpty={!positionsMissing && positionsList.length === 0}
              emptyText="目前沒有持倉"
              errorText={positionsMissing ? '' : '無法載入持倉'}
            >
              <div className="scroll">
                <table className="wl">
                  <thead>
                    <tr>
                      <th>ETF</th>
                      <th>主題</th>
                      <th className="num">數量</th>
                      <th className="num">平均成本</th>
                      <th className="num" title="開盤時間為出場監控每 20 秒取得的即時買價；其他時間為最新日線收盤">現價</th>
                      <th className="num">市值 (USD)</th>
                      <th className="num">權重 %</th>
                      <th className="num">未實現損益</th>
                      <th className="num">報酬率 %</th>
                    </tr>
                  </thead>
                  <tbody>
                    {positionsList.map((p) => {
                      const pnlNum = Number(p.unrealized_pnl || 0)
                      return (
                        <tr key={p.symbol}>
                          <td>
                            <button className="link-btn" onClick={() => onLocateChart({ symbol: p.symbol })}>
                              <b>{p.symbol}</b>
                            </button>
                            <small className="muted"> {p.leverage}x {p.side}</small>
                          </td>
                          <td>{show(p.theme)}</td>
                          <td className="num">{num(p.quantity)}</td>
                          <td className="num">{num(p.avg_cost)}</td>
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
                          <td className="num">{num(p.market_value)}</td>
                          <td className="num">{pct(p.weight_pct)}</td>
                          <td className={`num ${tone(pnlNum)}`}>
                            {signed(p.unrealized_pnl)}
                          </td>
                          <td className={`num ${tone(pnlNum)}`}>
                            {pct(p.unrealized_pnl_pct, { sign: true, arrow: true })}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </StateBlock>
          </>
        )}

        <div className="desk-status-row" style={{ marginTop: 18, marginBottom: 8 }}>
          <h3 style={{ margin: 0 }}>
            AI K 線價格／形態追蹤器{Array.isArray(watches.data?.items) ? ` (${activeWatches.length})` : ''}
          </h3>
          <SyncStatus res={watches} />
        </div>
        <StateBlock
          res={watchesMissing ? missingFieldRes(watches) : watches}
          isEmpty={watches.data != null && !watchesMissing && activeWatches.length === 0}
          emptyText="目前沒有追蹤器"
          errorText={watchesMissing ? '' : '無法載入追蹤器'}
        >
          <div className="scroll">
            <table className="wl">
              <thead>
                <tr>
                  <th>ETF</th>
                  <th>週期</th>
                  <th>條件</th>
                  <th className="num">目標價 / 幅度</th>
                  <th className="num">最小量比</th>
                  <th>AI 觀察原因</th>
                  <th>到期 (台北)</th>
                  <th className="center">操作</th>
                </tr>
              </thead>
              <tbody>
                {activeWatches.map((w) => {
                  const isPending = Boolean(cancelling[w.watch_id])
                  const rowError = cancelErrors[w.watch_id]
                  return (
                    <tr key={w.watch_id}>
                      <td>
                        <button
                          className="link-btn"
                          onClick={() => onLocateChart({ symbol: w.symbol, timeframe: w.timeframe })}
                        >
                          <b>{w.symbol}</b>
                        </button>
                      </td>
                      <td><code>{w.timeframe}</code></td>
                      <td><span className="chip waiting">{show(w.condition)}</span></td>
                      <td className="num">
                        {w.target_price != null ? num(w.target_price) : w.target_pct != null ? pct(w.target_pct) : '—'}
                      </td>
                      <td className="num">{Number(w.min_vol_ratio || 0) > 0 ? `${num(w.min_vol_ratio)}x` : '—'}</td>
                      <td>{show(w.note)}</td>
                      <td className="nowrap">{formatTaipei(w.expires_utc)}</td>
                      <td className="center">
                        <button
                          type="button"
                          className="link-btn"
                          disabled={isPending}
                          onClick={() => handleCancelWatch(w)}
                        >
                          {isPending ? '取消中…' : '取消追蹤'}
                        </button>
                        {rowError && (
                          <div className="down" role="alert">
                            取消失敗：{rowError}
                          </div>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </StateBlock>

        {d && (
          <>
            <h3>待成交與最近訂單 (明確區分「已送出」與「已成交」)</h3>
            <StateBlock
              res={ordersMissing ? missingFieldRes(overview) : overview}
              isEmpty={!ordersMissing && ordersList.length === 0}
              emptyText="目前沒有訂單紀錄"
              errorText={ordersMissing ? '' : '無法載入訂單'}
            >
              <div className="scroll">
                <table className="wl">
                  <thead>
                    <tr>
                      <th>建立時間 (台北)</th>
                      <th>代號</th>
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
                      const st = ORDER_STATUS_LABELS[o.status] || [o.status, 'cl-locked']
                      return (
                        <tr key={o.order_ref}>
                          <td className="nowrap">{formatTaipei(o.created_utc)}</td>
                          <td>
                            <button className="link-btn" onClick={() => onLocateChart({ symbol: o.symbol, focusTimeUtc: o.sent_utc || o.created_utc, researchId: o.research_id })}>
                              <b>{o.symbol}</b>
                            </button>
                          </td>
                          <td>{o.action}</td>
                          <td>{o.order_type}/{o.tif}</td>
                          <td className="num">{num(o.quantity)}</td>
                          <td className="num">{num(o.filled_qty)} / {num(o.remaining_qty)}</td>
                          <td className="num">
                            {num(o.decision_ref_price)}
                            {o.limit_price ? ` / LMT ${num(o.limit_price)}` : ''}
                          </td>
                          <td className="num">{num(o.avg_fill_price)}</td>
                          <td><span className={`chip ${st[1]}`}>{st[0]}</span></td>
                          <td>
                            <button className="link-btn" onClick={() => onOpenDecision(o.research_id)}>
                              決策詳情
                            </button>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </StateBlock>
          </>
        )}
      </section>

      <section className="card">
        <div className="card-head">
          <h2>每日損益更新 (Daily P&amp;L)</h2>
          <div className="controls">
            <SyncStatus res={dailyPnl} />
            <button onClick={() => dailyPnl.reload()} disabled={dailyPnl.manual}>更新每日損益</button>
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
                  <div className="desk-kpi">
                    <span className="muted">最新交易日 ({show(pnl.latest.trade_date)} 美東)</span>
                    <b>USD {num(pnl.latest.nlv_usd)}</b>
                  </div>
                  <div className="desk-kpi">
                    <span className="muted">當日損益</span>
                    <b className={tone(pnl.latest.daily_pnl_usd)}>
                      USD {signed(pnl.latest.daily_pnl_usd)} ({pct(pnl.latest.daily_pnl_pct, { sign: true, arrow: true })})
                    </b>
                  </div>
                  <div className="desk-kpi">
                    <span className="muted">累計損益 (相對首日)</span>
                    <b className={tone(pnl.latest.cum_pnl_usd)}>
                      USD {signed(pnl.latest.cum_pnl_usd)} ({pct(pnl.latest.cum_pnl_pct, { sign: true, arrow: true })})
                    </b>
                  </div>
                  <div className="desk-kpi">
                    <span className="muted">已記錄交易日數</span>
                    <b>{pnl.count != null ? `${num(pnl.count)} 天` : '—'}</b>
                  </div>
                </div>
              )}
              <DailyPnlChart items={pnlItems} />
              {pnlItems.length > 0 && (
                <div className="scroll">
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
                        const dNum = Number(r.daily_pnl_usd || 0)
                        const cNum = Number(r.cum_pnl_usd || 0)
                        return (
                          <tr key={r.trade_date}>
                            <td className="nowrap"><b>{show(r.trade_date)}</b></td>
                            <td className="num">{num(r.nlv_usd)}</td>
                            <td className={`num ${tone(dNum)}`}>
                              {signed(r.daily_pnl_usd)}
                            </td>
                            <td className={`num ${tone(dNum)}`}>
                              {pct(r.daily_pnl_pct, { sign: true, arrow: true })}
                            </td>
                            <td className={`num ${tone(cNum)}`}>
                              {signed(r.cum_pnl_usd)}
                            </td>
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
                </div>
              )}
            </>
          )}
        </StateBlock>
      </section>

      <section className="card">
        <div className="card-head">
          <h2>市場環境與波動度風控參考 (Market Regime &amp; Signal Edge)</h2>
          <div className="controls">
            <SyncStatus res={regime} />
            <button onClick={() => setShowSignals((v) => !v)}>
              {showSignals ? '收合訊號期望值' : '展開 K 線訊號期望值'}
            </button>
            <button onClick={handleRefreshRegime} disabled={regime.manual}>更新市場環境</button>
          </div>
        </div>
        <StateBlock
          res={regime}
          isEmpty={regimeEmpty}
          emptyText="目前沒有市場環境資料"
          errorText="無法載入市場環境"
        >
          {reg && (
            <>
              <div className="desk-status-row">
                <span
                  className={`badge ${
                    reg.macro?.regime === 'LOW_VOL' || reg.macro?.regime === 'NORMAL'
                      ? 'on'
                      : reg.macro?.regime === 'ELEVATED'
                        ? 'warn'
                        : reg.macro?.regime === 'STRESS'
                          ? 'danger'
                          : 'off'
                  }`}
                >
                  波動狀態：{show(reg.macro?.regime)}
                </span>
                <span className="muted">
                  新聞來源：{reg.data_sources?.rss_count || 0} 個 RSS ＋{' '}
                  {reg.data_sources?.sec_edgar_8k_enabled ? 'SEC 8-K ＋ ' : ''}
                  {reg.data_sources?.fred_enabled ? 'FRED 實質利率 ＋ ' : ''}
                  {reg.data_sources?.cot_enabled ? 'CFTC COT ＋ ' : ''}
                  {reg.data_sources?.options_enabled ? '選擇權情緒/IV ＋ ' : ''}
                  {reg.data_sources?.extended_hours_enabled ? '盤前盤後跳空 ＋ ' : ''}
                  {(Array.isArray(reg.data_sources?.massive_tickers) ? reg.data_sources.massive_tickers : []).length} 檔 Massive
                  {reg.data_sources?.finnhub_configured ? ' ＋ Finnhub' : ''}
                  {reg.data_sources?.alpaca_configured ? ' ＋ Alpaca IEX 即時報價' : ''} ·
                  更新時間：{formatTaipei(reg.macro?.taken_utc || reg.checked_utc)}
                </span>
              </div>
              <p>{show(reg.macro?.guidance)}</p>
              {reg.llm && (
                <div className="desk-status-row" style={{ marginBottom: 10 }}>
                  <span className="chip cl-locked">
                    主力 AI：{reg.llm.effective_provider} ({reg.llm.routing?.fast_model || reg.llm.model} / {reg.llm.routing?.intraday_model || reg.llm.model})
                  </span>
                  <span className={`chip ${(Array.isArray(reg.llm.configured_fallbacks) ? reg.llm.configured_fallbacks : []).length > 0 ? 'cl-done' : 'caution'}`}>
                    額度備援：{(Array.isArray(reg.llm.configured_fallbacks) ? reg.llm.configured_fallbacks : []).length > 0
                      ? reg.llm.configured_fallbacks.join(' → ')
                      : '未設定備援 Key'}
                  </span>
                </div>
              )}
              <div className="desk-kpi-grid">
                <div className="desk-kpi">
                  <span className="muted">VIX / VIX3M 期限結構</span>
                  <b>
                    {num(reg.macro?.vix)} / {num(reg.macro?.vix_term_ratio)}
                  </b>
                  <span className="muted">{show(reg.macro?.vix_term_state)}</span>
                </div>
                <div className="desk-kpi">
                  <span className="muted">10Y 實質利率 / 通膨預期 (FRED)</span>
                  <b>
                    {pct(reg.macro?.real_yield_10y)} / {pct(reg.macro?.breakeven_10y)}
                  </b>
                  <span className="muted">10Y 名目殖利率 (^TNX): {num(reg.macro?.tnx_yield)}</span>
                </div>
                <div className="desk-kpi">
                  <span className="muted">美元指數 (DXY) / 金銀比</span>
                  <b>
                    {num(reg.macro?.dxy)} / {num(reg.macro?.gold_silver_ratio)}
                  </b>
                  <span className="muted">
                    Au {num(reg.macro?.gold_price)} · Ag {num(reg.macro?.silver_price)}
                  </span>
                </div>
                <div className="desk-kpi">
                  <span className="muted">WTI 原油 / HYG 高收益債日變動</span>
                  <b>
                    {num(reg.macro?.wti_crude)} / {pct(reg.macro?.hyg_chg_1d, { sign: true })}
                  </b>
                  <span className="muted">
                    TLT {pct(reg.macro?.tlt_chg_1d, { sign: true })} · TIP {pct(reg.macro?.tip_chg_1d, { sign: true })}
                  </span>
                </div>
              </div>

              {reg.calendar && (
                <div className={`notice ${reg.calendar.high_impact_imminent ? 'strong' : ''}`} style={{ marginBottom: 12 }}>
                  <b>重大總經日曆：</b>{reg.calendar.warning_zh}
                  {(Array.isArray(reg.calendar.events) ? reg.calendar.events : []).length > 0 && (
                    <div className="desk-status-row" style={{ marginTop: 6, marginBottom: 0 }}>
                      {reg.calendar.events.slice(0, 4).map((ev) => (
                        <span
                          key={`${ev.event}-${ev.time_utc}`}
                          className={`chip ${ev.impact === 'HIGH' ? 'caution' : 'cl-locked'}`}
                        >
                          {ev.event} · {ev.time_taipei} ({ev.hours_until}h)
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {reg.sector_rs?.available && (
                <div className="notice" style={{ marginBottom: 12 }}>
                  <b>板塊相對強弱 (RS vs S&amp;P 500，20D / 5D，1x 還原)：</b>
                  <div className="desk-status-row" style={{ marginTop: 6, marginBottom: 0 }}>
                    {(Array.isArray(reg.sector_rs.leaders) ? reg.sector_rs.leaders : []).slice(0, 3).map((r) => (
                      <span key={`rs-lead-${r.theme}`} className="chip cl-done">
                        領漲 {r.theme} ({r.symbol}) · 20D {pct(r.rs_20d_pct, { sign: true })} / 5D {pct(r.rs_5d_pct, { sign: true })}
                      </span>
                    ))}
                    {(Array.isArray(reg.sector_rs.laggards) ? reg.sector_rs.laggards : []).slice(-3).map((r) => (
                      <span key={`rs-lag-${r.theme}`} className="chip cl-blocked">
                        落後 {r.theme} ({r.symbol}) · 20D {pct(r.rs_20d_pct, { sign: true })} / 5D {pct(r.rs_5d_pct, { sign: true })}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {reg.cftc_cot?.available && (
                <div className="desk-kpi-grid" style={{ marginBottom: 12 }}>
                  {(['gold', 'silver']).map((k) => {
                    const m = reg.cftc_cot[k]
                    if (!m) return null
                    const crowdMap = {
                      CROWDED_LONG: ['過度擁擠', 'cl-blocked'],
                      ELEVATED_LONG: ['偏高', 'caution'],
                      WASHED_OUT: ['籌碼洗清', 'cl-done'],
                      LIGHT_LONG: ['偏輕', 'cl-done'],
                      NEUTRAL: ['中性', 'cl-locked'],
                    }
                    const [cLab, cCls] = crowdMap[m.crowding_state] || [m.crowding_state, 'cl-locked']
                    return (
                      <div key={k} className="desk-kpi">
                        <span className="muted">
                          CFTC {k === 'gold' ? '黃金' : '白銀'}基金淨多單 ({show(m.report_date)})
                        </span>
                        <b>
                          {num(m.mm_net_long)} 口{' '}
                          <span className={`chip ${cCls}`} style={{ marginLeft: 4 }}>
                            {cLab} (52W {pct(m.percentile_52w)})
                          </span>
                        </b>
                        <span className="muted">
                          週變動：{signed(m.wow_change)} 口 · 佔 OI {pct(m.net_pct_oi)}
                        </span>
                      </div>
                    )
                  })}
                </div>
              )}

              {showSignals && (
                <>
                  <h3>K 線形態 3 日前瞻報酬統計 (Point-in-Time，僅計歷史已收盤資料)</h3>
                  <div className="scroll">
                    <table className="wl">
                      <thead>
                        <tr>
                          <th>形態代碼</th>
                          <th>方向</th>
                          <th className="num">樣本數</th>
                          <th className="num">1 日平均 %</th>
                          <th className="num">3 日平均 %</th>
                          <th className="num">3 日勝率 %</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(Array.isArray(reg.diagnostics?.signal_expectancy_3d) ? reg.diagnostics.signal_expectancy_3d : []).map((s) => (
                          <tr key={`${s.code}-${s.bias}`}>
                            <td><code>{s.code}</code></td>
                            <td>{s.bias}</td>
                            <td className="num">{num(s.samples)}</td>
                            <td className={`num ${tone(s.avg_1d_pct)}`}>
                              {pct(s.avg_1d_pct, { sign: true, arrow: true })}
                            </td>
                            <td className={`num ${tone(s.avg_horizon_pct)}`}>
                              {pct(s.avg_horizon_pct, { sign: true, arrow: true })}
                            </td>
                            <td className="num">{pct(s.win_rate_pct)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </>
          )}
        </StateBlock>
      </section>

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
          <div className="scroll">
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
                      <button className="link-btn" onClick={() => onLocateChart({ symbol: e.symbol })}>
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
                    <td>
                      {Array.isArray(e.alerts) && e.alerts.length > 0
                        ? e.alerts.map((c) => <span className="chip" key={c}>{c}</span>)
                        : '—'}
                    </td>
                    <td className="center">
                      {e.intraday_1m_available
                        ? <span className="chip cl-done">可用</span>
                        : e.intraday_1m_checked
                          ? <span className="chip cl-blocked" title={e.intraday_reason}>不可用 (僅日K)</span>
                          : <span className="chip cl-locked" title={e.intraday_reason}>尚未查詢</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </StateBlock>
      </section>
    </>
  )
}
