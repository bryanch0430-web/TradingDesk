import { useState } from 'react'
import { num, signed, pct, tone, show, formatTaipei } from '../../format.js'
import { CROWDING_LABELS } from '../../labels.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import Chip from '../../components/Chip.jsx'
import KpiTile from '../../components/KpiTile.jsx'
import TableScroll from '../../components/TableScroll.jsx'

function regimeBadgeClass(regimeName) {
  if (regimeName === 'LOW_VOL' || regimeName === 'NORMAL') return 'on'
  if (regimeName === 'ELEVATED') return 'warn'
  if (regimeName === 'STRESS') return 'danger'
  return 'off'
}

export default function RegimeCard({ regime, onRefresh }) {
  const [showSignals, setShowSignals] = useState(false)
  const reg = regime.data
  const regimeEmpty = reg != null && !reg.macro && !reg.calendar && !reg.sector_rs && !reg.cftc_cot && !reg.llm && !reg.data_sources
  const fallbacks = Array.isArray(reg?.llm?.configured_fallbacks) ? reg.llm.configured_fallbacks : []
  const massiveTickers = Array.isArray(reg?.data_sources?.massive_tickers) ? reg.data_sources.massive_tickers : []
  const calEvents = Array.isArray(reg?.calendar?.events) ? reg.calendar.events : []
  const rsLeaders = Array.isArray(reg?.sector_rs?.leaders) ? reg.sector_rs.leaders : []
  const rsLaggards = Array.isArray(reg?.sector_rs?.laggards) ? reg.sector_rs.laggards : []
  const signalRows = Array.isArray(reg?.diagnostics?.signal_expectancy_3d) ? reg.diagnostics.signal_expectancy_3d : []

  return (
    <section className="card">
      <div className="card-head">
        <h2>市場環境與波動度風控參考 (Market Regime &amp; Signal Edge)</h2>
        <div className="controls">
          <SyncStatus res={regime} />
          <button type="button" aria-expanded={showSignals} onClick={() => setShowSignals((v) => !v)}>
            {showSignals ? '收合訊號期望值' : '展開 K 線訊號期望值'}
          </button>
          <button type="button" onClick={onRefresh} disabled={regime.manual}>
            更新市場環境
          </button>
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
              <span className={`badge ${regimeBadgeClass(reg.macro?.regime)}`}>
                波動狀態：{show(reg.macro?.regime)}
              </span>
              <span className="muted">
                新聞來源：{reg.data_sources?.rss_count || 0} 個 RSS ＋{' '}
                {reg.data_sources?.sec_edgar_8k_enabled ? 'SEC 8-K ＋ ' : ''}
                {reg.data_sources?.fred_enabled ? 'FRED 實質利率 ＋ ' : ''}
                {reg.data_sources?.cot_enabled ? 'CFTC COT ＋ ' : ''}
                {reg.data_sources?.options_enabled ? '選擇權情緒/IV ＋ ' : ''}
                {reg.data_sources?.extended_hours_enabled ? '盤前盤後跳空 ＋ ' : ''}
                {massiveTickers.length} 檔 Massive
                {reg.data_sources?.finnhub_configured ? ' ＋ Finnhub' : ''}
                {reg.data_sources?.alpaca_configured ? ' ＋ Alpaca IEX 即時報價' : ''} ·
                更新時間：{formatTaipei(reg.macro?.taken_utc || reg.checked_utc)}
              </span>
            </div>

            <p>{show(reg.macro?.guidance)}</p>

            {reg.llm && (
              <div className="desk-status-row">
                <Chip tone="neutral">
                  主力 AI：{reg.llm.effective_provider} ({reg.llm.routing?.fast_model || reg.llm.model} / {reg.llm.routing?.intraday_model || reg.llm.model})
                </Chip>
                <Chip tone={fallbacks.length > 0 ? 'ok' : 'caution'}>
                  額度備援：{fallbacks.length > 0 ? fallbacks.join(' → ') : '未設定備援 Key'}
                </Chip>
              </div>
            )}

            <div className="desk-kpi-grid">
              <KpiTile
                label="VIX / VIX3M 期限結構"
                value={`${num(reg.macro?.vix)} / ${num(reg.macro?.vix_term_ratio)}`}
                sub={show(reg.macro?.vix_term_state)}
              />
              <KpiTile
                label="10Y 實質利率 / 通膨預期 (FRED)"
                value={`${pct(reg.macro?.real_yield_10y)} / ${pct(reg.macro?.breakeven_10y)}`}
                sub={`10Y 名目殖利率 (^TNX): ${num(reg.macro?.tnx_yield)}`}
              />
              <KpiTile
                label="美元指數 (DXY) / 金銀比"
                value={`${num(reg.macro?.dxy)} / ${num(reg.macro?.gold_silver_ratio)}`}
                sub={`Au ${num(reg.macro?.gold_price)} · Ag ${num(reg.macro?.silver_price)}`}
              />
              <KpiTile
                label="WTI 原油 / HYG 高收益債日變動"
                value={`${num(reg.macro?.wti_crude)} / ${pct(reg.macro?.hyg_chg_1d, { sign: true })}`}
                sub={`TLT ${pct(reg.macro?.tlt_chg_1d, { sign: true })} · TIP ${pct(reg.macro?.tip_chg_1d, { sign: true })}`}
              />
            </div>

            {reg.calendar && (
              <div className={`notice spaced${reg.calendar.high_impact_imminent ? ' strong' : ''}`}>
                <b>重大總經日曆：</b>{reg.calendar.warning_zh}
                {calEvents.length > 0 && (
                  <div className="desk-status-row">
                    {calEvents.slice(0, 4).map((ev) => (
                      <Chip key={`${ev.event}-${ev.time_utc}`} tone={ev.impact === 'HIGH' ? 'caution' : 'neutral'}>
                        {ev.event} · {ev.time_taipei} ({ev.hours_until}h)
                      </Chip>
                    ))}
                  </div>
                )}
              </div>
            )}

            {reg.sector_rs?.available && (
              <div className="notice spaced">
                <b>板塊相對強弱 (RS vs S&amp;P 500，20D / 5D，1x 還原)：</b>
                <div className="desk-status-row">
                  {rsLeaders.slice(0, 3).map((r) => (
                    <Chip key={`rs-lead-${r.theme}`} tone="up">
                      領漲 {r.theme} ({r.symbol}) · 20D {pct(r.rs_20d_pct, { sign: true })} / 5D {pct(r.rs_5d_pct, { sign: true })}
                    </Chip>
                  ))}
                  {rsLaggards.slice(-3).map((r) => (
                    <Chip key={`rs-lag-${r.theme}`} tone="down">
                      落後 {r.theme} ({r.symbol}) · 20D {pct(r.rs_20d_pct, { sign: true })} / 5D {pct(r.rs_5d_pct, { sign: true })}
                    </Chip>
                  ))}
                </div>
              </div>
            )}

            {reg.cftc_cot?.available && (
              <div className="desk-kpi-grid compact">
                {['gold', 'silver'].map((k) => {
                  const m = reg.cftc_cot[k]
                  if (!m) return null
                  const crowd = CROWDING_LABELS[m.crowding_state] || { label: show(m.crowding_state), tone: 'neutral' }
                  return (
                    <KpiTile
                      key={k}
                      label={`CFTC ${k === 'gold' ? '黃金' : '白銀'}基金淨多單 (${show(m.report_date)})`}
                      value={(
                        <>
                          {num(m.mm_net_long)} 口{' '}
                          <Chip tone={crowd.tone} className="cot-chip">
                            {crowd.label} (52W {pct(m.percentile_52w)})
                          </Chip>
                        </>
                      )}
                      sub={`週變動：${signed(m.wow_change)} 口 · 佔 OI ${pct(m.net_pct_oi)}`}
                    />
                  )
                })}
              </div>
            )}

            {showSignals && (
              <>
                <h3>K 線形態 3 日前瞻報酬統計 (Point-in-Time，僅計歷史已收盤資料)</h3>
                <TableScroll>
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
                      {signalRows.map((s) => (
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
                </TableScroll>
              </>
            )}
          </>
        )}
      </StateBlock>
    </section>
  )
}
