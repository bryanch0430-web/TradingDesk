// Pure logic for GET /api/desk/triggers: wording, distances, and which triggers are new (no React imports).
import { num, pct } from './format.js'
import { ORDER_STATUS_LABELS, OUTCOME_LABELS, conditionLabel } from './labels.js'
import { durationText, shortTaipei } from './deskStatus.js'

export const SEEN_STORAGE_KEY = 'desk-triggers-seen'

/** "1D" / "1H" / "5m" watch condition in plain words, e.g. "收盤站上 41.00". */
export function watchConditionText(w) {
  const label = conditionLabel(w?.condition)
  if (w?.target_price != null) return `${label} ${num(w.target_price)}`
  if (w?.target_pct != null) return `${label} ${pct(w.target_pct, { sign: true })}`
  return label
}

const LEVEL_NAMES = { TARGET: '目標價', VWAP: 'VWAP', SMA20: '20 均線' }

/** The line a watch waits for: "VWAP 99.20"; null when it waits for a pattern or a move. */
export function watchLevelText(w) {
  if (w?.level_price == null) return null
  return `${LEVEL_NAMES[w.level_kind] || ''} ${num(w.level_price)}`.trim()
}

/** How far the watch is from firing: { text, near }. `distance_pct` is signed: + = the price must rise to the line. */
export function watchDistance(w) {
  if (w?.last_price == null) return { text: '還沒有價格', near: false }
  if (w.condition === 'PCT_MOVE') {
    return { text: w.move_pct == null ? '—' : `最近一根 ${pct(w.move_pct, { sign: true })}`, near: false }
  }
  if (w.distance_pct == null) return { text: w.condition === 'SQUEEZE_BREAKOUT' ? '看形態，沒有固定價位' : '—', near: false }
  const d = Number(w.distance_pct)
  const size = pct(String(w.distance_pct).replace(/^[+-]/, ''))
  const near = Math.abs(d) <= 0.5
  if (w.condition === 'RECLAIM_VWAP' || w.condition === 'RECLAIM_SMA20') {
    return d > 0 ? { text: `還差 +${size}`, near } : { text: `已在線上方 ${size}，要先回落再站回`, near: false }
  }
  const mustFall = w.condition === 'CLOSE_BELOW' || w.condition === 'BREAK_LOW'
  if (mustFall ? d >= 0 : d <= 0) return { text: '已到價，等下一次檢查', near: true }
  return { text: `還差 ${mustFall ? '−' : '+'}${size}`, near }
}

/** Why a watch is not being checked now, or null. */
export function watchPausedText(w) {
  if (!w?.paused) return null
  return w.expires_before_open ? '開盤前就會到期，不會再檢查' : '非盤中，開盤後才檢查'
}

export const HELD_REASONS = {
  NEWS: '一般媒體新聞',
  KLINE_ALERT: '日線形態警示',
  MTF_SETUP: '逆勢共振訊號',
}

/** [["日線形態警示", 16], ...], largest group first. */
export function heldGroups(items) {
  const n = new Map()
  for (const it of Array.isArray(items) ? items : []) {
    const label = HELD_REASONS[it?.type] || String(it?.type ?? '—')
    n.set(label, (n.get(label) || 0) + 1)
  }
  return [...n].sort((a, b) => b[1] - a[1])
}

/** Sentence on the next hourly review. */
export function reviewText(held) {
  if (!held) return '無法讀取下次總覽'
  if (held.policy_on === false) return '觸發分級已關閉：每個訊號都會直接交給 AI，沒有每小時總覽'
  const r = held.review
  if (!r) return '近期沒有排定的總覽'
  if (r.due_now) return '總覽時間已到，等待後台程式送出'
  const at = shortTaipei(r.due_utc) ?? '—'
  return r.will_run ? `下次總覽：${at}（台北）` : `下次總覽時間：${at}（台北），屆時有待審訊號或持倉才會執行`
}

const TRADE_WORDS = { BUY: '買入', SELL: '賣出' }

