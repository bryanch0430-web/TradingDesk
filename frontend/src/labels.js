// Shared display labels, decision polling rules, and pure text helpers (no React imports: node --test loads it).
import { num, pct, show } from './format.js'

export const FINAL_ORDER_STATUSES = new Set([
  'FILLED',
  'CANCELLED',
  'INACTIVE',
  'REJECTED',
  'EXPIRED',
  'RECONCILE_NOT_FOUND',
  'BLOCKED',
])

export const ORDER_STATUS_LABELS = {
  PENDING_SEND: { label: '待送出', tone: 'waiting' },
  PRE_SUBMITTED: { label: '已送出 (PreSubmitted)', tone: 'waiting' },
  SUBMITTED: { label: '已送出 (待成交)', tone: 'waiting' },
  PARTIALLY_FILLED: { label: '部分成交', tone: 'waiting' },
  FILLED: { label: '完全成交', tone: 'ok' },
  PENDING_RECONCILE: { label: '待核對 (斷線不明)', tone: 'bad' },
  RECONCILE_NOT_FOUND: { label: '對帳無委託', tone: 'neutral' },
  CANCELLED: { label: '已撤單', tone: 'neutral' },
  INACTIVE: { label: '已失效 (Inactive)', tone: 'neutral' },
  EXPIRED: { label: '已過期', tone: 'neutral' },
  REJECTED: { label: '遭拒絕', tone: 'bad' },
  BLOCKED: { label: '風控/開關攔截', tone: 'bad' },
}

export const CROWDING_LABELS = {
  CROWDED_LONG: { label: '過度擁擠', tone: 'bad' },
  ELEVATED_LONG: { label: '多單偏高', tone: 'caution' },
  WASHED_OUT: { label: '籌碼洗清', tone: 'ok' },
  LIGHT_LONG: { label: '多單偏輕', tone: 'ok' },
  NEUTRAL: { label: '中性', tone: 'neutral' },
}

export const BIAS_LABELS = {
  BULL: { label: 'BULL', tone: 'up' },
  UP: { label: 'UP', tone: 'up' },
  BEAR: { label: 'BEAR', tone: 'down' },
  DOWN: { label: 'DOWN', tone: 'down' },
  NEUTRAL: { label: 'NEUTRAL', tone: 'neutral' },
  MIXED: { label: 'MIXED', tone: 'caution' },
  UNKNOWN: { label: 'UNKNOWN', tone: 'neutral' },
}

export const TRIGGER_LABELS = {
  NEWS: '新聞即時觸發',
  KLINE_ALERT: 'K 線形態警示',
  MTF_SETUP: '多週期 20MA 共振',
  KLINE_WATCH: 'AI K 線追蹤觸發',
  REVALIDATE_RTH: '開盤再驗證',
  POSITION_EXIT: '停損／到期出場',
  LEGACY_BATCH: '批次研究紀錄',
}

export const OUTCOME_LABELS = {
  RUNNING: { label: '執行中', tone: 'waiting', optionLabel: '執行中 (RUNNING)' },
  BUY: { label: '提案買入', tone: 'neutral', optionLabel: 'BUY' },
  SELL: { label: '提案賣出', tone: 'neutral', optionLabel: 'SELL' },
  HOLD: { label: '觀望 HOLD', tone: 'neutral', optionLabel: 'HOLD' },
  INSUFFICIENT_DATA: { label: '資料不足', tone: 'caution', optionLabel: 'INSUFFICIENT_DATA' },
  STALE_DATA: { label: '行情過期', tone: 'caution', optionLabel: 'STALE_DATA' },
  TIMEOUT: { label: '研究逾時', tone: 'bad', optionLabel: 'TIMEOUT' },
  INTERRUPTED: { label: '中斷回收', tone: 'neutral', optionLabel: '中斷回收 (INTERRUPTED)' },
  FAILED: { label: '執行失敗', tone: 'bad', optionLabel: 'FAILED' },
}

export const MARKER_META = {
  NEWS_ARRIVAL: { label: '新聞抵達', color: 'var(--mk-news)', glyph: '●' },
  KLINE_ALERT: { label: '形態警示', color: 'var(--warn)', glyph: '◆' },
  MTF_SETUP: { label: '多週期共振', color: 'var(--mk-setup)', glyph: '◈' },
  AI_DECISION: { label: 'AI 決策', color: 'var(--mk-ai)', glyph: '■' },
  ORDER_SUBMITTED: { label: '送出委託', color: 'var(--mk-order)', glyph: '▲' },
  FILL_PARTIAL: { label: '部分成交', color: 'var(--warn)', glyph: '◐' },
  FILL_FULL: { label: '完全成交', color: 'var(--ok)', glyph: '★' },
  FILL_BUY: { label: '買進成交', color: 'var(--up)', glyph: '▲' },
  FILL_SELL: { label: '賣出成交', color: 'var(--down)', glyph: '▼' },
}

