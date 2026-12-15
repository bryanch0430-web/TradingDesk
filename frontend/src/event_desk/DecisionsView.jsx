import { useEffect, useRef, useState } from 'react'
import useFetch from '../useFetch.js'
import { asPercent, num, pct, show, signed, formatTaipei } from '../format.js'
import { countArrivals, detailPollMs } from '../labels.js'
import StateBlock from '../components/StateBlock.jsx'
import SyncStatus from '../components/SyncStatus.jsx'


const TOOL_META = {
  get_holdings: { title: '查詢帳戶持倉與資金', short: '持倉資金' },
  get_quote: { title: '查詢即時盤中報價', short: '即時報價' },
  get_kline_summary: { title: '查詢日線技術指標與形態', short: '日線形態' },
  get_bars: { title: '讀取歷史 K 棒序列', short: 'K棒序列' },
  get_mtf_summary: { title: '檢查多週期 20MA 共振 (1D/1H/5m)', short: '多週期共振' },
  search_news: { title: '搜尋歷史相關新聞', short: '搜尋新聞' },
  get_market_regime: { title: '檢查總經與 VIX 波動環境', short: '總經波動' },
  get_macro_calendar: { title: '檢查未來總經／財報日曆', short: '總經日曆' },
  get_signal_stats: { title: '查詢波動建議倉位與形態勝率', short: '波動倉位' },
  get_kline_analogs: { title: '比對歷史最相似 K 線走勢', short: '歷史K線比對' },
  get_event_analogs: { title: '比對過去同類新聞漲跌反應', short: '同類新聞反應' },
  get_past_decisions: { title: '檢視過往 AI 決策事後成績單', short: '過往成績單' },
  get_extended_session_move: { title: '查詢盤前／盤後跳空與延伸成交量', short: '盤前盤後跳空' },
  get_options_sentiment: { title: '查詢標的選擇權情緒與隱含波動率', short: '選擇權情緒IV' },
  get_sector_rs_and_cot: { title: '檢查全板塊相對強弱 RS ＋ 金銀 COT 籌碼', short: '板塊RS與COT' },
  set_kline_watch: { title: '設定 AI K 線價格／形態追蹤器', short: '設定K線追蹤' },
  list_kline_watches: { title: '查詢進行中 AI K 線追蹤', short: '查詢K線追蹤' },
  cancel_kline_watch: { title: '取消 AI K 線追蹤', short: '取消K線追蹤' },
  list_universe: { title: '列出全觀察池概況', short: '觀察池概況' },
  get_symbol: { title: '查詢單一 ETF 完整日線特徵', short: '單一標的' },
}

const BIAS_TONE = {
  BULL: 'cl-done',
  UP: 'cl-done',
  BEAR: 'cl-blocked',
  DOWN: 'cl-blocked',
  NEUTRAL: 'cl-locked',
  MIXED: 'cl-waiting',
  UNKNOWN: 'cl-locked',
}

const VERDICT_LABEL = {
  HIT: ['命中賺錢', 'cl-done'],
  MISS: ['判斷失誤', 'cl-blocked'],
  GOOD_AVOID: ['成功避險', 'cl-done'],
  MISSED_OPPORTUNITY: ['錯失漲幅', 'cl-waiting'],
  NEUTRAL_HOLD: ['盤整觀望', 'cl-locked'],
  PENDING_CLOSE: ['尚未收盤結算', 'cl-locked'],
}

function formatToolArgs(name, args) {
  const a = args && typeof args === 'object' ? args : {}
  const parts = []
  if (a.symbol) parts.push(String(a.symbol).toUpperCase())
  if (a.timeframe) parts.push(String(a.timeframe))
  if (a.n != null) parts.push(`近 ${a.n} 筆`)
  if (a.window != null) parts.push(`${a.window} 日窗口`)
  if (a.query) parts.push(`關鍵字「${a.query}」`)
  if (a.horizon_hours != null) parts.push(`未來 ${a.horizon_hours} 小時`)
  if (a.hours != null && name !== 'get_macro_calendar') parts.push(`過去 ${a.hours} 小時`)
  if (parts.length > 0) return parts.join(' · ')
  if (name === 'get_kline_summary' || name === 'get_signal_stats' || name === 'list_universe') return '全部 ETF'
  if (name === 'get_market_regime' || name === 'get_holdings') return '當下快照'
  if (name === 'get_sector_rs_and_cot') return '全板塊 RS ＋ 金銀 COT'
  if (name === 'get_macro_calendar') return '排程事件'
  return '預設條件'
}

function KvItems({ items }) {
  const valid = (items || []).filter((x) => x && x.val !== null && x.val !== undefined && x.val !== '')
  if (!valid.length) return null
  return (
    <div className="tool-trace-kv">
      {valid.map((x) => (
        <span key={x.label} className={`tool-kv-item ${x.tone || ''}`}>
          <span className="muted">{x.label}：</span>
          <b>{x.val}</b>
        </span>
      ))}
    </div>
  )
}