/** One line per trade idea of a trigger: { text, reason }. */
export function tradeLines(outcome) {
  return (outcome?.trades || []).map((t) => {
    const what = TRADE_WORDS[t.action] ? `${TRADE_WORDS[t.action]} ${t.symbol}` : t.symbol
    if (t.state === 'ORDERED') return { text: `${what}：${ORDER_STATUS_LABELS[t.order_status]?.label || t.order_status}`, reason: null }
    if (t.state === 'DEFERRED') return { text: `${what}：延到開盤再驗證`, reason: t.reason }
    // The risk review turns a refused idea into a HOLD, so the original action is no longer known here.
    return { text: TRADE_WORDS[t.action] ? `想${what}，被擋下` : `${what} 的交易提案被擋下`, reason: t.reason }
  })
}

/** Chip of a trigger's outcome: { label, tone }. */
export function outcomeChip(outcome) {
  switch (outcome?.code) {
    case 'ORDERED': {
      const acts = [...new Set((outcome.trades || []).filter((t) => t.state === 'ORDERED').map((t) => TRADE_WORDS[t.action] || t.action))]
      return { label: `已下單：${acts.join('、')}`, tone: 'ok' }
    }
    case 'REFUSED': return { label: '提案被擋下', tone: 'bad' }
    case 'DEFERRED': return { label: '延到開盤', tone: 'waiting' }
    case 'HOLD': return { label: '觀望 HOLD', tone: 'neutral' }
    case 'QUEUED': return { label: '排隊等 AI', tone: 'waiting' }
    case 'RUNNING': return { label: 'AI 研究中', tone: 'waiting' }
    case 'FAILED': return { label: OUTCOME_LABELS[outcome.status]?.label || '研究失敗', tone: 'bad' }
    case 'NO_RUN': return { label: '沒有研究紀錄', tone: 'neutral' }
    default: return { label: String(outcome?.code ?? '—'), tone: 'neutral' }
  }
}

/** The sentence at the top of the trigger card: what is active right now, in plain words. */
export function leadText(data, { workerDown = false } = {}) {
  if (!data) return ''
  const watches = data.watches?.length || 0
  const waiting = data.held_back?.count || 0
  const running = (data.running || []).filter((r) => !r.suspect).length
  const parts = []
  if (running > 0) parts.push('AI 正在研究')
  if (watches > 0) parts.push(`${watches} 個追蹤器${workerDown || data.watches.every((w) => w.paused) ? '等待中' : '監看中'}`)
  if (watches === 0 && (running > 0 || waiting > 0)) parts.push('沒有生效中的追蹤器')
  if (waiting > 0) parts.push(`${waiting} 則訊號等待下次總覽`)
  const session = data.market?.session
  const open = shortTaipei(data.market?.next_rth_open_utc)
  const closed = session && session !== 'RTH' ? `現在不是盤中時段${open ? `，${open}（台北）開盤` : ''}。` : ''
  const main = parts.length > 0 ? `${parts.join('，')}。` : '目前沒有生效中的觸發。'
  return `${closed}${main}`
}

// ---- which triggers are new since the user last marked them read -------------------------------

const time = (t) => Date.parse(t?.received_utc)

/** Marker for "everything up to now is read": the newest trigger's time, plus the ids received at that same time. */
export function seenMarker(data) {
  const latest = Array.isArray(data?.latest) ? data.latest : []
  const times = latest.map(time).filter(Number.isFinite)
  const at = times.length > 0 ? Math.max(...times) : Date.parse(data?.checked_utc)
  if (!Number.isFinite(at)) return null
  return { at, ids: latest.filter((t) => time(t) === at).map((t) => t.event_id) }
}

/** Ids of the triggers that came after the marker. No marker (first visit) = nothing is new. */
export function newTriggerIds(latest, seen) {
  if (!seen || !Array.isArray(latest)) return []
  return latest.filter((t) => time(t) > seen.at || (time(t) === seen.at && !seen.ids.includes(t.event_id))).map((t) => t.event_id)
}

export function parseSeen(raw) {
  try {
    const v = JSON.parse(raw)
    return v && Number.isFinite(v.at) && Array.isArray(v.ids) ? { at: v.at, ids: v.ids } : null
  } catch {
    return null
  }
}

/** "3 分鐘前" from an age in seconds, e.g. a trigger's `age_seconds`. */
export function agoText(seconds) {
  const d = durationText(seconds)
  return d ? `${d}前` : '—'
}