export const TOOL_META = {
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

export const RISK_STATUS_META = {
  APPROVED: { label: '放行送單', tone: 'ok' },
  HOLD_NO_ORDER: { label: 'AI 觀望（未要求下單）', tone: 'neutral' },
  DEFERRED: { label: '暫緩至開盤再驗證', tone: 'waiting' },
  EXPIRED: { label: '提案逾時作廢', tone: 'caution' },
  REJECTED: { label: '風控攔截（禁止送單）', tone: 'bad' },
  BLOCKED: { label: '安全開關／模式攔截', tone: 'bad' },
  DUPLICATE: { label: '重複事件已略過', tone: 'neutral' },
  REPLAY_LOG_ONLY: { label: '回放模式僅紀錄', tone: 'neutral' },
}

export const RISK_POLICY_META = {
  INTRADAY_LMT: '盤中即時限價單 (LMT/DAY)',
  EXTENDED_LMT: '盤前盤後限價單',
  NEXT_SESSION_MOO: '次日開盤市價單 (MKT/OPG)',
  MOO_NEXT_OPEN: '次日開盤市價單 (MKT/OPG)',
  NONE: '無需下單',
}

export const ACTION_META = {
  BUY: { label: '提案買入 BUY', tone: 'neutral' },
  SELL: { label: '提案賣出 SELL', tone: 'neutral' },
  HOLD: { label: '觀望 HOLD', tone: 'neutral' },
}

export const VERDICT_LABELS = {
  HIT: { label: '命中賺錢', tone: 'ok' },
  MISS: { label: '判斷失誤', tone: 'bad' },
  GOOD_AVOID: { label: '成功避險', tone: 'ok' },
  MISSED_OPPORTUNITY: { label: '錯失漲幅', tone: 'caution' },
  NEUTRAL_HOLD: { label: '盤整觀望', tone: 'neutral' },
  PENDING_CLOSE: { label: '尚未收盤結算', tone: 'neutral' },
}

export const SESSION_LABELS = {
  PRE_MARKET: '盤前',
  AFTER_HOURS: '盤後',
  RTH: '盤中',
  EXTENDED: '延伸時段',
}

export const SENTIMENT_LABELS = {
  FEAR_PUT_HEAVY: { label: '避險看空偏重 (Put 偏高)', tone: 'bad' },
  GREED_CALL_HEAVY: { label: '追多偏熱 (Call 偏高)', tone: 'ok' },
  NEUTRAL: { label: '多空均衡', tone: 'neutral' },
  UNKNOWN: { label: '情緒未知', tone: 'neutral' },
}

export function resolveRiskMeta(rk, heldSyms) {
  const held = rk.action === 'HOLD' && heldSyms.has(String(rk.symbol || '').toUpperCase())
  const act = held
    ? { label: '續抱 HOLD（持有中）', tone: 'neutral' }
    : (ACTION_META[rk.action] || { label: String(rk.action ?? '—'), tone: 'neutral' })
  const st = held && rk.decision_status === 'HOLD_NO_ORDER'
    ? { label: 'AI 續抱（持有中，未要求下單）', tone: 'neutral' }
    : (RISK_STATUS_META[rk.decision_status] || {
        label: String(rk.decision_status ?? '—'),
        tone: rk.approved ? 'ok' : 'bad',
      })
  const policy = RISK_POLICY_META[rk.execution_policy] || String(rk.execution_policy ?? '—')
  return { held, act, st, policy }
}

/** Format a watch target summary such as "TNA [5m] ABOVE 47.5" or "TNA [5m] ABOVE 2%". */
export function watchTargetText(w) {
  if (!w || typeof w !== 'object') return '—'
  const parts = []
  if (w.symbol) parts.push(String(w.symbol))
  if (w.timeframe) parts.push(`[${w.timeframe}]`)
  if (w.condition) parts.push(String(w.condition))
  if (w.target_price != null && w.target_price !== '') {
    parts.push(num(w.target_price))
  } else if (w.target_pct != null && w.target_pct !== '') {
    parts.push(pct(w.target_pct))
  }
  return parts.length ? parts.join(' ') : '—'
}

// kline_watches.status as stored (ACTIVE / TRIGGERED / CANCELLED / EXPIRED); an unknown value is shown as is.
export const WATCH_STATUS_META = {
  ACTIVE: { label: '追蹤中', tone: 'waiting' },
  TRIGGERED: { label: '已觸發', tone: 'ok' },
  CANCELLED: { label: '已取消', tone: 'neutral' },
  EXPIRED: { label: '已到期', tone: 'neutral' },
}

export function watchStatusMeta(status) {
  if (typeof status === 'string' && Object.hasOwn(WATCH_STATUS_META, status)) return WATCH_STATUS_META[status]
  return { label: status == null || status === '' ? '—' : String(status), tone: 'neutral' }
}

// How a research run relates to a watch (API: decision detail `kline_watches[].relation`).
export const WATCH_RELATION = {
  SET: '本次研究設定',
  CANCEL: '本次研究取消',
  TRIGGERED_THIS: '觸發本次研究',
}

/** Human-readable tool call argument summary. */
export function formatToolArgs(name, args) {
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

/**
 * Polling interval (ms) for a decision detail record:
 * - 4000 while RUNNING or any order is neither final nor PENDING_RECONCILE
 * - 30000 while the only non-final orders are PENDING_RECONCILE
 * - 0 otherwise (including null/missing detail)
 */
export function detailPollMs(detail) {
  if (!detail || typeof detail !== 'object') return 0
  if (String(detail.status || '').toUpperCase() === 'RUNNING') return 4000

  const orders = Array.isArray(detail.orders) ? detail.orders : []
  let hasPendingReconcile = false
  for (const order of orders) {
    const status = String(order?.status || '').toUpperCase()
    if (FINAL_ORDER_STATUSES.has(status)) continue
    if (status === 'PENDING_RECONCILE') {
      hasPendingReconcile = true
    } else {
      return 4000
    }
  }
  return hasPendingReconcile ? 30000 : 0
}

/**
 * Count how many newer items appeared above `seenTopId` in a newest-first list.
 * Returns 0 when `seenTopId` is null/empty or absent from `items`.
 */
export function countArrivals(items, seenTopId) {
  if (!seenTopId || !Array.isArray(items) || items.length === 0) return 0
  const idx = items.findIndex((it) => it && it.research_id === seenTopId)
  return idx > 0 ? idx : 0
}

export const TRADE_STATUS = {
  OPEN: '持倉中',
  CLOSED: '已平倉',
  INCOMPLETE: '紀錄不完整',
}

export const BACKFILL_RUNNING = 'AI 模擬補登中'

/** { label, tone } of a trade's status chip. An open trade a running downtime backfill may still close reads 補登中. */
export function tradeStatusView(t) {
  if (t?.status === 'OPEN' && t.backfill_running === true) return { label: BACKFILL_RUNNING, tone: 'waiting', running: true }
  const tones = { OPEN: 'waiting', CLOSED: 'neutral', INCOMPLETE: 'caution' }
  const s = t?.status
  return {
    label: Object.hasOwn(TRADE_STATUS, s) ? TRADE_STATUS[s] : (s == null || s === '' ? '—' : String(s)),
    tone: Object.hasOwn(tones, s) ? tones[s] : 'neutral',
    running: false,
  }
}

export const LEG_ROLE = {
  entry: '進場',
  add: '加碼',
  reduce: '減碼',
  exit: '出場',
}

export const BACKFILL_LABEL = '系統關閉 · AI 模擬補登'
export const BACKFILL_UNCOUNTED = '實際平倉（系統恢復後）· 不計入損益'
export const backfillStillHeld = (n) => `實際仍持有 ${n} 股，待平倉`
export const BACKFILL_CLOSE_SCHEDULED = '已排程於下次開盤平倉'
export const BACKFILL_CLOSE_SENT = '平倉單已送出'
export const BACKFILL_NOTE = '含 AI 模擬補登；與 IBKR 帳戶淨值不同'
export const DECISION_SIM = '決策詳情（模擬）'
export const BACKFILL_TRIGGER_SOURCE = 'downtime_backfill'

// Ledger switch of the 交易紀錄 tab (the API's ?ledger= values; OBSERVED is the API default).
export const LEDGER_OBSERVED = 'OBSERVED_STRATEGY_LEDGER'
export const LEDGER_COUNTERFACTUAL = 'COUNTERFACTUAL_LEDGER'
export const LEDGER_SWITCH_LABEL = '帳本'
export const LEDGER_OPTIONS = [
  { value: LEDGER_OBSERVED, label: '實際成交', title: '只含實際成交' },
  { value: LEDGER_COUNTERFACTUAL, label: '含 AI 模擬', title: '實際成交加上系統關閉期間已套用的 AI 模擬平倉' },
]

// Reasons the API gives for a simulated downtime exit it did NOT count in COUNTERFACTUAL_LEDGER (event_desk/ledger.py).
// SIMULATED_EXIT_NOT_APPLIED is left out on purpose: those rows never became a simulated exit (a real exit was
// recorded or is still working), so they are not "missing" simulated closes.
export const SIMULATED_EXCLUSION_LABELS = {
  DECISION_UTC_MISSING: '缺少決策時間',
  DECISION_UTC_AFTER_FILL_UTC: '決策時間晚於成交時間',
  BAD_SIMULATED_ROW_VALUES: '模擬資料不完整',
}
export const simulatedExcludedNote = (n, parts) => `另有 ${n} 筆 AI 模擬平倉未計入：${parts}`

/** True for a research run of the downtime backfill (a simulation at a past moment, never a live decision). */
export function isBackfillDecision(d) {
  return Boolean(d && (d.trigger_source === BACKFILL_TRIGGER_SOURCE || d.is_backfill === true))
}

const EXIT_REASON_LABELS = {
  STOP_LOSS: '停損',
  TRAILING_STOP: '移動停損',
  TAKE_PROFIT: '停利',
  TIME_STOP: '持有期滿',
  EOD_EXIT: '收盤前出場',
}

/** Exit rule code -> 「收盤前出場（EOD_EXIT）」; an unknown code is shown as is. */
export function exitReasonText(code) {
  if (typeof code !== 'string') return code == null ? '' : String(code)
  return Object.hasOwn(EXIT_REASON_LABELS, code) ? `${EXIT_REASON_LABELS[code]}（${code}）` : code
}

// Display variants of chart markers that must not look like live ones. Kept out of MARKER_META, so the chart's kind
// filters stay the live kinds (hiding AI_DECISION / FILL_SELL hides these variants too).
const MARKER_VARIANT_META = {
  AI_DECISION_BACKFILL: { label: `${BACKFILL_LABEL}（AI 決策）`, color: 'var(--text-faint)', glyph: '□' },
  FILL_SELL_SIMULATED: { label: `${BACKFILL_LABEL}（模擬賣出）`, color: 'var(--down)', glyph: '▽' },
  FILL_SELL_UNCOUNTED: { label: BACKFILL_UNCOUNTED, color: 'var(--text-faint)', glyph: '▼' },
}

/** The display kind of a chart marker: its kind, or a backfill / simulated / uncounted variant of it. */
export function markerVariant(m) {
  const kind = m?.kind
  if (kind === 'AI_DECISION' && m.is_backfill === true) return 'AI_DECISION_BACKFILL'
  if (kind === 'FILL_SELL' && m.simulated === true) return 'FILL_SELL_SIMULATED'
  if (kind === 'FILL_SELL' && m.counted === false) return 'FILL_SELL_UNCOUNTED'
  return kind
}

/** { label, color, glyph } for a chart marker, variants included. */
export function markerMeta(m) {
  const v = markerVariant(m)
  if (Object.hasOwn(MARKER_VARIANT_META, v)) return MARKER_VARIANT_META[v]
  if (Object.hasOwn(MARKER_META, v)) return MARKER_META[v]
  return { label: show(v), color: 'var(--text-dim)', glyph: '●' }
}

const REASON_LABELS = {
  NO_MARK: '缺少即時價格',
  SELL_EXCEEDS_POSITION: '賣出數量超過持倉（成交紀錄不完整）',
  NO_CACHED_BARS: '沒有快取的 K 線資料',
  QTY_MISMATCH: '持倉數量與券商紀錄不符',
  BAD_FILL_TIME: '有成交時間無法解析，已略過',
}

const NO_CLOSE_RE = /^NO_CLOSE:([^:]+):([^:]+)$/
const STALE_MARK_RE = /^STALE_MARK:([^:]+)$/

/** Map an API reason code (e.g. NO_MARK, NO_CLOSE:TNA:2026-12-11, STALE_MARK:TNA) to Traditional Chinese copy. */
export function reasonText(code) {
  if (typeof code !== 'string') return code == null ? '' : String(code)
  if (Object.hasOwn(REASON_LABELS, code)) return REASON_LABELS[code]
  const m = code.match(NO_CLOSE_RE)
  if (m) return `${m[1]} ${m[2]} 缺少收盤價`
  const stale = code.match(STALE_MARK_RE)
  if (stale) return `${stale[1]} 今日價格尚未更新`
  return code
}