function ToolSnapshotSummary({ tc }) {
  const name = tc.tool_name
  const s = tc.result_snapshot
  if (!s || typeof s !== 'object') {
    return <p className="muted" style={{ margin: 0 }}>{show(tc.result_summary)}</p>
  }
  if (s.error) {
    return <p className="error" style={{ margin: 0 }}>錯誤：{s.error}</p>
  }

  if (name === 'get_market_regime') {
    return (
      <div className="tool-summary-body">
        <KvItems
          items={[
            { label: '波動環境', val: s.regime || '—' },
            { label: 'VIX', val: s.vix },
            { label: 'VIX/3M', val: s.vix_term_ratio ? `${s.vix_term_ratio} (${s.vix_term_state || ''})` : null },
            { label: '10Y 美債', val: s.tnx_yield ? `${s.tnx_yield}%` : null },
            { label: '10Y 實質利率', val: s.real_yield_10y ? `${s.real_yield_10y}%` : null },
            { label: '美元 DXY', val: s.dxy },
            { label: '原油 WTI', val: s.wti_crude },
            { label: '金銀比', val: s.gold_silver_ratio },
          ]}
        />
        {s.guidance && <p className="muted" style={{ margin: '4px 0 0' }}>{s.guidance}</p>}
      </div>
    )
  }

  if (name === 'get_mtf_summary') {
    const tfs = s.timeframes || {}
    return (
      <div className="tool-summary-body">
        <div className="tool-mini-list" style={{ marginBottom: 4 }}>
          {['1d', '1h', '5m'].map((k) => {
            const tf = tfs[k] || {}
            return (
              <span key={k} className={`chip ${BIAS_TONE[tf.bias] || 'cl-locked'}`}>
                {k.toUpperCase()} {tf.bias || '?'} · 現價 {num(tf.close)} / 20MA {num(tf.sma20)} ({tf.dist_sma20_pct ?? '—'}%)
                {k === '5m' && tf.vwap != null ? ` · VWAP ${num(tf.vwap)}` : ''}
              </span>
            )
          })}
          {(s.active_setups || []).map((sc) => (
            <span key={sc} className="chip cl-done">{sc}</span>
          ))}
        </div>
        {s.summary_zh && <p className="muted" style={{ margin: 0 }}>{s.summary_zh}</p>}
      </div>
    )
  }

  if (name === 'get_signal_stats') {
    const etfs = s.etfs || []
    const sigs = s.signal_expectancy_3d || []
    return (
      <div className="tool-summary-body">
        {etfs.length > 0 && (
          <div className="tool-mini-list">
            {etfs.slice(0, 6).map((e) => (
              <span key={e.symbol} className="chip metric-pill">
                <b>{e.symbol}</b> · 年化波動 {e.ann_vol_pct ?? '—'}% · 週耗損 {e.est_weekly_decay_pct ?? '—'}% · 建議上限 {e.suggested_max_pct ?? '—'}%
              </span>
            ))}
            {etfs.length > 6 && <span className="muted">…共 {etfs.length} 檔</span>}
          </div>
        )}
        {sigs.length > 0 && (
          <p className="muted" style={{ margin: '4px 0 0' }}>
            歷史形態 3 日期望報酬（前 3 名）：
            {sigs
              .slice(0, 3)
              .map((x) => {
                const avg = signed(x.avg_horizon_pct)
                return `${x.code} (${avg === '—' ? avg : `${avg}%`}, 勝率 ${pct(x.win_rate_pct)})`
              })
              .join(' ｜ ')}
          </p>
        )}
      </div>
    )
  }

  if (name === 'get_kline_summary') {
    const items = s.items || []
    if (items.length === 1) {
      const it = items[0]
      const f = it.features || {}
      const als = (it.alerts || []).map((a) => a.code).join(', ')
      return (
        <KvItems
          items={[
            { label: '標的', val: `${it.symbol} (${it.leverage}x ${it.side})` },
            { label: '日線日期', val: it.asof },
            { label: '收盤價', val: f.close },
            { label: '1D / 5D / 20D', val: `${f.chg_1d_pct ?? '—'}% / ${f.chg_5d_pct ?? '—'}% / ${f.chg_20d_pct ?? '—'}%` },
            { label: 'RSI14', val: f.rsi14 },
            { label: '趨勢', val: f.trend },
            { label: '形態警示', val: als || '無' },
          ]}
        />
      )
    }
    const alerted = items.filter((x) => (x.alerts || []).length > 0)
    const up = items.filter((x) => x.features?.trend === 'UP').length
    const down = items.filter((x) => x.features?.trend === 'DOWN').length
    return (
      <div className="tool-summary-body">
        <KvItems
          items={[
            { label: '資料日期', val: s.as_of_date },
            { label: '掃描檔數', val: `${items.length} 檔` },
            { label: '趨勢分佈', val: `${up} 多 / ${down} 空 / ${items.length - up - down} 盤整` },
            { label: '有形態警示', val: alerted.length > 0 ? alerted.map((x) => `${x.symbol}(${x.alerts.map((a) => a.code).join(',')})`).join(' · ') : '無' },
          ]}
        />
      </div>
    )
  }

  if (name === 'get_kline_analogs') {
    if (!s.available) return <p className="muted" style={{ margin: 0 }}>{s.reason || '無相似歷史窗口'}</p>
    return (
      <div className="tool-summary-body">
        <KvItems
          items={[
            { label: '相似樣本', val: `${s.sample_count} 次${s.low_sample_warning ? '（樣本偏少）' : ''}` },
            { label: '1D / 3D / 5D 平均', val: `${s.avg_1d_pct}% / ${s.avg_3d_pct}% / ${s.avg_5d_pct}%` },
            { label: '3D / 5D 勝率', val: `${s.win_rate_3d_pct}% / ${s.win_rate_5d_pct}%` },
            { label: '最差 5D 回撤 (MAE)', val: `${s.worst_mae_5d_pct}%` },
          ]}
        />
      </div>
    )
  }

  if (name === 'get_event_analogs') {
    if (!s.available) return <p className="muted" style={{ margin: 0 }}>過去未找到匹配的同類新聞或尚未有完整收盤報酬</p>
    return (
      <div className="tool-summary-body">
        <KvItems
          items={[
            { label: '同類新聞數', val: `${s.sample_count} 則${s.low_sample_warning ? '（樣本偏少）' : ''}` },
            { label: 'T+1 平均', val: s.avg_1d_pct != null ? `${s.avg_1d_pct}%` : null },
            { label: 'T+3 平均 / 勝率', val: s.avg_3d_pct != null ? `${s.avg_3d_pct}% (${s.win_rate_3d_pct}%)` : null },
            { label: 'T+5 平均', val: s.avg_5d_pct != null ? `${s.avg_5d_pct}%` : null },
          ]}
        />
        {(s.matches || []).length > 0 && (
          <div className="tool-mini-list" style={{ marginTop: 4 }}>
            {s.matches.slice(0, 3).map((m) => (
              <div key={m.news_id} className="tool-mini-row">
                <span className="muted">{m.anchor_date}</span>
                <span>{m.title}</span>
                <code>1D {m.ret_1d_pct}% · 3D {m.ret_3d_pct ?? '—'}%</code>
              </div>
            ))}
          </div>
        )}
      </div>
    )
  }

  if (name === 'get_macro_calendar') {
    const evs = s.events || []
    return (
      <div className="tool-summary-body">
        <p style={{ margin: '0 0 4px' }}>{show(s.warning_zh)}</p>
        {evs.length > 0 && (
          <div className="tool-mini-list">
            {evs.slice(0, 5).map((ev) => (
              <span key={`${ev.event}-${ev.time_utc}`} className={`chip ${ev.impact === 'HIGH' ? 'cl-waiting' : 'cl-locked'}`}>
                {ev.event} · {ev.time_taipei} ({ev.hours_until}h)
              </span>
            ))}
          </div>
        )}
      </div>
    )
  }

  if (name === 'get_past_decisions') {
    const runs = Array.isArray(s) ? s : (s.runs || [])
    const sm = Array.isArray(s) ? null : s.summary
    return (
      <div className="tool-summary-body">
        {sm && (
          <KvItems
            items={[
              { label: '參考筆數', val: `${sm.runs_loaded} 筆` },
              { label: '已評分買進', val: sm.scored_buys },
              { label: '買進勝率', val: sm.buy_win_rate_pct != null ? `${sm.buy_win_rate_pct}%` : '—' },
              { label: '成功避險 / 錯失', val: `${sm.good_avoids} / ${sm.missed_opportunities}` },
            ]}
          />
        )}
        {runs.length > 0 && (
          <div className="tool-mini-list" style={{ marginTop: 4 }}>
            {runs.slice(0, 4).flatMap((r) =>
              (r.decisions || []).map((dec, idx) => {
                const [vLab, vCls] = VERDICT_LABEL[dec.verdict] || [dec.verdict || r.status, 'cl-locked']
                return (
                  <span key={`${r.research_id}-${idx}`} className={`chip ${vCls}`}>
                    {dec.symbol} {dec.action} · T+3 {dec.realized_3d_pct != null ? `${dec.realized_3d_pct}%` : '—'} ({vLab})
                  </span>
                )
              }),
            )}
          </div>
        )}
      </div>
    )
  }

  if (name === 'get_quote') {
    if (!s.available) return <p className="muted" style={{ margin: 0 }}>無法取得即時報價：{show(s.unavailable_reason)}</p>
    return (
      <KvItems
        items={[
          { label: '標的', val: s.symbol },
          { label: 'Bid / Ask', val: `${s.bid} / ${s.ask}` },
          { label: '價差', val: s.spread_bps != null ? `${s.spread_bps} bps` : null },
          { label: '來源', val: s.source },
        ]}
      />
    )
  }

  if (name === 'search_news' && Array.isArray(s)) {
    if (s.length === 0) return <p className="muted" style={{ margin: 0 }}>沒有找到符合條件的歷史新聞</p>
    return (
      <div className="tool-mini-list">
        {s.slice(0, 5).map((n) => (
          <div key={n.id} className="tool-mini-row">
            <span className="muted">{formatTaipei(n.published_utc)}</span>
            <span className="chip">{n.source}</span>
            <span>{n.title}</span>
          </div>
        ))}
        {s.length > 5 && <span className="muted">…共 {s.length} 則新聞</span>}
      </div>
    )
  }

  if (name === 'get_holdings') {
    const vals = s.values || s.account_values || {}
    const pos = s.positions || s.rows?.filter((r) => r.symbol !== 'CASH') || []
    return (
      <div className="tool-summary-body">
        <KvItems
          items={[
            { label: '來源', val: s.source },
            { label: '總淨值 (USD)', val: vals.NetLiquidation ? num(vals.NetLiquidation) : null },
            { label: '可用資金 (USD)', val: vals.AvailableFunds ? num(vals.AvailableFunds) : null },
            { label: '持倉檔數', val: `${pos.length} 檔` },
          ]}
        />
        {pos.length > 0 && (
          <div className="tool-mini-list" style={{ marginTop: 4 }}>
            {pos.map((p) => (
              <span key={p.symbol} className="chip metric-pill">
                {p.symbol} {num(p.quantity)} 股
              </span>
            ))}
          </div>
        )}
      </div>
    )
  }

  if (name === 'get_bars') {
    const bars = s.bars || []
    if (!bars.length) return <p className="muted" style={{ margin: 0 }}>{show(s.reason || '無 K 棒資料')}</p>
    const last = bars[bars.length - 1]
    return (
      <KvItems
        items={[
          { label: '標的 / 週期', val: `${s.symbol} (${s.timeframe})` },
          { label: 'K 棒數量', val: `${bars.length} 根` },
          { label: '最新時間', val: last.date || formatTaipei(last.bar_utc) },
          { label: '最新收盤', val: last.close },
        ]}
      />
    )
  }

  if (name === 'get_extended_session_move') {
    if (!s.available) return <p className="muted" style={{ margin: 0 }}>{show(s.reason || '無盤前盤後報價')}</p>
    const sessMap = { PRE_MARKET: '盤前', AFTER_HOURS: '盤後', RTH: '盤中', EXTENDED: '延伸時段' }
    const gapSigned = signed(s.gap_pct)
    const gapVal = s.gap_pct != null
      ? `${gapSigned === '—' ? gapSigned : `${gapSigned}%`} (${s.gap_signal || ''})`
      : null
    const u = s.underlying
    const uGapSigned = u?.available ? signed(u.gap_pct) : null
    return (
      <div className="tool-summary-body">
        <KvItems
          items={[
            { label: '標的 / 時段', val: `${s.symbol} (${sessMap[s.session_label] || s.session_label})` },
            { label: '延伸參考價', val: s.extended_price },
            { label: '前次盤中收盤', val: s.prev_rth_close },
            { label: '跳空幅度', val: gapVal },
            { label: '時段成交量', val: s.extended_volume != null ? num(s.extended_volume) : null },
            u?.available
              ? { label: `基準 ${u.symbol} 跳空`, val: uGapSigned === '—' ? uGapSigned : `${uGapSigned}%` }
              : null,
          ]}
        />
        {s.execution_warning_zh && <p className="muted" style={{ margin: '4px 0 0' }}>{s.execution_warning_zh}</p>}
      </div>
    )
  }

  if (name === 'get_options_sentiment') {
    if (!s.available) return <p className="muted" style={{ margin: 0 }}>{show(s.reason || '無法取得選擇權鏈資料')}</p>
    const sentMap = {
      FEAR_PUT_HEAVY: ['避險看空偏重 (Put 偏高)', 'cl-blocked'],
      GREED_CALL_HEAVY: ['追多偏熱 (Call 偏高)', 'cl-done'],
      NEUTRAL: ['多空均衡', 'cl-locked'],
      UNKNOWN: ['情緒未知', 'cl-locked'],
    }
    const [sLabel, sCls] = sentMap[s.sentiment_label] || [show(s.sentiment_label), 'cl-locked']
    return (
      <div className="tool-summary-body">
        <div className="tool-mini-list" style={{ marginBottom: 4 }}>
          <span className={`chip ${sCls}`}>{s.underlying} · {sLabel}</span>
          {s.iv_state && <span className="chip metric-pill">IV 狀態：{s.iv_state}</span>}
        </div>
        <KvItems
          items={[
            { label: 'P/C 成交量比', val: s.put_call_vol_ratio },
            { label: 'P/C 未平倉比', val: s.oi_available ? s.put_call_oi_ratio : '盤前未更新' },
            { label: 'ATM 隱含波動率', val: s.atm_iv_pct != null ? `${s.atm_iv_pct}%` : null },
            { label: '20 日歷史波動率', val: s.hv20_pct != null ? `${s.hv20_pct}%` : null },
            { label: 'IV / HV20 倍數', val: s.iv_hv_ratio },
          ]}
        />
      </div>
    )
  }

  if (name === 'get_sector_rs_and_cot') {
    const rs = s.sector_rs || {}
    const cot = s.cftc_cot || {}
    const crowdZh = {
      CROWDED_LONG: '過度擁擠',
      ELEVATED_LONG: '多單偏高',
      WASHED_OUT: '籌碼洗清',
      LIGHT_LONG: '多單偏輕',
      NEUTRAL: '中性',
    }
    return (
      <div className="tool-summary-body">
        {rs.available && (
          <div className="tool-mini-list" style={{ marginBottom: 4 }}>
            {(rs.leaders || []).slice(0, 3).map((r) => {
              const rsVal = signed(r.rs_20d_pct)
              return (
                <span key={`lead-${r.theme}`} className="chip cl-done">
                  領漲 {r.theme} ({r.symbol}) · RS 20D {rsVal === '—' ? rsVal : `${rsVal}%`}
                </span>
              )
            })}
            {(rs.laggards || []).slice(-2).map((r) => {
              const rsVal = signed(r.rs_20d_pct)
              return (
                <span key={`lag-${r.theme}`} className="chip cl-blocked">
                  落後 {r.theme} ({r.symbol}) · RS 20D {rsVal === '—' ? rsVal : `${rsVal}%`}
                </span>
              )
            })}
          </div>
        )}
        {cot.available && (
          <KvItems
            items={[
              cot.gold
                ? {
                    label: `CFTC 黃金淨多 (${cot.gold.report_date})`,
                    val: `${num(cot.gold.mm_net_long)} 口 · 52W ${cot.gold.percentile_52w}% (${crowdZh[cot.gold.crowding_state] || cot.gold.crowding_state})`,
                  }
                : null,
              cot.silver
                ? {
                    label: `CFTC 白銀淨多 (${cot.silver.report_date})`,
                    val: `${num(cot.silver.mm_net_long)} 口 · 52W ${cot.silver.percentile_52w}% (${crowdZh[cot.silver.crowding_state] || cot.silver.crowding_state})`,
                  }
                : null,
            ]}
          />
        )}
      </div>
    )
  }

  if (name === 'set_kline_watch') {
    return (
      <div className="tool-summary-body">
        <KvItems
          items={[
            { label: '標的', val: s.symbol },
            { label: '週期', val: s.timeframe },
            { label: '條件', val: s.condition },
            { label: '目標價', val: s.target_price != null ? num(s.target_price) : null },
            { label: '漲跌幅門檻', val: s.target_pct != null ? `${s.target_pct}%` : null },
            { label: '最小量比', val: Number(s.min_vol_ratio || 0) > 0 ? `${s.min_vol_ratio}x` : null },
            { label: '狀態', val: s.status },
            { label: '到期', val: formatTaipei(s.expires_utc) },
          ]}
        />
        {s.note && <p className="muted" style={{ margin: '4px 0 0' }}>備註：{s.note}</p>}
      </div>
    )
  }

  if (name === 'list_kline_watches') {
    const ws = s.items || []
    return ws.length ? (
      <div className="tool-mini-list">
        {ws.map((w) => (
          <span key={w.watch_id} className="chip cl-waiting">
            {w.symbol} [{w.timeframe}] {w.condition}
            {w.target_price != null ? ` ${num(w.target_price)}` : w.target_pct != null ? ` ${w.target_pct}%` : ''}
          </span>
        ))}
      </div>
    ) : (
      <p className="muted" style={{ margin: 0 }}>目前無進行中的 K 線追蹤器。</p>
    )
  }

  return <p className="muted" style={{ margin: 0 }}>{show(tc.result_summary)}</p>
}

