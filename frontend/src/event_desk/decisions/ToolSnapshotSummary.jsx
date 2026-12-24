import { num, pct, show, signed, formatTaipei } from '../../format.js'
import {
  BIAS_LABELS,
  CROWDING_LABELS,
  LIQUIDITY_FLAG_LABELS,
  LIQUIDITY_SESSION_LABELS,
  SENTIMENT_LABELS,
  SESSION_LABELS,
  VERDICT_LABELS,
  conditionLabel,
  watchTargetText,
} from '../../labels.js'
import Chip from '../../components/Chip.jsx'

export function KvItems({ items }) {
  const valid = (items || [])
    .map((x) => (Array.isArray(x) ? { label: x[0], val: x[1], tone: x[2] } : x))
    .filter((x) => x && x.val !== null && x.val !== undefined && x.val !== '')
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

const pctOrDash = (v) => {
  const s = signed(v)
  return s === '—' ? s : `${s}%`
}

const usdText = (v) => (num(v) === '—' ? null : `USD ${num(v)}`)
const bpsText = (v) => (num(v) === '—' ? null : `${num(v)} bps`)
const minutesText = (v) => (num(v) === '—' ? null : `${num(v)} 分`)
const flagsText = (flags) => (Array.isArray(flags) && flags.length
  ? flags.map((f) => LIQUIDITY_FLAG_LABELS[f] || String(f)).join('、')
  : '無')
const unavailable = (text) => <p className="muted tool-note">{show(text)}</p>

const TOOL_RENDERERS = {
  get_market_regime: (s) => (
    <div className="tool-summary-body">
      <KvItems items={[
        ['波動環境', s.regime || '—'],
        ['VIX', s.vix != null ? num(s.vix) : null],
        ['VIX/3M', s.vix_term_ratio != null ? `${num(s.vix_term_ratio)}${s.vix_term_state ? ` (${s.vix_term_state})` : ''}` : null],
        ['10Y 美債', s.tnx_yield != null ? pct(s.tnx_yield) : null],
        ['10Y 實質利率', s.real_yield_10y != null ? pct(s.real_yield_10y) : null],
        ['美元 DXY', s.dxy != null ? num(s.dxy) : null],
        ['原油 WTI', s.wti_crude != null ? num(s.wti_crude) : null],
        ['金銀比', s.gold_silver_ratio != null ? num(s.gold_silver_ratio) : null],
      ]} />
      {s.guidance && <p className="muted tool-note-spaced">{s.guidance}</p>}
    </div>
  ),

  get_mtf_summary: (s) => {
    const tfs = s.timeframes || {}
    return (
      <div className="tool-summary-body">
        <div className="tool-mini-list spaced-bottom">
          {['1d', '1h', '5m'].map((k) => {
            const tf = tfs[k] || {}
            return (
              <Chip key={k} tone={BIAS_LABELS[tf.bias]?.tone || 'neutral'}>
                {k.toUpperCase()} {tf.bias || '?'} · 現價 {num(tf.close)} / 20MA {num(tf.sma20)} ({pct(tf.dist_sma20_pct)})
                {k === '5m' && tf.vwap != null ? ` · VWAP ${num(tf.vwap)}` : ''}
              </Chip>
            )
          })}
          {(s.active_setups || []).map((sc) => <Chip key={sc} tone="ok">{sc}</Chip>)}
        </div>
        {s.summary_zh && <p className="muted tool-note">{s.summary_zh}</p>}
      </div>
    )
  },

  get_signal_stats: (s) => {
    const etfs = s.etfs || []
    const sigs = s.signal_expectancy_3d || []
    return (
      <div className="tool-summary-body">
        {etfs.length > 0 && (
          <div className="tool-mini-list">
            {etfs.slice(0, 6).map((e) => (
              <Chip key={e.symbol} className="metric-pill">
                <b>{show(e.symbol)}</b> · 年化波動 {pct(e.ann_vol_pct)} · 週耗損 {pct(e.est_weekly_decay_pct)} · 建議上限 {pct(e.suggested_max_pct)}
              </Chip>
            ))}
            {etfs.length > 6 && <span className="muted">…共 {etfs.length} 檔</span>}
          </div>
        )}
        {sigs.length > 0 && (
          <p className="muted tool-note-spaced">
            歷史形態 3 日期望報酬（前 3 名）：
            {sigs.slice(0, 3).map((x) => `${x.code} (${pctOrDash(x.avg_horizon_pct)}, 勝率 ${pct(x.win_rate_pct)})`).join(' ｜ ')}
          </p>
        )}
      </div>
    )
  },

  get_kline_summary: (s) => {
    const items = s.items || []
    if (items.length === 1) {
      const it = items[0]
      const f = it.features || {}
      const als = (it.alerts || []).map((a) => a.code).join(', ')
      return (
        <KvItems items={[
          ['標的', `${show(it.symbol)} (${show(it.leverage)}x ${show(it.side)})`],
          ['日線日期', it.asof],
          ['收盤價', f.close != null ? num(f.close) : null],
          ['1D / 5D / 20D', `${pct(f.chg_1d_pct)} / ${pct(f.chg_5d_pct)} / ${pct(f.chg_20d_pct)}`],
          ['RSI14', f.rsi14 != null ? num(f.rsi14) : null],
          ['趨勢', f.trend],
          ['形態警示', als || '無'],
        ]} />
      )
    }
    const alerted = items.filter((x) => (x.alerts || []).length > 0)
    const up = items.filter((x) => x.features?.trend === 'UP').length
    const down = items.filter((x) => x.features?.trend === 'DOWN').length
    return (
      <div className="tool-summary-body">
        <KvItems items={[
          ['資料日期', s.as_of_date],
          ['掃描檔數', `${items.length} 檔`],
          ['趨勢分佈', `${up} 多 / ${down} 空 / ${items.length - up - down} 盤整`],
          ['有形態警示', alerted.length > 0 ? alerted.map((x) => `${x.symbol}(${x.alerts.map((a) => a.code).join(',')})`).join(' · ') : '無'],
        ]} />
      </div>
    )
  },

  get_kline_analogs: (s) => {
    if (!s.available) return <p className="muted tool-note">{s.reason || '無相似歷史窗口'}</p>
    return (
      <div className="tool-summary-body">
        <KvItems items={[
          ['相似樣本', `${num(s.sample_count)} 次${s.low_sample_warning ? '（樣本偏少）' : ''}`],
          ['1D / 3D / 5D 平均', `${pct(s.avg_1d_pct)} / ${pct(s.avg_3d_pct)} / ${pct(s.avg_5d_pct)}`],
          ['3D / 5D 勝率', `${pct(s.win_rate_3d_pct)} / ${pct(s.win_rate_5d_pct)}`],
          ['最差 5D 回撤 (MAE)', pct(s.worst_mae_5d_pct)],
        ]} />
      </div>
    )
  },

  get_event_analogs: (s) => {
    if (!s.available) return <p className="muted tool-note">過去未找到匹配的同類新聞或尚未有完整收盤報酬</p>
    return (
      <div className="tool-summary-body">
        <KvItems items={[
          ['同類新聞數', `${num(s.sample_count)} 則${s.low_sample_warning ? '（樣本偏少）' : ''}`],
          ['T+1 平均', s.avg_1d_pct != null ? pct(s.avg_1d_pct) : null],
          ['T+3 平均 / 勝率', s.avg_3d_pct != null ? `${pct(s.avg_3d_pct)} (${pct(s.win_rate_3d_pct)})` : null],
          ['T+5 平均', s.avg_5d_pct != null ? pct(s.avg_5d_pct) : null],
        ]} />
        {(s.matches || []).length > 0 && (
          <div className="tool-mini-list spaced-top">
            {s.matches.slice(0, 3).map((m) => (
              <div key={m.news_id} className="tool-mini-row">
                <span className="muted">{show(m.anchor_date)}</span>
                <span>{show(m.title)}</span>
                <code>1D {pct(m.ret_1d_pct)} · 3D {pct(m.ret_3d_pct)}</code>
              </div>
            ))}
          </div>
        )}
      </div>
    )
  },

  get_macro_calendar: (s) => {
    const evs = s.events || []
    return (
      <div className="tool-summary-body">
        <p className="tool-lead">{show(s.warning_zh)}</p>
        {evs.length > 0 && (
          <div className="tool-mini-list">
            {evs.slice(0, 5).map((ev) => (
              <Chip key={`${ev.event}-${ev.time_utc}`} tone={ev.impact === 'HIGH' ? 'caution' : 'neutral'}>
                {show(ev.event)} · {show(ev.time_taipei)}{ev.hours_until != null ? ` (${num(ev.hours_until)}h)` : ''}
              </Chip>
            ))}
          </div>
        )}
      </div>
    )
  },

  get_past_decisions: (s) => {
    const runs = Array.isArray(s) ? s : (s.runs || [])
    const sm = Array.isArray(s) ? null : s.summary
    return (
      <div className="tool-summary-body">
        {sm && (
          <KvItems items={[
            ['參考筆數', `${num(sm.runs_loaded)} 筆`],
            ['已評分買進', sm.scored_buys != null ? num(sm.scored_buys) : null],
            ['買進勝率', pct(sm.buy_win_rate_pct)],
            ['成功避險 / 錯失', `${num(sm.good_avoids)} / ${num(sm.missed_opportunities)}`],
          ]} />
        )}
        {runs.length > 0 && (
          <div className="tool-mini-list spaced-top">
            {runs.slice(0, 4).flatMap((r) =>
              (r.decisions || []).map((dec, idx) => {
                const v = VERDICT_LABELS[dec.verdict] || { label: show(dec.verdict || r.status), tone: 'neutral' }
                return (
                  <Chip key={`${r.research_id}-${idx}`} tone={v.tone}>
                    {show(dec.symbol)} {show(dec.action)} · T+3 {pct(dec.realized_3d_pct)} ({v.label})
                  </Chip>
                )
              }),
            )}
          </div>
        )}
      </div>
    )
  },

  get_quote: (s) => {
    if (!s.available) return <p className="muted tool-note">無法取得即時報價：{show(s.unavailable_reason)}</p>
    return (
      <KvItems items={[
        ['標的', s.symbol],
        ['Bid / Ask', `${num(s.bid)} / ${num(s.ask)}`],
        ['價差', s.spread_bps != null ? `${num(s.spread_bps)} bps` : null],
        ['來源', s.source],
      ]} />
    )
  },

  search_news: (s, tc) => {
    if (!Array.isArray(s)) return <p className="muted tool-note">{show(tc.result_summary)}</p>
    if (s.length === 0) return <p className="muted tool-note">沒有找到符合條件的歷史新聞</p>
    return (
      <div className="tool-mini-list">
        {s.slice(0, 5).map((n) => (
          <div key={n.id} className="tool-mini-row">
            <span className="muted">{formatTaipei(n.published_utc)}</span>
            <Chip>{n.source}</Chip>
            <span>{n.title}</span>
          </div>
        ))}
        {s.length > 5 && <span className="muted">…共 {s.length} 則新聞</span>}
      </div>
    )
  },

  get_holdings: (s) => {
    const vals = s.values || s.account_values || {}
    const pos = s.positions || s.rows?.filter((r) => r.symbol !== 'CASH') || []
    return (
      <div className="tool-summary-body">
        <KvItems items={[
          ['來源', s.source],
          ['總淨值 (USD)', vals.NetLiquidation != null ? num(vals.NetLiquidation) : null],
          ['可用資金 (USD)', vals.AvailableFunds != null ? num(vals.AvailableFunds) : null],
          ['持倉檔數', `${pos.length} 檔`],
        ]} />
        {pos.length > 0 && (
          <div className="tool-mini-list spaced-top">
            {pos.map((p) => <Chip key={p.symbol} className="metric-pill">{p.symbol} {num(p.quantity)} 股</Chip>)}
          </div>
        )}
      </div>
    )
  },

  get_bars: (s) => {
    const bars = s.bars || []
    if (!bars.length) return <p className="muted tool-note">{show(s.reason || '無 K 棒資料')}</p>
    const last = bars[bars.length - 1]
    return (
      <KvItems items={[
        ['標的 / 週期', `${show(s.symbol)} (${show(s.timeframe)})`],
        ['K 棒數量', `${bars.length} 根`],
        ['最新時間', last.date || formatTaipei(last.bar_utc)],
        ['最新收盤', last.close != null ? num(last.close) : null],
      ]} />
    )
  },

  get_extended_session_move: (s) => {
    if (!s.available) return <p className="muted tool-note">{show(s.reason || '無盤前盤後報價')}</p>
    const gapVal = s.gap_pct != null
      ? `${pctOrDash(s.gap_pct)}${s.gap_signal ? ` (${s.gap_signal})` : ''}`
      : null
    const u = s.underlying
    return (
      <div className="tool-summary-body">
        <KvItems items={[
          ['標的 / 時段', `${show(s.symbol)} (${SESSION_LABELS[s.session_label] || show(s.session_label)})`],
          ['延伸參考價', s.extended_price != null ? num(s.extended_price) : null],
          ['前次盤中收盤', s.prev_rth_close != null ? num(s.prev_rth_close) : null],
          ['跳空幅度', gapVal],
          ['時段成交量', s.extended_volume != null ? num(s.extended_volume) : null],
          u?.available ? [`基準 ${show(u.symbol)} 跳空`, pctOrDash(u.gap_pct)] : null,
        ]} />
        {s.execution_warning_zh && <p className="muted tool-note-spaced">{s.execution_warning_zh}</p>}
      </div>
    )
  },

  get_options_sentiment: (s) => {
    if (!s.available) return <p className="muted tool-note">{show(s.reason || '無法取得選擇權鏈資料')}</p>
    const sent = SENTIMENT_LABELS[s.sentiment_label] || { label: show(s.sentiment_label), tone: 'neutral' }
    return (
      <div className="tool-summary-body">
        <div className="tool-mini-list spaced-bottom">
          <Chip tone={sent.tone}>{s.underlying} · {sent.label}</Chip>
          {s.iv_state && <Chip className="metric-pill">IV 狀態：{s.iv_state}</Chip>}
        </div>
        <KvItems items={[
          ['P/C 成交量比', s.put_call_vol_ratio != null ? num(s.put_call_vol_ratio) : null],
          ['P/C 未平倉比', s.oi_available ? (s.put_call_oi_ratio != null ? num(s.put_call_oi_ratio) : null) : '盤前未更新'],
          ['ATM 隱含波動率', s.atm_iv_pct != null ? pct(s.atm_iv_pct) : null],
          ['20 日歷史波動率', s.hv20_pct != null ? pct(s.hv20_pct) : null],
          ['IV / HV20 倍數', s.iv_hv_ratio != null ? num(s.iv_hv_ratio) : null],
        ]} />
      </div>
    )
  },

  get_sector_rs_and_cot: (s) => {
    const rs = s.sector_rs || {}
    const cot = s.cftc_cot || {}
    const cotRow = (label, m) => m && [
      `${label} (${show(m.report_date)})`,
      `${num(m.mm_net_long)} 口 · 52W ${pct(m.percentile_52w)} (${CROWDING_LABELS[m.crowding_state]?.label || show(m.crowding_state)})`,
    ]
    return (
      <div className="tool-summary-body">
        {rs.available && (
          <div className="tool-mini-list spaced-bottom">
            {(rs.leaders || []).slice(0, 3).map((r) => (
              <Chip key={`lead-${r.theme}`} tone="up">
                領漲 {r.theme} ({r.symbol}) · RS 20D {pctOrDash(r.rs_20d_pct)}
              </Chip>
            ))}
            {(rs.laggards || []).slice(-2).map((r) => (
              <Chip key={`lag-${r.theme}`} tone="down">
                落後 {r.theme} ({r.symbol}) · RS 20D {pctOrDash(r.rs_20d_pct)}
              </Chip>
            ))}
          </div>
        )}
        {cot.available && <KvItems items={[cotRow('CFTC 黃金淨多', cot.gold), cotRow('CFTC 白銀淨多', cot.silver)]} />}
      </div>
    )
  },

  get_portfolio_risk: (s) => {
    if (!s.available) return unavailable(s.reason || '無法評估組合風險')
    const top = Array.isArray(s.by_theme) ? s.by_theme[0] : null
    const cl = Array.isArray(s.clusters) ? s.clusters : []
    const st = s.stress && typeof s.stress === 'object' ? s.stress : {}
    const dd = s.drawdown
    const rooms = Array.isArray(s.candidate_room) ? s.candidate_room : []
    const warns = Array.isArray(s.data_warnings) ? s.data_warnings : []
    return (
      <div className="tool-summary-body">
        <KvItems items={[
          ['總淨值 (USD)', s.nav != null ? num(s.nav) : null],
          ['持倉檔數', `${(s.positions || []).length} 檔`],
          top ? ['最大主題淨曝險', `${show(top.theme)} ${pctOrDash(top.net_eff_pct)}（槓桿調整）`] : null,
          cl.length ? ['高相關群組', `${cl.length} 組（最大 ${(cl[0].members || []).join('+')} · ${pct(cl[0].weight_pct)}）`] : null,
          ['壓力 -3% / +3%（佔淨值）', `${pctOrDash(st['-3'])} / ${pctOrDash(st['+3'])}`],
          dd ? ['回撤 / 距停機', `${pct(dd.dd_pct)} / ${pct(dd.room_to_stop_pct)}`] : null,
          warns.length ? ['資料警示', `${warns.length} 則`, 'caution'] : null,
        ]} />
        {rooms.length > 0 && (
          <div className="tool-mini-list spaced-top">
            {rooms.slice(0, 4).map((r) => (
              <Chip key={r.symbol} className="metric-pill">
                <b>{show(r.symbol)}</b> · 上限空間 {pct(r.cap_room_pct)} · 波動目標上限 {pct(r.vol_target_max_pct)}
                {r.max_corr_to_book ? ` · 最高相關 ${show(r.max_corr_to_book.symbol)} ${num(r.max_corr_to_book.corr)}` : ''}
              </Chip>
            ))}
          </div>
        )}
      </div>
    )
  },

  get_implied_move: (s) => {
    if (!s.available) return unavailable(s.reason || '無法取得選擇權隱含波動')
    return (
      <KvItems items={[
        ['標的 / 基準', `${show(s.symbol)} / ${show(s.underlying)}`],
        ['期間', s.horizon_days != null ? `${num(s.horizon_days)} 日` : null],
        ['期間隱含波動率', s.iv_horizon_pct != null ? pct(s.iv_horizon_pct) : null],
        ['基準 1σ', s.underlying_1sigma_pct != null ? `±${pct(s.underlying_1sigma_pct)}` : null],
        ['槓桿 / 方向', `${num(s.leverage)}x ${show(s.side)}`],
        ['ETF 1σ（約）', s.etf_1sigma_abs_pct != null ? `±${pct(s.etf_1sigma_abs_pct)}` : null],
        ['基準 +1σ / -1σ 時 ETF', `${pctOrDash(s.etf_pct_if_underlying_up_1sigma)} / ${pctOrDash(s.etf_pct_if_underlying_down_1sigma)}`],
      ]} />
    )
  },

  get_rebalance_flow: (s) => {
    const themes = s.themes && typeof s.themes === 'object' ? Object.entries(s.themes) : []
    if (!s.available && themes.length === 0) return unavailable(s.reason || '無法估算再平衡資金流')
    return (
      <div className="tool-summary-body">
        <KvItems items={[
          ['性質', s.estimate ? '估算值' : null],
          ['距收盤', minutesText(s.minutes_to_close)],
        ]} />
        <div className="tool-mini-list spaced-top">
          {themes.slice(0, 4).map(([theme, t]) => (
            <div key={theme} className="tool-mini-row">
              <b>{theme}</b>
              <span>
                {t.direction ? `${show(t.direction)} ${num(t.total_flow_usd_m) === '—' ? '—' : `USD ${num(t.total_flow_usd_m)}M`}` : '無估算'}
                {t.flow_pct_of_theme_aum != null ? `（佔主題 AUM ${pct(t.flow_pct_of_theme_aum)}）` : ''}
                {Array.isArray(t.funds_missing) && t.funds_missing.length ? ` · 缺資料 ${t.funds_missing.length} 檔` : ''}
              </span>
              {t.interpretation && <span className="muted">{t.interpretation}</span>}
            </div>
          ))}
        </div>
      </div>
    )
  },

  get_liquidity: (s) => {
    if (!s.available) return unavailable(s.reason || '無法評估流動性')
    const sess = LIQUIDITY_SESSION_LABELS[s.session] || show(s.session)
    const flags = Array.isArray(s.flags) ? s.flags : []
    return (
      <KvItems items={[
        ['標的 / 時段', `${show(s.symbol)} (${sess})`],
        ['Bid / Ask', `${num(s.bid)} / ${num(s.ask)}${s.quote_live === false ? '（非即時）' : ''}`],
        ['價差 / 上限', s.spread_bps != null ? `${bpsText(s.spread_bps)} / ${bpsText(s.max_spread_bps) || '—'}` : null],
        ['掛單量 Bid / Ask', s.bid_size != null || s.ask_size != null ? `${num(s.bid_size)} / ${num(s.ask_size)} 股` : null],
        ['20 日均成交額', usdText(s.adv20_usd)],
        ['佔日均量 / 倍掛單', s.pct_of_adv != null || s.x_touch != null ? `${pct(s.pct_of_adv)} / ${num(s.x_touch)}x` : null],
        ['距收盤', minutesText(s.minutes_to_close)],
        ['警示', flagsText(flags), flags.length ? 'caution' : ''],
      ]} />
    )
  },

  get_etf_nav: (s) => {
    if (!s.available) return unavailable(s.reason || s.note || '無 ETF 淨值資料')
    return (
      <div className="tool-summary-body">
        <KvItems items={[
          ['標的', s.symbol],
          ['盤中淨值', s.nav_last != null ? num(s.nav_last) : (s.nav_bid != null ? `${num(s.nav_bid)} / ${num(s.nav_ask)}` : null)],
          ['市價中間價', s.mid != null ? num(s.mid) : null],
          ['溢價 / 折價', s.premium_bps != null ? `${signed(s.premium_bps)} bps` : null],
          ['淨值時間', s.nav_utc ? formatTaipei(s.nav_utc) : null],
          ['來源', `${show(s.source)}${s.is_delayed ? '（延遲）' : ''}`],
        ]} />
        {s.note && <p className="muted tool-note-spaced">{s.note}</p>}
      </div>
    )
  },

  set_kline_watch: (s) => (
    <div className="tool-summary-body">
      <KvItems items={[
        ['標的', s.symbol],
        ['週期', s.timeframe],
        ['條件', s.condition ? conditionLabel(s.condition) : null],
        ['目標價', s.target_price != null ? num(s.target_price) : null],
        ['漲跌幅門檻', s.target_pct != null ? pct(s.target_pct) : null],
        ['最小量比', Number(s.min_vol_ratio || 0) > 0 ? `${num(s.min_vol_ratio)}x` : null],
        ['狀態', s.status],
        ['到期', formatTaipei(s.expires_utc)],
      ]} />
      {s.note && <p className="muted tool-note-spaced">備註：{s.note}</p>}
    </div>
  ),

  list_kline_watches: (s) => {
    const ws = s.items || []
    return ws.length ? (
      <div className="tool-mini-list">
        {ws.map((w) => <Chip key={w.watch_id} tone="waiting">{watchTargetText(w)}</Chip>)}
      </div>
    ) : (
      <p className="muted tool-note">目前無進行中的 K 線追蹤器。</p>
    )
  },
}

export default function ToolSnapshotSummary({ tc }) {
  const s = tc.result_snapshot
  if (!s || typeof s !== 'object') return <p className="muted tool-note">{show(tc.result_summary)}</p>
  if (s.error) return <p className="error tool-note">錯誤：{s.error}</p>
  const render = TOOL_RENDERERS[tc.tool_name]
  return render ? render(s, tc) : <p className="muted tool-note">{show(tc.result_summary)}</p>
}