const TRIGGER_LABELS = {
  NEWS: '新聞即時觸發',
  KLINE_ALERT: 'K 線形態警示',
  MTF_SETUP: '多週期 20MA 共振',
  KLINE_WATCH: 'AI K 線追蹤觸發',
  REVALIDATE_RTH: '開盤再驗證',
  POSITION_EXIT: '停損／到期出場',
  LEGACY_BATCH: '批次研究紀錄',
}

const OUTCOME_BADGE = {
  RUNNING: ['執行中', 'cl-waiting'],
  BUY: ['提案買入', 'cl-done'],
  SELL: ['提案賣出', 'cl-waiting'],
  HOLD: ['觀望 HOLD', 'cl-locked'],
  INSUFFICIENT_DATA: ['資料不足', 'cl-waiting'],
  STALE_DATA: ['行情過期', 'cl-waiting'],
  TIMEOUT: ['研究逾時', 'cl-blocked'],
  INTERRUPTED: ['中斷回收', 'cl-locked'],
  FAILED: ['執行失敗', 'cl-blocked'],
}

const ORDER_BADGE = {
  PENDING_SEND: ['待送出', 'cl-waiting'],
  PRE_SUBMITTED: ['已送出 (PreSubmitted)', 'cl-waiting'],
  SUBMITTED: ['已送出 (待成交)', 'cl-waiting'],
  PARTIALLY_FILLED: ['部分成交', 'warn'],
  FILLED: ['完全成交', 'cl-done'],
  PENDING_RECONCILE: ['待核對 (斷線不明)', 'cl-blocked'],
  RECONCILE_NOT_FOUND: ['對帳無委託', 'cl-locked'],
  CANCELLED: ['已撤單', 'cl-locked'],
  REJECTED: ['遭拒絕', 'cl-blocked'],
  BLOCKED: ['風控/開關攔截', 'cl-blocked'],
}

const RISK_STATUS_META = {
  APPROVED: ['放行送單', 'cl-done'],
  HOLD_NO_ORDER: ['AI 觀望（未要求下單）', 'cl-locked'],
  DEFERRED: ['暫緩至開盤再驗證', 'cl-waiting'],
  EXPIRED: ['提案逾時作廢', 'cl-waiting'],
  REJECTED: ['風控攔截（禁止送單）', 'cl-blocked'],
  BLOCKED: ['安全開關／模式攔截', 'cl-blocked'],
  DUPLICATE: ['重複事件已略過', 'cl-locked'],
  REPLAY_LOG_ONLY: ['回放模式僅紀錄', 'cl-locked'],
}

const RISK_POLICY_META = {
  INTRADAY_LMT: '盤中即時限價單 (LMT/DAY)',
  EXTENDED_LMT: '盤前盤後限價單',
  NEXT_SESSION_MOO: '次日開盤市價單 (MKT/OPG)',
  MOO_NEXT_OPEN: '次日開盤市價單 (MKT/OPG)',
  NONE: '無需下單',
}

const ACTION_META = {
  BUY: ['提案買入 BUY', 'cl-done'],
  SELL: ['提案賣出 SELL', 'cl-waiting'],
  HOLD: ['觀望 HOLD', 'cl-locked'],
}

function summarizeRun(r) {
  const decs = r.decisions || []
  if (r.status === 'RUNNING') {
    return r.target_symbols?.length
      ? `AI 研究進行中（${r.target_symbols.join(' / ')}）…`
      : 'AI 研究進行中…'
  }
  if (r.status === 'FAILED') return '研究失敗'
  if (r.status === 'TIMEOUT') return '研究逾時'
  if (r.status === 'INTERRUPTED') return '中斷自動回收'
  if (r.status === 'INSUFFICIENT_DATA') return '資料不足，不交易'
  if (r.status === 'STALE_DATA') return '行情過期，不交易'
  if (decs.length > 0) {
    return decs.map((d) => `${d.symbol} ${d.action}${d.size_pct ? ` ${d.size_pct}%` : ''}`).join(' · ')
  }
  return '觀望 HOLD（無交易提案）'
}

function ThoughtNode({ icon, tone, title, meta, badges, defaultOpen = false, muted = false, children }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className={`tc-node ${muted ? 'tc-muted' : ''}`}>
      <div className="tc-rail">
        <span className={`tc-dot tc-${tone}`}>{icon}</span>
        <span className="tc-line" />
      </div>
      <div className="tc-body">
        <button
          type="button"
          className="tc-head"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
        >
          <div className="tc-head-left">
            <span className="tc-title">{title}</span>
            {badges}
          </div>
          <div className="tc-head-right">
            {meta && <span className="muted">{meta}</span>}
            <span className="tc-chevron">{open ? '▾ 收合' : '▸ 展開'}</span>
          </div>
        </button>
        {open && <div className="tc-content">{children}</div>}
      </div>
    </div>
  )
}

function ExecutionConsequenceGate({ d }) {
  const orders = d.orders || []
  const risks = d.risk_checks || []

  if (orders.length > 0) {
    return (
      <div className="gate-card gate-active">
        <div className="gate-head">
          <span className="gate-tag">執行閘門與成交結果 (Doing)</span>
          <span className="muted">獨立於 AI 思考；僅由風控引擎放行至 IBKR Paper 4002</span>
        </div>
        {orders.map((o) => {
          const st = ORDER_BADGE[o.status] || [o.status, 'cl-locked']
          return (
            <div key={o.order_ref} className="gate-order-row">
              <div className="gate-order-main">
                <b>{o.symbol} {o.action} {num(o.quantity)} 股</b>
                <span className="chip">{o.order_type}/{o.tif}</span>
                <span className={`chip ${st[1]}`}>{st[0]}</span>
                <span className="muted">已成 {num(o.filled_qty)} / 剩餘 {num(o.remaining_qty)}</span>
              </div>
              <div className="gate-prices">
                <span>決策參考價：<b>{num(o.decision_ref_price)}</b></span>
                <span>保護限價：<b>{num(o.limit_price)}</b></span>
                <span>實際成交均價：<b>{num(o.avg_fill_price)}</b></span>
              </div>
            </div>
          )
        })}
      </div>
    )
  }

  const deferred = risks.find((rk) => rk.decision_status === 'DEFERRED')
  const rejected = risks.find((rk) => !rk.approved && rk.decision_status !== 'HOLD_NO_ORDER')
  let summaryText = '未進入下單流程（AI 未提出 BUY/SELL 提案，或屬歷史記錄未經自動送單閘門）。'
  let gateTone = 'gate-neutral'
  if (deferred) {
    summaryText = `已排程於美股開盤再驗證：${(deferred.reasons || []).join('; ')}`
    gateTone = 'gate-warn'
  } else if (rejected) {
    summaryText = `風控攔截，未送單：${(rejected.reasons || []).join('; ')}`
    gateTone = 'gate-blocked'
  }

  return (
    <div className={`gate-card ${gateTone}`}>
      <div className="gate-head">
        <span className="gate-tag">執行閘門結果 (Doing)</span>
        <span className="chip cl-locked">無外部送單</span>
      </div>
      <p className="gate-summary">{summaryText}</p>
    </div>
  )
}

function DetailPanel({ researchId, onLocateChart, autoRefresh = true }) {
  const detailUrl = researchId ? `/api/desk/decisions/${encodeURIComponent(researchId)}` : null
  const [pollMs, setPollMs] = useState(0)
  const detail = useFetch(detailUrl, { pollMs, enabled: Boolean(autoRefresh && detailUrl) })
  const [showReasoning, setShowReasoning] = useState(false)
  const [expandedTool, setExpandedTool] = useState(null)

  const d = detail.data
  // pollMs depends on the fetched detail, which useFetch needs as input:
  // adjust it during render (React's derived-state pattern), not in an effect.
  const nextPollMs = detailPollMs(d)
  if (nextPollMs !== pollMs) setPollMs(nextPollMs)

  if (!researchId) {
    return (
      <section className="card">
        <p className="muted">請從上方「行動稽核」列表點選一筆決策，檢視決策結論、證據標籤與思維鏈軌跡。</p>
      </section>
    )
  }

  const isNotFound = detail.status === 404 || (typeof detail.error === 'string' && /^HTTP 404\b/.test(detail.error))
  const detailRes = isNotFound ? { ...detail, error: '找不到這筆決策' } : detail

  const decs = d?.decisions || []
  // Symbols held when this research ran: a HOLD on them means "keep the position", not "stay out".
  const heldSyms = new Set(
    (d?.holdings_snapshot?.positions || [])
      .filter((p) => Number(p.quantity) > 0)
      .map((p) => String(p.symbol || '').toUpperCase()),
  )
  const primaryDec = decs[0] || null
  const heroSymbol = primaryDec?.symbol || d?.target_symbols?.[0] || ''
  const toolCalls = d?.tool_calls || []
  const risks = d?.risk_checks || []
  const orders = d?.orders || []
  const latency = d?.latency || {}

  const heroStatus = d?.status || 'OK'
  const heroTone = heroStatus === 'FAILED' || heroStatus === 'TIMEOUT'
    ? 'hero-bad'
    : primaryDec?.action === 'BUY'
      ? 'hero-buy'
      : primaryDec?.action === 'SELL'
        ? 'hero-sell'
        : 'hero-hold'

  return (
    <section className="card">
      <div className="card-head">
        <h2>決策詳情與思維鏈稽核</h2>
        <div className="controls">
          <span className="muted"><code>{researchId}</code></span>
          {nextPollMs === 30000 && (
            <span className="chip cl-waiting" role="status">待核對 — 每 30 秒檢查</span>
          )}
          {(detail.pollMs > 0 || detail.stale) && <SyncStatus res={detail} />}
          {heroSymbol && (
            <button
              onClick={() => onLocateChart({
                symbol: heroSymbol,
                focusTimeUtc: d?.completed_utc || d?.started_utc,
                researchId: d?.research_id,
              })}
            >
              在 K 線圖定位 ({heroSymbol})
            </button>
          )}
          <button onClick={() => detail.reload()} disabled={detail.loading || detail.manual}>重新整理</button>
        </div>
      </div>

      <StateBlock res={detailRes} errorText={isNotFound ? '' : '無法載入決策詳情'}>
        {d && (
          <div className="audit-detail">
          {/* 1. Explainable Rationale Hero (Top Priority) */}
          <div className={`decision-hero ${heroTone}`}>
            <div className="hero-top">
              <div className="hero-title-row">
                <span className="hero-action-badge">
                  {d.status === 'RUNNING'
                    ? '● AI 研究執行中…'
                    : primaryDec
                      ? `${primaryDec.action} ${primaryDec.symbol}${primaryDec.size_pct ? ` · ${primaryDec.size_pct}%` : ''}`
                      : d.status === 'OK'
                        ? 'HOLD 觀望'
                        : d.status}
                </span>
                <span className="chip">{TRIGGER_LABELS[d.trigger_type] || d.trigger_type}</span>
                <span className="muted">模型：<code>{show(d.model)}</code> ({show(d.prompt_version)})</span>
                {d.is_replay && <span className="chip warn">歷史回放</span>}
              </div>
              <div className="hero-time muted">
                決策時間：{formatTaipei(d.completed_utc || d.started_utc)}
              </div>
            </div>

            {decs.length > 0 ? (
              <div className="hero-proposals">
                {decs.map((dec, idx) => (
                  <div key={`${dec.symbol}-${idx}`} className="proposal-block">
                    <div className="proposal-metrics">
                      {decs.length > 1 && (
                        <button
                          type="button"
                          className="link-btn"
                          onClick={() => onLocateChart({
                            symbol: dec.symbol,
                            focusTimeUtc: d.completed_utc || d.started_utc,
                            researchId: d.research_id,
                          })}
                        >
                          <b>{dec.symbol} {dec.action} {dec.size_pct}%</b>
                        </button>
                      )}
                      <span className="metric-pill">信心 {asPercent(dec.conviction)}</span>
                      <span className="metric-pill">預計持有 {show(dec.holding_days)} 交易日</span>
                      <span className="metric-pill">參考停損 {pct(dec.stop_pct)}</span>
                    </div>

                    <p className="hero-rationale">{show(dec.rationale)}</p>

                    {(dec.evidence || []).length > 0 && (
                      <div className="citation-row">
                        <span className="muted">引用證據：</span>
                        {dec.evidence.map((ev) => (
                          <span key={ev} className="citation-pill">{ev}</span>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <p className="hero-rationale">
                {show(d.no_trade_reason || (d.errors?.length ? d.errors.join('; ') : '本次評估未提出交易方向，維持空手/觀望。'))}
              </p>
            )}

            {d.market_view && (
              <div className="reasoning-box">
                <button
                  type="button"
                  className="reasoning-toggle"
                  onClick={() => setShowReasoning((v) => !v)}
                >
                  <span>{showReasoning ? '▾' : '▸'} AI 市場脈絡與推理摘要 (Market View / Reasoning)</span>
                </button>
                {showReasoning && <p className="reasoning-text">{d.market_view}</p>}
              </div>
            )}
          </div>

          {/* 2. Visually Separated Doing / Execution Gate */}
          <ExecutionConsequenceGate d={d} />

          {/* 3. Ant Design X ThoughtChain + Vercel ChainOfThought Audit Trail */}
          <div className="thought-chain-wrap">
            <h3 className="tc-section-title">完整稽核思維鏈 (ThoughtChain Audit Trail)</h3>

            <ThoughtNode
              icon="✓"
              tone="done"
              title="1. 觸發事件與各段延遲"
              meta={`${TRIGGER_LABELS[d.trigger_type] || d.trigger_type} · ${show(d.trigger_source)}`}
              defaultOpen={false}
              badges={
                <span className="tc-inline-summary">
                  開始 {formatTaipei(latency.research_started_utc)} → 決策 {formatTaipei(latency.decision_utc)}
                </span>
              }
            >
              <p className="muted">{show(d.event?.headline)}</p>
              <div className="desk-latency-grid">
                <div><span className="muted">發布時間：</span>{formatTaipei(latency.published_utc)}</div>
                <div><span className="muted">收到時間：</span>{formatTaipei(latency.received_utc)}</div>
                <div><span className="muted">研究開始：</span>{formatTaipei(latency.research_started_utc)}</div>
                <div><span className="muted">決策完成：</span>{formatTaipei(latency.decision_utc)}</div>
                <div><span className="muted">送單時間：</span>{formatTaipei(latency.order_sent_utc)}</div>
                <div><span className="muted">Broker 確認：</span>{formatTaipei(latency.broker_ack_utc)}</div>
              </div>
            </ThoughtNode>

            <ThoughtNode
              icon={toolCalls.length > 0 ? '✓' : '–'}
              tone={toolCalls.length > 0 ? 'done' : 'skip'}
              muted={toolCalls.length === 0}
              title={`2. AI 工具查詢過程與結果 (${toolCalls.length} 次)`}
              defaultOpen={toolCalls.length > 0}
              badges={
                toolCalls.length > 0 && (
                  <span className="tc-pills">
                    {toolCalls.map((tc) => (
                      <span key={`${tc.step}-${tc.tool_name}`} className="chip tool-pill">
                        {TOOL_META[tc.tool_name]?.short || tc.tool_name}
                      </span>
                    ))}
                  </span>
                )
              }
            >
              {toolCalls.length === 0 ? (
                <p className="muted">此筆研究未額外呼叫工具（僅依預載快照直接判定）。</p>
              ) : (
                <div className="tool-trace-list">
                  {toolCalls.map((tc) => {
                    const meta = TOOL_META[tc.tool_name] || { title: tc.tool_name, short: tc.tool_name }
                    const isOpen = expandedTool === tc.step
                    return (
                      <div key={`${tc.step}-${tc.tool_name}`} className="tool-trace-card">
                        <div className="tool-trace-head">
                          <div className="tool-trace-title">
                            <span className="chip">{`步驟 #${tc.step}`}</span>
                            <b>{meta.title}</b>
                            <code className="muted" style={{ fontSize: 11 }}>{tc.tool_name}</code>
                            <span className="chip">{formatToolArgs(tc.tool_name, tc.args)}</span>
                          </div>
                          <div className="tool-trace-meta">
                            <span className={`chip ${tc.status === 'OK' ? 'cl-done' : 'cl-blocked'}`}>
                              {tc.status} · {num(tc.duration_ms)}ms
                            </span>
                            <button
                              type="button"
                              className="link-btn"
                              onClick={() => setExpandedTool(isOpen ? null : tc.step)}
                            >
                              {isOpen ? '收合原始 JSON' : '原始 JSON'}
                            </button>
                          </div>
                        </div>
                        {tc.why && (
                          <div className="tool-trace-why">
                            <span className="muted">AI 查詢目的：</span>{tc.why}
                          </div>
                        )}
                        <div className="tool-trace-result">
                          <ToolSnapshotSummary tc={tc} />
                        </div>
                        {isOpen && (
                          <pre className="snapshot-box" style={{ marginTop: 6 }}>
                            {JSON.stringify(tc.result_snapshot, null, 2)}
                          </pre>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </ThoughtNode>

            {(() => {
              const nApproved = risks.filter((r) => r.approved).length
              const nHold = risks.filter((r) => r.decision_status === 'HOLD_NO_ORDER').length
              const nDeferred = risks.filter((r) => r.decision_status === 'DEFERRED').length
              const nBlocked = risks.length - nApproved - nHold - nDeferred
              const rIcon = risks.length === 0 ? '–' : nApproved > 0 ? '✓' : nBlocked > 0 ? '✕' : nDeferred > 0 ? '●' : '–'
              const rTone = risks.length === 0 ? 'skip' : nApproved > 0 ? 'done' : nBlocked > 0 ? 'bad' : nDeferred > 0 ? 'active' : 'skip'
              return (
                <ThoughtNode
                  icon={rIcon}
                  tone={rTone}
                  muted={risks.length === 0 || (nApproved === 0 && nBlocked === 0 && nDeferred === 0)}
                  title={`3. 獨立風控閘門 (${risks.length} 筆檢查)`}
                  defaultOpen={risks.length > 0}
                  badges={
                    risks.length > 0 && (
                      <span className="tc-pills">
                        {nApproved > 0 && <span className="chip cl-done">放行 {nApproved} 筆</span>}
                        {nBlocked > 0 && <span className="chip cl-blocked">攔截 {nBlocked} 筆</span>}
                        {nDeferred > 0 && <span className="chip cl-waiting">暫緩 {nDeferred} 筆</span>}
                        {nHold > 0 && <span className="chip cl-locked">觀望不送單 {nHold} 筆</span>}
                      </span>
                    )
                  }
                >
                  {risks.length === 0 ? (
                    <p className="muted">未進入下單風控（HOLD／資料不足／失敗／歷史紀錄）。</p>
                  ) : (
                    <>
                      <p className="muted" style={{ margin: '0 0 8px' }}>
                        獨立程式把關（AI 無法直接下單）：逐筆核對帳號權限、即時報價時效（≤15秒）、買賣價差（≤50bps）與單檔 25% 資金上限，全部通過才會交給 IBKR Paper 送單。
                      </p>
                      <div className="tool-trace-list">
                        {risks.map((rk) => {
                          const held = rk.action === 'HOLD' && heldSyms.has(String(rk.symbol || '').toUpperCase())
                          const [actLab, actCls] = held
                            ? ['續抱 HOLD（持有中）', 'cl-locked']
                            : ACTION_META[rk.action] || [rk.action, 'cl-locked']
                          const [stLab, stCls] =
                            held && rk.decision_status === 'HOLD_NO_ORDER'
                              ? ['AI 續抱（持有中，未要求下單）', 'cl-locked']
                              : RISK_STATUS_META[rk.decision_status] || [rk.decision_status, rk.approved ? 'cl-done' : 'cl-blocked']
                          const polLab = RISK_POLICY_META[rk.execution_policy] || rk.execution_policy
                          const q = rk.quote_snapshot && typeof rk.quote_snapshot === 'object' ? rk.quote_snapshot : null
                          const showMetrics = rk.action !== 'HOLD' || Number(rk.planned_qty) > 0 || rk.ref_price != null || q
                          const reasonText = (rk.reasons || []).join('；')
                          return (
                            <div key={rk.risk_id} className="tool-trace-card">
                              <div className="tool-trace-head">
                                <div className="tool-trace-title">
                                  <b>{rk.symbol}</b>
                                  <span className={`chip ${actCls}`}>{actLab}</span>
                                  <span className={`chip ${stCls}`}>{stLab}</span>
                                </div>
                                <div className="tool-trace-meta">
                                  <span className="muted">{polLab}</span>
                                </div>
                              </div>
                              {showMetrics && (
                                <KvItems
                                  items={[
                                    { label: '核准股數', val: `${num(rk.planned_qty)} 股` },
                                    { label: '決策參考價', val: rk.ref_price != null ? num(rk.ref_price) : null },
                                    { label: '保護限價', val: rk.limit_price != null ? num(rk.limit_price) : null },
                                    Number(rk.reserved_notional) > 0
                                      ? { label: '保留資金', val: `USD ${num(rk.reserved_notional)}` }
                                      : null,
                                    q?.bid != null && q?.ask != null
                                      ? { label: '即時 Bid / Ask', val: `${num(q.bid)} / ${num(q.ask)}` }
                                      : null,
                                    q?.spread_bps != null ? { label: '買賣價差', val: `${q.spread_bps} bps` } : null,
                                    q?.source ? { label: '報價來源', val: q.source } : null,
                                  ]}
                                />
                              )}
                              {reasonText && (
                                <p className="muted" style={{ margin: '4px 0 0' }}>
                                  <b>
                                    {rk.decision_status === 'HOLD_NO_ORDER' ? (held ? 'AI 續抱原因：' : 'AI 觀望原因：') : '判定說明：'}
                                  </b>
                                  {reasonText}
                                </p>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    </>
                  )}
                </ThoughtNode>
              )
            })()}

            <ThoughtNode
              icon={orders.length === 0 ? '–' : orders.some((o) => o.status === 'FILLED') ? '✓' : '●'}
              tone={orders.length === 0 ? 'skip' : orders.some((o) => o.status === 'FILLED') ? 'done' : 'active'}
              muted={orders.length === 0}
              title={`4. Paper 委託與逐筆成交 (${orders.length} 筆)`}
              defaultOpen={orders.length > 0}
            >
              {orders.length === 0 ? (
                <p className="muted">無送出訂單。</p>
              ) : (
                orders.map((o) => (
                  <div key={o.order_ref} className="order-card">
                    <p>
                      <b>{o.symbol} {o.action} {num(o.quantity)} 股</b> ({o.order_type}/{o.tif}) ·
                      狀態：<b>{o.status}</b> ·
                      已成 {num(o.filled_qty)} / 剩餘 {num(o.remaining_qty)} ·
                      決策參考價 <b>{num(o.decision_ref_price)}</b> ·
                      實際成交均價 <b>{num(o.avg_fill_price)}</b>
                    </p>
                    {o.messages?.length > 0 && <p className="muted">訊息：{o.messages.join(' | ')}</p>}
                    {o.fills?.length > 0 && (
                      <div className="scroll">
                        <table>
                          <thead>
                            <tr>
                              <th>Fill ID</th>
                              <th>成交時間 (台北)</th>
                              <th className="num">股數</th>
                              <th className="num">成交價</th>
                              <th className="num">累計 / 剩餘</th>
                              <th>交易所</th>
                            </tr>
                          </thead>
                          <tbody>
                            {o.fills.map((fl) => (
                              <tr key={fl.fill_id}>
                                <td><code>{fl.fill_id}</code></td>
                                <td>{formatTaipei(fl.fill_utc)}</td>
                                <td className="num">{num(fl.filled_qty)}</td>
                                <td className="num">{num(fl.fill_price)}</td>
                                <td className="num">{num(fl.cumulative_qty)} / {num(fl.remaining_qty)}</td>
                                <td>{show(fl.exchange)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                ))
              )}
            </ThoughtNode>

            <ThoughtNode
              icon="✓"
              tone="skip"
              muted
              title="5. 研究啟動當下凍結帳戶快照 (Point-in-Time)"
              meta={formatTaipei(d.as_of_utc)}
              defaultOpen={false}
            >
              <p className="muted">
                凍結於 {formatTaipei(d.as_of_utc)}，不隨今日持倉變動而改變：
              </p>
              <pre className="snapshot-box">{JSON.stringify(d.holdings_snapshot, null, 2)}</pre>
            </ThoughtNode>
          </div>
        </div>
        )}
      </StateBlock>
    </section>
  )
}

export default function DecisionsView({ selectedResearchId, onSelectResearchId, onLocateChart, autoRefresh = true, universe }) {
  const [date, setDate] = useState('')
  const [symbol, setSymbol] = useState('')
  const [triggerType, setTriggerType] = useState('')
  const [outcome, setOutcome] = useState('')

  const etfs = Array.isArray(universe?.data?.etfs) ? universe.data.etfs.map((e) => e.symbol) : []

  const qs = new URLSearchParams()
  if (date) qs.set('date', date)
  if (symbol) qs.set('symbol', symbol)
  if (triggerType) qs.set('trigger_type', triggerType)
  if (outcome) qs.set('outcome', outcome)
  const listUrl = `/api/desk/decisions${qs.toString() ? `?${qs.toString()}` : ''}`

  const list = useFetch(listUrl, { pollMs: 8000, enabled: autoRefresh })
  const listMissing = list.data != null && !Array.isArray(list.data.items)
  const items = Array.isArray(list.data?.items) ? list.data.items : []
  const topId = items.length > 0 ? items[0].research_id : null
  const activeId = selectedResearchId || null

  const [seenTop, setSeenTop] = useState({ url: listUrl, id: null })
  const seenTopId = seenTop.url === listUrl ? seenTop.id : null
  const autoSelectedRef = useRef(false)

  useEffect(() => {
    if (selectedResearchId) {
      autoSelectedRef.current = true
      return
    }
    if (!autoSelectedRef.current && topId) {
      autoSelectedRef.current = true
      onSelectResearchId?.(topId)
    }
  }, [selectedResearchId, topId, onSelectResearchId])

  useEffect(() => {
    if (seenTopId === null && topId) {
      setSeenTop({ url: listUrl, id: topId })
    }
  }, [listUrl, seenTopId, topId])

  const arrivals = countArrivals(items, seenTopId)
  const handleJumpArrivals = () => {
    if (!topId) return
    onSelectResearchId?.(topId)
    setSeenTop({ url: listUrl, id: topId })
  }
  const handleSelectRow = (id) => {
    onSelectResearchId?.(id)
    if (id === topId) setSeenTop({ url: listUrl, id: topId })
  }

  const listRes = listMissing
    ? { ...list, data: null, loading: false, error: '資料缺少此欄位' }
    : list

  const extra = (
    <>
      <label>
        日期 <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
      </label>
      <label>
        ETF{' '}
        <select value={symbol} onChange={(e) => setSymbol(e.target.value)}>
          <option value="">全部</option>
          {etfs.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </label>
      <label>
        觸發來源{' '}
        <select value={triggerType} onChange={(e) => setTriggerType(e.target.value)}>
          <option value="">全部</option>
          <option value="NEWS">新聞即時觸發</option>
          <option value="KLINE_ALERT">K 線形態警示</option>
          <option value="MTF_SETUP">多週期 20MA 共振</option>
          <option value="KLINE_WATCH">AI K 線追蹤觸發</option>
          <option value="REVALIDATE_RTH">開盤再驗證</option>
          <option value="POSITION_EXIT">停損／到期出場</option>
          <option value="LEGACY_BATCH">批次研究紀錄</option>
        </select>
      </label>
      <label>
        結果{' '}
        <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
          <option value="">全部</option>
          <option value="RUNNING">執行中 (RUNNING)</option>
          <option value="BUY">BUY</option>
          <option value="SELL">SELL</option>
          <option value="HOLD">HOLD</option>
          <option value="INSUFFICIENT_DATA">INSUFFICIENT_DATA</option>
          <option value="STALE_DATA">STALE_DATA</option>
          <option value="TIMEOUT">TIMEOUT</option>
          <option value="FAILED">FAILED</option>
        </select>
      </label>
    </>
  )

  return (
    <>
      <section className="card">
        <div className="card-head">
          <h2>行動稽核紀錄{Array.isArray(list.data?.items) ? ` (${items.length})` : ''}</h2>
          <div className="controls">
            {arrivals > 0 && (
              <button type="button" className="active-btn" onClick={handleJumpArrivals}>
                {arrivals} 筆新決策
              </button>
            )}
            {extra}
            <SyncStatus res={list} />
            <button onClick={() => list.reload()} disabled={list.loading || list.manual}>重新整理</button>
          </div>
        </div>
        <StateBlock
          res={listRes}
          isEmpty={list.data != null && !listMissing && items.length === 0}
          emptyText="目前沒有符合條件的決策"
          errorText={listMissing ? '' : '無法載入決策'}
        >
          <div className="scroll">
            <table className="wl">
              <thead>
                <tr>
                  <th className="nowrap">時間 (台北)</th>
                  <th>決策摘要</th>
                  <th className="center">觸發來源</th>
                  <th className="center">狀態</th>
                  <th className="num">工具查詢</th>
                  <th className="center">執行閘門</th>
                  <th className="center">檢視</th>
                </tr>
              </thead>
              <tbody>
                {items.map((r) => {
                  const isRunning = r.status === 'RUNNING'
                  const ob = isRunning
                    ? OUTCOME_BADGE.RUNNING
                    : (OUTCOME_BADGE[r.outcome] || [r.outcome, 'cl-locked'])
                  const isSel = activeId === r.research_id
                  return (
                    <tr
                      key={r.research_id}
                      className={isSel ? 'desk-row-selected' : undefined}
                      onClick={() => handleSelectRow(r.research_id)}
                      style={{ cursor: 'pointer' }}
                    >
                      <td className="nowrap">{formatTaipei(r.started_utc)}</td>
                      <td>
                        <div style={{ maxWidth: 560 }}>
                          <b>{summarizeRun(r)}</b>
                          {r.headline && <div className="muted clip" title={r.headline}>{r.headline}</div>}
                        </div>
                      </td>
                      <td className="center">
                        <span className="chip">{TRIGGER_LABELS[r.trigger_type] || r.trigger_type}</span>
                      </td>
                      <td className="center">
                        <span className={`chip ${ob[1]}`}>{ob[0]}</span>
                      </td>
                      <td className="num">{num(r.tool_call_count)} 次</td>
                      <td className="center">
                        {isRunning
                          ? '等待決策…'
                          : r.orders?.length
                            ? r.orders.map((o) => `${o.symbol} ${o.action} [${o.status}]`).join(', ')
                            : '無送單'}
                      </td>
                      <td className="center nowrap">
                        <button
                          type="button"
                          className="link-btn"
                          onClick={(e) => {
                            e.stopPropagation()
                            handleSelectRow(r.research_id)
                          }}
                        >
                          {isSel ? '檢視中' : '時間線詳情'}
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </StateBlock>
      </section>

      <DetailPanel
        key={activeId || 'none'}
        researchId={activeId}
        onLocateChart={onLocateChart}
        autoRefresh={autoRefresh}
      />
    </>
  )
}
